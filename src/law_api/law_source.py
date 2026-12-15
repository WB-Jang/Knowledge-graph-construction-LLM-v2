"""law_source.py — 법제처 Open API에서 법령 본문을 받아 파이프라인 입력(평문)으로 만든다.

PDF 경로(process_pdf.py)가 만들던 것과 같은 모양의 값을 돌려준다.
  doc_id / title : "법령명(법종)(제NNNNN호)(시행일자)"  ← PDF 파일명과 같은 형식
  content        : "제N조(제목) ① … \n1. … \n가. …" 형태의 평문

변환 로직(포맷터·파서·추출·평가)은 건드리지 않는다. 파서(split_into_units)가 쓰는 경계
— 조 제목 괄호, 원문자 항 번호, 줄 시작의 호 번호 — 가 유지되도록 조립만 한다.

지원 대상
  법령(법률·시행령·시행규칙)      : target=law
  행정규칙(고시·훈령·예규 등)      : target=admrul

표준 라이브러리만 사용한다. 인증은 LAW_OC 환경변수(.env 가능).
"""
from __future__ import annotations

import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import List, Optional

BASE = os.environ.get("LAW_BASE", "https://www.law.go.kr/DRF")
SLEEP = float(os.environ.get("LAW_API_SLEEP", "1.0"))

KIND_LAW = "law"
KIND_ADMRUL = "admrul"


class LawApiError(RuntimeError):
    """API 호출·응답 해석 실패."""


@dataclass
class LawCandidate:
    """검색 결과 한 건."""
    kind: str                 # KIND_LAW | KIND_ADMRUL
    serial: str               # 법령일련번호(MST) 또는 행정규칙일련번호
    name: str
    law_type: str             # 법률 / 대통령령 / 금융위원회고시 …
    number: str               # 공포번호 / 발령번호
    enforcement_date: str     # YYYYMMDD
    status: str = ""          # 현행 / 연혁 등


@dataclass
class LawSource:
    """파이프라인에 넘길 한 법령의 본문과 메타데이터."""
    kind: str
    serial: str
    name: str
    law_type: str
    number: str
    enforcement_date: str
    content: str
    raw_xml: bytes = field(repr=False, default=b"")

    @property
    def doc_id(self) -> str:
        return make_doc_id(self.name, self.law_type, self.number, self.enforcement_date)

    @property
    def law_number(self) -> str:
        return f"{self.law_type} {format_number(self.number)}".strip()


# ── 호출 ────────────────────────────────────────────────────────────────────
def get_oc() -> str:
    oc = (os.environ.get("LAW_OC") or "").strip()
    if not oc:
        raise LawApiError("LAW_OC 환경변수(.env)에 법제처 Open API OC 값을 넣어 주세요.")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", oc):
        raise LawApiError("LAW_OC 값에 영문·숫자 이외의 문자가 섞여 있습니다.")
    return oc


def fetch(endpoint: str, params: dict, retries: int = 3) -> bytes:
    """호출해서 응답 바이트를 돌려준다. HTML(인증 오류 안내)이 오면 예외."""
    url = f"{BASE}/{endpoint}?" + urllib.parse.urlencode(dict(params, OC=get_oc()))
    last: Optional[Exception] = None
    for k in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
            time.sleep(SLEEP)
            break
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(SLEEP * (k + 1) * 2)
    else:
        raise LawApiError(f"{endpoint} 호출 실패: {last}")
    head = body[:400].decode("utf-8", "replace").lstrip().lower()
    if head.startswith(("<!doctype", "<html")):
        plain = re.sub(r"<[^>]+>|\s+", " ", body[:600].decode("utf-8", "replace")).strip()
        raise LawApiError(f"XML 대신 HTML 응답(OC 인증·IP 등록 문제일 수 있음): {plain[:200]}")
    return body


def _parse(body: bytes) -> ET.Element:
    try:
        return ET.fromstring(body)
    except ET.ParseError as e:
        raise LawApiError(f"XML 파싱 실패: {e}: {body[:200]!r}")


# ── 작은 도우미 ─────────────────────────────────────────────────────────────
def _t(el: Optional[ET.Element], *tags: str) -> str:
    """el 바로 아래(없으면 하위 전체)에서 처음 나오는 비어 있지 않은 텍스트."""
    if el is None:
        return ""
    for tag in tags:
        v = el.findtext(tag)
        if v and v.strip():
            return v.strip()
    for tag in tags:
        for sub in el.iter(tag):
            v = "".join(sub.itertext()).strip()
            if v:
                return v
    return ""


