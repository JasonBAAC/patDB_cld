# patDB

특허문헌을 수집해 SQLite, DuckDB, MongoDB에 적재합니다. 현재 KR(KIPRIS Plus)을 지원합니다.

## 준비
```bash
pip install -r requirements.txt
```
`.env`:
```
KIPRIS_ACCESS_KEY=...
USPTO_API_KEY=...
MONGODB_URI=mongodb://localhost:27017   # 생략 시 기본값
```

## 실행
```bash
python patdb.py --country KR --start 2024-01-01 --end 2024-01-31 --db sqlite,duckdb,mongo --limit 100
python patdb.py --number KR1020140022331 --db sqlite
```
| 인자 | 설명 |
|---|---|
| `--start`, `--end` | 공개일 범위 |
| `--number` | 출원번호 직접 지정 |
| `--db` | 적재 대상 (기본: 전체) |
| `--limit` | 최대 건수 |
| `--refresh` | 보관된 원본을 무시하고 다시 다운로드 (상태 변경, 신규 등록 반영) |
| `--data` | 저장 폴더 (기본: `data/`) |

## 저장 위치
- `data/raw/KR/2024/<출원번호>.zip`: 원본 XML. 재실행 시 API 호출 없이 재사용
- `data/sqlite3/KR_2024.sqlite3`: 테이블 `KR`, 30개 컬럼
- `data/duckdb/KR_2024.duckdb`: 테이블 `KR`, 서지 23개 컬럼 + `specification` JSON
- MongoDB `patentdb.KR`: 출원 1건당 문서 1개

파일의 연도는 공개연도이며, 공개일이 없으면 등록연도입니다.
