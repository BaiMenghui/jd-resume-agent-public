import io
import os
import re
import subprocess
import tempfile
import threading
import warnings
import xml.etree.ElementTree as ET
import zipfile
from contextlib import closing
from pathlib import Path, PureWindowsPath


MAX_UPLOAD = 8_000_000
MAX_RESUME = 20_000
IMAGE_TYPES = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
PDF_LOCK = threading.Lock()
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def safe_filename(name):
    filename = PureWindowsPath(name.strip()).name
    if not filename or filename in {".", ".."} or len(filename) > 160 or any(ord(ch) < 32 for ch in filename):
        raise ValueError("文件名无效，请重新选择文件。")
    return filename


def word_text(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            document = "word/document.xml"
            extras = sorted(name for name in archive.namelist() if re.fullmatch(r"word/(header|footer)\d+\.xml", name))
            parts = [document, *extras]
            if sum(archive.getinfo(part).file_size for part in parts) > 3_000_000:
                raise ValueError("Word 文档正文过大，请拆分后上传。")
            lines = []
            for part in parts:
                root = ET.fromstring(archive.read(part))
                for paragraph in root.iter(f"{WORD}p"):
                    pieces = []
                    queue = list(reversed(list(paragraph)))
                    while queue:
                        item = queue.pop()
                        if item.tag == f"{WORD}t":
                            pieces.append(item.text or "")
                        elif item.tag in {f"{WORD}br", f"{WORD}cr", f"{WORD}tab"}:
                            pieces.append("\t" if item.tag.endswith("}tab") else "\n")
                        elif item.tag not in {f"{WORD}p", f"{WORD}del"}:
                            queue.extend(reversed(list(item)))
                    line = "".join(pieces).strip()
                    if line:
                        lines.append(line)
    except (zipfile.BadZipFile, ET.ParseError, KeyError, RuntimeError) as error:
        raise ValueError("无法读取 Word 文件，请确认它是未加密的 .docx。") from error
    return "\n".join(lines)


def normalized_image(data, suffix, *, enlarge_text=False):
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as error:
        raise ValueError("图片读取依赖尚未安装，请先安装 requirements.txt。") from error
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as original:
                if original.format != IMAGE_TYPES[suffix] or getattr(original, "is_animated", False):
                    raise ValueError("请上传实际格式与扩展名一致的静态图片。")
                image = ImageOps.exif_transpose(original)
                image.thumbnail((2500, 2500))
                if enlarge_text:
                    scale = min(2, 2500 / max(image.size))
                    if scale > 1:
                        image = image.resize(tuple(round(side * scale) for side in image.size), Image.Resampling.LANCZOS)
                buffer = io.BytesIO()
                image.convert("RGB").save(buffer, format="JPEG", quality=92)
                return buffer.getvalue()
    except (Image.DecompressionBombWarning, Image.DecompressionBombError, UnidentifiedImageError, OSError) as error:
        raise ValueError("图片无法读取或尺寸过大，请上传清晰的简历截图或照片。") from error


def pdf_pages(data):
    try:
        import pypdfium2 as pdfium
    except ImportError as error:
        raise ValueError("PDF 读取依赖尚未安装，请先安装 requirements.txt。") from error
    if not data.startswith(b"%PDF-"):
        raise ValueError("文件内容不是 PDF。")
    pages = []
    try:
        # PDFium calls share native process state. Keep the lock limited to local decoding.
        with PDF_LOCK, closing(pdfium.PdfDocument(data)) as document:
            if not 0 < len(document) <= 12:
                raise ValueError("请上传 1–12 页的简历 PDF。")
            for index in range(len(document)):
                with closing(document[index]) as page:
                    with closing(page.get_textpage()) as text_page:
                        text = text_page.get_text_bounded().strip()
                    if any(ch.isalpha() for ch in text):
                        pages.append((text, None))
                        continue
                    width, height = page.get_size()
                    if not min(width, height) > 0:
                        raise ValueError("PDF 页面的尺寸无效。")
                    with closing(page.render(scale=min(3, 2200 / max(width, height)))) as bitmap:
                        buffer = io.BytesIO()
                        bitmap.to_pil().convert("RGB").save(buffer, format="JPEG", quality=92)
                        pages.append(("", buffer.getvalue()))
    except (pdfium.PdfiumError, OSError) as error:
        raise ValueError("无法读取 PDF，请确认文件未加密且可以正常打开。") from error
    return pages


def preview_resume(filename, data, ocr):
    if not 0 < len(data) <= MAX_UPLOAD:
        raise ValueError("请选择不超过 8 MB 的简历文件。")
    filename = safe_filename(filename)
    suffix = PureWindowsPath(filename).suffix.lower()
    pages = []
    if suffix == ".docx":
        text = word_text(data)
    elif suffix in {".txt", ".md"}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("请使用 UTF-8 文本，或上传 PDF、DOCX。") from error
    elif suffix in IMAGE_TYPES:
        text = ocr(normalized_image(data, suffix))
        pages.append(1)
    elif suffix == ".pdf":
        chunks = []
        for number, (page_text, bitmap) in enumerate(pdf_pages(data), 1):
            if bitmap is not None:
                page_text = ocr(bitmap)
                pages.append(number)
            chunks.append(page_text)
        text = "\n\n".join(chunks)
    else:
        raise ValueError("请选择 PDF、Word .docx、PNG、JPEG、WebP、TXT 或 Markdown。旧版 .doc 请另存为 .docx。")
    text = text.replace("\x00", "").strip()
    if not text:
        raise ValueError("文件没有可读取的简历文字，可试用清晰截图。")
    return {"name": filename, "resume": text[:MAX_RESUME], "ocr_pages": pages, "truncated": len(text) > MAX_RESUME}


def local_windows_ocr(path):
    if os.name != "nt":
        return ""
    system_root = os.environ.get("SystemRoot")
    if not system_root:
        return ""
    powershell = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    command = Path(__file__).with_name("windows_ocr.ps1").read_text(encoding="utf-8")
    try:
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
                                env={**os.environ, "JDA_RESUME_IMAGE_PATH": str(path.resolve())},
                                capture_output=True, encoding="utf-8", errors="replace", timeout=20,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode:
        return ""
    return re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", result.stdout).strip()


def read_ocr_image(jpeg, model_factory, *, resume=False):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "image.jpg"
        path.write_bytes(jpeg)
        text = local_windows_ocr(path)
        return text if text else model_factory().read_image(path, resume=resume)


def ocr_resume(jpeg, model_factory):
    return read_ocr_image(jpeg, model_factory, resume=True)


def ocr_job_image(data, suffix, model_factory):
    if suffix not in IMAGE_TYPES or not 0 < len(data) <= MAX_UPLOAD:
        raise ValueError("请选择不超过 8 MB 的 PNG、JPEG 或 WebP 岗位截图。")
    return read_ocr_image(normalized_image(data, suffix, enlarge_text=True), model_factory)[:15_000]
