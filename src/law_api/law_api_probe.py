"""law_api_probe.py — 법제처 Open API로 데이터셋 구축이 가능한지 확인하는 샘플 테스트.

확인하는 것
  0) 인증(OC) 동작: 매뉴얼의 예시 호출(target=eflaw, 자동차관리법)
  1) 법제처 법령해석례 검색(target=expc): 키워드별 전체 건수(totalCnt)
  2) 법제처 법령해석례 본문: 실제 필드 이름, '관련법령' 필드 유무와 형식, 다중법 분포
  3) 중앙부처 1차 해석(국토교통부, target=molitCgmExpc): 같은 항목을 비교용으로 확인
  4) 그래프 원천: 법령 검색 -> 위임법령(lsDelegated), 3단비교(thdCmp)

실행 (Windows, 표준 라이브러리만 사용)
  PowerShell:  $env:LAW_OC="발급받은OC값"; python law_api_probe.py
  cmd:         set LAW_OC=발급받은OC값 && python law_api_probe.py

결과: 이 파일과 같은 폴더의 law_api_probe_out 폴더
  summary.txt        사람이 읽는 요약 (중간에 실패해도 그때까지의 내용이 저장됨)
  expc_samples.csv   본문 샘플의 주요 필드와 관련법령 파싱 결과
  raw/               모든 원본 응답
"""

from __future__ import annotations

import csv
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

OC = (os.environ.get("LAW_OC") or (sys.argv[1] if len(sys.argv) > 1 else "")).strip()
if not OC:
    sys.exit("LAW_OC 환경변수(또는 첫 번째 인자)로 OC 값을 넘겨 주세요.")
if not re.fullmatch(r"[A-Za-z0-9._-]+", OC):
    sys.exit("OC 값에 영문·숫자 이외의 문자가 섞여 있습니다. 한/영 키를 영문으로 바꾸고 "
             "다시 입력하세요. (한글 입력 상태에서 지운 글자의 일부가 남는 경우가 많습니다)")

BASE = os.environ.get("LAW_BASE", "https://www.law.go.kr/DRF")
OUT = Path(__file__).resolve().parent / "law_api_probe_out"
RAW = OUT / "raw"
RAW.mkdir(parents=True, exist_ok=True)

KEYWORDS = ["신용정보", "자본시장", "금융", "은행", "보험", "전자금융", "건축", "조세"]
N_BODIES = 30          # 법제처 해석례 본문을 받아 볼 건수
N_MOLIT = 5            # 국토교통부 1차 해석 본문 건수
SLEEP = 0.5            # 호출 간격(초). 대량 수집 때는 1초 이상 권장

LAW_RE = re.compile(r"「([^」]+)」")
ART_RE = re.compile(r"제\s*\d+\s*조(?:\s*의\s*\d+)?(?:\s*제\s*\d+\s*항)?")
FIELDS = ["안건명", "안건번호", "해석일자", "해석기관명", "질의기관명",
          "질의요지", "회답", "이유", "관련법령"]

log_lines: list[str] = []


def log(msg=""):
    print(msg)
    log_lines.append(str(msg))
    (OUT / "summary.txt").write_text("\n".join(log_lines), encoding="utf-8")


def call(endpoint, params, raw_name):
    """호출하고 XML 루트를 돌려준다. 실패·오류 응답이면 이유를 기록하고 None."""
    q = dict(params, OC=OC)
    url = f"{BASE}/{endpoint}?" + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        log(f"  [HTTP {e.code}] {endpoint} {params}")
        return None
    except Exception as e:
        log(f"  [연결 실패] {endpoint} {params} -> {e}")
        return None
    finally:
        time.sleep(SLEEP)
    (RAW / raw_name).write_bytes(body)
    head = body[:400].decode("utf-8", "replace")
    if head.lstrip().lower().startswith(("<!doctype", "<html")):
        plain = re.sub(r"<[^>]+>|\s+", " ", head)[:200]
        log(f"  [XML 대신 HTML 응답: 인증·권한 문제일 수 있음] {raw_name}: {plain}")
        return None
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        log(f"  [XML 파싱 실패] {raw_name}: {head[:200]!r}")
        return None
    if len(list(root)) == 0 or root.tag.lower() in ("error", "result", "response"):
        log(f"  [내용 없는 응답 또는 오류] {raw_name}: {head[:300]!r}")
    return root


