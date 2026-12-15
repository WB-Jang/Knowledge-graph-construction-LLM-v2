"""build_moleg_pairs.py — 법제처 법령해석례로 기존 FSC 평가셋과 같은 형태의 데이터셋을 만든다.

기존 방식과 같게: 질의 = 질의요지, 정답 = 회답·이유에 직접 인용된 조문(KG 30개 법령만).

단계 (각 단계는 이어서 실행 가능 — 중간에 끊겨도 다시 실행하면 이어 받는다)
  list    전체 해석례 목록을 받는다            -> out/list.csv
  bodies  본문을 받는다(이미 받은 건 건너뜀)     -> out/bodies/<ID>.xml
  build   인용 조문을 추출해 데이터셋을 만든다   -> out/moleg_review.csv, out/moleg_test_pairs.jsonl, out/stats.txt

실행 (Ubuntu/WSL)
  LAW_OC=값 python3 build_moleg_pairs.py --nodes /mnt/c/Users/eeari/Desktop/Financial_HGT/data/nodes.csv
  옵션: --steps list,bodies,build  --since 20160101  --sleep 1.0  --max_bodies 0(전체)

같은 폴더에 cite_extract.py 가 있어야 한다.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cite_extract import KG_IDS, _SURFACE, _compact, extract  # noqa: E402

BASE = os.environ.get("LAW_BASE", "https://www.law.go.kr/DRF")


def get_oc() -> str:
    oc = (os.environ.get("LAW_OC") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", oc or "-"):
        sys.exit("LAW_OC 값이 비었거나 영문·숫자 이외의 문자가 섞여 있습니다.")
    if not oc:
        sys.exit("LAW_OC 환경변수로 OC 값을 넘겨 주세요.")
    return oc


def fetch(endpoint: str, params: dict, oc: str, sleep: float, retries: int = 3) -> bytes | None:
    url = f"{BASE}/{endpoint}?" + urllib.parse.urlencode(dict(params, OC=oc))
    for k in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read()
            time.sleep(sleep)
            return body
        except (urllib.error.URLError, TimeoutError) as e:
            print(f"  재시도 {k + 1}/{retries}: {e}")
            time.sleep(sleep * (k + 2) * 2)
    return None


def txt(root, tag: str) -> str:
    return (root.findtext(tag) or "").strip()


# ── 1. 목록 ─────────────────────────────────────────────────────────────────
def step_list(out: Path, oc: str, sleep: float) -> None:
    path = out / "list.csv"
    rows: list[dict] = []
    page, total = 1, None
    while True:
        body = fetch("lawSearch.do", {"target": "expc", "type": "XML", "display": 100, "page": page}, oc, sleep)
        if body is None:
            sys.exit(f"목록 {page}쪽을 받지 못했습니다. 다시 실행하면 처음부터 받습니다.")
        root = ET.fromstring(body)
        if total is None:
            total = int(txt(root, "totalCnt") or 0)
            print(f"전체 해석례 {total:,}건 · {-(-total // 100)}쪽")
            if total == 0:
                (out / "list_page1_raw.xml").write_bytes(body)
                sys.exit("totalCnt=0 입니다. list_page1_raw.xml을 확인하세요(검색어 없는 조회가 막혔을 수 있음).")
        items = root.findall("expc")
        for it in items:
            rows.append({k: txt(it, k) for k in ("법령해석례일련번호", "안건명", "안건번호", "질의기관명",
                                                  "회신기관명", "회신일자")})
        if page % 10 == 0:
            print(f"  {page}쪽 · 누적 {len(rows):,}건")
        if not items or len(rows) >= total:
            break
        page += 1
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"목록 저장: {path} ({len(rows):,}건)")


# ── 2. 본문 ─────────────────────────────────────────────────────────────────
def step_bodies(out: Path, oc: str, sleep: float, max_bodies: int) -> None:
    with open(out / "list.csv", encoding="utf-8-sig") as f:
        lst = list(csv.DictReader(f))
    bdir = out / "bodies"
    bdir.mkdir(exist_ok=True)
    todo = [r["법령해석례일련번호"] for r in lst if not (bdir / f"{r['법령해석례일련번호']}.xml").exists()]
    done = len(lst) - len(todo)
    if max_bodies:
        todo = todo[:max_bodies]
    print(f"본문: 이번에 받을 것 {len(todo):,}건 (이미 받은 것 {done:,}건) · 예상 {len(todo) * sleep / 60:.0f}분 이상")
    fail = 0
    for k, eid in enumerate(todo, 1):
        body = fetch("lawService.do", {"target": "expc", "type": "XML", "ID": eid}, oc, sleep)
        if body is None or b"<ExpcService" not in body[:500]:
            fail += 1
            continue
        (bdir / f"{eid}.xml").write_bytes(body)
        if k % 200 == 0:
            print(f"  {k:,}/{len(todo):,} · 실패 {fail}")
    print(f"본문 완료 · 실패 {fail}건(다시 실행하면 재시도)")


# ── 3. 데이터셋 ─────────────────────────────────────────────────────────────
def load_kg_articles(nodes_csv: str) -> tuple[set, set]:
    arts, hangs = set(), set()
    with open(nodes_csv, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            law = re.sub(r"\s+", "", r["law_nm"])
            art = re.sub(r"\s+", "", r["article_number"])
            arts.add((law, art))
            h = re.sub(r"\s+", "", r.get("hang_number") or "")
            if h:
                hangs.add((law, art, h if h.endswith("항") else f"제{h}항"))
    return arts, hangs


def nonkg_laws(text: str) -> set[str]:
    names = set()
    for n in re.findall(r"「([^」]+)」", _compact(text)):
        base = n[:-3] if n.endswith("시행령") else n
        if base not in _SURFACE:
            names.add(n)
    return names


def bucket(n: int) -> str:
    return "1" if n <= 1 else ("2" if n == 2 else "3+")


def step_build(out: Path, nodes_csv: str, since: str) -> None:
    arts, hangs = load_kg_articles(nodes_csv)
    bdir = out / "bodies"
    review, pairs = [], []
    st = Counter()
    for p in sorted(bdir.glob("*.xml")):
        try:
            root = ET.parse(p).getroot()
        except ET.ParseError:
            st["XML 파싱 실패"] += 1
            continue
        st["본문"] += 1
        date = txt(root, "해석일자")
        if since and date and date < since:
            st[f"{since} 이전 제외"] += 1
            continue
        q, ans, why = txt(root, "질의요지"), txt(root, "회답"), txt(root, "이유")
        if not q or not (ans or why):
            st["질의요지/회답 없음"] += 1
            continue
        cites = extract(ans + " " + why)
        if not cites:
            st["KG 인용 없음"] += 1
            continue
        in_kg = [c for c in cites if (c[0], c[1]) in arts]
        missing = [c for c in cites if (c[0], c[1]) not in arts]
        if not in_kg:
            st["인용 조문이 KG에 없음(개정·폐지 등)"] += 1
            continue
        pos_set = {f"{l}::{a}::{h}" if h and (l, a, h) in hangs else f"{l}::{a}" for l, a, h in in_kg}
        with_hang = {x.rsplit("::", 1)[0] for x in pos_set if x.count("::") == 2}
        pos = sorted(x for x in pos_set if x.count("::") == 2 or x not in with_hang)   # 항이 있으면 조 단위 중복 제거
        laws = sorted({l for l, _, _ in in_kg})
        other = nonkg_laws(ans + " " + why)
        st["채택"] += 1
        st[f"채택·KG법령 {bucket(len(laws))}개"] += 1
        st["채택·KG 밖 법령 인용 없음"] += int(not other)
        eid = p.stem
        review.append({
            "id": eid, "date": date, "title": txt(root, "안건명"),
            "jilui": q, "hoedap_iyu": (ans + " " + why).strip(),
            "auto_johang": " | ".join(f"{l} {a}" + (f" {h}" if h else "") for l, a, h in in_kg),
            "missing_in_kg": " | ".join(f"{l} {a}" for l, a, _ in missing),
            "num_kg_laws": len(laws), "kg_laws": "|".join(laws),
            "num_nonkg_laws": len(other), "nonkg_laws": "|".join(sorted(other)),
            "checking": "",
        })
        pairs.append({"query": q, "positives": pos, "num_laws": len(laws), "laws": "|".join(laws),
                      "source": "moleg_expc", "id": eid, "date": date, "num_nonkg_laws": len(other)})
    with open(out / "moleg_review.csv", "w", encoding="utf-8-sig", newline="") as f:
        if review:
            w = csv.DictWriter(f, fieldnames=list(review[0]))
            w.writeheader()
            w.writerows(review)
    with open(out / "moleg_test_pairs.jsonl", "w", encoding="utf-8") as f:
        for r in pairs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    lines = [f"{k}: {v:,}" for k, v in sorted(st.items())]
    (out / "stats.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n검수용: {out / 'moleg_review.csv'}\n평가셋: {out / 'moleg_test_pairs.jsonl'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", required=True, help="KG nodes.csv 경로 (Financial_HGT/data/nodes.csv)")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "moleg_out"))
    ap.add_argument("--steps", default="list,bodies,build")
    ap.add_argument("--since", default="", help="해석일자 하한 (예: 20160101). 비우면 전체")
    ap.add_argument("--sleep", type=float, default=1.0)
    ap.add_argument("--max_bodies", type=int, default=0, help="본문 최대 건수(시험용). 0이면 전체")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    steps = set(a.steps.split(","))
    if steps & {"list", "bodies"}:
        oc = get_oc()
    if "list" in steps:
        step_list(out, oc, a.sleep)
    if "bodies" in steps:
        step_bodies(out, oc, a.sleep, a.max_bodies)
    if "build" in steps:
        step_build(out, a.nodes, a.since)


if __name__ == "__main__":
    main()
