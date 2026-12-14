"""Loopback-only web workspace for the existing JD Agent."""

import argparse
import base64
import binascii
import difflib
import io
import json
import logging
import re
import sqlite3
import tempfile
import threading
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .__main__ import PROFILE, ROOT, configured_keys, configured_text_model, render_research, save_report, task_agent
from .agent import Agent, Run, check_simulation_context, fingerprint
from .browser_access import BrowserAccess, BrowserError, normalize_capture
from .checkpoint import Checkpoint
from .intake import MAX_MATERIAL, approve_facts, draft_from_lines, extract_from_lines, material_lines, read_draft, write_draft
from .providers import RUN_BUDGET_SECONDS, FreeGlm, ProviderError, provider_budget, read_job_url
from .resume_docx import resume_files
from .resume_input import ocr_job_image, ocr_resume, preview_resume, safe_filename


STATIC = Path(__file__).with_name("static")
RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
DRAFT_ID = re.compile(r"[0-9a-f]{20}-[0-9a-f]{8}")
DRAFT_PREFIX = "经历草稿-"
BROWSER_TASK = re.compile(r"/api/browser/tasks/(\d{8}-\d{6}-[0-9a-f]{6})/(state|resume|original|research|application)")
DEFAULT_GOAL = "分析岗位要求和面经，评估现有简历。按证据和适用性决定是否准备简历条目和招呼话术。"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}


def field(data, key, maximum, minimum=0):
    value = data.get(key, "")
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise ValueError(f"请检查输入长度（{minimum}–{maximum} 字）。")
    return value.strip()


def pending_question(messages):
    calls = Agent.pending_calls(messages)
    if calls:
        function = calls[0]["function"]
        if function["name"] in ("ask_user", "ask_to_continue"):
            try:
                args = json.loads(function["arguments"])
                text = args.get("question") if args.keys() == {"question"} else None
            except (AttributeError, ValueError):
                return None
            if isinstance(text, str) and text.strip():
                return {"id": calls[0]["id"], "text": text[:1000],
                        "confirmation": function["name"] == "ask_to_continue"}
    return None


class AwaitingAnswer(Exception):
    pass


class MaterialConflict(ValueError):
    pass


