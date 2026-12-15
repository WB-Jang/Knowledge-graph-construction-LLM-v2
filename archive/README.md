# archive

실행에 사용하지 않는 파일 보관 폴더

| 폴더 | 내용 |
|---|---|
| `output_v1/` | v1 파이프라인 결과 (2026.04~05, 금융 법령 10종) — README의 v1 스키마 준수율 산출 근거 |
| `output_superseded/` | 재실행으로 대체된 결과, 실패한 실행 결과 |
| `backups/` | Memgraph 데이터 백업, 전체 쿼리 결과 백업 |
| `exports/` | Memgraph·Neo4j 중간 쿼리 결과 (2025.12 ~ 2026.02) |
| `legacy_code/` | 현재 파이프라인에서 호출하지 않는 코드 (`gemini_client.py`, `test_import.py`, `requirements.txt`) |
| `legacy_env/` | v1 GPU·Poetry 실행 환경 (`Dockerfile`, `docker-compose.yml`, `pyproject.toml`, `poetry.lock`) |
| `legacy_docs/` | v1 기준 PDF 사용 가이드 |
| `notes/` | 대상 법령 목록 메모 |
