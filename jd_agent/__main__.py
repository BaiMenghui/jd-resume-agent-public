import argparse
import difflib
import json
import logging
import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from .agent import Agent, Run
from .checkpoint import Checkpoint
from .intake import STAR, approve_facts, extract_draft, manual_draft, read_draft, write_draft
from .matching import REQUIREMENT_KINDS
from .profile import Profile, read_facts
from .providers import FreeGlm, LocalOllama, ProviderError, TavilySearch, read_job_url
from .resume_docx import resume_files
from .resume_input import MAX_UPLOAD, ocr_job_image, ocr_resume, preview_resume
from .skills import Skill, import_skill, registry


ROOT = Path(__file__).resolve().parent.parent
USER_SKILLS = ROOT / "skills" / "user"
PROFILE = Profile(ROOT / "data" / "profile.sqlite3")


def load_environment():
    path = ROOT / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not key.strip().isidentifier():
            raise ValueError(".env 包含无效的 KEY=VALUE 配置行。")
        os.environ.setdefault(key.strip(), value.strip())


def read_text(path):
    if path.stat().st_size > 180_000:
        raise ValueError("输入文本太大，请截取相关部分。")
    return path.read_text(encoding="utf-8-sig").strip()


def configured_keys():
    load_environment()
    keys = {name: os.getenv(name, "").strip() for name in ("GLM_API_KEY", "TAVILY_API_KEY")}
    return keys


def configured_text_model(keys=None):
    if keys is None:
        keys = configured_keys()
    provider = os.getenv("JD_AGENT_TEXT_PROVIDER", "glm").strip().lower()
    if provider == "glm":
        return FreeGlm(keys["GLM_API_KEY"])
    if provider == "ollama":
        try:
            port = int(os.getenv("JD_AGENT_OLLAMA_PORT", "11434"))
        except ValueError as error:
            raise ValueError("JD_AGENT_OLLAMA_PORT 必须为本机服务的整数端口。") from error
        return LocalOllama(port)
    raise ValueError("JD_AGENT_TEXT_PROVIDER 只支持 glm 或 ollama。")


def local_matching(keys):
    provider = os.getenv("JD_AGENT_TEXT_PROVIDER", "glm").strip().lower()
    return provider == "glm" and not keys["GLM_API_KEY"]


def task_agent(keys, ask, *, check_credits=False):
    from .local_match import LocalMatch

    if local_matching(keys):
        return LocalMatch(ask)
    model = configured_text_model(keys)
    search = TavilySearch(keys["TAVILY_API_KEY"]) if keys["TAVILY_API_KEY"] else None
    if search and check_credits and search.credits_left() < 2:
        raise ProviderError("启动调研至少需要两次免费搜索额度。")
    skills = registry(USER_SKILLS)
    if search is None:
        skills.pop("search_job_web", None)
    return Agent(model, search, skills, ask, search_enabled=search is not None)


def source_text(args, glm_key):
    if args.url:
        return read_job_url(args.url)
    if args.jd_text:
        return read_text(args.jd_text)
    with args.image.open("rb") as file:
        data = file.read(MAX_UPLOAD + 1)
    return ocr_job_image(data, args.image.suffix.lower(), lambda: FreeGlm(glm_key, vision=True))


