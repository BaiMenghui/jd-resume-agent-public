import io
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from jd_agent.resume_docx import resume_files
from jd_agent.resume_input import ocr_job_image, ocr_resume, preview_resume


def text_pdf():
    content = b"BT /F1 18 Tf 30 200 Td (Candidate with Spark SQL) Tj ET"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    data = b"%PDF-1.4\n"
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(data)
    data += b"xref\n0 6\n0000000000 65535 f \n"
    data += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    return data + f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


class ResumeInputTests(unittest.TestCase):
    def test_word_and_text_pdf_are_read_locally(self):
        ocr = Mock(side_effect=AssertionError("文字型文件不应请求 OCR"))
        sample = resume_files("示例候选人\n教育经历\n使用 Spark SQL 校验订单数据。")["复用简历.docx"]
        docx = preview_resume(r"C:\fakepath\样例.DOCX", sample, ocr)
        self.assertEqual(docx["name"], "样例.DOCX")
        self.assertIn("使用 Spark SQL 校验订单数据", docx["resume"])
        pdf = preview_resume("sample.pdf", text_pdf(), ocr)
        self.assertIn("Candidate with Spark SQL", pdf["resume"])
        self.assertEqual(pdf["ocr_pages"], [])
        ocr.assert_not_called()

    def test_photo_and_scan_route_normalized_jpeg_to_ocr(self):
        def check(jpeg):
            self.assertTrue(jpeg.startswith(b"\xff\xd8"))
            return "示例简历\n项目经历"

        with Image.new("RGB", (64, 64), color="white") as img:
            photo = io.BytesIO()
            scan = io.BytesIO()
            img.save(photo, format="PNG")
            img.save(scan, format="PDF")
        ocr = Mock(side_effect=check)
        self.assertEqual(preview_resume("sample.png", photo.getvalue(), ocr)["ocr_pages"], [1])
        self.assertEqual(preview_resume("scan.pdf", scan.getvalue(), ocr)["ocr_pages"], [1])
        self.assertEqual(ocr.call_count, 2)

    def test_unsupported_wrong_and_truncated_inputs(self):
        ocr = Mock()
        with self.assertRaisesRegex(ValueError, "另存"):
            preview_resume("legacy.doc", b"wrong", ocr)
        with self.assertRaisesRegex(ValueError, "不是 PDF"):
            preview_resume("broken.pdf", b"wrong", ocr)
        with self.assertRaisesRegex(ValueError, "图片无法读取"):
            preview_resume("not-photo.jpg", b"wrong", ocr)
        result = preview_resume("long.txt", b"A" * 20_001, ocr)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["resume"]), 20_000)

    def test_local_ocr_does_not_construct_remote_model(self):
        remote = Mock()
        with patch("jd_agent.resume_input.local_windows_ocr", return_value="本地简历内容"):
            self.assertEqual(ocr_resume(b"sample-data", remote), "本地简历内容")
        remote.assert_not_called()

    def test_cloud_ocr_is_available_if_local_recognizer_is_unavailable(self):
        remote = Mock()
        remote.return_value.read_image.return_value = "云端简历内容"
        with patch("jd_agent.resume_input.local_windows_ocr", return_value=""):
            self.assertEqual(ocr_resume(b"sample-data", remote), "云端简历内容")
        self.assertTrue(remote.return_value.read_image.call_args.kwargs["resume"])

    def test_job_screenshot_prefers_local_and_uses_job_prompt_on_fallback(self):
        photo = io.BytesIO()
        Image.new("RGB", (50, 40), "white").save(photo, format="PNG")
        remote = Mock()
        remote.return_value.read_image.return_value = "云端岗位正文"
        with patch("jd_agent.resume_input.local_windows_ocr", side_effect=["本地岗位正文", ""]):
            self.assertEqual(ocr_job_image(photo.getvalue(), ".png", remote), "本地岗位正文")
            remote.assert_not_called()
            self.assertEqual(ocr_job_image(photo.getvalue(), ".png", remote), "云端岗位正文")
        self.assertFalse(remote.return_value.read_image.call_args.kwargs["resume"])