class Workspace:
    def __init__(self, exports, *, profile=None, profile_drafts=None, browser=None):
        self.exports = exports
        self.profile = PROFILE if profile is None else profile
        self.profile_drafts = ROOT / "data" / "profile-drafts" if profile_drafts is None else profile_drafts
        self.active = set()
        self.lock = threading.Lock()
        self.browser = browser

    def make_agent(self, ask, *, check_credits=False):
        return task_agent(configured_keys(), ask, check_credits=check_credits)

    def preview(self, data):
        if data.get("source") == "url":
            return read_job_url(field(data, "url", 2048, 1))
        if data.get("source") != "image":
            raise ValueError("请选择链接或截图。")
        suffix = field(data, "suffix", 5).lower()
        try:
            image = base64.b64decode(field(data, "image", 10_666_668, 1), validate=True)
        except binascii.Error as error:
            raise ValueError("截图编码无效，请重新选择。") from error
        return ocr_job_image(image, suffix, lambda: FreeGlm(configured_keys()["GLM_API_KEY"], vision=True))

    def preview_resume_upload(self, data):
        filename = field(data, "filename", 200, 1)
        try:
            payload = base64.b64decode(field(data, "content", 10_666_668, 1), validate=True)
        except binascii.Error as error:
            raise ValueError("简历文件编码不正确，请重新选择。") from error
        return preview_resume(filename, payload,
                              lambda image: ocr_resume(image, lambda: FreeGlm(configured_keys()["GLM_API_KEY"], vision=True)))

    def profile_draft(self, draft_id):
        if not DRAFT_ID.fullmatch(draft_id):
            raise ValueError("档案草稿编号无效。")
        path = self.profile_drafts / f"{DRAFT_PREFIX}{draft_id}.json"
        if not path.is_file():
            raise ValueError("找不到该档案草稿。")
        return path

    def profile_facts(self):
        drafts = []
        for path in self.profile_drafts.glob(f"{DRAFT_PREFIX}*.json"):
            draft_id = path.stem.removeprefix(DRAFT_PREFIX)
            if not DRAFT_ID.fullmatch(draft_id):
                continue
            try:
                changed_at = path.stat().st_mtime
            except FileNotFoundError:
                continue
            drafts.append({"id": draft_id, "modified_at": changed_at})
        drafts.sort(key=lambda draft: (-draft["modified_at"], draft["id"]))
        return {"facts": self.profile.list_facts(), "drafts": drafts}

    def draft_state(self, draft_id):
        facts = read_draft(self.profile_draft(draft_id))
        confirmed = {fact["id"] for fact in self.profile.list_facts()}
        return {"id": draft_id, "candidates": [
            {**fact, "confirmed": key in confirmed} for key, fact in facts.items()
        ]}

    def stage_profile(self, data):
        material = safe_filename(field(data, "name", 200, 1))
        text = data.get("text")
        if not isinstance(text, str) or len(text) > MAX_MATERIAL:
            raise ValueError("材料需为不超过 18,000 字的纯文本。")
        lines = material_lines(text)
        if "lines" in data:
            selected = data["lines"]
            if not isinstance(selected, list) or not selected:
                raise ValueError("手动建档时，请至少选择一行原文。")
            draft = draft_from_lines(material, lines, selected)
        else:
            draft = extract_from_lines(material, lines, configured_text_model())
        path = write_draft(self.profile_drafts, draft)
        return self.draft_state(path.stem.removeprefix(DRAFT_PREFIX))

    def confirm_profile(self, draft_id, data):
        ids = data.get("ids")
        if data.get("confirmed") is not True or not isinstance(ids, list) or len(ids) > 24 or any(not isinstance(key, str) for key in ids):
            raise ValueError("请确认所选的事实编号后再入库。")
        added = approve_facts(self.profile_draft(draft_id), ids, self.profile)
        return {"added": added, **self.draft_state(draft_id)}

    def checkpoint(self, run_id):
        if not RUN_ID.fullmatch(run_id) or not (self.exports / run_id).is_dir():
            raise ValueError("找不到该任务。")
        return Checkpoint(self.exports / run_id)

    def start(self, data):
        checkpoint = self.create_task(self.new_task_id(), data)
        self.launch(checkpoint)
        return checkpoint.directory.name

    @staticmethod
    def new_task_id():
        return f"{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:6]}"

    def create_task(self, run_id, data, *, capture=None):
        job = field(data, "job", 15_000, 30)
        resume = field(data, "resume", 20_000)
        goal = field(data, "goal", 1500) or DEFAULT_GOAL
        run = Run(job=job, resume=resume, facts=self.profile.list_facts(),
                  matching_enabled=True, job_capture=capture)
        directory = self.exports / run_id
        directory.mkdir(parents=True, exist_ok=capture is not None)
        checkpoint = Checkpoint(directory)
        with checkpoint.locked():
            checkpoint.write(run, goal, [])
        return checkpoint

    def shareable_resume(self, task_id):
        if not isinstance(task_id, str):
            raise BrowserError("请选择有效的本机任务简历。")
        checkpoint = self.checkpoint(task_id)
        if not checkpoint.path.is_file():
            raise BrowserError("该任务没有可授权的原简历快照。")
        run, _, _, _ = checkpoint.read()
        if not run.resume:
            raise BrowserError("该任务没有原简历。")
        return run.resume

    def start_browser(self, owner, data):
        if data.keys() - {"capture", "confirmed", "key", "resume", "resume_task_id", "goal"} or data.get("confirmed") is not True:
            raise BrowserError("请核对并确认当前 JD 草稿。")
        capture = normalize_capture(data.get("capture"))
        if "resume" in data and "resume_task_id" in data:
            raise BrowserError("请选择一个简历来源。")
        goal = field(data, "goal", 1500) or DEFAULT_GOAL
        text = capture["jd_text"]
        metadata = [capture[key] for key in ("company", "title", "location", "job_number")
                    if key in capture and capture[key] not in text]
        if metadata:
            text = "\n".join([*metadata, text])
        resume_id = data.get("resume_task_id")
        raw_resume = field(data, "resume", 20_000)
        payload_hash = fingerprint([capture, raw_resume, resume_id, goal])
        with self.browser.task_slot(owner, data.get("key"), payload_hash, self.new_task_id()) as task_id:
            if Checkpoint(self.exports / task_id).path.is_file():
                return task_id, False
            if "resume_task_id" in data:
                if not isinstance(resume_id, str) or resume_id not in self.browser.resume_ids(owner):
                    raise BrowserError("该原简历未获工作台授权。", 404)
                raw_resume = self.shareable_resume(resume_id)
            checkpoint = self.create_task(task_id, {"job": text, "resume": raw_resume, "goal": goal}, capture=capture)
        self.launch(checkpoint)
        return task_id, True

    def launch(self, checkpoint, data=None):
        run_id = checkpoint.directory.name
        with self.lock:
            if run_id in self.active:
                raise ValueError("任务正在运行。")
            _, _, messages, result = checkpoint.read()
            if result is not None:
                raise ValueError("任务已完成。")
            question = pending_question(messages)
            answer = None
            if question:
                if not data or data.get("question_id") != question["id"]:
                    raise ValueError("请先回答当前问题。")
                answer = field(data, "answer", 2000, 1)
                if question["confirmation"] and answer not in ("YES", "NO"):
                    raise ValueError("请选择继续生成或仅保留调研。")
            self.active.add(run_id)
            try:
                question_id = question["id"] if question else None
                threading.Thread(target=self.run, args=(checkpoint, question_id, answer), daemon=True).start()
            except RuntimeError:
                self.active.remove(run_id)
                raise

    def run(self, checkpoint, question_id, answer):
        def ask(_question):
            nonlocal answer
            if answer is None:
                raise AwaitingAnswer
            reply, answer = answer, None
            return reply

        try:
            with checkpoint.locked():
                run, goal, messages, result = checkpoint.read()
                if result is not None:
                    return
                question = pending_question(messages)
                if question_id != (question["id"] if question else None):
                    return
                try:
                    with provider_budget(RUN_BUDGET_SECONDS):
                        agent = self.make_agent(ask, check_credits=not messages)
                        result = agent.execute(run, goal, messages, lambda history: checkpoint.write(run, goal, history))
                except AwaitingAnswer:
                    save_report(checkpoint.directory, run.job, run, "任务等待您的回复。")
                except (ProviderError, ValueError, OSError) as error:
                    save_report(checkpoint.directory, run.job, run, f"任务暂停。{error}",
                                error_kind=getattr(error, "kind", None))
                else:
                    # execute creates the history when a fresh run starts with an empty list.
                    _, _, history, _ = checkpoint.read()
                    checkpoint.write(run, goal, history, result)
                    save_report(checkpoint.directory, run.job, run, result)
        except (OSError, ValueError):
            logging.exception("Unable to persist or lock task %s", checkpoint.directory.name)
        finally:
            with self.lock:
                self.active.discard(checkpoint.directory.name)

    def state(self, run_id):
        checkpoint = self.checkpoint(run_id)
        with self.lock:
            active = run_id in self.active
        def read_report():
            try:
                return json.loads((checkpoint.directory / "运行记录.json").read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError):
                # The CLI may be writing a report in another process.
                return {}

        if not checkpoint.path.is_file():
            report = read_report()
            run = self.archived_run(report)
            return {**report, "job": run.job, "id": run_id, "status": "archived", "materials": self.materials(run)}
        run, goal, messages, result = checkpoint.read()
        question = pending_question(messages)
        if active:
            status = "running"
        elif result is not None:
            status = "complete"
        else:
            status = "question" if question else "paused"
        diff = []
        materials = self.materials(run)
        if materials["application"]["status"] == "review" and run.resume and run.proposal and run.proposal["type"] == "draft":
            candidate = [claim["text"] for claim in run.proposal["claims"]]
            roles = {"+": "add", "-": "remove", " ": "same"}
            diff = [(roles[line[0]], line) for line in difflib.ndiff(run.resume.splitlines(), candidate)
                    if line[0] in roles]
        report = read_report() if status in ("paused", "question") else {}
        report_result = report.get("result", "")
        pause_reason = report_result if report_result.startswith("任务暂停") else None
        if status == "paused" and not pause_reason:
            pause_reason = "任务可从上次存档继续。"
        if question and question["confirmation"] and run.hard_gaps():
            question["gaps"] = [{"id": item["id"], "title": item["title"]} for item in run.hard_gaps()]
        return dict(id=run_id, status=status, job=run.job, goal=goal, resume=run.resume,
                    job_capture=run.job_capture,
                    requirements=run.requirements, assessments=run.assessments, research=run.research,
                    research_status=run.research_status(), decision=run.decision,
                    confirmed_fact_count=len(run.facts), materials=materials,
                    trace=run.trace, result=result, proposal=run.proposal, greeting=run.greeting, diff=diff,
                    question=question if status == "question" else None,
                    pause_reason=pause_reason, error_kind=report.get("error_kind"), model_session=run.model_session)

    @staticmethod
    def archived_run(report):
        return Run(job=report.get("jd", ""), research=report.get("research", []),
                   requirements=report.get("requirements", []), assessments=report.get("assessments", {}),
                   research_attempts=report.get("research_status", {}), decision=report.get("decision"))

    @staticmethod
    def materials(run):
        report_available = bool(run.job or run.research or run.requirements)
        block = run.application_block()
        if not block and (run.proposal or {}).get("type") == "reuse":
            block = run.reuse_block()
        candidate = bool(run.proposal or run.greeting)
        version = fingerprint([run.material_revision, run.proposal, run.greeting, run.decision,
                               run.assessments, run.approved_gap_version]) if candidate and not block else None
        return {
            "original": {"status": "available" if run.resume else "unavailable",
                         "reason": "从已读取的原简历文本排版。" if run.resume else "任务未保存原简历文本。"},
            "research": {"status": "available" if report_available else "unavailable",
                         "reason": "可下载当前保存的研究，未完成的内容会标注。" if report_available else "暂无岗位资料。"},
            "application": {"status": "review" if candidate and not block else "unavailable",
                            "reason": block or ("请核对并确认当前版本。" if candidate else "暂无可审阅的投递材料。"),
                            "version": version},
        }

    def download_material(self, run_id, kind):
        checkpoint = self.checkpoint(run_id)
        if checkpoint.path.is_file():
            run, _, _, result = checkpoint.read()
        elif kind == "research":
            report = json.loads((checkpoint.directory / "运行记录.json").read_text(encoding="utf-8"))
            run, result = self.archived_run(report), report.get("result")
        else:
            raise ValueError("该历史任务未保存原简历文本。")
        material = self.materials(run)[kind]
        if material["status"] != "available":
            raise ValueError(material["reason"])
        if kind == "research":
            summary = result or "这是当前已保存的岗位研究快照，未完成情况以各项状态为准。"
            return render_research(run, summary).encode(), "text/markdown; charset=utf-8", f"job-research-{run_id}.md"
        doc, = resume_files(run.resume).values()
        return doc, "application/vnd.openxmlformats-officedocument.wordprocessingml.document", f"original-text-layout-{run_id}.docx"

    def history(self):
        if not self.exports.is_dir():
            return []
        rows = []
        for directory in sorted(self.exports.iterdir(), reverse=True):
            if not directory.is_dir() or not RUN_ID.fullmatch(directory.name):
                continue
            try:
                state = self.state(directory.name)
            except (ValueError, OSError):
                continue
            title = next((line.strip() for line in state["job"].splitlines() if line.strip()), "岗位调研")
            rows.append({"id": state["id"], "status": state["status"], "title": title[:90]})
        return rows

    def export(self, run_id, data, *, require_version=False):
        checkpoint = self.checkpoint(run_id)
        if data.get("confirmed") is not True:
            raise ValueError("请确认当前勾选的投递材料。")
        run, _, _, result = checkpoint.read()
        material = self.materials(run)["application"]
        version = material["version"]
        if "version" in data and (not version or data["version"] != version):
            raise MaterialConflict("投递方案已变更，请刷新并确认当前版本。")
        if material["status"] != "review":
            raise ValueError(material["reason"])
        # Finished legacy snapshots are immutable and may still use the old UI.
        if "version" not in data and (require_version or result is None or run.decision is not None):
            raise MaterialConflict("请重新打开投递方案并确认当前版本。")
        files = self.application_files(run, data)
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
            for name, content in files.items():
                handle.writestr(name, content if isinstance(content, bytes) else content.rstrip("\n") + "\n")
        # Check the current snapshot again after any remote edit validation.
        latest, _, _, _ = checkpoint.read()
        if self.materials(latest)["application"]["version"] != version:
            raise MaterialConflict("投递方案已变更，请刷新并确认当前版本。")
        content = archive.getvalue()
        name = f"application-{run_id}-{uuid4().hex[:6]}.zip"
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=checkpoint.directory, delete=False) as handle:
                temp = Path(handle.name)
                handle.write(content)
            temp.replace(checkpoint.directory / name)
        finally:
            if temp:
                temp.unlink(missing_ok=True)
        return content, name

    def application_files(self, run, data):
        files = {}
        if data.get("reuse") is True:
            if not run.proposal or run.proposal["type"] != "reuse":
                raise ValueError("没有可采纳的复用建议。")
            files["复用简历.txt"] = run.proposal["text"]
            files.update(resume_files(run.proposal["text"]))
        edits = data.get("claims", [])
        if not isinstance(edits, list) or len(edits) > 18:
            raise ValueError("请选择有效的简历条目。")
        if edits:
            if not run.proposal or run.proposal["type"] != "draft":
                raise ValueError("没有可采纳的改写条目。")
            originals = run.proposal["claims"]
            selected = {}
            changed = []
            for item in edits:
                if not isinstance(item, dict) or type(item.get("index")) is not int:
                    raise ValueError("简历条目编号无效。")
                index = item["index"]
                if not 0 <= index < len(originals) or index in selected:
                    raise ValueError("简历条目不存在或重复提交。")
                text = field(item, "text", 400, 1)
                original = originals[index]
                check_simulation_context(text, original["evidence"])
                selected[index] = text
                if text != original["text"]:
                    changed.append({"text": text, "fact_ids": [fact["id"] for fact in original["evidence"]]})
            if changed:
                self.make_agent(lambda _: "").verify_claims(run, changed)
            selected_texts = [selected[index] for index in sorted(selected)]
            files["已确认简历条目.md"] = "\n".join(f"- {text}" for text in selected_texts)
            files.update(resume_files(run.resume, selected_texts))
        if data.get("greeting") is True:
            if not run.greeting:
                raise ValueError("没有可采纳的招呼话术。")
            check_simulation_context(run.greeting["text"], run.greeting.get("evidence", []))
            files["招呼话术.txt"] = run.greeting["text"]
        if not files:
            raise ValueError("请至少选择一项要导出的材料。")
        return files


