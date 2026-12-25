"""특허문헌 DB 구축.

  python patdb.py --country KR --start 2024-01-04 --end 2024-01-05 --db sqlite,duckdb
  python patdb.py --number KR1020140022331 --db sqlite
"""
import argparse
import os
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pymongo.errors
from dotenv import load_dotenv

from common import ApiError
from kipris import Kipris
from store import Duckdb, Mongo, Sqlite, year_of

HERE = Path(__file__).parent
BATCH = 100


def args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--country", default="KR", help="국가 코드, 쉼표 구분 (현재 KR만 지원)")
    p.add_argument("--start", type=date.fromisoformat, help="공개일 시작 YYYY-MM-DD")
    p.add_argument("--end", type=date.fromisoformat, help="공개일 끝 (생략 시 --start와 동일)")
    p.add_argument("--number", help="출원번호 직접 지정, 쉼표 구분 (예: KR1020140022331)")
    p.add_argument("--db", default="sqlite,duckdb,mongo", help="적재 대상 (기본: 전체)")
    p.add_argument("--limit", type=int, help="국가별 최대 건수")
    p.add_argument("--refresh", action="store_true", help="보관된 원본이 있어도 다시 다운로드")
    p.add_argument("--data", type=Path, default=HERE / "data", help="저장 폴더")
    a = p.parse_args()
    a.db = a.db.lower().split(",")
    a.country = a.country.upper().split(",")
    a.number = a.number.upper().split(",") if a.number else []
    if bool(a.number) == bool(a.start):
        p.error("--start 또는 --number 중 하나를 지정하세요")
    a.end = a.end or a.start
    if a.start and a.end < a.start:
        p.error("--end가 --start보다 빠릅니다")
    if set(a.db) - {"sqlite", "duckdb", "mongo"}:
        p.error("--db는 sqlite, duckdb, mongo 중에서 지정하세요")
    if a.limit is not None and a.limit < 1:
        p.error("--limit은 1 이상이어야 합니다")
    if {n[:2] for n in a.number} | set(a.country) != {"KR"}:
        p.error("현재는 KR만 지원합니다")
    return a


def load(source, app_no, raw, refresh):
    """보관된 원본이 있으면 그것을, 없으면 API에서 받아 저장한 뒤 변환."""
    saved = next(raw.glob(f"*/{app_no}.zip"), None)
    if saved and not refresh:
        with zipfile.ZipFile(saved) as z:
            return source.parse({n: z.read(n) for n in z.namelist()})
    files = source.fetch(app_no)
    rec = source.parse(files)
    path = saved or raw / year_of(rec) / f"{app_no}.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    tmp.replace(path)                            # 중단돼도 불완전한 원본이 남지 않음
    return rec


def run(source, country, numbers, stores, a):
    """배치 단위로 수집·적재하고 (성공, 실패) 건수를 반환."""
    def job(n):
        try:
            return load(source, n, a.data / "raw" / country, a.refresh)
        except Exception as e:                   # 한 건의 실패가 전체를 멈추지 않게 함
            print(f"  실패 {n}: {e if isinstance(e, ApiError) else type(e).__name__}")

    ok = 0
    with ThreadPoolExecutor(8) as pool:
        for i in range(0, len(numbers), BATCH):
            recs = [r for r in pool.map(job, numbers[i:i + BATCH]) if r]
            if not recs:
                sys.exit("배치 전체가 실패하여 중단합니다 (API 키/한도/네트워크 확인)")
            for s in stores:
                s.save(country, recs)
            ok += len(recs)
            print(f"  {min(i + BATCH, len(numbers))}/{len(numbers)}")
    return ok, len(numbers) - ok


def main():
    a = args()
    load_dotenv(HERE / ".env")
    key = os.getenv("KIPRIS_ACCESS_KEY") or sys.exit(".env에 KIPRIS_ACCESS_KEY가 없습니다")
    stores = []
    if "sqlite" in a.db:
        stores.append(Sqlite(a.data))
    if "duckdb" in a.db:
        stores.append(Duckdb(a.data))
    if "mongo" in a.db:
        try:
            stores.append(Mongo(os.getenv("MONGODB_URI", "mongodb://localhost:27017")))
        except pymongo.errors.PyMongoError:
            sys.exit("MongoDB에 접속할 수 없습니다. 서버와 .env의 MONGODB_URI를 확인하거나 "
                     "--db sqlite,duckdb로 실행하세요")

    source, country, ok, failed = Kipris(key), "KR", 0, 0
    days = [a.start + timedelta(d) for d in range((a.end - a.start).days + 1)] if a.start else [None]
    for day in days:
        numbers = source.search(day) if day else a.number
        if a.limit:
            numbers = numbers[:a.limit - ok - failed]
        print(f"{country} {day or '번호 지정'}: {len(numbers)}건")
        o, f = run(source, country, numbers, stores, a)
        ok, failed = ok + o, failed + f
        if a.limit and ok + failed >= a.limit:
            break
    print(f"완료: 성공 {ok}, 실패 {failed}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        sys.exit(f"API 오류: {e}")