def doctor(args):
    keys = configured_keys()
    if local_matching(keys) and not args.image:
        print("本地匹配可用，无需密钥。支持原文对照与 Word 排版。未启用模型和联网调研。")
        return
    model = configured_text_model(keys)
    print(f"文本模型：{model.name}；云端截图模型：{FreeGlm.vision_name}")
    for name, value in keys.items():
        print(f"{name}：{'已配置' if value else '待填写'}")
    required = set()
    if model.protocol == "glm" or args.image:
        required.add("GLM_API_KEY")
    missing = sorted(name for name in required if not keys[name])
    if missing:
        raise ValueError(f"请在本地 .env 填写：{', '.join(missing)}。")
    if not args.live:
        if args.image:
            raise ValueError("检查图片识别时请同时指定 --live。")
        print("配置检查通过。用 doctor --live 验证模型工具调用与搜索账户状态。")
        return
    if keys["TAVILY_API_KEY"]:
        credits = TavilySearch(keys["TAVILY_API_KEY"]).credits_left()
        print(f"Tavily 免费额度剩余：{credits}。")
        if not credits:
            raise ProviderError("Tavily 免费搜索额度已用完。")
    else:
        print("未配置搜索，按 JD 原文分析。")
    probe = Skill("verify_connection", "返回用于校验工具连接的标识。", {}).definition()
    messages = [{"role": "user", "content": "请调用 verify_connection 一次，然后原样返回工具给出的标识。"}]
    reply = model.reply(messages, [probe])
    calls = reply.get("tool_calls") or []
    if len(calls) != 1 or calls[0]["function"]["name"] != "verify_connection":
        raise ProviderError("模型已响应，但未返回预期的单次工具调用。")
    messages.extend([{"role": "assistant", **reply, "_model": [model.protocol, model.name]},
                     {"role": "tool", "tool_call_id": calls[0]["id"], "content": "JD_AGENT_PROBE_731"}])
    followup = model.reply(messages, [probe])
    if "JD_AGENT_PROBE_731" not in (followup.get("content") or "") or followup.get("tool_calls"):
        raise ProviderError("模型没有在下一轮使用预期的工具结果。")
    print(f"{model.name} 多轮工具调用检查通过。")
    if args.image:
        result = FreeGlm(keys["GLM_API_KEY"], vision=True).read_image(args.image)
        print(f"智谱截图识别返回 {len(result)} 个字符，请再用 run 验证岗位内容。")


