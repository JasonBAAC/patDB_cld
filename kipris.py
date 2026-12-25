"""KIPRIS Plus: 한국 특허 검색, 원본 다운로드, 표준 필드 변환."""
import re

from common import ApiError, Http, iso_date, numbered, parse_xml, text

BASE = "https://plus.kipris.or.kr"
REST = BASE + "/openapi/rest/patUtiModInfoSearchSevice/"
KIPI = BASE + "/kipo-api/kipi/patUtiModInfoSearchSevice/"
BIBLIO = KIPI + "getBibliographyDetailInfoSearch"

STATUS = {"공개": "PUBLISHED", "등록": "GRANTED", "소멸": "LAPSED",
          "거절": "REJECTED", "취하": "WITHDRAWN", "포기": "ABANDONED",
          "무효": "INVALIDATED"}
# 목록에 없는 국가는 원문 그대로 저장
COUNTRY = {"대한민국": "KR", "미국": "US", "일본": "JP", "중국": "CN", "대만": "TW", "독일": "DE",
           "영국": "GB", "프랑스": "FR", "스위스": "CH", "네덜란드": "NL", "스웨덴": "SE",
           "이탈리아": "IT", "캐나다": "CA", "덴마크": "DK", "핀란드": "FI", "벨기에": "BE",
           "오스트리아": "AT", "이스라엘": "IL", "싱가포르": "SG", "오스트레일리아": "AU", "인도": "IN"}
# 다른 청구항 인용. "제1 항체", "2 항목" 등은 제외
OWN_NUMBER = re.compile(r"^청구항\s*\d+\s*[.:]?\s+(?!에|의|내지|또는)")   # 본문 앞에 붙은 자기 번호
CLAIM_REF = re.compile(r"\d+\s*항(?![체원목균암산생염])|청구항\s*\d")
DOC_TYPE = {"KR_OpenPatent": "publication.xml", "KR_RegisterPatent": "grant.xml"}


