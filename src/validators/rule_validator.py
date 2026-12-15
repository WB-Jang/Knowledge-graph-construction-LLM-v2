"""Deterministic rule-based validator for LegalEntity and GraphTriplet objects.

Applied before the LLM evaluator to catch cheap/obvious errors without LLM cost.
All checks are O(1) per item and have zero API cost.

문제 5 대응: enum에 없는 relation 값을 런타임에 수집하여 세션이 끝날 때
data/output/unknown_relations.csv에 기록한다. 이를 검토해 주기적으로 enum을 확장한다.
"""
import csv
import os
import re
from collections import Counter
from typing import List, Tuple
from models.schemas import LegalEntity, GraphTriplet, RelationType

# Set of valid relation strings derived from the RelationType enum
VALID_RELATIONS = {r.value for r in RelationType}

# 런타임 unknown relation 집계 (세션 내 누적)
_UNKNOWN_RELATION_COUNTER: Counter = Counter()

# --- Relation 정규화 ---
# LLM이 같은 관계를 서법/활용형만 다르게 출력하는 경우가 많다
# (예: "취소함" / "취소할 수 있다" / "취소해야 한다" / "취소할수있음").
# 여기서 활용형을 표준 종결형("~함"/"~됨")으로 축약한 뒤 유효 relation과
# 대조하고, 실패하면 동의어 사전·"OO대상임" 패턴 순으로 매핑을 시도한다.
# 끝까지 실패해도 축약된 표준형을 반환해 unknown_relations.csv 집계 시
# 활용형끼리는 하나로 뭉치도록 한다.

_ENDING_RULES = [
    # 의무형: "~하여야 한다/함/합니다", "~해야 한다/함/합니다" → "~함"
    (re.compile(r'^(.+?)(?:하여야\s*합니다|하여야\s*한다|하여야\s*함|해야\s*합니다|해야\s*한다|해야\s*함)$'), r'\1함'),
    # 피동 의무형: "~되어야 한다/함", "~돼야 한다/함" → "~됨"
    (re.compile(r'^(.+?)(?:되어야\s*한다|되어야\s*함|돼야\s*한다|돼야\s*함)$'), r'\1됨'),
    # 가능형: "~할 수 있다/있음" → "~함"
    (re.compile(r'^(.+?)(?:할\s*수\s*있습니다|할\s*수\s*있다|할\s*수\s*있음)$'), r'\1함'),
    # 피동 가능형: "~될 수 있다/있음" → "~됨"
    (re.compile(r'^(.+?)(?:될\s*수\s*있다|될\s*수\s*있음)$'), r'\1됨'),
    # 평서형: "~하다" → "~함", "~된다/됩니다" → "~됨"
    (re.compile(r'^(.+?)하다$'), r'\1함'),
    (re.compile(r'^(.+?)(?:된다|됩니다)$'), r'\1됨'),
]

# "OO대상임/대상/사유임/사유" 패턴 → 범용 IS_SUBJECT_TO("대상임")로 흡수.
# 단, 이미 유효한 값(처벌대상임/과태료대상임/적용대상임 등)은 normalize_relation()에서
# 먼저 유효성 검사를 통과하므로 이 규칙까지 도달하지 않는다.
_SUBJECT_SUFFIX_RE = re.compile(r'.+(?:대상임|대상|사유임|사유)$')

# 형태는 다르지만 기존 표준 관계와 의미가 같은 동의어 매핑
_SYNONYM_MAP = {
    "보관함": "보존함",     # RETAINS
    "선임함": "위촉함",     # APPOINTS
    "지명함": "위촉함",     # APPOINTS
    "고지함": "통보함",     # NOTIFIES
    "안내함": "통보함",     # NOTIFIES
    "알림": "통보함",       # NOTIFIES
    "알리고": "통보함",     # NOTIFIES
    "권고함": "추천함",     # RECOMMENDS
}


def _canonicalize_ending(relation: str) -> str:
    """활용형/서법 변형을 표준 종결형("~함"/"~됨")으로 축약한다."""
    for pattern, repl in _ENDING_RULES:
        if pattern.match(relation):
            return pattern.sub(repl, relation)
    return relation


def normalize_relation(relation: str) -> str:
    """미등록 relation 문자열을 표준 RelationType 값으로 정규화 시도한다.

    1) 이미 유효하면 그대로 반환
    2) 활용형을 표준 종결형으로 축약 → 유효하면 반환
    3) 동의어 사전 매핑 → 유효하면 반환
    4) "OO대상임/대상/사유" 패턴 → IS_SUBJECT_TO로 흡수
    5) 그래도 실패하면 축약된 표준형(가능한 경우)을 반환해 집계만이라도 정리
    """
    rel = relation.strip()
    if rel in VALID_RELATIONS:
        return rel

    canon = _canonicalize_ending(rel)
    if canon in VALID_RELATIONS:
        return canon

    mapped = _SYNONYM_MAP.get(rel) or _SYNONYM_MAP.get(canon)
    if mapped and mapped in VALID_RELATIONS:
        return mapped

    if _SUBJECT_SUFFIX_RE.match(canon):
        return RelationType.IS_SUBJECT_TO.value

    return canon

_UNKNOWN_RELATIONS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "data", "output", "unknown_relations.csv"
)


def configure_output_dir(output_dir: str) -> None:
    """출력 디렉토리를 지정하여 unknown_relations.csv 저장 경로를 변경한다.

    process_pdf.py에서 워크플로우 시작 전에 호출한다.
    """
    global _UNKNOWN_RELATIONS_PATH
    _UNKNOWN_RELATIONS_PATH = os.path.join(output_dir, "unknown_relations.csv")


