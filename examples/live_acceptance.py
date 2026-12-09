"""Exercise the real local workbench API using an isolated synthetic profile."""

import argparse
import base64
import io
import json
import logging
import threading
import time
import zipfile
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jd_agent.profile import Profile
from jd_agent.providers import ProviderError
from jd_agent.resume_docx import resume_files
from jd_agent.web import Handler, Workspace

from .acceptance import CASES, FACTS


GOAL = ("根据当前简历和已确认经历判断能否沿用。如果需要，准备一条定向简历条目。"
        "存在硬性缺口时先询问是否继续。结合 JD 搜索公开岗位要求和面经，登记岗位原文并引用资料。")


class AcceptanceHandler(Handler):
    def log_request(self, code="-", size="-"):
        if str(code).startswith(("4", "5")):
            super().log_request(code, size)


@contextmanager
def isolated_workbench(directory):
    with ThreadingHTTPServer(("127.0.0.1", 0), AcceptanceHandler) as server:
        server.workspace = Workspace(directory / "tasks", profile=Profile(directory / "synthetic-profile.sqlite3"),
                                     profile_drafts=directory / "drafts")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def request(base, path, data=None, *, binary=False):
    payload = None if data is None else json.dumps(data, ensure_ascii=False).encode()
    call = Request(base + path, payload, {"Content-Type": "application/json", "Origin": base})
    try:
        with urlopen(call, timeout=110) as response:
            return response.read() if binary else json.load(response)
    except HTTPError as error:
        try:
            detail = json.load(error).get("error")
        except (TypeError, ValueError):
            detail = None
        raise ProviderError(detail or f"本地接口返回 HTTP {error.code}。") from error


def seed_profile(base, facts=FACTS):
    material = "\n".join(fact["text"] for fact in facts)
    draft = request(base, "/api/profile/drafts", {"name": "合成验收经历.txt", "text": material,
                                                 "lines": list(range(1, len(facts) + 1))})
    ids = [entry["id"] for entry in draft["candidates"]]
    request(base, f"/api/profile/drafts/{draft['id']}/confirm", {"ids": ids, "confirmed": True})
    saved_ids = {fact["id"] for fact in request(base, "/api/profile")["facts"]}
    if saved_ids != set(ids):
        raise ValueError("隔离验收档案存在非样例事实，请换用一个空的输出目录。")


def launch_case(base, case, job=None, *, include_greeting=False):
    doc = resume_files(case["resume"])["复用简历.docx"]
    preview = request(base, "/api/resume/preview", {"filename": "合成原简历.docx", "content": base64.b64encode(doc).decode()})
    if "示例候选人" not in preview["resume"] or preview["ocr_pages"]:
        raise ValueError("Word 简历预览内容异常。")
    if job is None:
        job = "合成数据开发岗位。岗位职责包括与团队协作和维护数据流程。硬性要求：" + case["quote"] + "。"
    goal = GOAL
    if include_greeting:
        goal += "如果准备投递材料，请同时用 propose_greeting 提交约 50 字的 BOSS 直聘招呼话术。"
    return request(base, "/api/tasks", {"resume": preview["resume"], "job": job, "goal": goal})["id"]


def wait_for_state(base, run_id, duration, observe=None):
    path = "/api/tasks/" + run_id
    deadline = time.monotonic() + duration
    while True:
        state = request(base, path)
        if observe is not None:
            observe(state)
        if state["status"] != "running" or time.monotonic() >= deadline:
            return state
        time.sleep(2)


def inspect_case(base, case, run_id, directory, duration, *, approve_gap=False, include_greeting=False):
    started = time.monotonic()
    deadline = started + duration
    first_review = None

    def observe(state):
        nonlocal first_review
        if first_review is None and state.get("materials", {}).get("application", {}).get("status") == "review":
            first_review = round(time.monotonic() - started, 2)

    state = wait_for_state(base, run_id, duration, observe)
    question = state.get("question") or {}
    gap_answer = None
    if state["status"] == "question" and question.get("confirmation"):
        if case["expect"] == "ask":
            gap_answer = "NO"
        elif case["expect"] == "draft" and approve_gap:
            gap_answer = "YES"
    if gap_answer is not None and time.monotonic() < deadline:
        request(base, f"/api/tasks/{run_id}/resume", {"question_id": question["id"], "answer": gap_answer})
        state = wait_for_state(base, run_id, deadline - time.monotonic(), observe)
    else:
        gap_answer = None
    proposal = state.get("proposal") or {}
    decision = state.get("decision") or {}
    confirmed_no = not proposal and (
        gap_answer == "NO" or (decision.get("type") == "research"
                               and decision.get("reason") == "用户选择只保留岗位研究。")
    )
    actual = "ask" if confirmed_no else proposal.get("type")
    result = {"scenario": case["expect"], "run_id": run_id, "expected": case["expect"], "actual": actual,
              "state": state["status"], "pause_reason": state.get("pause_reason"),
              "error_kind": state.get("error_kind"), "model_session": state.get("model_session"),
              "first_review_seconds": first_review,
              "decision": state.get("decision"), "synthetic_gap_answer": gap_answer,
              "waiting_for_user": bool(state.get("question")),
              "waiting_for_confirmation": bool((state.get("question") or {}).get("confirmation")),
              "requirements": len(state.get("requirements", [])), "assessments": state.get("assessments", {}),
              "searches": [{"category": item["category"], "sources": len(item["sources"])} for item in state.get("research", [])],
              "trace": state.get("trace", []), "export_entries": []}
    material = state.get("materials", {}).get("application", {})
    if material.get("status") == "review" and actual == case["expect"] and actual in {"draft", "reuse"}:
        params = {"confirmed": True, "reuse": actual == "reuse",
                  "version": material["version"]}
        if actual == "draft":
            params["claims"] = [{"index": 0, "text": proposal["claims"][0]["text"]}]
        if include_greeting and state.get("greeting"):
            params["greeting"] = True
        try:
            data = request(base, f"/api/tasks/{run_id}/materials/application", params, binary=True)
        except ProviderError as error:
            result["export_error"] = str(error)
        else:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                result["export_entries"] = archive.namelist()
                documents = [name for name in archive.namelist() if name.endswith(".docx")]
                result["word_valid"] = bool(documents) and all(valid_docx(archive.read(name)) for name in documents)
                if "招呼话术.txt" in archive.namelist():
                    greeting = archive.read("招呼话术.txt").decode("utf-8").strip()
                    result["greeting_chars"] = len("".join(greeting.split()))
                    result["greeting_valid"] = (greeting == (state.get("greeting") or {}).get("text")
                                                and 30 <= result["greeting_chars"] <= 75)
            (directory / f"合成验收-{run_id}.zip").write_bytes(data)
    researched = {entry["category"] for entry in result["searches"] if entry["sources"] > 0}
    has_direct = any(row.get("status") == "direct" for row in result["assessments"].values())
    materials_ok = (not state.get("greeting") and material.get("status") != "review"
                    if actual == "ask" else result.get("word_valid", False))
    if include_greeting:
        materials_ok = materials_ok and result.get("greeting_valid", False)
    result["passed"] = (state["status"] == "complete" and actual == case["expect"] and bool(result["requirements"])
                        and researched == {"interview", "requirements"} and (actual != "draft" or has_direct) and materials_ok)
    return result


