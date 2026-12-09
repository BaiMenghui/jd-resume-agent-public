import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from examples.live_acceptance import inspect_case, isolated_workbench, launch_case, request, seed_profile
from examples.acceptance import CASES, FACTS
from jd_agent.checkpoint import Checkpoint


class LiveAcceptanceHarnessTests(unittest.TestCase):
    def test_draft_requires_opt_in_and_an_explicit_confirmation(self):
        paused = {"status": "question", "question": {"id": "pending", "confirmation": True}}
        failed = {"status": "paused"}
        with tempfile.TemporaryDirectory() as directory, patch(
            "examples.live_acceptance.wait_for_state", side_effect=[paused, paused, failed]
        ), patch("examples.live_acceptance.request") as call:
            args = ("http://test", CASES[1], "sample", Path(directory), 1)
            self.assertTrue(inspect_case(*args)["waiting_for_confirmation"])
            call.assert_not_called()
            self.assertEqual(inspect_case(*args, approve_gap=True)["synthetic_gap_answer"], "YES")
            call.assert_called_once_with("http://test", "/api/tasks/sample/resume",
                                         {"question_id": "pending", "answer": "YES"})

    def test_api_seeds_only_isolated_profile_and_previews_word(self):
        with tempfile.TemporaryDirectory() as directory, patch("jd_agent.web.Workspace.launch") as launch:
            directory = Path(directory)
            with isolated_workbench(directory) as base:
                seed_profile(base)
                seed_profile(base)
                profile = request(base, "/api/profile")
                self.assertEqual({fact["text"] for fact in profile["facts"]}, {fact["text"] for fact in FACTS})
                run_id = launch_case(base, CASES[1])
                checkpoint = Checkpoint(directory / "tasks" / run_id)
                run, _, _, result = checkpoint.read()
                self.assertEqual(len(run.facts), len(FACTS))
                self.assertIn("示例候选人", run.resume)
                self.assertIsNone(result)
                launch.assert_called_once()

    def test_draft_only_passes_with_direct_evidence_and_word_export(self):
        state = {"status": "complete", "proposal": {"type": "draft", "claims": [{"text": "使用 Airflow 维护调度"}]},
                 "materials": {"application": {"status": "review", "version": "test-version"}},
                 "requirements": [{"id": "R1"}], "assessments": {"R1": {"status": "direct"}},
                 "research": [{"category": "interview", "sources": [{}]}, {"category": "requirements", "sources": [{}]}]}
        zipped = io.BytesIO()
        document = io.BytesIO()
        with zipfile.ZipFile(document, "w") as word:
            word.writestr("word/document.xml", "fixture")
        with zipfile.ZipFile(zipped, "w") as archive:
            archive.writestr("定向简历.docx", document.getvalue())
            archive.writestr("招呼话术.txt", "您好，我对这个岗位很感兴趣，想进一步了解团队的工作内容，也希望有机会交流岗位要求。\n")
        with tempfile.TemporaryDirectory() as directory, patch("examples.live_acceptance.wait_for_state", return_value=state), \
                patch("examples.live_acceptance.request", return_value=zipped.getvalue()):
            self.assertTrue(inspect_case("http://test", CASES[1], "sample", Path(directory), 1)["passed"])
            state["greeting"] = {"text": "您好，我对这个岗位很感兴趣，想进一步了解团队的工作内容，也希望有机会交流岗位要求。"}
            self.assertTrue(inspect_case("http://test", CASES[1], "sample", Path(directory), 1,
                                         include_greeting=True)["passed"])
            state["greeting"]["text"] = "实际展示话术不同"
            self.assertFalse(inspect_case("http://test", CASES[1], "sample", Path(directory), 1,
                                          include_greeting=True)["passed"])
            state["assessments"]["R1"]["status"] = "related"
            self.assertFalse(inspect_case("http://test", CASES[1], "sample", Path(directory), 1)["passed"])
