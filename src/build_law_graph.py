"""여러 법령을 법제처 API에서 받아 지식 그래프로 만들고 한 벌의 CSV로 합친다.

  python build_law_graph.py --plan                  # LLM 없이 대상·분량만 확인
  python build_law_graph.py --run                   # 아직 안 된 법령을 차례로 변환
  python build_law_graph.py --run "건축법" "농지법"   # 일부만 (여러 프로세스로 나눠 돌릴 때)
  python build_law_graph.py --merge                 # 끝난 법령을 nodes.csv / triplets.csv로 합침
  python build_law_graph.py --memgraph              # 끝난 법령을 Memgraph에 저장 (이미 있는 doc_id는 건너뜀)

법령 하나가 끝날 때마다 data/law_api_graph/done/<법령명>.json 을 남기므로, 중간에 끊겨도
다시 --run 하면 끝난 법령은 건너뛴다. 합친 파일은 data/nodes.csv · data/triplets.csv 와
같은 열 구성이며(law_nm은 정식 명칭), data/law_api_graph/ 아래에 따로 만든다.
"""
import argparse
import csv
import glob
import json
import os
import sys
import time

from dotenv import load_dotenv

load_dotenv()

from law_api import law_source  # noqa: E402
from law_api.law_lists import MOLEG_TOP20  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GRAPH_DIR = os.path.join(ROOT, "data", "law_api_graph")
DONE_DIR = os.path.join(GRAPH_DIR, "done")

NODE_COLS = ["law_nm", "article_number", "hang_number", "article_title", "structural_index",
             "entity_type", "concept", "subject", "action", "object", "legal_force", "full_text",
             "cross_law_refs", "intra_law_refs", "pipeline_version", "generator_model",
             "evaluator_model", "eval_score", "retry_count"]
TRIPLET_COLS = ["law_nm", "subject", "relation", "relation_category", "object", "article_number",
                "confidence", "concepts", "created_at", "pipeline_version", "generator_model",
                "evaluator_model", "eval_score", "retry_count"]
NUMERIC_COLS = {"pipeline_version", "eval_score", "confidence"}


def _marker(name: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)
    return os.path.join(DONE_DIR, f"{safe}.json")


def _num(v: str) -> str:
    """기존 파일과 같은 숫자 표기: 2.0 → 2, 1.0 → 1, 0.9 → 0.9."""
    try:
        return f"{float(v):g}" if v != "" else ""
    except ValueError:
        return v


