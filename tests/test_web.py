import io
import json
import tempfile
import unittest
import zipfile
from base64 import b64encode
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import Request, urlopen
from unittest.mock import Mock, patch

from examples.acceptance import FACTS, ScriptedModel, SyntheticSearch, call
from examples.live_acceptance import isolated_workbench, request, wait_for_state
from jd_agent.agent import Agent, Run
from jd_agent.checkpoint import Checkpoint
from jd_agent.profile import Profile
from jd_agent.providers import ProviderError, ProviderTransportError
from jd_agent.skills import registry
from jd_agent.web import Handler, MaterialConflict, Workspace


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.id = "20261205-180000-a1b2c3"
        self.directory = self.root / self.id
        self.directory.mkdir()
        self.checkpoint = Checkpoint(self.directory)
        self.workspace = Workspace(self.root, profile=Profile(self.root / "profile.sqlite3"),
                                   profile_drafts=self.root / "profile-drafts")

    def test_pending_question_survives_new_workspace_and_rejects_stale_reply(self):
        call = {"id": "tool-current", "function": {"name": "ask_to_continue",
                "arguments": json.dumps({"question": "证据不足，是否继续？"})}}
        self.checkpoint.write(Run("岗位正文"), "评估", [{"role": "assistant", "tool_calls": [call]}])
        state = self.workspace.state(self.id)
        self.assertEqual(state["status"], "question")
        self.assertEqual(state["question"]["id"], "tool-current")
        with self.assertRaisesRegex(ValueError, "回答当前问题"):
            self.workspace.launch(self.checkpoint, {"question_id": "tool-old", "answer": "YES"})
        self.assertEqual(self.workspace.history()[0]["status"], "question")

    def test_confirmed_export_rechecks_edits_and_keeps_exactly_selected_content(self):
        fact = {"id": "F1", "text": "使用 Spark SQL 校验订单数据。", "source": "测试档案"}
        proposal = {"type": "draft", "claims": [
            {"text": fact["text"], "evidence": [fact]},
            {"text": "使用 Spark SQL。", "evidence": [fact]},
        ]}
        self.checkpoint.write(Run("岗位正文", facts=[fact], proposal=proposal), "评估", [], "已完成。")
        model = Mock()
        model.reply.return_value = {"content": "PASS"}
        self.workspace.make_agent = Mock(return_value=Agent(model, None, {}, ask=None))

        with self.assertRaisesRegex(ValueError, "请确认"):
            self.workspace.export(self.id, {"claims": [{"index": 0, "text": fact["text"]}]})
        with self.assertRaisesRegex(ValueError, "数字或百分比"):
            self.workspace.export(self.id, {"confirmed": True,
                "claims": [{"index": 0, "text": "使用 Spark SQL 提高效率 70%。"}]})
        self.assertEqual(list(self.directory.glob("*.zip")), [])
        model.reply.assert_not_called()

        edited = "用 Spark SQL 做订单数据校验。"
        content, name = self.workspace.export(self.id, {"confirmed": True,
            "claims": [{"index": 0, "text": edited}]})
        model.reply.assert_called_once()
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            self.assertEqual(archive.namelist(), ["已确认简历条目.md", "简历要点.docx"])
            self.assertEqual(archive.read("已确认简历条目.md").decode(), "- " + edited + "\n")
            with zipfile.ZipFile(io.BytesIO(archive.read("简历要点.docx"))) as docx:
                document = docx.read("word/document.xml").decode()
                self.assertIn(edited, document)
                self.assertNotIn("使用 Spark SQL。", document)
        self.assertEqual((self.directory / name).read_bytes(), content)
        run, _, _, _ = self.checkpoint.read()
        self.assertEqual(run.proposal, proposal)

    def test_new_task_has_its_own_resume_and_keeps_previous_conversation(self):
        self.checkpoint.write(Run("旧岗位", resume="旧简历"), "旧目标", [], "已完成")
        self.workspace.launch = Mock()
        new_id = self.workspace.start({"job": "数据开发实习，要求掌握 Spark SQL 与数据清洗方法并处理异常订单。"})
        new_run, _, new_messages, _ = self.workspace.checkpoint(new_id).read()
        old_run, _, _, _ = self.checkpoint.read()
        self.assertNotEqual(new_id, self.id)
        self.assertEqual(new_run.resume, "")
        self.assertEqual(new_messages, [])
        self.assertEqual(old_run.resume, "旧简历")

    def test_paused_materials_and_stale_application_version(self):
        run = Run("数据平台岗位", resume="示例候选人\n原简历正文。",
                  research=[{"category": "interview", "query": "数据平台", "sources": [
                      {"id": "S1", "title": "示例", "url": "https://example.org/test"}]}],
                  proposal={"type": "reuse", "reason": "适合沿用", "text": "原简历正文。"},
                  decision={"type": "reuse", "reason": "适合沿用"})
        self.checkpoint.write(run, "评估", [])
        state = self.workspace.state(self.id)
        self.assertEqual(state["status"], "paused")
        content, _, filename = self.workspace.download_material(self.id, "original")
        self.assertIn("original-text-layout", filename)
        with zipfile.ZipFile(io.BytesIO(content)) as docx:
            self.assertIn("原简历正文。", docx.read("word/document.xml").decode())
        research, _, _ = self.workspace.download_material(self.id, "research")
        self.assertIn("岗位要求：待调研", research.decode())
        self.assertIn("[S1]", research.decode())
        data = {"confirmed": True, "reuse": True, "version": state["materials"]["application"]["version"]}
        content, _ = self.workspace.export(self.id, data, require_version=True)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            self.assertIn("复用简历.docx", archive.namelist())
        run.proposal["reason"] = "已更新为另一建议"
        self.checkpoint.write(run, "评估", [])
        with self.assertRaises(MaterialConflict):
            self.workspace.export(self.id, data, require_version=True)
        run.continue_denied = True
        self.checkpoint.write(run, "评估", [])
        self.assertEqual(self.workspace.state(self.id)["materials"]["application"]["status"], "unavailable")
        self.assertEqual(self.workspace.state(self.id)["materials"]["original"]["status"], "available")

    def test_export_rechecks_the_version_after_remote_edit_validation(self):
        fact = {"id": "F1", "text": "使用 SQL 校验数据。", "source": "合成档案"}
        run = Run("岗位正文", facts=[fact], proposal={"type": "draft", "claims": [
            {"text": fact["text"], "evidence": [fact]}]}, decision={"type": "draft", "reason": "待审阅"})
        self.checkpoint.write(run, "评估", [])
        version = self.workspace.state(self.id)["materials"]["application"]["version"]

        def replace_proposal(*_):
            run.material_revision += 1
            self.checkpoint.write(run, "评估", [])

        verifier = Mock()
        verifier.verify_claims.side_effect = replace_proposal
        self.workspace.make_agent = Mock(return_value=verifier)
        with self.assertRaises(MaterialConflict):
            self.workspace.export(self.id, {"version": version, "confirmed": True,
                                  "claims": [{"index": 0, "text": "用 SQL 校验业务数据。"}]}, require_version=True)
        self.assertFalse(list(self.directory.glob("*.zip")))

    def test_confirmed_docx_download_survives_summary_transport_error(self):
        job = "数据开发岗位。硬性要求：使用 Spark SQL 校验订单数据。职责：处理任务失败后的重跑。"
        requirements = [
            {"kind": "required", "title": "订单校验", "quote": "使用 Spark SQL 校验订单数据", "keywords": ["Spark SQL"]},
            {"kind": "duty", "title": "任务重跑", "quote": "处理任务失败后的重跑", "keywords": ["重跑"]},
        ]
        judgments = [{"requirement_id": key, "status": "direct", "reason": "档案原文直接支持。",
                      "citations": [{"fact_id": fact["id"], "quote": fact["text"]}]}
                     for key, fact in zip(("R1", "R2"), FACTS)]

        class InterruptedModel(ScriptedModel):
            def reply(self, messages, tools=None):
                try:
                    return super().reply(messages, tools)
                except StopIteration as error:
                    raise ProviderTransportError("合成测试中的模型总结超时。") from error

        model = InterruptedModel([
            call(1, "jd_analyze", requirements=requirements),
            call(2, "search_job_web", category="requirements", keywords="Spark SQL"),
            call(3, "search_job_web", category="interview", keywords="Spark SQL"),
            call(4, "find_evidence", requirement_ids=["R1", "R2"]),
            call(5, "assess_evidence_batch", assessments=judgments),
            call(6, "propose_draft", claims=[{"text": FACTS[0]["text"], "fact_ids": ["F1"], "requirement_ids": ["R1"]}]),
        ])
        agent = Agent(model, SyntheticSearch(), registry(self.root), ask=None)
        directory = self.root / "acceptance"
        directory.mkdir()
        Profile(directory / "synthetic-profile.sqlite3").import_facts(FACTS)
        with patch.object(Workspace, "make_agent", return_value=agent), isolated_workbench(directory) as base:
            result = request(base, "/api/tasks", {"job": job, "resume": "示例简历\n参与数据开发。"})
            run_id = result["id"]
            state = wait_for_state(base, run_id, 6)
            self.assertEqual(state["status"], "complete")
            self.assertEqual(set(state["assessments"]), {"R1", "R2"})
            self.assertIn("模型暂时无法生成调研总结", state["result"])
            args = {"claims": [{"index": 0, "text": FACTS[0]["text"]}],
                    "version": state["materials"]["application"]["version"]}
            with self.assertRaisesRegex(ProviderError, "请确认"):
                request(base, f"/api/tasks/{run_id}/materials/application", args, binary=True)
            archive_data = request(base, f"/api/tasks/{run_id}/materials/application", {**args, "confirmed": True}, binary=True)
        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            word, = [item for item in archive.namelist() if item.endswith(".docx")]
            with zipfile.ZipFile(io.BytesIO(archive.read(word))) as docx:
                content = docx.read("word/document.xml").decode()
                self.assertIn(FACTS[0]["text"], content)
                self.assertIn("参与数据开发。", content)

    def test_profile_browser_routes_preview_stage_confirm_and_list(self):
        text = "使用 Spark SQL 清洗数据。\n准备开展对照实验。"
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.workspace = self.workspace
            thread = Thread(target=server.serve_forever)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"

            def send(path, data=None):
                payload = json.dumps(data).encode() if data is not None else None
                request = Request(base + path, payload, {"Content-Type": "application/json", "Origin": base})
                with urlopen(request, timeout=4) as response:
                    return response.status, json.load(response)

            try:
                code, preview = send("/api/resume/preview", {"filename": "sample.txt", "content": b64encode(text.encode()).decode()})
                self.assertEqual(code, 200)
                self.assertEqual(preview["resume"], text)
                code, draft = send("/api/profile/drafts", {"name": "sample.txt", "text": text, "lines": [1, 2]})
                self.assertEqual(code, 201)
                draft_url = f"/api/profile/drafts/{draft['id']}"
                fact_id = draft["candidates"][0]["id"]
                self.assertEqual(send("/api/profile")[1]["facts"], [])
                self.assertFalse(send(draft_url)[1]["candidates"][0]["confirmed"])
                code, confirmed = send(draft_url + "/confirm", {"confirmed": True, "ids": [fact_id]})
                self.assertEqual(code, 200)
                self.assertEqual(confirmed["added"], 1)
                self.assertTrue(confirmed["candidates"][0]["confirmed"])
                self.assertFalse(confirmed["candidates"][1]["confirmed"])
                self.assertEqual(send(draft_url + "/confirm", {"confirmed": True, "ids": [fact_id]})[1]["added"], 0)
                self.assertEqual([item["id"] for item in send("/api/profile")[1]["facts"]], [fact_id])
            finally:
                server.shutdown()
                thread.join()