def flush_unknown_relations():
    """세션 종료 시 또는 수동 호출로 미등록 relation을 CSV에 기록한다."""
    if not _UNKNOWN_RELATION_COUNTER:
        return
    os.makedirs(os.path.dirname(_UNKNOWN_RELATIONS_PATH), exist_ok=True)
    with open(_UNKNOWN_RELATIONS_PATH, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["relation", "count"])
        for rel, cnt in _UNKNOWN_RELATION_COUNTER.most_common():
            w.writerow([rel, cnt])
    print(f"📋 미등록 relation {len(_UNKNOWN_RELATION_COUNTER)}종 → {_UNKNOWN_RELATIONS_PATH}")

# Article number format: 제N조, 제N조의N, 제N조의N제N항, etc.
ARTICLE_NUMBER_RE = re.compile(r'^제\d+조(?:의\d+)?(?:제\d+항(?:제\d+호)?)?$')

# Max word count for subject/object noun phrases (too long = a clause, not a noun)
MAX_NOUN_WORDS = 10


def _word_count(text: str) -> int:
    return len(text.split())


class RuleValidationResult:
    def __init__(self):
        self.errors: List[str] = []
        self.warnings: List[str] = []

    @property
    def passed(self) -> bool:
        return len(self.errors) == 0

    def __repr__(self) -> str:
        return f"RuleValidationResult(passed={self.passed}, errors={self.errors}, warnings={self.warnings})"


def validate_entity(entity: LegalEntity) -> RuleValidationResult:
    """Validate a single LegalEntity."""
    result = RuleValidationResult()

    # 1. article_number must match expected format
    if entity.article_number and entity.article_number not in ("Unknown", "N/A"):
        num = entity.article_number.replace(" ", "")
        if not ARTICLE_NUMBER_RE.match(num):
            result.errors.append(f"article_number format invalid: '{entity.article_number}'")

    # 2. concept must be present
    if not entity.concept or entity.concept == "Unknown":
        result.errors.append("concept is missing or Unknown")

    # 3. subject noun phrase length
    if entity.subject and _word_count(entity.subject) > MAX_NOUN_WORDS:
        result.warnings.append(f"subject may be a clause, not a noun ({_word_count(entity.subject)} words): '{entity.subject[:50]}'")

    # 4. object noun phrase length
    if entity.object and _word_count(entity.object) > MAX_NOUN_WORDS:
        result.warnings.append(f"object may be a clause, not a noun ({_word_count(entity.object)} words): '{entity.object[:50]}'")

    # 5. full_text must be non-empty
    if not entity.full_text or not entity.full_text.strip():
        result.errors.append("full_text is empty")

    return result


def validate_triplet(triplet: GraphTriplet) -> RuleValidationResult:
    """Validate a single GraphTriplet."""
    result = RuleValidationResult()

    # 0. relation 정규화 — 활용형/동의어를 표준 relation으로 치환해 불필요한 폐기를 방지
    normalized_relation = normalize_relation(triplet.relation)
    if normalized_relation != triplet.relation:
        triplet.relation = normalized_relation

    # 1. Self-reference (subject == object) is invalid
    if triplet.subject.strip() == triplet.object.strip():
        result.errors.append(f"self-reference: subject == object == '{triplet.subject}'")

    # 2. Relation must be in the defined enum (문제 5: unknown 집계)
    if triplet.relation not in VALID_RELATIONS:
        result.errors.append(f"unknown relation type: '{triplet.relation}'")
        _UNKNOWN_RELATION_COUNTER[triplet.relation] += 1

    # 3. Subject and object must be non-empty
    if not triplet.subject.strip():
        result.errors.append("subject is empty")
    if not triplet.object.strip():
        result.errors.append("object is empty")

    # 4. Confidence must be 0–1
    if not (0.0 <= triplet.confidence <= 1.0):
        result.errors.append(f"confidence out of range: {triplet.confidence}")

    # 5. Subject/object noun phrase length
    if _word_count(triplet.subject) > MAX_NOUN_WORDS:
        result.warnings.append(f"subject may be a clause ({_word_count(triplet.subject)} words)")
    if _word_count(triplet.object) > MAX_NOUN_WORDS:
        result.warnings.append(f"object may be a clause ({_word_count(triplet.object)} words)")

    return result


def validate_article_triplets(
    entity: LegalEntity,
    triplets: List[GraphTriplet],
) -> Tuple[List[GraphTriplet], List[str]]:
    """Run rule validation on all triplets for one article.

    Returns (valid_triplets, error_messages).
    Invalid triplets are filtered out; warnings are printed but not filtered.
    """
    valid: List[GraphTriplet] = []
    errors: List[str] = []

    entity_result = validate_entity(entity)
    if not entity_result.passed:
        errors.extend([f"[entity:{entity.article_number}] {e}" for e in entity_result.errors])
    for w in entity_result.warnings:
        print(f"  ⚠️  [rule_warn entity:{entity.article_number}] {w}")

    for triplet in triplets:
        t_result = validate_triplet(triplet)
        if t_result.passed:
            valid.append(triplet)
        else:
            for e in t_result.errors:
                errors.append(f"[triplet:{entity.article_number}] {e}")
        for w in t_result.warnings:
            print(f"  ⚠️  [rule_warn triplet:{entity.article_number}] {w}")

    return valid, errors