def _norm_name(s: str) -> str:
    return re.sub(r"\s+", "", s or "").replace("·", "ㆍ")


def format_number(number: str) -> str:
    """공포번호·발령번호를 PDF 파일명과 같은 '제NNNNN호' 형식으로."""
    n = re.sub(r"^제|호$", "", (number or "").strip())
    if not n:
        return ""
    if n.isdigit():
        n = n.zfill(5)
    return f"제{n}호"


def make_doc_id(name: str, law_type: str, number: str, enforcement_date: str) -> str:
    """국가법령정보센터 PDF 파일명과 같은 형식: 법령명(법종)(제NNNNN호)(YYYYMMDD)."""
    parts = [name.strip()]
    if law_type:
        parts.append(f"({law_type})")
    if number:
        parts.append(f"({format_number(number)})")
    if enforcement_date:
        parts.append(f"({re.sub(r'[^0-9]', '', enforcement_date)})")
    return "".join(parts)


# ── 검색 ────────────────────────────────────────────────────────────────────
def search(name: str, kind: str = KIND_LAW, display: int = 50) -> List[LawCandidate]:
    """법령명으로 검색. kind=law는 현행 법령, kind=admrul은 행정규칙."""
    root = _parse(fetch("lawSearch.do", {"target": kind, "type": "XML",
                                         "query": name, "display": display}))
    out: List[LawCandidate] = []
    if kind == KIND_LAW:
        for it in root.iter("law"):
            out.append(LawCandidate(
                kind=kind,
                serial=_t(it, "법령일련번호"),
                name=_t(it, "법령명한글"),
                law_type=_t(it, "법령구분명"),
                number=_t(it, "공포번호"),
                enforcement_date=_t(it, "시행일자"),
                status=_t(it, "현행연혁코드"),
            ))
    else:
        for it in root.iter("admrul"):
            out.append(LawCandidate(
                kind=kind,
                serial=_t(it, "행정규칙일련번호"),
                name=_t(it, "행정규칙명"),
                law_type=_admrul_type(_t(it, "소관부처명"), _t(it, "행정규칙종류")),
                number=_t(it, "발령번호"),
                enforcement_date=_t(it, "시행일자", "발령일자"),
                status=_t(it, "현행연혁구분"),
            ))
    return [c for c in out if c.serial]


def find_exact(name: str) -> Optional[LawCandidate]:
    """정확히 같은 이름의 법령을 찾는다. 법령에서 먼저, 없으면 행정규칙에서."""
    want = _norm_name(name)
    for kind in (KIND_LAW, KIND_ADMRUL):
        hits = [c for c in search(name, kind) if _norm_name(c.name) == want]
        if hits:
            # 현행이 여럿이면(행정규칙 연혁 등) 시행일자가 가장 늦은 것
            current = [c for c in hits if c.status in ("현행", "")] or hits
            return max(current, key=lambda c: c.enforcement_date)
    return None


def _admrul_type(ministry: str, rule_type: str) -> str:
    """PDF 파일명과 같은 '금융위원회고시' 형식(소관부처명+종류)."""
    return f"{ministry}{rule_type}".strip()


# ── 본문 → 평문 ─────────────────────────────────────────────────────────────
def _with_prefix(number: str, content: str) -> str:
    """내용이 번호로 시작하지 않으면 번호를 앞에 붙인다(API가 대개 이미 붙여 준다)."""
    number, content = (number or "").strip(), (content or "").strip()
    if not content:
        return ""
    if not number or content.startswith(number) or content.startswith(number.rstrip(".")):
        return content
    return f"{number} {content}"


