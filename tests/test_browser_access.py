import io
import json
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from examples.acceptance import FACTS, ScriptedModel, SyntheticSearch, call
from jd_agent.agent import Agent
from jd_agent.browser_access import BrowserAccess, digest, normalize_capture
from jd_agent.profile import Profile
from jd_agent.skills import registry
from jd_agent.web import Handler, Workspace


PRIMARY = "a" * 32
SECONDARY = "b" * 32
JOB = "数据开发岗位。硬性要求：使用 Spark SQL 校验订单数据，并维护项目交付后的数据质量。"
CAPTURE = {
    "schema_version": 1, "source_type": "browser_page", "source_url": "https://example.org/job?jobAdId=abc",
    "captured_at": "2026-12-07T09:00:00.000Z", "method": "selection", "jd_text": JOB,
    "title": "数据开发", "edited": True,
}


class BrowserBridgeTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.access = BrowserAccess(self.root / "extension.sqlite3", [PRIMARY, SECONDARY])
        self.profile = Profile(self.root / "profile.sqlite3")
        self.workspace = Workspace(self.root / "tasks", profile=self.profile, browser=self.access)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        server.workspace = self.workspace
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"

    def send(self, path, data=None, *, origin=None, token=None, method=None):
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        if token:
            headers["Authorization"] = f"Bearer {token}"
        payload = None if data is None else json.dumps(data).encode()
        request = Request(self.base + path, payload, headers, method=method)
        try:
            response = urlopen(request, timeout=6)
        except HTTPError as error:
            response = error
        with response:
            body = response.read()
            content = json.loads(body) if response.headers.get_content_type() == "application/json" else body
            return response.code, content, dict(response.headers)

    def admin(self, action, owner=PRIMARY, **data):
        return self.send("/api/browser/admin", {"action": action, "extension_id": owner, **data}, origin=self.base)

    def browser(self, route, data, *, owner=PRIMARY, token=None):
        return self.send(f"/api/browser/{route}", data, origin=f"chrome-extension://{owner}", token=token)

    def pair(self, owner=PRIMARY):
        issued, details, _ = self.admin("issue", owner)
        self.assertEqual(issued, 201)
        status, response, headers = self.browser("pair", {"code": details["code"]}, owner=owner)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Access-Control-Allow-Origin"], f"chrome-extension://{owner}")
        self.assertEqual(self.browser("pair", {"code": details["code"]}, owner=owner)[0], 401)
        return response["token"]

    def test_origin_and_token_boundaries_expiration_revocation_and_restart(self):
        self.assertEqual(self.send("/api/browser/pair", {}, origin="https://example.org")[0], 403)
        self.assertEqual(self.send("/api/browser/admin", {}, origin=f"chrome-extension://{PRIMARY}")[0], 403)
        self.assertEqual(self.browser("tasks/list", {})[0], 401)
        code = self.admin("issue")[1]["code"]
        self.assertEqual(self.browser("pair", {"code": code}, owner=SECONDARY)[0], 401)
        with patch("jd_agent.browser_access.time.time", return_value=time.time() + 600):
            self.assertEqual(self.browser("pair", {"code": code})[0], 401)
        token = self.pair()
        self.workspace.browser = BrowserAccess(self.access.path, [PRIMARY, SECONDARY])
        self.assertEqual(self.browser("tasks/list", {}, token=token)[0], 200)
        self.assertEqual(self.browser("tasks/list", {}, owner=SECONDARY, token=token)[0], 401)
        self.assertEqual(self.send("/api/profile", origin=f"chrome-extension://{PRIMARY}")[0], 403)
        self.assertEqual(self.send("/api/profile", origin=self.base)[0], 200)
        self.assertEqual(self.send("/api/browser/tasks", origin=f"chrome-extension://{PRIMARY}", method="OPTIONS")[0], 204)
        self.assertEqual(self.send("/api/browser/tasks", origin="https://example.org", method="OPTIONS")[0], 403)
        self.admin("revoke")
        self.assertEqual(self.browser("tasks/list", {}, token=token)[0], 401)

    def test_both_browser_sessions_survive_restart_until_extension_is_revoked(self):
        chrome, edge = self.pair(), self.pair()
        self.workspace.browser = BrowserAccess(self.access.path, [PRIMARY, SECONDARY])
        self.assertNotEqual(chrome, edge)
        for token in (chrome, edge):
            self.assertEqual(self.browser("tasks/list", {}, token=token)[0], 200)
        self.admin("revoke")
        for token in (chrome, edge):
            self.assertEqual(self.browser("tasks/list", {}, token=token)[0], 401)

    def test_legacy_pairing_token_is_migrated_and_can_be_revoked(self):
        legacy = "old_installation_credential_12345"
        with self.access.connect() as conn:
            conn.execute("INSERT INTO pairing (owner, token) VALUES (?, ?)", (PRIMARY, digest(legacy)))
        self.workspace.browser = BrowserAccess(self.access.path, [PRIMARY, SECONDARY])
        self.assertEqual(self.browser("tasks/list", {}, token=legacy)[0], 200)
        self.admin("revoke")
        self.workspace.browser = BrowserAccess(self.access.path, [PRIMARY, SECONDARY])
        self.assertEqual(self.browser("tasks/list", {}, token=legacy)[0], 401)

    def test_concurrent_creation_snapshots_confirmed_profile_and_scopes_access(self):
        token = self.pair()
        other = self.pair(SECONDARY)
        body = {"capture": CAPTURE, "confirmed": True, "key": "same_key_for_all_tries"}
        with patch.object(self.workspace, "launch") as launch:
            self.profile.import_facts(FACTS[:1])
            previous = self.workspace.start({"job": JOB, "resume": "用户授权的原简历。"})
            self.assertEqual(self.browser("tasks", {**body, "confirmed": False}, token=token)[0], 400)
            self.assertEqual(self.browser("tasks", {**body, "resume_task_id": previous}, token=token)[0], 404)
            self.assertEqual(self.admin("share_resume", task_id=previous)[0], 200)
            self.assertEqual(self.browser("resumes", {}, token=token)[1]["resumes"][0]["task_id"], previous)
            self.assertEqual(self.browser("resumes", {}, owner=SECONDARY, token=other)[1]["resumes"], [])
            body["resume_task_id"] = previous
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: self.browser("tasks", body, token=token), range(2)))
            self.assertEqual(sorted(result[0] for result in results), [200, 202])
            self.assertEqual(len({result[1]["id"] for result in results}), 1)
            self.assertEqual(launch.call_count, 2)
            task_id = results[0][1]["id"]
            self.assertEqual(self.browser("tasks", {**body, "goal": "另一目标"}, token=token)[0], 409)
            self.profile.import_facts(FACTS[1:2])
            snapshot = self.browser(f"tasks/{task_id}/state", {}, token=token)[1]
            self.assertEqual(snapshot["job_capture"], CAPTURE)
            self.assertEqual(snapshot["resume"], "用户授权的原简历。")
            self.assertEqual(snapshot["confirmed_fact_count"], 1)
            self.assertEqual(self.browser(f"tasks/{task_id}/state", {}, owner=SECONDARY, token=other)[0], 404)
            self.assertEqual(self.browser(f"tasks/{previous}/state", {}, token=token)[0], 404)
            self.assertEqual(self.browser(f"tasks/{task_id}/original", {}, token=token)[0], 200)

    def test_browser_task_runs_existing_agent_and_exports_only_reviewed_version(self):
        token = self.pair()
        self.profile.import_facts(FACTS[:1])
        quote = "使用 Spark SQL 校验订单数据"
        model = ScriptedModel([
            call(1, "jd_analyze", requirements=[{"kind": "required", "title": "订单校验", "quote": quote, "keywords": ["Spark SQL"]}]),
            call(2, "search_job_web", category="requirements", keywords="Spark SQL"),
            call(3, "search_job_web", category="interview", keywords="Spark SQL"),
            call(4, "find_evidence", requirement_id="R1"),
            call(5, "evidence_assess", requirement_id="R1", status="direct", reason="原文支持。",
                 citations=[{"fact_id": "F1", "quote": quote}]),
            call(6, "propose_reuse", reason="已有简历包含原文。"),
            {"content": "岗位要求 [S1]。面经 [S2]。"},
        ])
        with patch.object(self.workspace, "make_agent",
                          side_effect=lambda ask, **_: Agent(model, SyntheticSearch(), registry(self.root), ask)):
            status, data, _ = self.browser("tasks", {"capture": CAPTURE, "confirmed": True,
                "key": "generate_real_workspace_flow", "resume": FACTS[0]["text"]}, token=token)
            self.assertEqual(status, 202)
            task_id = data["id"]
            self.wait_for_task(task_id, token, "complete")
        state = self.browser(f"tasks/{task_id}/state", {}, token=token)[1]
        version = state["materials"]["application"]["version"]
        action = f"tasks/{task_id}/application"
        self.assertEqual(state["proposal"]["type"], "reuse")
        self.assertEqual(self.browser(action, {"version": version, "reuse": True}, token=token)[0], 400)
        self.assertEqual(self.browser(action, {"confirmed": True, "version": "old", "reuse": True}, token=token)[0], 409)
        status, data, headers = self.browser(action, {"confirmed": True, "version": version, "reuse": True}, token=token)
        self.assertEqual(status, 200)
        self.assertIn("Content-Disposition", headers["Access-Control-Expose-Headers"])
        with zipfile.ZipFile(io.BytesIO(data)) as output:
            self.assertIn(FACTS[0]["text"], output.read("复用简历.txt").decode())
            with zipfile.ZipFile(io.BytesIO(output.read("复用简历.docx"))) as word:
                self.assertIn(FACTS[0]["text"], word.read("word/document.xml").decode())

    def test_failed_snapshot_reuses_reserved_id_on_retry(self):
        token = self.pair()
        body = {"capture": CAPTURE, "confirmed": True, "key": "retry_interrupted_snapshot"}
        with patch.object(self.workspace, "create_task", side_effect=OSError("模拟写入中断")), \
                patch("jd_agent.web.logging.exception"):
            self.assertEqual(self.browser("tasks", body, token=token)[0], 500)
        reserved, = self.access.task_ids(PRIMARY)
        with patch.object(self.workspace, "launch"):
            status, data, _ = self.browser("tasks", body, token=token)
        self.assertEqual(status, 202)
        self.assertEqual(data["id"], reserved)
        self.assertEqual(self.browser("tasks", body, token=token)[0], 200)

    def wait_for_task(self, task_id, token, expected):
        for attempt in range(40):
            state = self.browser(f"tasks/{task_id}/state", {}, token=token)[1]
            if state["status"] == expected:
                return state
            threading.Event().wait(0.05)
        self.fail(f"任务未到达预期状态 {expected}，实际为 {state['status']}")

    def test_declined_browser_question_keeps_research_and_blocks_application_export(self):
        token = self.pair()
        model = ScriptedModel([
            call(1, "jd_analyze", requirements=[{"kind": "required", "title": "订单校验",
                 "quote": "使用 Spark SQL 校验订单数据", "keywords": ["Spark SQL"]}]),
            call(2, "search_job_web", category="requirements", keywords="Spark SQL"),
            call(3, "search_job_web", category="interview", keywords="Spark SQL"),
            call(4, "evidence_assess", requirement_id="R1", status="missing", reason="档案无相关事实。", citations=[]),
            call(5, "ask_to_continue", question="没有 Spark SQL 经历，是否仍然继续？"),
        ])
        with patch.object(self.workspace, "make_agent",
                          side_effect=lambda ask, **_: Agent(model, SyntheticSearch(), registry(self.root), ask)):
            _, data, _ = self.browser("tasks", {"capture": CAPTURE, "confirmed": True, "key": "review_the_pending_gap"}, token=token)
            task_id = data["id"]
            pending = self.wait_for_task(task_id, token, "question")["question"]
            self.assertTrue(pending["confirmation"])
            path = f"tasks/{task_id}/resume"
            self.assertEqual(self.browser(path, {"question_id": "stale", "answer": "NO"}, token=token)[0], 400)
            self.assertEqual(self.browser(path, {"question_id": pending["id"], "answer": "NO"}, token=token)[0], 202)
            state = self.wait_for_task(task_id, token, "complete")
        self.assertEqual(state["decision"]["type"], "research")
        self.assertEqual(state["materials"]["application"]["status"], "unavailable")
        code, report, _ = self.browser(f"tasks/{task_id}/research", {}, token=token)
        self.assertEqual(code, 200)
        self.assertIn(CAPTURE["source_url"], report.decode())
        self.assertEqual(self.browser(f"tasks/{task_id}/application", {"confirmed": True}, token=token)[0], 400)

    def test_v1_rejects_unsafe_sources_and_invalid_timestamps(self):
        for url in ("file:///private", "http://127.0.0.1:8765/", "https://name:pw@example.org/",
                    "https://example.org/job?access_token=secret", "https://example.org/#/job?session_id=secret"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "来源必须"):
                normalize_capture({**CAPTURE, "source_url": url})
        with self.assertRaisesRegex(ValueError, "时区"):
            normalize_capture({**CAPTURE, "captured_at": "2026-12-07T00:00:00"})
        self.assertEqual(normalize_capture(CAPTURE), CAPTURE)
