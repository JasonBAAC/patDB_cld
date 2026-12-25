"""USPTO ODP: 미국 특허 검색, 원본 다운로드, 표준 필드 변환."""
import json
import re

from lxml import etree

from common import ApiError, Http, iso_date, numbered, parse_xml, text

API = "https://api.uspto.gov/api/v1/patent/applications/"
SEARCH = API + "search"
WANTED = ["applicationNumberText", "applicationMetaData", "grantDocumentMetaData",
          "pgpubDocumentMetaData", "patentTermAdjustmentData", "assignmentBag",
          "parentContinuityBag", "childContinuityBag"]
RELATION = {"CON": "CONTINUATION", "CIP": "CONTINUATION_IN_PART", "DIV": "DIVISIONAL",
            "NST": "NATIONAL_PHASE", "PRO": "PROVISIONAL"}
# 명세서 구획 표시(Processing Instruction): 등록공보 / 공개공보
SUMMARY_PI = {"BRFSUM", "summary-of-invention"}
DETAIL_PI = {"DETDESC", "detailed-description"}


class Uspto:
    workers = 10

    def __init__(self, key):
        self.headers, self.http, self.found = {"x-api-key": key}, Http(per_sec=5), {}

    def _search(self, offset=0, **query):
        body = {**query, "fields": WANTED, "pagination": {"offset": offset, "limit": 100},
                "sort": [{"field": "applicationNumberText", "order": "asc"}]}
        try:
            result = json.loads(self.http.get(SEARCH, headers=self.headers, json=body))
        except ApiError as e:
            if e.status == 404:                       # USPTO는 결과 0건을 404로 응답
                return 0, []
            raise
        return result["count"], result["patentFileWrapperDataBag"]

    def search(self, day, limit=None):
        """해당 공개일의 Utility 특허 출원번호 목록."""
        self.found, seen, total = {}, 0, 1
        while seen < total and not (limit and seen >= limit):
            total, page = self._search(
                seen,
                rangeFilters=[{"field": "applicationMetaData.earliestPublicationDate",
                               "valueFrom": str(day), "valueTo": str(day)}],
                filters=[{"name": "applicationMetaData.applicationTypeLabelName", "value": ["Utility"]}])
            if not page:
                break
            seen += len(page)
            self.found.update(("US" + r["applicationNumberText"], r) for r in page)
        if not limit and len(self.found) != total and seen:
            print(f"  경고: {day} 검색 총 {total}건 중 {len(self.found)}건만 확인됨")
        return list(self.found)[:limit]

    def fetch(self, app_no):
        rec = self.found.get(app_no)
        if not rec:
            _, page = self._search(q=f"applicationNumberText:{app_no.removeprefix('US')}")
            if not page:
                raise ApiError("검색 결과 없음")
            rec = page[0]
        files = {"record.json": json.dumps(rec, ensure_ascii=False).encode()}
        for name, key in (("grant.xml", "grantDocumentMetaData"),
                          ("publication.xml", "pgpubDocumentMetaData")):
            uri = (rec.get(key) or {}).get("fileLocationURI")
            if not uri:
                continue
            try:
                files[name] = self.http.get(uri, headers=self.headers)
            except ApiError as e:
                if e.status != 404:
                    raise
                print(f"  경고: {app_no} {name} 파일이 USPTO에 없음")
        return files

    def drawings(self, app_no, files):
        """제출된 도면 PDF 중 공보와 장수가 같은 것(여러 벌이면 발행 전 가장 최근)."""
        full = files.get("grant.xml") or files.get("publication.xml") or b""
        sheets = len(set(re.findall(rb'<figure id="Fig-EMI-(D\d+)"', full)) - {b"D00000"})
        if full and not sheets:
            return {"pdf": None}
        meta = json.loads(files["record.json"])["applicationMetaData"]
        issued = meta.get("grantDate" if "grant.xml" in files else "earliestPublicationDate") or "9999"
        listing = json.loads(self.http.get(f"{API}{app_no.removeprefix('US')}/documents",
                                           headers=self.headers))
        found = [(o.get("pageTotalQuantity") or 0, d["officialDate"][:10], o["downloadUrl"])
                 for d in listing["documentBag"] if d["documentCode"] in ("DRW", "DRW.NONBW")
                 for o in d["downloadOptionBag"] if o["mimeTypeIdentifier"] == "PDF"]
        if not found:
            raise ApiError("도면 PDF 없음")
        found = [f for f in found if f[1] <= issued] or found
        pages, _, url = max(found, key=lambda f: (-abs(f[0] - sheets), f[1]))
        if pages != sheets:
            print(f"  경고: {app_no} 도면 장수가 공보({sheets})와 다름({pages})")
        return {"pdf": self.http.get(url, headers=self.headers)}

    @staticmethod
    def parse(files):
        raw = json.loads(files["record.json"])
        meta, own = raw["applicationMetaData"], raw["applicationNumberText"]
        patent = meta.get("patentNumber")
        rec = {
            "applicationNumber": "US" + own,
            "applicationType": meta.get("applicationTypeLabelName"),
            "applicationDate": iso_date(meta.get("filingDate")),
            "applicantName": [a.get("applicantNameText") for a in meta.get("applicantBag", [])] or None,
            "currentStatus": status(meta.get("applicationStatusDescriptionText") or "", patent),
            "publicationNumber": meta.get("earliestPublicationNumber"),
            "publicationDate": iso_date(meta.get("earliestPublicationDate")),
            "patentNumber": "US" + patent if patent else None,
            "grantDate": iso_date(meta.get("grantDate")),
            "ptaDays": (raw.get("patentTermAdjustmentData") or {}).get("adjustmentTotalQuantity"),
            "assigneeName": current_owner(raw.get("assignmentBag") or []),
            "familyInfo": family(raw, own),
            "inventionTitle": meta.get("inventionTitle"),
        }
        # 본문: 등록공보 우선, 없으면 공개공보
        full = files.get("grant.xml") or files.get("publication.xml")
        if not full:
            return rec
        # 서열목록 등 별도 문서가 뒤에 이어 붙은 파일이 있어 첫 문서까지만 해석
        end = re.search(rb"</us-patent-(grant|application)>", full)
        doc = parse_xml(full[:end.end()] if end else full)
        bib = doc[0]

        applicants = bib.findall("us-parties/us-applicants/us-applicant")
        if applicants:
            rec["applicantName"] = [party(a) for a in applicants]
            rec["applicantCountry"] = [text(a.find("residence/country")) for a in applicants]
        rec["assigneeName"] = rec["assigneeName"] or [
            party(a) for a in bib.iterfind("assignees/assignee")] or None
        cpc = "classifications-cpc/{}-cpc/classification-cpc"
        rec["cpcMain"] = next((cpc_code(c) for c in bib.iterfind(cpc.format("main"))), None)
        rec["cpcFurther"] = [cpc_code(c) for c in bib.iterfind(cpc.format("further"))] or None
        rec["cpcSearched"] = [text(c) for c in bib.iterfind(
            "us-field-of-classification-search/classification-cpc-text")] or None
        figures = text(bib.find("figures/number-of-figures"))
        rec["numberOfFigures"] = int(figures) if figures else None
        rec["abstract"] = text(doc.find("abstract"))

        # 청구항: 앞의 "1. "은 키와 중복이므로 제거
        # 취소항은 "01-20"처럼 범위로 묶이기도 함 -> allClaims-0001-0020
        claims = [("-".join(f"{int(n):04d}" for n in re.findall(r"\d+", c.get("num"))),
                   re.sub(r"^[\d\s.\-\u2013]+" if "-" in c.get("num") else r"^\d+\s*\.\s*",
                          "", text(c) or ""), c)
                  for c in doc.iterfind(".//claims/claim")]
        active = [c for c in claims if not re.search(r"\(?cancell?ed\)?\.?$", c[1][:60], re.I)]
        rec["allClaims"] = numbered("allClaims", [c[:2] for c in claims])
        rec["numberOfClaims"] = len(active) or None
        exemplary = re.match(r"\d+", text(bib.find("us-exemplary-claim")) or "")
        rec["exemplaryClaim"] = int(exemplary[0]) if exemplary else None
        independent = [c for c in active if c[2].find(".//claim-ref") is None]
        # 지정된 대표 청구항이 독립항이면 그것을, 아니면 첫 독립항을 사용
        chosen = [c for c in independent if c[0] == f"{rec['exemplaryClaim'] or 0:04d}"] or independent
        rec["rep_ind_Claim"] = numbered("rep_ind_Claim", [c[:2] for c in chosen[:1]])
        rec.update(sections(doc.find("description")))
        return rec


