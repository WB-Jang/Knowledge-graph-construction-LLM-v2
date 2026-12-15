"""law_source: API XML → 평문 조립이 기존 파서(split_into_units)와 맞물리는지 확인."""
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src"))

from law_api import law_source as ls  # noqa: E402
from utils.text_processor import split_into_units  # noqa: E402

LAW_XML = """<법령>
  <기본정보>
    <법령ID>000001</법령ID><공포번호>436</공포번호>
    <법종구분 법종구분코드="A0002">법률</법종구분>
    <법령명_한글><![CDATA[시험법]]></법령명_한글>
    <시행일자>20250131</시행일자>
  </기본정보>
  <조문>
    <조문단위><조문번호>1</조문번호><조문여부>전문</조문여부>
      <조문내용><![CDATA[제1장 총칙]]></조문내용></조문단위>
    <조문단위><조문번호>1</조문번호><조문여부>조문</조문여부><조문제목>목적</조문제목>
      <조문내용><![CDATA[제1조(목적) 이 법은 시험을 목적으로 한다.]]></조문내용></조문단위>
    <조문단위><조문번호>2</조문번호><조문여부>조문</조문여부><조문제목>정의</조문제목>
      <조문내용><![CDATA[제2조(정의) 이 법에서 사용하는 용어의 뜻은 다음과 같다.]]></조문내용>
      <항>
        <호><호번호>1.</호번호><호내용><![CDATA[1. "갑"이란 「보험업법」 제2조에 따른 자를 말한다.]]></호내용>
          <목><목번호>가.</목번호><목내용><![CDATA[가. 첫째 목]]></목내용></목>
          <목><목번호>나.</목번호><목내용><![CDATA[나. 둘째 목]]></목내용></목>
        </호>
        <호><호번호>2.</호번호><호내용><![CDATA["을"이란 갑이 아닌 자를 말한다.]]></호내용></호>
      </항>
    </조문단위>
    <조문단위><조문번호>2</조문번호><조문여부>전문</조문여부>
      <조문내용><![CDATA[제2장 의무]]></조문내용></조문단위>
    <조문단위><조문번호>3</조문번호><조문가지번호>2</조문가지번호><조문여부>조문</조문여부>
      <조문제목>신고</조문제목>
      <조문내용><![CDATA[제3조의2(신고)]]></조문내용>
      <항><항번호>①</항번호><항내용><![CDATA[① 갑은 제1조에 따라 신고하여야 한다.]]></항내용></항>
      <항><항번호>②</항번호><항내용><![CDATA[을은 신고할 수 있다.]]></항내용></항>
    </조문단위>
  </조문>
  <부칙><부칙단위><부칙내용><![CDATA[부칙 <제436호, 2025. 1. 31.>
제1조(시행일) 이 법은 공포한 날부터 시행한다.]]></부칙내용></부칙단위></부칙>
</법령>"""

ADMRUL_XML = """<AdmRulService>
  <행정규칙기본정보>
    <행정규칙명>시험감독규정</행정규칙명><행정규칙종류>고시</행정규칙종류>
    <발령번호>2026-9</발령번호><시행일자>20260317</시행일자><소관부처명>금융위원회</소관부처명>
  </행정규칙기본정보>
  <조문내용><![CDATA[제1장 총칙]]></조문내용>
  <조문내용><![CDATA[제1조(목적) 이 규정은 시험을 목적으로 한다.]]></조문내용>
  <조문내용><![CDATA[제2조(보고) ① 갑은 보고하여야 한다.
② 을은 보고할 수 있다.]]></조문내용>
</AdmRulService>"""


def test_doc_id_matches_pdf_filename_format():
    assert ls.make_doc_id("보험업법", "법률", "20436", "20250131") == "보험업법(법률)(제20436호)(20250131)"
    assert ls.make_doc_id("자본시장과 금융투자업에 관한 법률 시행규칙", "총리령", "2034", "20250602") \
        == "자본시장과 금융투자업에 관한 법률 시행규칙(총리령)(제02034호)(20250602)"
    assert ls.make_doc_id("금융투자업규정", "금융위원회고시", "2026-9", "20260317") \
        == "금융투자업규정(금융위원회고시)(제2026-9호)(20260317)"


def test_law_text_feeds_existing_parser():
    text = ls.render_law_text(ET.fromstring(LAW_XML))
    assert "부칙" not in text
    units = split_into_units(text)["main_raw"]
    got = [(u["article_number"], u["hang_number"], u["ho_number"], u["structural_index"][0]) for u in units]
    assert got == [
        ("제1조", None, None, 1),
        ("제2조", None, 1, 1),      # 항 없는 조 → 호 단위
        ("제2조", None, 2, 1),
        ("제3조의2", 1, None, 2),   # 항 단위, 제2장
        ("제3조의2", 2, None, 2),
    ]
    assert units[0]["article_title"] == "목적"
    # 번호가 빠진 호·항 내용에는 번호를 붙여 준다
    assert '2. "을"이란' in units[2]["full_text"]
    assert "② 을은" in units[4]["full_text"]
    # 목은 호에 딸려 간다
    assert "나. 둘째 목" in units[1]["full_text"]
    assert units[1]["cross_law_refs"] == ["「보험업법」 제2조"]
    assert units[3]["intra_law_refs"] == ["제1조"]


def test_addenda_optional_and_not_main_units():
    text = ls.render_law_text(ET.fromstring(LAW_XML), include_addenda=True)
    units = split_into_units(text)
    assert len(units["main_raw"]) == 5
    assert [u["article_number"] for u in units["back_raw"]] == ["제1조"]


def test_admrul_text_feeds_existing_parser():
    text = ls.render_admrul_text(ET.fromstring(ADMRUL_XML))
    units = split_into_units(text)["main_raw"]
    assert [(u["article_number"], u["hang_number"]) for u in units] == [
        ("제1조", None), ("제2조", 1), ("제2조", 2)]


def test_load_builds_source(monkeypatch):
    monkeypatch.setattr(ls, "fetch", lambda endpoint, params, retries=3:
                        (LAW_XML if params["target"] == "law" else ADMRUL_XML).encode("utf-8"))
    law = ls.load("1", ls.KIND_LAW)
    assert law.doc_id == "시험법(법률)(제00436호)(20250131)"
    assert law.law_number == "법률 제00436호"
    rule = ls.load("2", ls.KIND_ADMRUL)
    assert rule.doc_id == "시험감독규정(금융위원회고시)(제2026-9호)(20260317)"


def test_load_by_name_uses_search_enforcement_date(monkeypatch):
    """본문 기본정보의 시행일자(일부 조문 시행 예정일)가 아니라 검색 결과의 현재 시행일자를 쓴다."""
    seen = {}

    def fake_fetch(endpoint, params, retries=3):
        seen.update(params)
        return LAW_XML.encode("utf-8")

    monkeypatch.setattr(ls, "fetch", fake_fetch)
    monkeypatch.setattr(ls, "find_exact", lambda name: ls.LawCandidate(
        ls.KIND_LAW, "1", "시험법", "법률", "436", "20241112", "현행"))
    assert ls.load_by_name("시험법").doc_id == "시험법(법률)(제00436호)(20241112)"
    # 현재 시행 본문을 받도록 시행일 기준 조회를 쓴다
    assert (seen["target"], seen["efYd"]) == ("eflaw", "20241112")
