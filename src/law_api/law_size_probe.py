"""law_size_probe.py — 후보 법령(민법 제외 top20)의 분량을 법제처 API로 잰다.

각 법령의 현행 본문을 받아 다음을 센다 (부칙·별표 제외)
  조문 수, 항 수, 호 수, 본문 글자 수(공백 제외), 예상 A4 쪽수, KG 노드 수(조·항 단위)

실행 (Ubuntu/WSL):  LAW_OC=값 python3 law_size_probe.py
결과: 같은 폴더의 law_size_out/law_sizes.csv, law_sizes.md, raw/*.xml
"""
from __future__ import annotations

import csv
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# (순위, 정식 명칭, 해석례 인용 건수) — 법령해석례 8,927건 집계, 민법 제외, 법·시행령 구분
LAWS = [
    (1, "건축법", 998), (2, "국토의 계획 및 이용에 관한 법률", 834), (3, "주택법", 762),
    (4, "건축법 시행령", 558), (5, "지방자치법", 440), (6, "도시 및 주거환경정비법", 353),
    (7, "산지관리법", 320), (8, "초ㆍ중등교육법", 270), (9, "주택법 시행령", 264),
    (10, "국가공무원법", 244), (11, "공익사업을 위한 토지 등의 취득 및 보상에 관한 법률", 227),
    (12, "고등교육법", 222), (13, "도로법", 207), (14, "지방공기업법", 198), (15, "도시개발법", 196),
    (16, "지방공무원법", 190), (17, "공공기관의 운영에 관한 법률", 185),
    (18, "산업집적활성화 및 공장설립에 관한 법률", 183), (19, "농지법", 180), (20, "공동주택관리법", 166),
]
CHARS_PER_PAGE = 1600       # A4·10pt 한글 본문 기준 대략값(쪽수는 추정치)

OC = (os.environ.get("LAW_OC") or "").strip()
if not re.fullmatch(r"[A-Za-z0-9._-]+", OC or "-") or not OC:
    sys.exit("LAW_OC 환경변수로 OC 값을 넘겨 주세요(영문·숫자만).")
BASE = os.environ.get("LAW_BASE", "https://www.law.go.kr/DRF")
OUT = Path(__file__).resolve().parent / "law_size_out"
RAW = OUT / "raw"
RAW.mkdir(parents=True, exist_ok=True)


def call(endpoint: str, params: dict, raw_name: str):
    url = f"{BASE}/{endpoint}?" + urllib.parse.urlencode(dict(params, OC=OC))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
    (RAW / raw_name).write_bytes(body)
    time.sleep(1.0)
    return ET.fromstring(body)


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").replace("·", "ㆍ")


def text_of(el) -> str:
    return "".join(el.itertext()) if el is not None else ""


rows = []
for rank, name, n_cited in LAWS:
    rec = {"순위": rank, "법령": name, "해석례_인용": n_cited}
    try:
        root = call("lawSearch.do", {"target": "law", "type": "XML", "query": name, "display": 20},
                    f"search_{rank:02d}.xml")
        pick = None
        for it in root.iter("law"):
            if norm(it.findtext("법령명한글")) == norm(name):
                pick = it
                break
        if pick is None:
            rec["비고"] = "검색 결과에서 같은 이름을 찾지 못함"
            rows.append(rec)
            print(f"{rank:2d} {name}: 이름 불일치")
            continue
        mst = pick.findtext("법령일련번호")
        rec.update({"MST": mst, "시행일자": pick.findtext("시행일자"), "소관부처": pick.findtext("소관부처명")})
        body = call("lawService.do", {"target": "law", "type": "XML", "MST": mst}, f"law_{rank:02d}.xml")
        units = [u for u in body.iter("조문단위") if (u.findtext("조문여부") or "").strip() == "조문"]
        n_hang = sum(len(u.findall(".//항")) for u in units)
        n_ho = sum(len(u.findall(".//호")) for u in units)
        n_nohang = sum(1 for u in units if not u.findall(".//항"))
        chars = sum(len(re.sub(r"\s+", "", text_of(u))) for u in units)
        rec.update({"조문수": len(units), "항수": n_hang, "호수": n_ho, "글자수": chars,
                    "예상A4쪽": round(chars / CHARS_PER_PAGE), "KG노드수": n_hang + n_nohang})
        print(f"{rank:2d} {name}: 조문 {len(units)} · 항 {n_hang} · {chars:,}자 · 약 {rec['예상A4쪽']}쪽")
    except Exception as e:                       # 한 법령이 실패해도 나머지는 계속
        rec["비고"] = f"오류: {e}"
        print(f"{rank:2d} {name}: 오류 {e}")
    rows.append(rec)

cols = ["순위", "법령", "해석례_인용", "조문수", "항수", "호수", "글자수", "예상A4쪽", "KG노드수",
        "시행일자", "소관부처", "MST", "비고"]
with open(OUT / "law_sizes.csv", "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=cols)
    w.writeheader()
    w.writerows(rows)
lines = ["| " + " | ".join(cols[:10]) + " |", "|" + "---|" * 10]
for r in rows:
    lines.append("| " + " | ".join(str(r.get(c, "")) for c in cols[:10]) + " |")
(OUT / "law_sizes.md").write_text("\n".join(lines), encoding="utf-8")
print(f"\n완료: {OUT / 'law_sizes.csv'}")
