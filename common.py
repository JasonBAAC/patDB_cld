"""공통 기능: HTTP 호출(속도 제한/재시도), XML 텍스트 추출, 날짜 정규화."""
import re
import threading
import time

import requests
from lxml import etree


class ApiError(Exception):
    """메시지에 URL(=API 키)을 절대 넣지 않는다."""


class Http:
    def __init__(self, per_sec):
        self.gap, self.next, self.lock = 1 / per_sec, 0.0, threading.Lock()
        self.session = requests.Session()        # 연결 재사용

    def get(self, url, params=None, headers=None, tries=4):
        for i in range(tries):
            with self.lock:                      # 모든 스레드가 호출 간격을 공유
                now = time.monotonic()
                at = max(now, self.next)
                self.next = at + self.gap
            time.sleep(at - now)
            try:
                r = self.session.get(url, params=params, headers=headers, timeout=60)
                if r.status_code == 200:
                    return r.content
                error = f"HTTP {r.status_code}"
                if r.status_code < 500 and r.status_code != 429:
                    break
            except requests.RequestException as e:
                error = type(e).__name__
            if i < tries - 1:
                time.sleep(2 ** i)
        raise ApiError(error)


def parse_xml(data):
    # KIPRIS 전문은 EUC-KR로 선언돼 있어도 CP949 확장 문자를 포함한다.
    # CP949로도 읽을 수 없는 바이트는 U+FFFD로 대체한다(원본은 raw에 그대로 보관).
    if re.match(rb'<\?xml[^>]*encoding="euc-kr"', data, re.I):
        data = data.decode("cp949", "replace").split("?>", 1)[1].encode()
    return etree.fromstring(data, etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, huge_tree=True))


def text(el):
    """요소의 전체 텍스트. <br/>은 줄바꿈, 이미지는 [IMG:파일명]으로 남긴다."""
    if el is None:
        return None

    def walk(e):
        if isinstance(e.tag, str):
            if e.tag == "br":
                yield "\n"
            elif e.tag == "img":
                yield f"[IMG:{e.get('file')}]"
            yield e.text or ""
            for child in e:
                yield from walk(child)
                yield child.tail or ""

    s = re.sub(r"[ \t\r\f\v]+", " ", "".join(walk(el)))
    return re.sub(r" ?\n\s*", "\n", s).strip() or None


def numbered(field, pairs):
    """[(번호, 텍스트)] -> {"field-0001": 텍스트}. 번호가 없으면 G0001부터 생성."""
    out, generated = {}, 0
    for num, value in pairs:
        if not value:
            continue
        if not num:
            generated += 1
            num = f"G{generated:04d}"
        key = base = f"{field}-{num.zfill(4)}"
        n = 2
        while key in out:                        # 원본 번호가 중복돼도 덮어쓰지 않음
            key, n = f"{base}_{n}", n + 1
        out[key] = value
    return out or None


def iso_date(s):
    """20240104 / 2024.01.04 / 2024년01월04일 -> 2024-01-04"""
    d = re.sub(r"\D", "", s or "")
    return f"{d[:4]}-{d[4:6]}-{d[6:]}" if len(d) == 8 else None
