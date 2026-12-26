# patDB

특허문헌을 수집해 SQLite, DuckDB, MongoDB에 적재합니다. US(USPTO ODP)와 KR(KIPRIS Plus)을 지원합니다.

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
python patdb.py --country US,KR --start 2024-01-01 --end 2024-01-31 --db sqlite,duckdb,mongo --limit 100
python patdb.py --number US18338878,KR1020140022331 --db sqlite
```
| 인자 | 설명 |
|---|---|
| `--country` | 국가 코드 (기본: `US,KR`) |
| `--start`, `--end` | 공개일 범위 |
| `--number` | 출원번호 직접 지정 |
| `--db` | 적재 대상 (기본: 전체) |
| `--limit` | 국가별 최대 건수 |
| `--image` | `YES`: 도면도 수집, `NO`: 본문만 (기본), `ASK`: 실행 시 질문 |
| `--refresh` | 보관된 원본을 무시하고 다시 다운로드 (상태 변경, 신규 등록 반영) |
| `--data` | 저장 폴더 (기본: `data/`) |

## 저장 위치
- `data/raw/KR/2024/<출원번호>.zip`: 원본 XML. 재실행 시 API 호출 없이 재사용
- `data/sqlite3/KR_2024.sqlite3`: 테이블 `KR`, 30개 컬럼
- `data/duckdb/KR_2024.duckdb`: 테이블 `KR`, 서지 23개 컬럼 + `specification` JSON
- `data/images/KR/2024/<출원번호>/`: 도면 `001.png`…(200dpi, 페이지당 1파일)과 `thumb.png`(최대 1024px)
- MongoDB `patDB.KR` (`MONGODB_URI`에 DB 이름이 있으면 그 DB): 출원 1건당 문서 1개

경로의 `KR`, `2024`는 국가와 연도에 따라 바뀝니다. 연도는 공개연도이며, 공개일이 없으면 등록연도입니다.

## 도면
본문을 먼저 적재하고, 나중에 같은 범위를 `--image YES`로 다시 실행하면 도면만 추가로 받습니다. 실패한 도면도 같은 방법으로 재시도됩니다.
- KR: 공보 PDF에서 도면 페이지를 추출합니다.
- US: 출원 서류 중 도면 PDF를 받습니다. 공보와 장수가 같은 것을 고르며, 없으면 가장 가까운 것을 쓰고 경고를 출력합니다.
- PDF는 저장하지 않습니다. 경로는 `drawingPath`, `thumbnailPath`에 `data/` 기준 상대경로로 기록됩니다.

## 본문 텍스트 표기
위첨자는 `10^-6`, 표의 셀은 ` | `, 이미지·화학식은 `[IMG:파일명]`으로 저장합니다. 원문에 번호가 없는 문단은 `G0001`부터 번호를 붙입니다.

## 검증
`python verify.py US 2024`: 원본과 세 DB의 건수와 내용을 비교합니다. 세 DB에 모두 적재한 경우에 사용합니다.

## 주의
호출 속도 제한(KR 초당 40건, US 초당 5건)은 프로세스마다 따로 적용됩니다. 같은 국가를 여러 프로세스로 동시에 실행하지 마세요.
