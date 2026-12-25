"""도면 PDF를 페이지별 PNG로 변환. PDF는 메모리에서만 쓰고 저장하지 않는다."""
import io
import re
import shutil
import threading

import pypdfium2 as pdfium
from PIL import Image, ImageChops

DPI = 200
THUMB = 1024
PDFIUM = threading.Lock()                       # pdfium은 스레드 안전하지 않음


def compact(im):
    """흑백 도면은 16단계 회색, 색이 있으면 256색 팔레트로 줄인다."""
    im = im.convert("RGB")
    gray = im.convert("L")
    diff = ImageChops.difference(im, gray.convert("RGB")).convert("L")
    colored = sum(diff.histogram()[24:])
    if colored > im.width * im.height * 0.0002:
        return im.quantize(256, method=Image.Quantize.FASTOCTREE)   # 기본 방식보다 약 6배 빠름
    levels = gray.point([round(v / 17) for v in range(256)])
    levels.putpalette([17 * i for i in range(16) for _ in range(3)])
    return levels


def gazette_start(doc):
    """한국 공보에서 '도면' 제목이 있는 페이지 번호(뒤에서부터 탐색)."""
    for heading in (r"(?m)^\s*도\s*면\s*$", r"(?m)^\s*도\s*면\s*1\s*\w?\s*$"):
        for i in reversed(range(len(doc))):
            if re.search(heading, doc[i].get_textpage().get_text_range().replace("\r", "")):
                return i
    raise ValueError("PDF에서 도면 페이지를 찾지 못함")


def save(folder, pdf, gazette=False, thumb=None):
    """folder에 001.png ... 과 thumb.png를 저장. 도면이 없으면 빈 폴더(=처리 완료 표시)."""
    tmp = folder.with_name(folder.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    first = None
    if pdf:
        with PDFIUM:
            doc = pdfium.PdfDocument(pdf)
        try:
            with PDFIUM:
                start, count = gazette_start(doc) if gazette else 0, len(doc)
            for n, i in enumerate(range(start, count), 1):
                with PDFIUM:
                    page = doc[i].render(scale=DPI / 72).to_pil().copy()
                compact(page).save(tmp / f"{n:03d}.png")
                first = first or page
        finally:
            with PDFIUM:
                doc.close()
    try:
        image = Image.open(io.BytesIO(thumb or b"")).convert("RGB")
    except OSError:                              # 대표도면이 없으면 첫 도면
        image = first
    if image:
        image.thumbnail((THUMB, THUMB))
        compact(image).save(tmp / "thumb.png")
    shutil.rmtree(folder, ignore_errors=True)
    tmp.rename(folder)


def attach(rec, folder, root):
    """저장된 이미지가 있으면 data 폴더 기준 상대경로를 기록."""
    paths = [p.relative_to(root).as_posix() for p in sorted(folder.glob("[0-9]*.png"))]
    rec["drawingPath"] = paths or None
    thumb = folder / "thumb.png"
    rec["thumbnailPath"] = thumb.relative_to(root).as_posix() if thumb.exists() else None