def _credits_left():
    """OpenRouter 잔액(USD). 확인할 수 없으면 None."""
    import urllib.request
    key = os.getenv("OPENROUTER_API_KEY", "")
    if not key:
        return None
    try:
        req = urllib.request.Request("https://openrouter.ai/api/v1/credits",
                                     headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.load(r)["data"]
        return d["total_credits"] - d["total_usage"]
    except Exception:
        return None


MIN_CREDITS = float(os.getenv("MIN_CREDITS", "1.5"))   # 이보다 적게 남으면 새 법령을 시작하지 않는다


def plan(names):
    from utils.text_processor import split_into_units
    total = 0
    for name in names:
        src = law_source.load_by_name(name)
        units = split_into_units(src.content)["main_raw"]
        total += len(units)
        done = "완료" if os.path.exists(_marker(name)) else ""
        print(f"{len(units):5d} 단위 · {len(src.content):7,}자 · {src.doc_id} {done}", flush=True)
    print(f"합계 {total:,} 단위")


def run(names):
    from process_law_api import process_law_source
    from utils.common_utils import test_llm_connection

    todo = [n for n in names if not os.path.exists(_marker(n))]
    print(f"대상 {len(names)}개 중 남은 것 {len(todo)}개", flush=True)
    if not todo:
        return
    if not test_llm_connection():
        sys.exit(1)
    os.makedirs(DONE_DIR, exist_ok=True)
    failed = []
    for name in todo:
        t0 = time.time()
        left = _credits_left()
        if left is not None and left < MIN_CREDITS:
            print(f"⛔ 잔액 ${left:.2f} < ${MIN_CREDITS} — {name}부터 중단", flush=True)
            sys.exit(2)
        try:
            src = law_source.load_by_name(name)
            result, out_dir = process_law_source(src, memgraph=False)
            if not result or not result.entities:
                raise RuntimeError("결과가 비어 있음")
            left = _credits_left()
            if left is not None and left < 0.05:
                # 도중에 잔액이 바닥났으면 뒤쪽 단위가 오류로 빠졌을 수 있다 — 완료로 치지 않는다.
                raise RuntimeError(f"잔액 소진(${left:.2f}) — 결과가 불완전할 수 있음")
        except Exception as e:          # 한 법령이 실패해도 나머지는 계속
            import traceback
            traceback.print_exc()
            print(f"❌ {name}: {e}", flush=True)
            failed.append(name)
            continue
        with open(_marker(name), "w", encoding="utf-8") as f:
            json.dump({"law_nm": name, "doc_id": src.doc_id, "out_dir": out_dir,
                       "nodes": len(result.entities), "triplets": len(result.triplets),
                       "minutes": round((time.time() - t0) / 60, 1)}, f, ensure_ascii=False, indent=1)
        print(f"✅ {name}: 노드 {len(result.entities)} · 트리플 {len(result.triplets)} · "
              f"{(time.time() - t0) / 60:.0f}분", flush=True)
    if failed:
        print(f"실패 {len(failed)}개: {failed}", flush=True)
        sys.exit(1)


def merge(names):
    nodes, triplets, missing = [], [], []
    for name in names:
        if not os.path.exists(_marker(name)):
            missing.append(name)
            continue
        with open(_marker(name), encoding="utf-8") as f:
            out_dir = json.load(f)["out_dir"]
        for kind, cols, acc in (("nodes", NODE_COLS, nodes), ("triplets", TRIPLET_COLS, triplets)):
            path = sorted(glob.glob(os.path.join(out_dir, f"{kind}_*.csv")))[-1]
            with open(path, encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    row["law_nm"] = name
                    acc.append({c: _num(row.get(c, "")) if c in NUMERIC_COLS else row.get(c, "")
                                for c in cols})
    os.makedirs(GRAPH_DIR, exist_ok=True)
    for fname, cols, rows in (("nodes.csv", NODE_COLS, nodes), ("triplets.csv", TRIPLET_COLS, triplets)):
        with open(os.path.join(GRAPH_DIR, fname), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
    print(f"{GRAPH_DIR}: 법령 {len(names) - len(missing)}개 · 노드 {len(nodes):,} · 트리플 {len(triplets):,}")
    if missing:
        print(f"아직 안 된 법령 {len(missing)}개: {missing}")


def _load_document(name):
    """완료된 법령의 CSV에서 LegalDocument를 다시 조립한다 (LLM 재실행 없이 저장하기 위함)."""
    import ast
    import re
    from models.schemas import GraphTriplet, LegalDocument, LegalEntity

    with open(_marker(name), encoding="utf-8") as f:
        mk = json.load(f)
    out_dir, doc_id = mk["out_dir"], mk["doc_id"]

    def rows(kind):
        path = sorted(glob.glob(os.path.join(out_dir, f"{kind}_*.csv")))[-1]
        with open(path, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def split(v, sep):
        return [x.strip() for x in v.split(sep) if x.strip()]

    def flt(v):
        return float(v) if v != "" else None

    entities = [LegalEntity(
        article_number=r["article_number"] or None,
        hang_number=int(r["hang_number"]) if r["hang_number"] else None,
        article_title=r["article_title"] or None,
        structural_index=ast.literal_eval(r["structural_index"]),
        entity_type=r["entity_type"] or None, concept=r["concept"] or None,
        subject=r["subject"] or None, action=r["action"] or None, object=r["object"] or None,
        legal_force=r["legal_force"] or None, full_text=r["full_text"],
        cross_law_refs=split(r["cross_law_refs"], ";"), intra_law_refs=split(r["intra_law_refs"], ";"),
        pipeline_version=r["pipeline_version"] or None, generator_model=r["generator_model"] or None,
        evaluator_model=r["evaluator_model"] or None, eval_score=flt(r["eval_score"]),
        retry_count=int(r["retry_count"] or 0)) for r in rows("nodes")]
    triplets = [GraphTriplet(
        subject=r["subject"], relation=r["relation"], relation_category=r["relation_category"] or None,
        object=r["object"], article_number=r["article_number"] or None,
        confidence=float(r["confidence"]) if r["confidence"] else 1.0,
        concepts=split(r["concepts"], "|"), created_at=r["created_at"],
        pipeline_version=r["pipeline_version"] or None, generator_model=r["generator_model"] or None,
        evaluator_model=r["evaluator_model"] or None, eval_score=flt(r["eval_score"]),
        retry_count=int(r["retry_count"] or 0)) for r in rows("triplets")]

    m = re.search(r"\((\d{8})\)$", doc_id)
    stamp = re.search(r"_(\d{4})(\d{2})(\d{2})_\d{6}$", out_dir)   # 변환을 시작한 날
    num = re.search(r"\((제[^)]*호)\)", doc_id)
    doc = LegalDocument(
        doc_id=doc_id, title=doc_id, law_number=num.group(1) if num else None,
        enforcement_date=m.group(1) if m else None, content="",
        entities=entities, triplets=triplets,
        generator_model=next((e.generator_model for e in entities if e.generator_model), None),
        evaluator_model=next((e.evaluator_model for e in entities if e.evaluator_model), None))
    if stamp:
        doc.created_at = "-".join(stamp.groups())
    return doc


def to_memgraph(names):
    from database.memgraph_client import MemgraphClient

    mg = MemgraphClient()
    try:
        mg.create_indexes()
        for name in names:
            if not os.path.exists(_marker(name)):
                print(f"⏭  {name}: 아직 변환되지 않음", flush=True)
                continue
            doc = _load_document(name)
            with mg.driver.session() as s:
                exists = s.run("MATCH (d:Document {doc_id: $id}) RETURN count(d) AS n",
                               id=doc.doc_id).single()["n"]
            if exists:      # RELATION은 CREATE라 다시 넣으면 중복된다
                print(f"⏭  {name}: 이미 저장됨 ({doc.doc_id})", flush=True)
                continue
            mg.save_document(doc)
    finally:
        mg.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*", help="법령 정식 명칭 (생략하면 MOLEG_TOP20 전체)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true")
    g.add_argument("--run", action="store_true")
    g.add_argument("--merge", action="store_true")
    g.add_argument("--memgraph", action="store_true")
    a = ap.parse_args()
    names = a.names or MOLEG_TOP20
    (plan if a.plan else run if a.run else to_memgraph if a.memgraph else merge)(names)


if __name__ == "__main__":
    main()