def status(s, patent):
    if s == "Patented Case":
        return "GRANTED"
    if "Abandoned" in s:
        return "ABANDONED"
    if "Expired" in s:
        return "LAPSED"
    return s if patent or not s else "PENDING"


def current_owner(assignments):
    """권리 이전 기록(담보 설정·해제 제외) 중 가장 최근 등록 건의 양수인."""
    moves = [a for a in assignments
             if re.search(r"ASSIGN|MERGER|CHANGE OF NAME", a.get("conveyanceText") or "", re.I)
             and not re.search(r"SECURITY|RELEASE|LIEN|COLLATERAL|LICENSE", a["conveyanceText"], re.I)]
    if not moves:
        return None
    last = max(moves, key=lambda a: a.get("assignmentRecordedDate") or "")
    return [x.get("assigneeNameText") for x in last.get("assigneeBag") or []] or None


def family(raw, own):
    """USPTO 계속출원 관계. INDIRECT는 상위 출원의 상위 출원."""
    full = lambda n: n if not n or n.startswith("PCT") else "US" + n
    out = []
    for side in ("parent", "child"):
        for r in raw.get(side + "ContinuityBag") or []:
            parent, child = r.get("parentApplicationNumberText"), r.get("childApplicationNumberText")
            patent = r.get(side + "PatentNumber")
            out.append({
                "applicationNumber": full(parent if side == "parent" else child),
                "patentNumber": "US" + patent if patent else None,
                "relationshipType": RELATION.get(r.get("claimParentageTypeCode"),
                                                 r.get("claimParentageTypeCode")),
                "parentApplicationNumber": full(parent),
                "childApplicationNumber": full(child),
                "relationshipScope": "DIRECT" if own in (parent, child) else "INDIRECT"})
    return out or None