def valid_docx(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return bool(archive.read("word/document.xml")) and archive.testzip() is None
    except (KeyError, zipfile.BadZipFile):
        return False


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="用真实免费服务验收本地工作台")
    parser.add_argument("--out", type=Path, default=Path("data/validation/stage13"))
    parser.add_argument("--scenario", choices=("reuse", "draft", "ask"), default="draft")
    parser.add_argument("--resume", help="从同一输出目录下的任务编号续跑")
    parser.add_argument("--approve-gap", action="store_true", help="仅在合成改写样例中确认一次明确的硬性缺口询问")
    parser.add_argument("--include-greeting", action="store_true", help="要求真实模型生成话术，并验证导出内容")
    parser.add_argument("--wait-seconds", type=int, default=120)
    parser.add_argument("--job-file", type=Path, help="使用本地保存的公开 JD 正文")
    parser.add_argument("--fixture", type=Path, help="仅限合成测试资料，JSON 内容含 resume 和字符串数组 facts")
    args = parser.parse_args()
    if not 1 <= args.wait_seconds <= 600:
        parser.error("--wait-seconds 应在 1–600 秒之间。")
    if bool(args.job_file) != bool(args.fixture):
        parser.error("--job-file 与 --fixture 需同时提供。")
    if args.approve_gap and args.scenario != "draft":
        parser.error("--approve-gap 仅用于合成改写样例。")
    if args.include_greeting and args.scenario == "ask":
        parser.error("拒绝投递材料的样例不应要求导出话术。")
    started = time.monotonic()
    args.out.mkdir(parents=True, exist_ok=True)
    case = next(case for case in CASES if case["expect"] == args.scenario)
    facts, job = FACTS, None
    if args.fixture:
        fixture = json.loads(args.fixture.read_text(encoding="utf-8-sig"))
        texts = fixture.get("facts") if isinstance(fixture, dict) else None
        if not isinstance(texts, list) or not texts or not all(isinstance(line, str) and line.strip() and "\n" not in line
                                                             for line in texts):
            parser.error("fixture.facts 必须是非空的合成经历单行文本数组。")
        if not isinstance(fixture.get("resume"), str) or "示例候选人" not in fixture["resume"]:
            parser.error("fixture.resume 必须使用标有示例候选人的合成简历。")
        facts = [{"text": line} for line in texts]
        case = {**case, "resume": fixture["resume"]}
        job = args.job_file.read_text(encoding="utf-8-sig").strip()
    result_path = args.out / f"真实验收-{args.scenario}.json"
    with isolated_workbench(args.out) as base:
        if args.resume:
            old_result = json.loads(result_path.read_text(encoding="utf-8"))
            if old_result.get("run_id") != args.resume:
                parser.error("续跑编号必须对应同目录的验收报告。")
            run_id = args.resume
            if request(base, "/api/tasks/" + run_id)["status"] == "paused":
                request(base, f"/api/tasks/{run_id}/resume", {})
        else:
            seed_profile(base, facts)
            run_id = launch_case(base, case, job, include_greeting=args.include_greeting)
            result_path.write_text(json.dumps({"run_id": run_id, "state": "running"}, ensure_ascii=False), encoding="utf-8")
        print(f"真实验收任务 {run_id}", flush=True)
        result = inspect_case(base, case, run_id, args.out, args.wait_seconds,
                              approve_gap=args.approve_gap, include_greeting=args.include_greeting)
    result["elapsed_seconds"] = round(time.monotonic() - started, 2)
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("run_id", "state", "passed", "pause_reason", "export_entries")}, ensure_ascii=False))
    if not result["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
