"""법제처 Open API에서 법령 본문을 받아 지식 그래프로 변환하는 스크립트.

process_pdf.py와 같은 변환을 탄다. 다른 것은 본문의 출처뿐이다.

실행 (src/ 안에서, .env 또는 환경변수에 LAW_OC 필요)
  python process_law_api.py "보험업법"
  python process_law_api.py "보험업법" "보험업법 시행령" "보험업감독규정"
  python process_law_api.py --mst 123456 --efyd 20250131   # 특정 연혁·시행일 지정
  python process_law_api.py --admrul-id 2100000123  # 행정규칙일련번호 지정
  python process_law_api.py "보험업법" --dump-only   # LLM 없이 본문·분할 결과만 확인

--dump-only는 받은 XML과 조립한 평문을 출력 폴더에 저장하고 파서가 만든 조·항 단위
수를 보여 준다. PDF로 만든 결과와 단위 수를 맞춰 볼 때 쓴다.
"""
import argparse
import os
import sys

from dotenv import load_dotenv
from rich.console import Console
from rich.prompt import Prompt

load_dotenv()

from law_api import law_source  # noqa: E402
from law_api.law_source import KIND_ADMRUL, KIND_LAW, LawApiError, LawSource  # noqa: E402

console = Console()


def _save_source(src: LawSource, out_dir: str) -> None:
    """받은 원본과 파이프라인에 넣은 평문을 결과 옆에 남긴다(재현·대조용)."""
    with open(os.path.join(out_dir, "source_api.xml"), "wb") as f:
        f.write(src.raw_xml)
    with open(os.path.join(out_dir, "source_text.txt"), "w", encoding="utf-8") as f:
        f.write(src.content)


def _dump(src: LawSource) -> None:
    from utils.export_utils import make_output_dir
    from utils.text_processor import split_into_units

    out_dir = make_output_dir(src.doc_id)
    _save_source(src, out_dir)
    units = split_into_units(src.content)
    main = units["main_raw"]
    articles = {u["article_number"] for u in main}
    console.print(f"   조 {len(articles)}개 → 추출 단위 {len(main)}개 "
                  f"(항 분할 {sum(1 for u in main if u['hang_number'])}, "
                  f"호 분할 {sum(1 for u in main if u['ho_number'])}), "
                  f"부칙 단위 {len(units['back_raw'])}개")
    console.print(f"📁 저장: {out_dir}", style="dim")


def process_law_source(src: LawSource, dump_only: bool = False, memgraph: bool = None):
    console.print(f"\n📜 {src.doc_id}", style="bold blue")
    console.print(f"   {src.kind} 일련번호 {src.serial} · 본문 {len(src.content):,}자")
    if dump_only:
        _dump(src)
        return None, None

    from models.schemas import LegalDocument
    from process_pdf import process_document
    from utils.export_utils import export_all, make_output_dir

    # doc_id·title은 PDF 경로와 같은 형식(파일명)이라 기존 그래프와 키가 맞는다.
    document = LegalDocument(
        doc_id=src.doc_id,
        title=src.doc_id,
        law_number=src.law_number,
        enforcement_date=src.enforcement_date or None,
        content=src.content,
    )
    out_dir = make_output_dir(src.doc_id)
    _save_source(src, out_dir)
    result, out_dir = process_document(document, out_dir=out_dir, memgraph=memgraph)
    if result:
        export_all(result, out_dir=out_dir)
    return result, out_dir


def main():
    ap = argparse.ArgumentParser(description="법제처 Open API → 지식 그래프")
    ap.add_argument("names", nargs="*", help="법령 정식 명칭 (여러 개 가능)")
    ap.add_argument("--mst", action="append", default=[], help="법령일련번호(MST)로 직접 지정")
    ap.add_argument("--efyd", default="", help="--mst와 함께: 이 시행일자(YYYYMMDD) 기준 본문. "
                    "생략하면 공포된 전체 본문(시행 전 조문 포함 가능)")
    ap.add_argument("--admrul-id", action="append", default=[], help="행정규칙일련번호로 직접 지정")
    ap.add_argument("--include-addenda", action="store_true", help="부칙도 본문에 포함")
    ap.add_argument("--memgraph", choices=["ask", "yes", "no"], default="ask",
                    help="Memgraph 저장: ask(물어봄, 기본) / yes / no")
    ap.add_argument("--dump-only", action="store_true", help="LLM 변환 없이 본문·분할 결과만 저장")
    a = ap.parse_args()

    console.print("=" * 80, style="bold cyan")
    console.print("📜 Law API Legal Knowledge Graph Processor", style="bold cyan")
    console.print("=" * 80, style="bold cyan")

    names = list(a.names)
    if not (names or a.mst or a.admrul_id):
        entered = Prompt.ask("\n처리할 법령명을 입력하세요 (여러 개는 쉼표로 구분)")
        names = [n.strip() for n in entered.split(",") if n.strip()]
    if not (names or a.mst or a.admrul_id):
        console.print("❌ 법령명이 없습니다.", style="bold red")
        sys.exit(1)

    # 본문을 먼저 모두 받아 둔다 — 이름 오타·인증 문제를 LLM 비용을 쓰기 전에 드러낸다.
    sources = []
    try:
        for name in names:
            console.print(f"🔎 검색: {name}")
            sources.append(law_source.load_by_name(name, a.include_addenda))
        for mst in a.mst:
            if not a.efyd:
                console.print(f"⚠️  MST {mst}: --efyd 없이 받으면 아직 시행 전인 조문이 "
                              "포함될 수 있습니다.", style="yellow")
            sources.append(law_source.load(mst, KIND_LAW, a.include_addenda, efyd=a.efyd))
        for rid in a.admrul_id:
            sources.append(law_source.load(rid, KIND_ADMRUL, a.include_addenda))
    except LawApiError as e:
        console.print(f"\n❌ {e}", style="bold red")
        sys.exit(1)

    if not a.dump_only:
        from utils.common_utils import check_gpu, test_llm_connection
        check_gpu()
        if not test_llm_connection():
            sys.exit(1)

    failed = []
    for src in sources:
        try:
            result, _ = process_law_source(
                src, dump_only=a.dump_only,
                memgraph={"ask": None, "yes": True, "no": False}[a.memgraph])
            if not a.dump_only and not result:
                failed.append(src.doc_id)
        except Exception as e:
            import traceback
            console.print(f"\n❌ 처리 중 오류: {e}", style="bold red")
            console.print(traceback.format_exc(), style="red")
            failed.append(src.doc_id)

    console.print("\n" + "=" * 80, style="bold cyan")
    if failed:
        console.print(f"❌ 실패 {len(failed)}건: {', '.join(failed)}", style="bold red")
        sys.exit(1)
    console.print("✨ 모든 작업이 완료되었습니다!", style="bold green")


if __name__ == "__main__":
    main()