def first_text(root, *names):
    for el in root.iter():
        if el.tag in names and (el.text or "").strip():
            return el.text.strip()
    return ""


def items(root):
    """검색 결과의 항목 노드(자식 태그를 3개 이상 가진 노드)."""
    return [el for el in root.iter() if el is not root and len(list(el)) > 2]


def item_id(it):
    for name in ("법령해석례일련번호", "법령해석일련번호"):
        v = first_text(it, name)
        if v:
            return v
    for el in it:
        if "일련번호" in el.tag and (el.text or "").strip():
            return el.text.strip()
    return it.get("id", "")


def schema(root, depth_limit=2):
    """응답의 태그 구조를 짧게 요약한다(실제 필드 이름 확인용)."""
    tags = []
    for el in root.iter():
        if el is root:
            continue
        if el.tag not in tags:
            tags.append(el.tag)
        if len(tags) >= 30:
            break
    return f"<{root.tag}> " + ", ".join(tags)


def parse_body(root, eid, source):
    rel = first_text(root, "관련법령")
    reason = first_text(root, "이유")
    laws_rel = sorted(set(LAW_RE.findall(rel)))
    return {
        "출처": source,
        "ID": eid,
        "안건명": first_text(root, "안건명")[:80],
        "해석기관명": first_text(root, "해석기관명"),
        "질의기관명": first_text(root, "질의기관명"),
        "질의요지_길이": len(first_text(root, "질의요지")),
        "회답_길이": len(first_text(root, "회답")),
        "이유_길이": len(reason),
        "관련법령_원문": rel.replace("\n", " / ")[:500],
        "관련법령_법령수": len(laws_rel),
        "관련법령_조문수": len(ART_RE.findall(rel)),
        "이유_인용법령수": len(set(LAW_RE.findall(reason))),
        "관련법령_법령목록": "; ".join(laws_rel),
        "없는_필드": ",".join(f for f in FIELDS if not first_text(root, f)),
    }


def report_bodies(rows, label):
    if not rows:
        log(f"  {label}: 본문 0건")
        return
    dist: dict[str, int] = {}
    for r in rows:
        k = r["관련법령_법령수"]
        k = "3+" if k >= 3 else str(k)
        dist[k] = dist.get(k, 0) + 1
    log(f"  {label}: 본문 {len(rows)}건 · 관련법령 법령 수 분포 {dict(sorted(dist.items()))}")
    log(f"  {label}: 관련법령이 빈 건수 {sum(1 for r in rows if not r['관련법령_원문'])}")
    missing: dict[str, int] = {}
    for r in rows:
        for f in filter(None, r["없는_필드"].split(",")):
            missing[f] = missing.get(f, 0) + 1
    if missing:
        log(f"  {label}: 비어 있는 필드(건수) {missing}")


rows: list[dict] = []

# ── 0) 인증 확인: 매뉴얼 예시 호출 ───────────────────────────────────────────
log("=== 0. 인증 확인 (target=eflaw, 자동차관리법) ===")
root = call("lawSearch.do", {"target": "eflaw", "type": "XML", "query": "자동차관리법"}, "auth_check.xml")
if root is None or not items(root):
    log("  인증 확인 실패. raw/auth_check.xml을 열어 오류 문구를 확인하세요. 이후 단계도 시도합니다.")
else:
    log(f"  정상: totalCnt={first_text(root, 'totalCnt')} · {schema(root)}")

# ── 1) 법제처 법령해석례 검색 ────────────────────────────────────────────────
log("\n=== 1. 법제처 법령해석례 검색 (target=expc) ===")
ids: list[str] = []
for kw in KEYWORDS:
    root = call("lawSearch.do", {"target": "expc", "type": "XML", "query": kw,
                                 "display": 20, "page": 1}, f"search_expc_{kw}.xml")
    if root is None:
        continue
    its = items(root)
    log(f"  {kw}: totalCnt={first_text(root, 'totalCnt')} · 이번 페이지 {len(its)}건")
    if kw == KEYWORDS[0]:
        log(f"  응답 구조: {schema(root)}")
    ids += [i for i in (item_id(it) for it in its) if i]
