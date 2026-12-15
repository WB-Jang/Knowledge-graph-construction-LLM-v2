from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field
from enum import Enum
import os

# false로 두면 LLM에게 트리플별 confidence(확신도)를 묻지 않는다(출력 토큰 절약).
# 이때 confidence는 내부적으로 1.0으로 채워지고, 내보내는 파일에는 빈 값으로 남는다.
EXTRACT_CONFIDENCE = os.getenv("EXTRACT_CONFIDENCE", "true").lower() == "true"

# class LegalEntity(BaseModel):
#     """법률 개체"""
#     article_number: str = Field(description="조항 번호")
#     concept: str = Field(description="핵심 개념")
#     subject: Optional[str] = Field(default=None, description="의무 주체")
#     action: Optional[str] = Field(default=None, description="행위")
#     object: Optional[str] = Field(default=None, description="대상")
#     full_text: str = Field(description="원문")
class LegalEntity(BaseModel):
    """GNN 및 관계 추출에 최적화된 법률 개체 — 항(項) 단위"""
    article_number: Optional[str] = Field(default=None, description="조항 번호 (예: 제28조)")
    hang_number: Optional[int] = Field(default=None, description="항 번호 (①=1, ②=2 …; 항 없으면 None)")
    ho_number: Optional[int] = Field(default=None, description="호 번호 (1=제1호 …; 호 분할 시 설정, 그 외 None)")
    article_title: Optional[str] = Field(default=None, description="조 제목 (괄호 안 이름)")
    structural_index: List[Optional[int]] = Field(default=[], description="계층 인덱스 [장, 절, 조, 항] 또는 [장, 절, 조, None] (호 분할 시)")
    entity_type: Optional[str] = Field(description="노드 타입 (ACTOR, CONCEPT, REGULATION, PENALTY 등)")
    concept: Optional[str] = Field(description="핵심 개념")
    subject: Optional[str] = Field(default=None, description="의무 주체 (ACTOR일 경우)")
    action: Optional[str] = Field(default=None, description="행위")
    object: Optional[str] = Field(default=None, description="대상")
    legal_force: Optional[str] = Field(default=None, description="강제성 (MANDATORY, PROHIBITIVE, PERMISSIVE 등)")
    full_text: str = Field(description="원문")
    cross_law_refs: List[str] = Field(default=[], description="타 법령(「법명」) 조항 참조 — HGT 다법령 통합 추론 학습용 핵심 특성")
    intra_law_refs: List[str] = Field(default=[], description="본 법령 내부 조항 상호참조 (REFERS_TO 엣지용)")
    # Pipeline metadata (populated during graph generation)
    pipeline_version: Optional[str] = Field(default=None)
    generator_model: Optional[str] = Field(default=None)
    evaluator_model: Optional[str] = Field(default=None)
    eval_score: Optional[float] = Field(default=None)
    retry_count: int = Field(default=0)

