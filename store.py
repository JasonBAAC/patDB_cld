"""SQLite / DuckDB / MongoDB 적재. applicationNumber 기준 upsert."""
import json
import sqlite3

import duckdb
import pymongo

GROUPS = {
    "app": ["applicationNumber", "applicationType", "applicationDate", "applicantName",
            "applicantCountry", "currentStatus", "publicationNumber", "publicationDate",
            "patentNumber", "grantDate", "ptaDays", "assigneeName", "familyInfo"],
    "class": ["cpcMain", "cpcFurther", "cpcSearched"],
    "meta": ["numberOfClaims", "numberOfFigures", "exemplaryClaim", "inventionTitle"],
    "specification": ["abstract", "allClaims", "rep_ind_Claim", "briefSummary",
                      "detailedDescription", "briefSummaryBackground", "briefSummarySummary"],
    "image": ["drawingPath", "thumbnailPath"],
}
FIELDS = [f for fields in GROUPS.values() for f in fields] + ["serialNumber"]
SPEC = GROUPS["specification"]
INTEGER = {"ptaDays", "numberOfClaims", "numberOfFigures", "exemplaryClaim"}


def year_of(rec):
    """파일 분할 기준: 공개연도, 없으면 등록연도."""
    return (rec.get("publicationDate") or rec.get("grantDate") or "unknown")[:4]


def to_json(v):
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v


class SqlStore:
    """국가_연도별 파일, 파일 안의 테이블명은 국가 코드."""

    def __init__(self, root):
        self.dir = root / self.name
        self.dir.mkdir(parents=True, exist_ok=True)

    def save(self, country, recs):
        by_year = {}
        for r in recs:
            by_year.setdefault(year_of(r), []).append(self.row(r))
        cols = ", ".join(f'"{c}" {"INTEGER" if c in INTEGER else self.types.get(c, "TEXT")}'
                         + (" PRIMARY KEY" if c == "applicationNumber" else "")
                         for c in self.columns)
        for year, rows in by_year.items():
            con = self.connect(str(self.dir / f"{country}_{year}.{self.name}"))
            try:
                con.execute(f'CREATE TABLE IF NOT EXISTS "{country}" ({cols})')
                self.insert(con, f'INSERT OR REPLACE INTO "{country}" VALUES ', rows)
            finally:
                con.close()


class Sqlite(SqlStore):
    name, connect, types = "sqlite3", staticmethod(sqlite3.connect), {}
    columns = FIELDS                                           # 30개 컬럼

    def insert(self, con, sql, rows):
        with con:
            con.executemany(sql + "(" + ", ".join("?" * len(rows[0])) + ")", rows)

    def row(self, r):
        return [to_json(r.get(f)) for f in FIELDS]


class Duckdb(SqlStore):
    name, connect = "duckdb", staticmethod(duckdb.connect)
    types = {"specification": "JSON", "applicationDate": "DATE",
             "publicationDate": "DATE", "grantDate": "DATE"}
    columns = [f for f in FIELDS if f not in SPEC] + ["specification"]   # 23개 + JSON 1개

    def insert(self, con, sql, rows):
        # DuckDB는 행 단위 저장이 느려 한 문장으로 모아 넣는다(갱신 시 20배 이상 빠름)
        one = "(" + ", ".join("?" * len(rows[0])) + ")"
        con.execute(sql + ", ".join([one] * len(rows)), [v for row in rows for v in row])

    def row(self, r):
        return [to_json(r.get(f)) for f in self.columns[:-1]] + [to_json({f: r.get(f) for f in SPEC})]


class Mongo:
    """국가별 컬렉션, 출원 1건 = 문서 1개."""

    def __init__(self, uri):
        client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=3000)
        client.admin.command("ping")
        self.db = client.get_default_database("patDB")   # URI에 DB 이름이 있으면 그것을 사용

    def save(self, country, recs):
        self.db[country].bulk_write([
            pymongo.ReplaceOne({"_id": r["applicationNumber"]},
                               {g: {f: r.get(f) for f in fs} for g, fs in GROUPS.items()}
                               | {"serialNumber": r.get("serialNumber")}, upsert=True)
            for r in recs], ordered=False)
