"""특허문헌 DB 구축.

  python patdb.py --country US,KR --start 2024-01-04 --end 2024-01-05 --db sqlite,duckdb
  python patdb.py --number US18338878,KR1020140022331 --db sqlite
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

import images
from common import ApiError
from kipris import Kipris
from store import Duckdb, Mongo, Sqlite, year_of
from uspto import Uspto

HERE = Path(__file__).parent
BATCH = 100
SOURCES = {"US": (Uspto, "USPTO_API_KEY"), "KR": (Kipris, "KIPRIS_ACCESS_KEY")}


def args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--country", default="US,KR", help="국가 코드, 쉼표 구분 (US, KR)")
    p.add_argument("--start", type=date.fromisoformat, help="공개일 시작 YYYY-MM-DD")
    p.add_argument("--end", type=date.fromisoformat, help="공개일 끝 (생략 시 --start와 동일)")
    p.add_argument("--number", help="출원번호 직접 지정, 쉼표 구분 (예: US18338878,KR1020140022331)")
    p.add_argument("--db", default="sqlite,duckdb,mongo", help="적재 대상 (기본: 전체)")
    p.add_argument("--limit", type=int, help="국가별 최대 건수")
    p.add_argument("--image", default="NO", type=str.upper, choices=["YES", "NO", "ASK"],
                   help="도면 수집 여부 (기본: NO). 이미 적재한 범위에 나중에 YES로 실행해도 됨")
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
    if a.number:
        a.country = sorted({n[:2] for n in a.number})
    if set(a.country) - set(SOURCES):
        p.error("현재는 US와 KR만 지원합니다")
    if a.image == "ASK":
        try:
            a.image = "YES" if input("도면도 수집할까요? [y/N] ").strip().lower() in ("y", "yes") else "NO"
        except EOFError:
            p.error("입력을 받을 수 없는 환경에서는 --image YES 또는 NO를 지정하세요")
    return a


def load(source, app_no, raw, refresh):
    """(원본 파일들, 표준 레코드). 보관된 원본이 있으면 그것을, 없으면 API에서 받아 저장."""
    # glob은 파일이 많은 폴더에서 스레드로 쓰면 매우 느려 경로를 직접 확인한다
    years = raw.iterdir() if raw.exists() else []
    saved = next((p for y in years if (p := y / f"{app_no}.zip").exists()), None)
    if saved and not refresh:
        with zipfile.ZipFile(saved) as z:
            files = {n: z.read(n) for n in z.namelist()}
        return files, source.parse(files)
    files = source.fetch(app_no)
    rec = source.parse(files)
    path = saved or raw / year_of(rec) / f"{app_no}.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    tmp.replace(path)                            # 중단돼도 불완전한 원본이 남지 않음
    return files, rec


def add_images(source, app_no, files, rec, country, a):
    """도면을 받아 저장하고 경로를 기록. 도면이 실패해도 본문은 적재한다."""
    folder = a.data / "images" / country / year_of(rec) / app_no
    if a.image == "YES" and (a.refresh or not folder.exists()):
        try:
            images.save(folder, **source.drawings(app_no, files))
        except Exception as e:
            a.image_failed.append(app_no)
            print(f"  도면 실패 {app_no}: {e if isinstance(e, (ApiError, ValueError)) else type(e).__name__}")
    images.attach(rec, folder, a.data)


def run(source, country, numbers, stores, a):
    """배치 단위로 수집·적재하고 (성공, 실패) 건수를 반환."""
    def job(n):
        try:
            files, rec = load(source, n, a.data / "raw" / country, a.refresh)
            add_images(source, n, files, rec, country, a)
            return rec
        except Exception as e:                   # 한 건의 실패가 전체를 멈추지 않게 함
            print(f"  실패 {n}: {e if isinstance(e, ApiError) else type(e).__name__}")

    ok = 0
    with ThreadPoolExecutor(source.workers) as pool:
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
    keys = {c: os.getenv(SOURCES[c][1]) or sys.exit(f".env에 {SOURCES[c][1]}가 없습니다") for c in a.country}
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

    days = [a.start + timedelta(d) for d in range((a.end - a.start).days + 1)] if a.start else [None]
    total_failed, a.image_failed = 0, []
    for country in a.country:
        source, ok, failed = SOURCES[country][0](keys[country]), 0, 0
        for day in days:
            left = a.limit - ok - failed if a.limit else None
            numbers = source.search(day, left) if day else [n for n in a.number if n[:2] == country][:left]
            print(f"{country} {day or '번호 지정'}: {len(numbers)}건")
            o, f = run(source, country, numbers, stores, a)
            ok, failed = ok + o, failed + f
            if a.limit and ok + failed >= a.limit:
                break
        print(f"{country} 완료: 성공 {ok}, 실패 {failed}")
        total_failed += failed
    if a.image == "YES":
        print(f"도면 실패 {len(a.image_failed)}건 (같은 명령을 다시 실행하면 재시도)")
    sys.exit(1 if total_failed or a.image_failed else 0)


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        sys.exit(f"API 오류: {e}")