class Handler(BaseHTTPRequestHandler):
    browser_origin = None

    def respond(self, content, kind, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.browser_origin:
            self.send_header("Access-Control-Allow-Origin", self.browser_origin)
            self.send_header("Access-Control-Expose-Headers", "Content-Disposition")
            self.send_header("Vary", "Origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(content)

    def json(self, data, status=200):
        self.respond(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def do_GET(self):
        self.dispatch(post=False)

    def do_POST(self):
        self.dispatch(post=True)

    def local_host(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        return host if host in (f"127.0.0.1:{port}", f"localhost:{port}") else None

    def do_OPTIONS(self):
        access = self.server.workspace.browser
        path = urlsplit(self.path).path
        origin = self.headers.get("Origin")
        if not self.local_host() or not access or not path.startswith("/api/browser/") or path == "/api/browser/admin":
            self.json({"error": "该请求不支持跨源访问。"}, 403)
            return
        try:
            access.owner(origin)
        except BrowserError as error:
            self.json({"error": str(error)}, error.status)
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "POST")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        if self.headers.get("Access-Control-Request-Private-Network") == "true":
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Vary", "Origin")
        self.end_headers()

    def dispatch(self, post):
        self.browser_origin = None
        host = self.local_host()
        if not host:
            self.json({"error": "请从本机地址打开工作台。"}, 403)
            return
        path = urlsplit(self.path).path
        origin = self.headers.get("Origin")
        local = origin == f"http://{host}"
        workspace = self.server.workspace
        try:
            if path.startswith("/api/browser/"):
                self.route_browser(path, post, local, origin)
            else:
                if post and (not local or self.headers.get_content_type() != "application/json"):
                    raise BrowserError("请求必须来自本机工作台。", 403)
                if (workspace.browser and not post and path.startswith("/api/") and not local
                        and not (origin is None and self.headers.get("Sec-Fetch-Site") == "same-origin")):
                    raise BrowserError("请通过本机工作台读取数据。", 403)
                self.route(path, post)
        except (BrokenPipeError, ConnectionResetError):
            return
        except BrowserError as error:
            self.json({"error": str(error)}, error.status)
        except MaterialConflict as error:
            self.json({"error": str(error)}, 409)
        except (ValueError, ProviderError) as error:
            self.json({"error": str(error)}, 400)
        except (OSError, sqlite3.Error):
            logging.exception("Local web request failed")
            self.json({"error": "读取或保存本地文件失败。"}, 500)

    def browser_body(self):
        if self.headers.get_content_type() != "application/json":
            raise BrowserError("请求必须是 JSON。", 415)
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 300_000:
            raise BrowserError("请求为空或超过允许的大小。", 413)
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise BrowserError("请求必须是 JSON 对象。")
        return data

    def route_browser(self, path, post, local, origin):
        workspace = self.server.workspace
        access = workspace.browser
        if not access:
            raise BrowserError("当前工作台未启用浏览器接入。", 404)
        if not post:
            raise BrowserError("浏览器接口需要 POST。", 405)
        if path == "/api/browser/admin":
            if not local:
                raise BrowserError("请从本机工作台管理配对和简历授权。", 403)
            self.browser_admin(workspace, self.browser_body())
            return
        owner = access.owner(origin)
        self.browser_origin = origin
        if path == "/api/browser/pair":
            self.json(access.pair(owner, self.browser_body().get("code")))
            return
        access.authenticate(owner, self.headers.get("Authorization"))
        data = self.browser_body()
        if path == "/api/browser/tasks":
            task_id, fresh = workspace.start_browser(owner, data)
            self.json({"id": task_id}, 202 if fresh else 200)
        elif path == "/api/browser/tasks/list":
            rows = []
            for task_id in access.task_ids(owner):
                if not (workspace.exports / task_id / "任务续跑.json").is_file():
                    continue
                state = workspace.state(task_id)
                capture = state["job_capture"] or {}
                title = capture.get("title") or state["job"].splitlines()[0][:90]
                rows.append({"id": task_id, "title": title, "status": state["status"]})
            self.json({"tasks": rows})
        elif path == "/api/browser/resumes":
            self.json({"resumes": [{"task_id": key, "label": f"原简历 · {key}"} for key in access.resume_ids(owner)]})
        elif match := BROWSER_TASK.fullmatch(path):
            task_id, action = match.groups()
            access.require_task(owner, task_id)
            if action == "state":
                self.json(workspace.state(task_id))
            elif action == "resume":
                workspace.launch(workspace.checkpoint(task_id), data)
                self.json({"id": task_id}, 202)
            elif action == "application":
                archive, name = workspace.export(task_id, data, require_version=True)
                self.respond(archive, "application/zip", filename=name)
            else:
                content, kind, name = workspace.download_material(task_id, action)
                self.respond(content, kind, filename=name)
        else:
            self.json({"error": "页面不存在。"}, 404)

    def browser_admin(self, workspace, data):
        access = workspace.browser
        owner = data.get("extension_id")
        if not isinstance(owner, str) or owner not in access.ids:
            raise BrowserError("该扩展 ID 没有在本机启用。", 403)
        action = data.get("action")
        if action == "issue":
            self.json(access.issue(owner), 201)
        elif action == "revoke":
            access.revoke(owner)
            self.json({"revoked": True})
        elif action in ("share_resume", "unshare_resume"):
            task_id = data.get("task_id")
            if not isinstance(task_id, str) or not RUN_ID.fullmatch(task_id):
                raise BrowserError("请选择有效的本机任务简历。")
            if action == "share_resume":
                workspace.shareable_resume(task_id)
            allowed = action == "share_resume"
            access.share_resume(owner, task_id, allowed)
            self.json({"shared": allowed})
        else:
            raise BrowserError("未知的本机配对操作。")

    def route(self, path, post):
        workspace = self.server.workspace
        if not post and path in ASSETS:
            name, kind = ASSETS[path]
            self.respond((STATIC / name).read_bytes(), kind)
            return
        if not post and path == "/api/tasks":
            self.json(workspace.history())
            return
        if not post and path == "/api/profile":
            self.json(workspace.profile_facts())
            return
        draft = re.fullmatch(r"/api/profile/drafts/([^/]+)(/confirm)?", path)
        if not post and draft and not draft[2]:
            self.json(workspace.draft_state(draft[1]))
            return
        material = re.fullmatch(r"/api/tasks/([^/]+)/materials/(original|research|application)", path)
        if material and not post and material[2] != "application":
            content, kind, name = workspace.download_material(material[1], material[2])
            self.respond(content, kind, filename=name)
            return
        match = re.fullmatch(r"/api/tasks/([^/]+)(?:/(resume|export))?", path)
        if not post and match and not match[2]:
            self.json(workspace.state(match[1]))
            return
        versioned_export = material and material[2] == "application"
        if post and (path in ("/api/preview", "/api/resume/preview", "/api/profile/drafts", "/api/tasks")
                     or (match and match[2]) or (draft and draft[2]) or versioned_export):
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 11_000_000:
                self.json({"error": "请求为空或超过允许的大小。"}, 413)
                return
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("请求格式无效。")
            if path == "/api/preview":
                self.json({"job": workspace.preview(data)})
            elif path == "/api/resume/preview":
                self.json(workspace.preview_resume_upload(data))
            elif path == "/api/profile/drafts":
                self.json(workspace.stage_profile(data), 201)
            elif draft and draft[2]:
                self.json(workspace.confirm_profile(draft[1], data))
            elif path == "/api/tasks":
                self.json({"id": workspace.start(data)}, 202)
            elif match and match[2] == "resume":
                workspace.launch(workspace.checkpoint(match[1]), data)
                self.json({"id": match[1]}, 202)
            else:
                run_id = material[1] if versioned_export else match[1]
                archive, name = workspace.export(run_id, data, require_version=bool(versioned_export))
                self.respond(archive, "application/zip", filename=name)
            return
        self.json({"error": "页面不存在。"}, 404)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="启动本地简历定向工作台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--extension-id", action="append", default=[],
                        help="启用受限浏览器接入，可重复指定 Edge/Chrome 扩展 ID")
    parser.add_argument("--open-browser", action="store_true", help="启动后打开本机工作台")
    parser.add_argument("--prepare-extension", action="store_true",
                        help="为 Chrome 和 Edge 生成本机专属扩展副本，并预置一次性连接信息")
    args = parser.parse_args()
    try:
        if args.prepare_extension:
            from .quick_start import extension_folders
            folders = extension_folders(ROOT)
            args.extension_id.extend(folders)
        access = BrowserAccess(ROOT / "data" / "browser-access.sqlite3", args.extension_id) if args.extension_id else None
    except ValueError as error:
        parser.error(str(error))
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        if args.prepare_extension:
            from .quick_start import prepare_extensions
            prepare_extensions(ROOT, folders, access, server.server_port)
        server.workspace = Workspace(ROOT / "exports", browser=access)
        print(f"简历定向 Agent 工作台：http://127.0.0.1:{server.server_port}", flush=True)
        if args.open_browser:
            import webbrowser
            webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