def party(e):
    book = e.find("addressbook")
    book = e if book is None else book
    return text(book.find("orgname")) or " ".join(
        filter(None, (text(book.find(t)) for t in ("first-name", "last-name")))) or None


def cpc_code(c):
    g = lambda t: c.findtext(t) or ""
    return f"{g('section')}{g('class')}{g('subclass')} {g('main-group')}/{g('subgroup')}"


def sections(description):
    """PI로 요약부/상세설명을, 제목(heading)으로 요약부 안의 배경/요약을 구분."""
    found = {"briefSummary": [], "briefSummaryBackground": [],
             "briefSummarySummary": [], "detailedDescription": []}
    if description is None:
        return {}
    # 번호가 있는 하위 문단/목록은 별도 문단 (표·수식·화학식의 num은 문단번호가 아님)
    nested = lambda e: e.tag in ("p", "li") and (e.get("num") or "").strip("0") != ""
    part = sub = None
    for e in description:
        if isinstance(e, etree._ProcessingInstruction):
            starts = 'end="lead"' in (e.text or "")
            part = ("sum" if e.target in SUMMARY_PI else "det" if e.target in DETAIL_PI
                    else None) if starts else None
            sub = None
        elif e.tag == "heading":
            h = (text(e) or "").upper()
            if re.search(r"BACKGROUND|RELATED ART|PRIOR ART", h):
                sub = "briefSummaryBackground"
            elif re.search(r"SUMMARY|DISCLOSURE|DESCRIPTION OF THE INVENTION|TECHNICAL (PROBLEM|SOLUTION)", h):
                sub = "briefSummarySummary"
            elif re.search(r"FIELD|CROSS.?REFERENCE|SEQUENCE LISTING|GOVERNMENT|FEDERAL", h):
                sub = None
        elif part:
            inner = [d for d in e.iterdescendants("p", "li") if nested(d)]
            pairs = [(x.get("num"), text(x, skip=nested)) for x in [e, *inner]]
            if part == "det":
                found["detailedDescription"] += pairs
            else:
                found["briefSummary"] += pairs
                if sub:
                    found[sub] += pairs
    return {field: numbered(field, pairs) for field, pairs in found.items()}
