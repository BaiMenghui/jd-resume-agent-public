import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from jd_agent.intake import approve_facts, extract_draft, manual_draft, read_draft, write_draft
from jd_agent.profile import Profile


class IntakeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.material = self.root / "示例经历.md"
        self.material.write_text("使用 Spark SQL 校验订单数据。\n计划进行性能对照，尚未开展。\n", encoding="utf-8")
        self.profile = Profile(self.root / "archive.sqlite3")

    def test_model_selects_lines_and_confirm_only_chosen_fact(self):
        model = Mock()
        model.reply.return_value = {"tool_calls": [{"function": {"name": "propose_profile_facts",
            "arguments": json.dumps({"facts": [{"line": 1, "star": "action"}, {"line": 2, "star": "task"}]})}}]}
        draft = extract_draft(self.material, model)
        path = write_draft(self.root, draft)
        selected = draft["facts"][0]["id"]
        self.assertEqual(list(read_draft(path)), [fact["id"] for fact in draft["facts"]])
        self.assertEqual(self.profile.list_facts(), [])
        self.assertEqual(approve_facts(path, [selected], self.profile), 1)
        self.assertEqual(self.profile.list_facts()[0]["text"], "使用 Spark SQL 校验订单数据。")
        self.assertNotIn("性能", self.profile.list_facts()[0]["text"])

    def test_manual_snapshot_is_idempotent_across_drafts(self):
        draft = manual_draft(self.material, [2])
        first = write_draft(self.root, draft)
        second = write_draft(self.root, draft)
        selected = draft["facts"][0]["id"]
        self.assertEqual(approve_facts(first, [selected], self.profile), 1)
        self.assertEqual(approve_facts(second, [selected], self.profile), 0)
        self.assertIn("尚未开展", self.profile.list_facts()[0]["text"])

    def test_altered_quote_and_unknown_candidate_are_rejected(self):
        draft = manual_draft(self.material, [1])
        path = write_draft(self.root, draft)
        with self.assertRaisesRegex(ValueError, "候选编号"):
            approve_facts(path, ["不存在"], self.profile)
        draft["facts"][0]["text"] = "性能提升 90%。"
        path.write_text(json.dumps(draft), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "不一致"):
            approve_facts(path, [draft["facts"][0]["id"]], self.profile)
        self.assertEqual(self.profile.list_facts(), [])