def save_report(directory, job, run, result, *, error_kind=None):
    (directory / "运行记录.json").write_text(json.dumps({
        "jd": job, "research": run.research, "trace": run.trace,
        "missing_research": run.missing_research(), "result": result,
        "requirements": run.requirements, "assessments": run.assessments,
        "research_status": run.research_status(), "decision": run.decision,
        "model_session": run.model_session, "error_kind": error_kind,
        "job_capture": run.job_capture,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    (directory / "岗位研究.md").write_text(render_research(run, result, job=job), encoding="utf-8")


def render_research(run, result, *, job=None):
    lines = ["# 岗位研究", "", result, "", "## JD 原文", "", job if job is not None else run.job, ""]
    if run.job_capture:
        lines.extend([f"[招聘页面原始来源](<{run.job_capture['source_url']}>)", ""])
    if run.decision:
        labels = {"research": "只保留研究", "draft": "定向改写", "reuse": "建议复用"}
        lines.extend(["## 投递结论", "", f"- {labels[run.decision['type']]}。{run.decision['reason']}", ""])
    if run.requirements:
        lines.extend(["## JD 要求与个人证据", ""])
        for item in run.requirements:
            requirement_id = item["id"]
            lines.extend([f"### {requirement_id} {item['title']}", "",
                          f"- 类型：{REQUIREMENT_KINDS[item['kind']]}", f"- JD 原文：{item['quote']}"])
            assessment = run.assessments.get(requirement_id)
            if assessment is None:
                lines.extend(["- 尚未评估个人证据。", ""])
                continue
            lines.append(f"- {assessment['label']}：{assessment['reason']}")
            for citation in assessment["citations"]:
                lines.append(f"- [{citation['fact_id']}] {citation['quote']}（{citation['source']}）")
                fact_text = " ".join(citation.get("fact_text", "").split())
                if fact_text and fact_text != citation["quote"]:
                    lines.append(f"  - 事实完整内容：{fact_text}")
            lines.append("")
    lines.extend(["## 检索记录与来源", ""])
    status_labels = {"not_started": "待调研", "failed": "请求失败", "empty": "成功但无来源", "available": "已得到来源"}
    categories = {"interview": "面试经验", "requirements": "岗位要求"}
    for key, status in run.research_status().items():
        lines.append(f"- {categories[key]}：{status_labels[status['status']]}（{status['sources']} 条）")
    lines.append("")
    for entry in run.research:
        category = categories[entry["category"]]
        lines.extend([f"### {category}", "", f"检索词 `{entry['query']}`", ""])
        if not entry["sources"]:
            lines.append("本次检索未返回来源。")
        for source in entry["sources"]:
            title = " ".join(source["title"].replace("[", "").replace("]", "").split())
            lines.append(f"- [{source['id']}] [{title}](<{source['url']}>)")
            if source.get("excerpt"):
                lines.append(f"  {' '.join(source['excerpt'].split())}")
        lines.append("")
    return "\n".join(lines)


def confirm_export(directory, run):
    proposal = run.proposal
    greeting = run.greeting
    if not proposal and not greeting:
        return
    if block := run.application_block():
        print(block)
        return
    candidate = None
    if proposal and proposal["type"] == "reuse":
        candidate = proposal["text"]
        print(f"建议复用现有简历。{proposal['reason']}")
    elif proposal:
        candidate = "\n".join(f"- {claim['text']}" for claim in proposal["claims"])
        print("\n候选版本与事实依据")
        for claim in proposal["claims"]:
            print(claim["text"])
            for fact in claim["evidence"]:
                print(f"  [{fact['id']}] {fact['text']} （{fact['source']}）")
        print("\n".join(difflib.unified_diff(run.resume.splitlines(), candidate.splitlines(),
                                             fromfile="原简历", tofile="候选条目", lineterm="")))
    if greeting:
        print(f"\n{greeting['channel']}招呼话术\n{greeting['text']}")
        for fact in greeting["evidence"]:
            print(f"  [{fact['id']}] {fact['text']} （{fact['source']}）")
    if input("输入 YES 确认导出本次候选版本，直接回车跳过。\n> ").strip() == "YES":
        if candidate is not None:
            name = "复用简历.txt" if proposal["type"] == "reuse" else "已确认简历条目.md"
            (directory / name).write_text(candidate + "\n", encoding="utf-8")
            files = resume_files(candidate) if proposal["type"] == "reuse" else resume_files(
                run.resume, [claim["text"] for claim in proposal["claims"]])
            for filename, contents in files.items():
                (directory / filename).write_bytes(contents if isinstance(contents, bytes) else contents.encode("utf-8"))
        if greeting:
            (directory / "招呼话术.txt").write_text(greeting["text"] + "\n", encoding="utf-8")


def run_task(args):
    keys = configured_keys()
    agent = task_agent(keys, lambda question: input(f"\n{question}\n> "), check_credits=True)
    job = source_text(args, keys["GLM_API_KEY"])
    if len(job) < 30:
        raise ValueError("岗位正文太短，请提供包含公司、岗位和要求的清晰截图或可读链接。")
    resume = ""
    if args.resume:
        if args.resume.stat().st_size > MAX_UPLOAD:
            raise ValueError("请选择不超过 8 MB 的简历文件。")
        resume = preview_resume(args.resume.name, args.resume.read_bytes(),
            lambda image: ocr_resume(image, lambda: FreeGlm(keys["GLM_API_KEY"], vision=True)))["resume"]
    facts = read_facts(args.facts) if args.facts else PROFILE.list_facts()
    run = Run(job=job[:15_000], resume=resume[:20_000], facts=facts, matching_enabled=True)
    directory = ROOT / "exports" / f"{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:6]}"
    directory.mkdir(parents=True, exist_ok=False)
    checkpoint = Checkpoint(directory)
    with checkpoint.locked():
        continue_run(checkpoint, agent, run, args.goal)


def continue_run(checkpoint, agent, run, goal, messages=None):
    def save(history):
        nonlocal messages
        messages = history
        checkpoint.write(run, goal, history)

    try:
        result = agent.execute(run, goal, messages=messages, save=save)
    except (ProviderError, KeyboardInterrupt, EOFError) as error:
        reason = str(error) if isinstance(error, ProviderError) else "用户中断或当前终端没有提供回复。"
        save_report(checkpoint.directory, run.job, run, f"任务暂停。{reason}", error_kind=getattr(error, "kind", None))
        raise ProviderError(f"{reason}\n继续任务：python -m jd_agent resume {checkpoint.directory.name}") from error
    checkpoint.write(run, goal, messages, result)
    show_result(checkpoint.directory, run, result)


def show_result(directory, run, result):
    save_report(directory, run.job, run, result)
    print(result)
    print(f"\n研究报告和调用记录已保存：{directory}")
    confirm_export(directory, run)


def resume_task(run_id):
    if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", run_id):
        raise ValueError("请输入 exports 下的任务编号。")
    directory = ROOT / "exports" / run_id
    if not directory.is_dir():
        raise ValueError(f"找不到任务：{run_id}")
    checkpoint = Checkpoint(directory)
    with checkpoint.locked():
        run, goal, messages, result = checkpoint.read()
        if result is not None:
            show_result(directory, run, result)
            return
        keys = configured_keys()
        agent = task_agent(keys, lambda question: input(f"\n{question}\n> "))
        continue_run(checkpoint, agent, run, goal, messages)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="JD 定向简历 Agent")
    subcommands = parser.add_subparsers(dest="command", required=True)
    diagnostics = subcommands.add_parser("doctor", help="检查国内免费模型与搜索配置")
    diagnostics.add_argument("--live", action="store_true", help="调用供应商验证密钥和能力")
    diagnostics.add_argument("--image", type=Path, help="用于视觉联调的岗位截图")
    subcommands.add_parser("skills", help="列出模型可用的 Skill")
    importer = subcommands.add_parser("import-skill", help="导入用户 Skill 目录")
    importer.add_argument("path", type=Path)
    profile = subcommands.add_parser("profile", help="管理本地已确认经历档案")
    profile_commands = profile.add_subparsers(dest="profile_command", required=True)
    profile_import = profile_commands.add_parser("import", help="将已确认事实导入本地档案")
    profile_import.add_argument("path", type=Path)
    profile_stage = profile_commands.add_parser("stage", help="从材料提取候选事实，等待确认")
    profile_stage.add_argument("path", type=Path, help="UTF-8 TXT 或 Markdown 材料")
    profile_stage.add_argument("--lines", type=int, nargs="+", help="手动选取原文行号，此方式无须连接模型")
    profile_review = profile_commands.add_parser("review", help="查看候选事实和对应原文")
    profile_review.add_argument("path", type=Path)
    profile_confirm = profile_commands.add_parser("confirm", help="只将指定候选编号确认入库")
    profile_confirm.add_argument("path", type=Path)
    profile_confirm.add_argument("ids", nargs="+", help="本人核对通过的候选编号")
    profile_commands.add_parser("list", help="列出档案中的已确认事实")
    resume = subcommands.add_parser("resume", help="恢复此前保存的任务")
    resume.add_argument("run_id", help="exports 下的任务编号")
    task = subcommands.add_parser("run", help="输入岗位并执行")
    source = task.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", help="公开岗位链接")
    source.add_argument("--image", type=Path, help="岗位截图")
    source.add_argument("--jd-text", type=Path, help="文本回退入口")
    task.add_argument("--resume", type=Path, help="当前简历 PDF、DOCX、图片或 UTF-8 文本")
    task.add_argument("--facts", type=Path, help="仅本次任务使用的经历 JSON 档案，默认使用本地档案")
    task.add_argument("--goal", default="分析岗位要求和面经，评估现有简历。按证据和适用性决定是否准备简历条目和招呼话术。")
    args = parser.parse_args()
    try:
        if args.command == "doctor":
            doctor(args)
        elif args.command == "skills":
            for skill in registry(USER_SKILLS).values():
                print(f"{skill.name}\t{skill.description}")
        elif args.command == "import-skill":
            print(f"已导入 {import_skill(args.path, USER_SKILLS)}。下次运行模型即可选择它。")
        elif args.command == "resume":
            resume_task(args.run_id)
        elif args.command == "profile":
            if args.profile_command == "import":
                print(f"新增 {PROFILE.import_facts(read_facts(args.path))} 条已确认事实。")
            elif args.profile_command == "stage":
                if args.lines:
                    draft = manual_draft(args.path, args.lines)
                else:
                    draft = extract_draft(args.path, configured_text_model())
                path = write_draft(ROOT / "data" / "profile-drafts", draft)
                print(f"共 {len(draft['facts'])} 条待确认事实。可用 profile review 查看：{path}")
            elif args.profile_command == "review":
                for fact in read_draft(args.path).values():
                    print(f"{fact['id']}  {STAR.get(fact['star'], '手动选取')}  {fact['source']}\n  {fact['text']}")
            elif args.profile_command == "confirm":
                print(f"新增 {approve_facts(args.path, args.ids, PROFILE)} 条已确认事实。")
            else:
                print(json.dumps(PROFILE.list_facts(), ensure_ascii=False, indent=2))
        else:
            run_task(args)
    except (OSError, ValueError, ProviderError, EOFError, sqlite3.Error) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
