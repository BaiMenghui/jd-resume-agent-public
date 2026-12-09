import io
import unittest
import xml.etree.ElementTree as ET
import zipfile

from jd_agent.resume_docx import W, resume_files


def text_rows(document):
    with zipfile.ZipFile(io.BytesIO(document)) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    return [node.text for node in root.iter(f"{{{W}}}t")]


class ResumeDocumentTests(unittest.TestCase):
    def test_tailored_resume_preserves_source_and_adds_only_selected_content(self):
        original = "候选人\n数据开发方向\n教育经历\n- 某校数据科学专业\n项目经历\n- 清洗示例订单"
        selected = ["用 Spark SQL 校验订单 & 记录异常。", "清洗示例订单"]
        files = resume_files(original, selected)
        rows = text_rows(files["定向简历.docx"])
        self.assertEqual(rows[0], "候选人")
        self.assertLess(rows.index("岗位相关经历"), rows.index("教育经历"))
        self.assertEqual(rows.count("清洗示例订单"), 1)
        self.assertTrue(all(item in rows for item in ("某校数据科学专业", selected[0])))
        self.assertIn("+岗位相关经历", files["简历对照.diff"])

    def test_reused_document_creates_no_new_claims(self):
        original = "候选人\n专业技能\nSpark SQL"
        files = resume_files(original)
        self.assertEqual(list(files), ["复用简历.docx"])
        self.assertEqual(text_rows(files["复用简历.docx"]), original.splitlines())

    def test_missing_original_exports_resume_points(self):
        files = resume_files("", ["维护订单数据管道"])
        self.assertEqual(list(files), ["简历要点.docx"])
        self.assertEqual(text_rows(files["简历要点.docx"]), ["简历要点", "岗位相关经历", "维护订单数据管道"])