def _lines(text: str) -> List[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def render_law_text(root: ET.Element, include_addenda: bool = False) -> str:
    """target=law 본문 XML을 파서가 읽는 평문으로 조립한다.

    조·항·호·목을 각각 줄 단위로 내보낸다. 장·절 제목(조문여부=전문)도 그대로 넣어
    structural_index의 장·절이 채워지게 한다. 부칙은 그래프 노드로 추출되지 않으므로
    기본으로 넣지 않는다.
    """
    out: List[str] = []
    for unit in root.iter("조문단위"):
        body = _t(unit, "조문내용")
        if (unit.findtext("조문여부") or "").strip() != "조문":
            out.extend(_lines(body))                      # 제1장 총칙 등
            continue
        if not re.match(r"제\s*\d+\s*조", body):
            no = (unit.findtext("조문번호") or "").strip()
            branch = (unit.findtext("조문가지번호") or "").strip()
            title = (unit.findtext("조문제목") or "").strip()
            head = f"제{no}조" + (f"의{branch}" if branch and branch != "0" else "")
            head += f"({title})" if title else ""
            body = f"{head} {body}".strip()
        out.extend(_lines(body))
        for hang in unit.findall("항"):
            out.extend(_lines(_with_prefix(hang.findtext("항번호"), hang.findtext("항내용"))))
            for ho in hang.findall("호"):
                out.extend(_lines(_with_prefix(ho.findtext("호번호"), ho.findtext("호내용"))))
                for mok in ho.findall("목"):
                    out.extend(_lines(_with_prefix(mok.findtext("목번호"), mok.findtext("목내용"))))
    if include_addenda:
        for unit in root.iter("부칙단위"):
            out.extend(_lines(_t(unit, "부칙내용")))
    return "\n".join(out)


def render_admrul_text(root: ET.Element, include_addenda: bool = False) -> str:
    """target=admrul 본문 XML(조문내용이 평문으로 반복됨)을 평문으로 조립한다."""
    out: List[str] = []
    for el in root.iter("조문내용"):
        out.extend(_lines("".join(el.itertext())))
    if include_addenda:
        for el in root.iter("부칙내용"):
            out.extend(_lines("".join(el.itertext())))
    return "\n".join(out)


# ── 한 법령 받기 ────────────────────────────────────────────────────────────
def load(serial: str, kind: str = KIND_LAW, include_addenda: bool = False,
         efyd: str = "") -> LawSource:
    """일련번호(MST / 행정규칙일련번호)로 본문을 받아 LawSource를 만든다.

    efyd(시행일자 YYYYMMDD)를 주면 그날 기준으로 시행 중인 본문(target=eflaw)을 받는다.
    주지 않으면 target=law인데, 이 본문은 공포된 전체 내용이라 아직 시행 전인 조문까지
    섞여 있을 수 있다(시행일이 여러 단계로 나뉜 개정).
    """
    if kind == KIND_LAW:
        params = {"target": "law", "type": "XML", "MST": serial}
        if efyd:
            params.update(target="eflaw", efYd=re.sub(r"[^0-9]", "", efyd))
        body = fetch("lawService.do", params)
        root = _parse(body)
        info = root.find("기본정보")
        if info is None:
            info = root
        src = LawSource(
            kind=kind, serial=serial,
            name=_t(info, "법령명_한글", "법령명한글"),
            law_type=_t(info, "법종구분", "법령구분명"),
            number=_t(info, "공포번호"),
            enforcement_date=_t(info, "시행일자"),
            content=render_law_text(root, include_addenda),
            raw_xml=body,
        )
    elif kind == KIND_ADMRUL:
        body = fetch("lawService.do", {"target": "admrul", "type": "XML", "ID": serial})
        root = _parse(body)
        info = root.find("행정규칙기본정보")
        if info is None:
            info = root
        src = LawSource(
            kind=kind, serial=serial,
            name=_t(info, "행정규칙명"),
            law_type=_admrul_type(_t(info, "소관부처명"), _t(info, "행정규칙종류")),
            number=_t(info, "발령번호"),
            enforcement_date=_t(info, "시행일자", "발령일자"),
            content=render_admrul_text(root, include_addenda),
            raw_xml=body,
        )
    else:
        raise LawApiError(f"알 수 없는 종류: {kind}")
    if not src.name or not src.content.strip():
        raise LawApiError(
            f"본문을 해석하지 못했습니다(kind={kind}, serial={serial}). "
            f"응답 앞부분: {body[:300].decode('utf-8', 'replace')!r}")
    return src


def load_by_name(name: str, include_addenda: bool = False) -> LawSource:
    """법령명(정식 명칭)으로 현행 본문을 받는다."""
    cand = find_exact(name)
    if cand is None:
        raise LawApiError(f"'{name}'과 이름이 정확히 같은 법령·행정규칙을 찾지 못했습니다.")
    # 검색 결과의 시행일자가 현재 시행 기준이며 국가법령정보센터 PDF 파일명과도 같다.
    # 그 날짜로 본문을 받아야 아직 시행 전인 조문이 섞이지 않는다.
    src = load(cand.serial, cand.kind, include_addenda,
               efyd=cand.enforcement_date if cand.kind == KIND_LAW else "")
    if cand.enforcement_date:
        src.enforcement_date = cand.enforcement_date
    return src