class RelationType(str, Enum):
    # --- 구조 및 참조 관계 ---
    PARENT_ARTICLE = "상위조항"      # 장-절-조-항-호 간의 계층 구조
    REFERS_TO = "참조함"           # 단순 인용 및 참조
    APPLIES_MUTATIS_MUTANDIS = "준용함" # 다른 조항을 성질에 맞게 적용
    DELEGATES_TO = "위임함"        # 하위 법령(시행령/규칙)으로 세부사항 위임

    # --- 논리 및 효력 관계 ---
    EXCEPTION_TO = "예외로함"       # 일반 원칙에 대한 특례
    EXCLUDES = "제외함"            # 특정 대상·경우를 범위에서 제외
    SUPERSEDES = "우선함"          # 특별법 우선의 원칙 등 상충 시 우선순위
    BASED_ON = "근거함"            # 행정 처분 등의 법적 근거
    DEEMED_AS = "간주함"           # …으로 본다 / …으로 간주

    # --- 행위 및 규제 관계 ---
    DEFINES = "정의함"             # 용어 또는 개념의 정의
    CONSTITUTES = "구성함"         # …에 해당함 / …을 구성함
    REQUIRES = "요구함"            # 작위 의무 (해야 한다) — 제출/공시/공고보다 일반적인 경우
    SUBMITS = "제출함"             # 서류·신고서·보고서를 특정 기관에 제출 ("제출하여야 한다")
    DISCLOSES = "공시함"           # 정보를 공시 또는 공개 ("공시하여야 한다")
    ANNOUNCES = "공고함"           # 관보·홈페이지 등에 공고 ("공고하여야 한다")
    PROHIBITS = "금지함"           # 부작위 의무 (해서는 안 된다)
    ALLOWS = "허용함"              # 권리 부여 또는 허가 사항
    GUARANTEES = "보장함"          # 독립성·지위·권한 보장
    INSPECTS = "점검함"            # 준수 여부 점검·감독
    CORRECTS = "시정함"            # 위반사항 시정·개선 요구
    PERFORMS = "수행함"            # 직무·업무 수행 (unknown_relations 1위, 622회)
    PROVIDES = "제공함"            # 정보·자료 제공 (123회)
    USES = "이용함"                # 정보·자료 이용 (23회)
    PREPARES = "작성함"            # 문서·서류 작성 (23회)
    DELETES = "삭제함"             # 정보·기록 삭제 (30회)
    EXPLAINS = "설명함"            # 설명의무 이행 — 금융소비자보호 핵심 개념 (33회)
    ENTRUSTS_TO = "위탁함"         # 업무를 타 기관·법인에 위탁 (사인간 아웃소싱, DELEGATES_TO와 구분) (134회)

    # --- 보고 및 협력 관계 ---
    REPORTS_TO = "보고함"          # 결과·의견 등을 기관에 보고
    COOPERATES_WITH = "협조함"     # 업무 협조·지원 의무
    DELIBERATES_AND_RESOLVES = "심의·의결함"  # 이사회 등의 심의·의결 (추가: 49회)
    RECOMMENDS = "추천함"          # 추천 또는 제안 (추가: 7회)
    COMPLIES_WITH = "준수함"       # 준수 또는 따름 (추가: 5회)
    NOTIFIES = "통보함"            # 통보 또는 고지 (추가: 4회)
    INVESTIGATES = "조사함"        # 조사 또는 확인 (추가: 3회)
    RESTRICTS = "제한함"           # 범위 또는 권한 제한 (추가: 3회)
    VIOLATES = "위반함"            # 위반 또는 불준수 (추가: 1회, 의미상 중요)

    # --- 제재 및 책임 관계 ---
    PUNISHMENT_FOR = "처벌대상임"    # 형벌(징역, 벌금) 대상
    PENALTY_FOR = "과태료대상임"     # 행정질서벌(과태료) 대상
    RESPONSIBLE_FOR = "책임이있음"   # 손해배상 등 민사적 책임
    IMPOSES = "부과함"             # 과태료·과징금 등 제재를 부과하는 행위 자체 (PENALTY_FOR의 능동형, 81회+)
    IS_SUBJECT_TO = "대상임"       # 범용 "…의 대상이다" 관계 (과징금·검사·청문·보고·삭제·등록 등 다양한 "OO대상임" 표현 흡수, 140회+)
    REVOKES = "취소함"             # 인가·등록·지정 등의 취소 (34회+, 9개 법령 — relation 정규화의 활용형 흡수 대상 1순위)

    # --- 주체 및 절차 관계 ---
    HAS_AUTHORITY = "권한을가짐"    # 행정 주체의 직무 범위
    APPLIES_TO = "적용대상임"       # 법 적용을 받는 주체/대상 명시
    FOLLOWS_PROCEDURE = "절차를따름" # 신고, 승인, 협의 등 행정 절차 연결
    SATISFIES = "충족함"           # 요건 충족 또는 만족 (추가: 3회)
    IS_CONDITION_FOR = "조건임"     # 특정 행위의 조건 (추가: 3회)
    PRESCRIBES = "정함"            # 정함 또는 규정 (추가: 3회)
    REVIEWS = "심사함"             # 신청·자격 등을 심사 (38회, 12개 법령)
    DISPOSES = "처분함"            # 행정처분 (38회)
    CONCLUDES = "체결함"           # 계약 체결 (35회)
    RECOGNIZES = "인정함"          # 인정·승인 (35회)
    DECIDES = "결정함"             # 결정 (33회)
    RETAINS = "보존함"             # 기록·서류 보존·보관 의무 (보존함+보관함 합산 57회)
    APPOINTS = "위촉함"            # 임원·위원 임명·위촉·선임 (위촉함+선임함+지명함 합산 61회)
    ESTABLISHES = "설치함"         # 기구·조직 설치 (28회)
    ISSUES = "발급함"              # 증명서·인허가증 발급 (28회)
    ACCEPTS = "수리함"             # 신청·신고 수리 (23회)
    COLLECTS = "징수함"            # 수수료·과태료 등 징수 (61회)
    VERIFIES = "확인함"            # 확인·검증 (59회)


# class GraphTriplet(BaseModel):
#     """지식 그래프 트리플"""
#     subject: str = Field(description="주체")
#     relation: str = Field(description="관계")
#     object: str = Field(description="대상")
#     article_number: str = Field(description="조항 번호")
#     confidence: float = Field(default=1.0, description="신뢰도")

class GraphTriplet(BaseModel):
    """지식 그래프 트리플 (Edge)"""
    subject: str
    relation: str
    relation_category: Optional[str]
    object: str
    article_number: Optional[str] = None
    confidence: float = 1.0
    concepts: List[str]
    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d"))
    # Pipeline metadata
    pipeline_version: Optional[str] = Field(default=None)
    generator_model: Optional[str] = Field(default=None)
    evaluator_model: Optional[str] = Field(default=None)
    eval_score: Optional[float] = Field(default=None)
    retry_count: int = Field(default=0)
    
# class LegalDocument(BaseModel):
#     """법률 문서"""
#     title: str = Field(description="법령명")
#     law_number: str = Field(description="법령 번호")
#     content: str = Field(description="법령 내용")
#     entities: List[LegalEntity] = Field(default_factory=list)
#     triplets: List[GraphTriplet] = Field(default_factory=list)

class LegalDocument(BaseModel):
    """법률 문서 최상위 컨테이너"""
    doc_id: str
    title: str
    law_number: Optional[str] = None
    enforcement_date: Optional[str] = None
    content: str
    entities: List[LegalEntity] = Field(default_factory=list)
    triplets: List[GraphTriplet] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d"))
    # Document-level pipeline metadata
    pipeline_version: str = Field(default="2.0")
    generator_model: Optional[str] = Field(default=None)
    evaluator_model: Optional[str] = Field(default=None)