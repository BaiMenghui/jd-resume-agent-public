import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from jd_agent.__main__ import task_agent
from jd_agent.agent import Run
from jd_agent.browser_access import BrowserAccess, BrowserError
from jd_agent.profile import Profile
from jd_agent.providers import ProviderError
from jd_agent.quick_start import extension_folders, prepare_extensions
from jd_agent.web import Workspace


KEYS = {"GLM_API_KEY": "", "TAVILY_API_KEY": ""}
JOB = "数据工程实习生。要求熟悉 Python 数据清洗与 SQL 查询。参与数据质量监控。"


class KeylessTests(unittest.TestCase):
    @patch.dict(os.environ, {"JD_AGENT_TEXT_PROVIDER": "glm"})
    @patch("jd_agent.web.configured_keys", return_value=KEYS)
    def test_local_review_and_export(self, _keys):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = Profile(root / "profile.sqlite3")
            fact = "在练习项目中使用 Python 清洗订单数据。"
            profile.import_facts([{"id": "demo", "text": fact, "source": "虚构档案"}])
            ws = Workspace(root / "exports", profile=profile)
            task = ws.new_task_id()
            cp = ws.create_task(task, {"job": JOB, "resume": "原文使用 SQL 查询。"})
            with patch("jd_agent.providers.provider_json", side_effect=AssertionError):
                ws.run(cp, None, None)
                state = ws.state(task)
                self.assertEqual(state["status"], "complete")
                self.assertEqual(state["research"], [])
                self.assertTrue(all(r["status"] != "direct" for r in state["assessments"].values()))
                self.assertEqual(state["proposal"]["claims"][0]["text"], fact)
                data = {"confirmed": True, "version": state["materials"]["application"]["version"],
                        "claims": [{"index": 0, "text": fact}]}
                archive, _ = ws.export(task, data, require_version=True)
                with zipfile.ZipFile(io.BytesIO(archive)) as package:
                    self.assertIn("定向简历.docx", package.namelist())
                data["claims"][0]["text"] = "主导上线了大型生产平台。"
                with self.assertRaises(ValueError):
                    ws.export(task, data, require_version=True)

    @patch.dict(os.environ, {"JD_AGENT_TEXT_PROVIDER": "glm"})
    def test_no_profile_and_existing_model_task(self):
        agent = task_agent(KEYS, None)
        run = Run(job=JOB, resume="使用 SQL 完成练习。", matching_enabled=True)
        agent.execute(run, "核对")
        self.assertIsNone(run.proposal)
        self.assertTrue(any(r["citations"] for r in run.assessments.values()))
        with self.assertRaises(ProviderError):
            agent.execute(Run(job=JOB), "续跑", [{"role": "user", "content": "旧任务"}])

    @patch.dict(os.environ, {"JD_AGENT_TEXT_PROVIDER": "ollama"})
    def test_ollama_without_search_key(self):
        agent = task_agent(KEYS, None, check_credits=True)
        self.assertEqual(agent.model.protocol, "ollama")
        self.assertNotIn("search_job_web", agent.skills)
        self.assertIn("find_evidence", agent.skills)

    def test_local_grant_is_scoped_single_use_and_revocable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "browser_extension").mkdir()
            folders = extension_folders(root)
            access = BrowserAccess(root / "access.db", folders)
            prepare_extensions(root, folders, access, 8765)
            first, second = folders
            grant = json.loads((folders[first] / "local-pair.json").read_text("utf-8"))
            with self.assertRaises(BrowserError):
                access.pair(second, grant["code"])
            token = access.pair(first, grant["code"])["token"]
            with self.assertRaises(BrowserError):
                access.pair(first, grant["code"])
            access.authenticate(first, "Bearer " + token)
            access.revoke(first)
            with self.assertRaises(BrowserError):
                access.authenticate(first, "Bearer " + token)
