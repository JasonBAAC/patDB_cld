"""적재 결과 검증(읽기 전용): 원본과 세 DB의 건수·내용 비교, 용량.

  python verify.py US 2024
"""
import json
import os
import random
import sqlite3
import sys
from pathlib import Path

import duckdb
from dotenv import load_dotenv

from store import Mongo

HERE = Path(__file__).parent
country, year = sys.argv[1].upper(), sys.argv[2]
load_dotenv(HERE / ".env")
data = HERE / "data"
raw_files = list((data / "raw" / country / year).glob("*.zip"))
lite_path = data / "sqlite3" / f"{country}_{year}.sqlite3"
duck_path = data / "duckdb" / f"{country}_{year}.duckdb"
lite = sqlite3.connect(f"file:{lite_path}?mode=ro", uri=True)
duck = duckdb.connect(str(duck_path), read_only=True)
db = Mongo(os.getenv("MONGODB_URI", "mongodb://localhost:27017")).db
mongo = db[country]

ids = {
    "raw": {p.stem for p in raw_files},
    "sqlite": {r[0] for r in lite.execute(f'SELECT applicationNumber FROM "{country}"')},
    "duckdb": {r[0] for r in duck.execute(f'SELECT applicationNumber FROM "{country}"').fetchall()},
    # 연도 기준은 store.year_of와 같음: 공개연도, 없으면 등록연도
    "mongo": {d["_id"] for d in mongo.find({"$or": [
        {"app.publicationDate": {"$regex": f"^{year}"}},
        {"app.publicationDate": None, "app.grantDate": {"$regex": f"^{year}"}}]}, {"_id": 1})},
}
same_ids = len({frozenset(v) for v in ids.values()}) == 1
print("건수", {k: len(v) for k, v in ids.items()}, "| 출원번호 일치:", same_ids)

common = sorted(set.intersection(*ids.values()))
sample = random.sample(common, min(200, len(common)))
equal = 0
for n in sample:
    a = lite.execute(f'SELECT allClaims, detailedDescription FROM "{country}" WHERE applicationNumber=?', (n,)).fetchone()
    a = [json.loads(x) if x else None for x in a]
    b = json.loads(duck.execute(f'SELECT specification FROM "{country}" WHERE applicationNumber=?', [n]).fetchone()[0])
    c = mongo.find_one({"_id": n})["specification"]
    equal += all(x == b[f] == c[f] for x, f in zip(a, ("allClaims", "detailedDescription")))
print(f"내용 일치 {equal}/{len(sample)}건")

mb = lambda size: round(size / 1e6)
print("용량(MB)", {"raw": mb(sum(p.stat().st_size for p in raw_files)), "sqlite": mb(lite_path.stat().st_size),
                  "duckdb": mb(duck_path.stat().st_size),
                  "mongo(국가 전체)": mb(db.command("collstats", country)["storageSize"])})
sys.exit(0 if same_ids and equal == len(sample) else 1)
