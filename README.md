# Legal Knowledge Graph Construction with LLM (v2)

**한국어 법령을 생성–검증–평가 반영 루프로 지식그래프화하는 파이프라인**

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-workflow-1C3C3C)
![Pydantic](https://img.shields.io/badge/Pydantic-schema-E92063)
![OpenRouter](https://img.shields.io/badge/LLM-OpenRouter-6566F1)
![Memgraph](https://img.shields.io/badge/Memgraph-graph%20DB-FB6E00)

<br>

## 한눈에 보기

| 항목 | 내용 |
|---|---|
| **입력** | 법령 PDF 또는 법제처 Open API (법률·시행령·행정규칙) |
| **처리** | 텍스트 정규화 → 조·항·호 계층 파싱 → 노드·관계 생성 → 규칙 검증 → LLM 평가·재생성 |
| **모델** | Formatter `mistral-nemo` · Generator `gemma-4-26b-a4b-it` · Evaluator `deepseek-v4-flash` |
| **구축 결과** | 금융 법령 30종 : 노드 10,702 · 트리플 26,572 / 일반 법령 20종 : 노드 8,725 · 트리플 12,649 |
| **스키마 준수** | 관계명 68.2% (v1) → 100% (v2, 검증 통과 기준) · 노드 타입 83.4% → 95.9% |
| **활용** | 석사 학위논문 「법령 구조 정보를 활용한 금융 규제 질의응답 검색」 법령 그래프 기반 |

<br>

## 파이프라인

```mermaid
flowchart LR
    A[법령 PDF<br/>법제처 API] --> B[Formatter<br/>텍스트 정규화]
    B --> C[계층 파서<br/>조·항·호 · 참조 추출]
    C --> D[Generator<br/>노드 + 트리플]
    D --> E[규칙 검증<br/>Enum · 형식 · 자기참조]
    E --> F[Evaluator<br/>완전성 · 충실성]
    F -- PASS --> G[중복 제거]
    F -- "FAIL : 피드백 주입 후 재생성 (최대 3회)" --> D
    F -. 4회 실패 .-> H[DLQ 격리]
    G --> I[(Memgraph)]
    G --> J[CSV / TSV]
```

| 단계 | 구현 | 위치 |
|---|---|---|
| 정규화 | 줄바꿈 복원·머리말 제거·항 번호 복원, 길이 비율(0.8~1.3) 이탈 청크는 원문 사용 | [`chains/formatting_chain.py`](src/chains/formatting_chain.py) |
| 계층 파싱 | 조·항·호 단위 분할, 장·절 계층 인덱스, 타법(「법명」)·내부 조항 참조 추출 | [`utils/text_processor.py`](src/utils/text_processor.py) |
| 생성 | 항 단위 노드 + 트리플 생성, Global·Local 컨텍스트 주입 | [`chains/entity_extraction_chain.py`](src/chains/entity_extraction_chain.py) · [`chains/relation_extraction_chain.py`](src/chains/relation_extraction_chain.py) |
| 규칙 검증 | 관계명 정규화(활용형·동의어) 후 Enum 검사, 미등록 관계 필터링·집계 | [`validators/rule_validator.py`](src/validators/rule_validator.py) |
| LLM 평가 | 완전성·충실성 각 0~5점, PASS 판정 + 점수 0.7 이상 통과, 실패 시 피드백 재생성 | [`chains/evaluator_chain.py`](src/chains/evaluator_chain.py) |
| 워크플로우 | LangGraph 상태 그래프, 재시도·DLQ·중복 제거 | [`graphs/legal_graph.py`](src/graphs/legal_graph.py) |

<br>

## 핵심 설계

**1. 구조는 파서, 의미는 LLM**
- 조·항·호 번호, 계층 인덱스, 참조 관계는 결정론적 파서 값으로 LLM 출력을 덮어씀 → 구조 환각 방지
- 정규화본과 원문을 모두 파싱해 단위 수가 많은 쪽 채택 → 조항 누락 방지

**2. 생성–검증–평가 반영 루프**
- 무비용 규칙 검증 → LLM 평가 → 실패 시 평가 피드백을 주입해 재생성 (최대 3회)
- 4회 실패 단위는 `dead_letter_queue.csv`로 격리, 미등록 관계는 `unknown_relations.csv`로 집계

**3. 컨텍스트 주입**
- Global : 문서 앞 3개 조항(목적·정의·적용범위) · Local : 직전 3개 단위
- 옵션 : 의미 유사도 기반 동적 앵커 선택 (`ENABLE_SEMANTIC_GLOBAL_CONTEXT`)

**4. 법령 간 참조 그래프**
- 타법 참조 포함 노드 : 금융 1,645개 (15.4%) · 일반 1,209개 (13.9%)
- Memgraph에 `ExternalLaw`·`ExternalArticle` 노드로 연결 → 다법령 질의 탐색 가능

**5. 버전 추적**
- 모든 노드·엣지에 `pipeline_version` · `generator_model` · `evaluator_model` · `eval_score` · `retry_count` 기록

<br>

## 스키마

| 구분 | 값 |
|---|---|
| 노드 단위 | 항 (항이 없으면 조, 필요 시 호) |
| 노드 타입 `entity_type` | ACTOR · CONCEPT · REGULATION · PENALTY · PROCEDURE · DEFINITION |
| 법적 강제성 `legal_force` | MANDATORY · PROHIBITIVE · PERMISSIVE · DEFINITIONAL |
| 노드 속성 | 조·항·호 번호, 조 제목, 계층 인덱스, 핵심 개념, 주체·행위·대상, 원문, 타법·내부 참조 |

| 관계 대분류 (6종) | 대표 관계 유형 (전체 60종, [`models/schemas.py`](src/models/schemas.py)) |
|---|---|
| STRUCTURE | 상위조항 · 참조함 · 준용함 · 위임함 · 근거함 |
| LOGICAL | 정의함 · 구성함 · 예외로함 · 제외함 · 간주함 · 조건임 · 정함 |
| ACTION | 요구함 · 제출함 · 공시함 · 금지함 · 허용함 · 권한을가짐 · 준수함 |
| REPORT | 보고함 · 협조함 · 통보함 |
| SANCTION | 처벌대상임 · 과태료대상임 · 책임이있음 · 위반함 |
| SCOPE | 적용대상임 |

<br>

## 스키마 준수율 (v1 → v2)

| 항목 | v1 (10종) | v2 금융 (30종) | v2 일반 (20종) |
|---|---:|---:|---:|
| 관계명 Enum 일치 | 68.2% | **100%** | **100%** |
| 관계 대분류 일치 | 99.9% | 99.9% | 99.8% |
| 노드 타입 일치 | 83.4% | **95.9%** | **95.6%** |
| 법적 강제성 일치 | 65.1% | **95.5%** | **95.4%** |

- v1 : 관계 19종, 관계명 검증 없음 → 비표준 관계명 2,079가지 (`위반함`·`정한다`·`할 수 있다` 등)
- v2 개선
  1. `unknown_relations.csv` 빈도 분석 기반 Enum 확장 (19종 → 60종), 프롬프트 동기화
  2. 활용형·동의어 정규화 (`취소할 수 있다` → `취소함`, `보관함` → `보존함`)
  3. 규칙 검증으로 미등록 관계 필터링 → 검증 통과 트리플 100% Enum 일치
- 사후 정규화 한계 : v1 산출물을 v2 Enum·정규화로 재판정 시 68.2% → 74.8% → 생성 단계 개선(프롬프트·Enum 동기화)과 검증 필터 병행

**남은 과제**

| 항목 | 금융 | 일반 | 비고 |
|---|---:|---:|---|
| 첫 시도 평가 통과 | 44.1% | 31.7% | 재생성 루프 의존도 높음 |
| 재시도 상한(3회) 도달 | 27.4% | 46.8% | 최종 통과 또는 DLQ |
| 평균 평가 점수 | 0.833 | 0.773 | 일반 법령에서 낮음 |
| 노드 타입에 강제성 값 혼입 | 281건 | 274건 | 노드 필드 규칙 검증 미적용 |

<br>

## 실행 방법

```bash
pip install -r requirements.txt      # 선택 의존성 : requirements-optional.txt
cp .env.example .env                 # OPENROUTER_API_KEY 필수, 법제처 API 사용 시 LAW_OC
cd src                               # 모든 스크립트는 src/ 안에서 실행
```

| 용도 | 명령 |
|---|---|
| 샘플 텍스트 검증 | `python main.py` |
| PDF 변환 (`data/pdfs/`에 PDF 배치) | `python process_pdf.py` |
| 법제처 API 변환 | `python process_law_api.py "보험업법" "보험업법 시행령"` |
| 본문·분할 결과만 확인 (LLM 미사용) | `python process_law_api.py "보험업법" --dump-only` |
| 여러 법령 일괄 구축·통합 | `python build_law_graph.py --plan` → `--run` → `--merge` |
| 테스트 | `pytest` (저장소 루트에서) |

> Memgraph 저장은 선택 사항 : `docker run -p 7687:7687 -p 3000:3000 memgraph/memgraph-platform` 후 `MEMGRAPH_HOST=localhost`

<br>

## 결과 데이터

| 경로 | 내용 |
|---|---|
| [`data/nodes.csv`](data/nodes.csv) · [`data/triplets.csv`](data/triplets.csv) | 금융 법령 30종 통합 그래프 |
| [`data/law_api_graph/`](data/law_api_graph) | 일반 법령 20종 통합 그래프 (법령해석례 인용 상위 20개 법령) |
| [`data/output/`](data/output) | 법령별 실행 결과 — 노드·트리플 CSV/TSV, 요약, DLQ, 미등록 관계, API 원문 |

```cypher
// 그래프 모델
(:Document)-[:CONTAINS]->(:Article {number, hang, entity_type, legal_force, concept, ...})
(:Entity)-[:RELATION {type, relation_category, eval_score, pipeline_version}]->(:Entity)
(:Article)-[:REFERS_TO_EXTERNAL]->(:ExternalArticle)-[:OF_LAW]->(:ExternalLaw)

// 예 : 평가 점수 상위 트리플
MATCH (s:Entity)-[r:RELATION]->(o:Entity)
RETURN s.name, r.type, o.name, r.eval_score ORDER BY r.eval_score DESC LIMIT 10;
```

<br>

## 저장소 구조

```
.
├── src/
│   ├── process_pdf.py · process_law_api.py · build_law_graph.py · main.py   # 실행 진입점
│   ├── graphs/          # LangGraph 워크플로우 (반영 루프 · DLQ)
│   ├── chains/          # Formatter · 노드 · 관계 · Evaluator 체인
│   ├── validators/      # 규칙 검증 · 관계명 정규화
│   ├── models/          # Pydantic 스키마 · RelationType Enum
│   ├── utils/           # 계층 파서 · PDF · 내보내기 · 의미 유사도 컨텍스트
│   ├── law_api/         # 법제처 Open API 수집 · 법령해석례 평가셋 구축
│   ├── llm/             # OpenRouter · Groq · Gemini · llama.cpp 클라이언트
│   └── database/        # Memgraph 저장
├── tests/               # 법제처 API 본문 → 파서 연동 테스트
├── data/                # 통합 그래프 · 법령별 결과 · 입력 PDF
├── docs/                # 그래프 품질 개선 분석 · 계획
├── archive/             # v1 결과 · 백업 · 미사용 코드 (실행에 불필요)
└── requirements.txt · requirements-optional.txt · .env.example · pytest.ini
```

<br>

## 관련 연구

- 금융 법령 30종 그래프 : 석사 학위논문 **「법령 구조 정보를 활용한 금융 규제 질의응답 검색」** (한양대학교 인공지능융합대학원) 법령 그래프 기반
- 평가셋 구축 : 법제처 법령해석례에서 질의–인용 조문 쌍 추출 ([`law_api/build_moleg_pairs.py`](src/law_api/build_moleg_pairs.py))
- 상세 분석 : [`docs/GRAPH_QUALITY_IMPROVEMENT_PLAN.md`](docs/GRAPH_QUALITY_IMPROVEMENT_PLAN.md)

<br>

## 라이선스

MIT License