ids = list(dict.fromkeys(ids))[:N_BODIES]
log(f"  본문 조회 대상 ID {len(ids)}개")

# ── 2) 법제처 법령해석례 본문 ────────────────────────────────────────────────
log("\n=== 2. 법제처 법령해석례 본문 (lawService target=expc) ===")
expc_rows = []
for k, eid in enumerate(ids):
    root = call("lawService.do", {"target": "expc", "type": "XML", "ID": eid}, f"expc_{eid}.xml")
    if root is None:
        continue
    if k == 0:
        log(f"  응답 구조: {schema(root)}")
    r = parse_body(root, eid, "법제처")
    expc_rows.append(r)
    if k < 3:
        log(f"  [샘플 {eid}] 관련법령 원문: {r['관련법령_원문'][:300]!r}")
report_bodies(expc_rows, "법제처")
rows += expc_rows

# ── 3) 중앙부처 1차 해석: 국토교통부 (가이드 샘플로 확인된 target) ───────────
log("\n=== 3. 국토교통부 1차 해석 (target=molitCgmExpc) ===")
molit_rows = []
root = call("lawSearch.do", {"target": "molitCgmExpc", "type": "XML", "query": "주택",
                             "display": 10, "page": 1}, "search_molit.xml")
molit_ids = []
if root is not None:
    its = items(root)
    log(f"  목록: totalCnt={first_text(root, 'totalCnt')} · {len(its)}건 · {schema(root)}")
    molit_ids = [i for i in (item_id(it) for it in its) if i][:N_MOLIT]
if not molit_ids:
    molit_ids = ["315912"]                    # 가이드의 샘플 ID
    log("  목록에서 ID를 얻지 못해 가이드 샘플 ID 315912로 본문만 확인합니다.")
for k, eid in enumerate(molit_ids):
    root = call("lawService.do", {"target": "molitCgmExpc", "type": "XML", "ID": eid},
                f"molit_{eid}.xml")
    if root is None:
        continue
    if k == 0:
        log(f"  응답 구조: {schema(root)}")
    r = parse_body(root, eid, "국토교통부")
    molit_rows.append(r)
    if k < 2:
        log(f"  [샘플 {eid}] 관련법령 원문: {r['관련법령_원문'][:300]!r}")
report_bodies(molit_rows, "국토교통부")
rows += molit_rows

if rows:
    with open(OUT / "expc_samples.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

# ── 4) 그래프 원천: 위임법령, 3단비교 ────────────────────────────────────────
log("\n=== 4. 그래프 원천 (자본시장법 기준) ===")
LAW_NAME = "자본시장과 금융투자업에 관한 법률"
root = call("lawSearch.do", {"target": "law", "type": "XML", "query": LAW_NAME}, "search_law.xml")
law_id = mst = ""
if root is not None:
    its = items(root)
    log(f"  법령 검색 {len(its)}건 · {schema(root)}")
    pick = next((it for it in its if first_text(it, "법령명한글") == LAW_NAME), its[0] if its else None)
    if pick is not None:
        law_id = first_text(pick, "법령ID")
        mst = first_text(pick, "법령일련번호")
        log(f"  선택: {first_text(pick, '법령명한글')} · 법령ID={law_id} · MST={mst}")

if law_id or mst:
    p = {"target": "lsDelegated", "type": "XML"}
    p.update({"ID": law_id} if law_id else {"MST": mst})
    r = call("lawService.do", p, "lsDelegated.xml")
    log(f"  위임법령(lsDelegated): {'수신 · ' + schema(r) if r is not None else '실패'}")
if mst:
    for knd in (None, "1", "2"):
        p = {"target": "thdCmp", "type": "XML", "MST": mst}
        if knd:
            p["knd"] = knd
        r = call("lawService.do", p, f"thdCmp_knd{knd or 'none'}.xml")
        log(f"  3단비교(thdCmp, knd={knd}): {'수신 · ' + schema(r) if r is not None else '실패'}")

log(f"\n완료. 결과 폴더: {OUT}")