class Kipris:
    workers = 8

    def __init__(self, key):
        self.key, self.http = key, Http(per_sec=40)   # 공식 제한: 초당 50건 미만

    def _call(self, url, key_name, **params):
        root = parse_xml(self.http.get(url, {**params, key_name: self.key}))
        code = (root.findtext(".//resultCode") or "").strip()
        if code != "00":
            raise ApiError(f"KIPRIS {code}: {(root.findtext('.//resultMsg') or '').strip()}")
        return root

    def _file(self, url):
        return self.http.get(url.strip().replace("http://", "https://", 1))

    def search(self, day, limit=None):
        """해당 공개일의 특허 출원번호 목록(실용신안 제외)."""
        found, start = {}, 1
        while True:
            root = self._call(REST + "openDateSearchInfo", "accessKey",
                              openDate=day.strftime("%Y%m%d"), docsStart=start)
            total = int(root.findtext(".//TotalSearchCount") or 0)
            page = [e.text.strip() for e in root.iter("ApplicationNumber") if e.text]
            found.update(dict.fromkeys(page))
            start += len(page)
            patents = ["KR" + n for n in found if n.startswith("10")]
            if not page or start > total or (limit and len(patents) >= limit):
                break
        if not limit and len(found) != total:
            print(f"  경고: {day} 검색 총 {total}건 중 {len(found)}건만 확인됨")
        return patents[:limit]

    def fetch(self, app_no):
        """원본 파일 {이름: bytes}. 공개/등록은 응답 순서가 아니라 XML 루트로 구분."""
        no = app_no.removeprefix("KR")
        biblio = self.http.get(BIBLIO, {"applicationNumber": no, "ServiceKey": self.key})
        root = parse_xml(biblio)
        if not (root.findtext(".//biblioSummaryInfo/applicationNumber") or "").strip():
            raise ApiError(f"서지정보 없음 (code {root.findtext('.//resultCode')})")
        files = {"biblio.xml": biblio}
        listing = self._call(REST + "patentFullTextFileInfo", "accessKey", applicationNumber=no)
        for path in listing.iterfind(".//fullTextFileInfo/path"):
            data = self._file(path.text)
            name = DOC_TYPE.get(parse_xml(data).tag)
            if name:
                files[name] = data
            else:
                print(f"  경고: {app_no} 알 수 없는 문헌 유형, 원본만 보관")
                files[f"unknown_{len(files)}.xml"] = data
        return files

    def drawings(self, app_no, files):
        """도면이 포함된 공보 PDF(본문과 같은 문헌)와 대표도면."""
        full = files.get("grant.xml") or files.get("publication.xml")
        if full and parse_xml(full).find(".//drawings/figure") is None:
            return {"pdf": None}
        ops = ["getAnnFullTextInfoSearch", "getPubFullTextInfoSearch"]
        for op in ops if "grant.xml" in files else ops[::-1]:
            path = self._call(KIPI + op, "ServiceKey",
                              applicationNumber=app_no.removeprefix("KR")).findtext(".//item/path")
            if path:
                break
        else:
            raise ApiError("전문 PDF 없음")
        thumb = parse_xml(files["biblio.xml"]).findtext(".//imagePathInfo/largePath")
        try:
            thumb = self._file(thumb) if thumb else None
        except ApiError:                         # 보관된 주소가 만료된 경우 첫 도면을 사용
            thumb = None
        return {"pdf": self._file(path), "gazette": True, "thumb": thumb}

    @staticmethod
    def parse(files):
        item = parse_xml(files["biblio.xml"]).find(".//item")
        bib = item.find("biblioSummaryInfoArray/biblioSummaryInfo")
        get = lambda tag: (bib.findtext(tag) or "").strip() or None
        number = lambda s: "KR" + re.sub(r"\D", "", s) if s else None
        applicants = item.findall("applicantInfoArray/applicantInfo")
        countries = [(a.findtext("country") or "").strip() or None for a in applicants]
        status = get("registerStatus")
        family = [{c.tag: c.text.strip() for c in f if (c.text or "").strip()}
                  for f in item.iterfind("familyInfoArray/familyInfo")]
        rec = {
            "applicationNumber": number(get("applicationNumber")),
            "applicationType": "PATENT",
            "applicationDate": iso_date(get("applicationDate")),
            "applicantName": [text(a.find("name")) for a in applicants] or None,
            "applicantCountry": [COUNTRY.get(c, c) for c in countries] or None,
            "currentStatus": STATUS.get(status, status),
            "publicationNumber": number(get("openNumber")),
            "publicationDate": iso_date(get("openDate")),      # KIPRIS의 publicationDate는 '공고일'
            # 10-1552100-0000 -> KR101552100 (공보 표기와 동일하게 끝 -0000 제거)
            "patentNumber": number(re.sub(r"-0000$", "", get("registerNumber") or "")),
            "grantDate": iso_date(get("registerDate")),
            "familyInfo": [f for f in family if f] or None,
            "inventionTitle": get("inventionTitle"),
            "abstract": text(item.find("abstractInfoArray/abstractInfo/astrtCont")),
        }
        claims = [(str(i), text(c.find("claim"))) for i, c in
                  enumerate(item.iterfind("claimInfoArray/claimInfo"), 1)]

        # 본문: 등록공보 우선, 없으면 공개공보
        full = files.get("grant.xml") or files.get("publication.xml")
        if full:
            doc = parse_xml(full)
            cpc = "KR_Bibliographic/KR_CPCInformation/"
            code = lambda e: (e.text or "").split("\t")[0].strip()
            rec["cpcMain"] = next((code(e) for e in doc.iterfind(cpc + "KR_MainClassification")), None)
            rec["cpcFurther"] = [code(e) for e in doc.iterfind(cpc + "KR_SubClassification")] or None
            # 등록공보의 특허권자(등록 시점 기준)
            rec["assigneeName"] = [
                text(h.find("KR_ORGName") if h.find("KR_ORGName") is not None else h.find("KR_Name"))
                for h in doc.iterfind(".//KR_RightHolderInformation")] or None
            rec["numberOfFigures"] = len(doc.findall(".//drawings/figure")) or None
            claims = [(c.get("num"), text(c)) for c in doc.iterfind(".//claims/claim")] or claims

            def section(field, *tags):
                return numbered(field, [
                    (p.get("num"), text(p)) for tag in tags
                    for p in doc.iterfind(f".//description/{tag}//p")
                    if next(p.iterancestors("p"), None) is None])

            # briefSummary = 도면 설명 이전의 모든 본문
            rec["briefSummary"] = section("briefSummary", "technical-field", "background-art",
                                          "citation-list", "summary-of-invention")
            rec["briefSummaryBackground"] = section("briefSummaryBackground", "background-art")
            rec["briefSummarySummary"] = section("briefSummarySummary", "summary-of-invention")
            rec["detailedDescription"] = section("detailedDescription", "description-of-embodiments")

        active = [(n, t) for n, t in claims if t and t != "삭제"]
        rec["allClaims"] = numbered("allClaims", claims)       # 삭제항도 포함
        rec["numberOfClaims"] = len(active) or None            # 유효 청구항만
        # 다른 항을 인용하지 않는 첫 유효 청구항
        rec["rep_ind_Claim"] = numbered("rep_ind_Claim", [
            c for c in active if not CLAIM_REF.search(OWN_NUMBER.sub("", c[1])[:200])][:1])
        if any("\ufffd" in str(v) for v in rec.values()):
            print(f"  경고: {rec['applicationNumber']} 원문에 해독 불가 문자가 있어 �로 대체됨")
        return rec
