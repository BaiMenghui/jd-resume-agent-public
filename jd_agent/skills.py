import json
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path


FIELDS = {"job", "resume", "facts", "research", "requirements", "assessments"}
SCALAR_TYPES = {"string": str, "integer": int, "boolean": bool, "array": list, "object": dict}


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    parameters: dict
    required: tuple = ()
    inputs: tuple = ()
    instructions: str = ""

    def definition(self):
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": {"type": "object", "properties": self.parameters,
                           "required": list(self.required), "additionalProperties": False},
        }}

    def validate(self, args):
        if not isinstance(args, dict) or not set(self.required) <= args.keys() or args.keys() - self.parameters.keys():
            raise ValueError("Skill 参数缺失或包含未知字段。")
        for key, value in args.items():
            schema = self.parameters[key]
            if type(value) is not SCALAR_TYPES[schema["type"]] or ("enum" in schema and value not in schema["enum"]):
                raise ValueError(f"Skill 参数格式不正确：{key}")
            if isinstance(value, str) and not value.strip():
                raise ValueError(f"Skill 文本参数不能为空：{key}")


def text(description):
    return {"type": "string", "description": description}


CATEGORIES = ("interview", "requirements")
ASSESSMENT_FIELDS = {
    "requirement_id": text("已登记的 R 编号"),
    "status": {"type": "string", "enum": ["direct", "related", "missing"]},
    "reason": text("具体匹配依据、差距或缺失的证据"),
    "citations": {"type": "array", "items": {"type": "object", "properties": {
        "fact_id": text("本项检索返回的事实编号"), "quote": text("本条事实中支持判断的连续原文"),
    }, "required": ["fact_id", "quote"], "additionalProperties": False}},
}
BUILTINS = (
    Skill("search_job_web", "从公开网络搜本 JD 对应的面经或岗位要求。可自主换关键词重搜。",
          {"category": {"type": "string", "enum": list(CATEGORIES)},
           "keywords": text("公司、岗位和相关技术/面试线索，只取自 JD。")}, ("category", "keywords")),
    Skill("read_jd_segments", "读取带有 J 编号的岗位原文句段，供 jd_analyze 按编号选择引文。", {}),
    Skill("jd_analyze", "登记岗位要求并获得 R 编号。先读取 J 编号。每项优先只选一个句段（如 segment_ids: [J2]），分开的句段应拆成不同要求。长 JD 分批，每次 2–6 项，requirements 是 JSON 数组。",
          {"requirements": {"type": "array", "maxItems": 16, "items": {"type": "object", "properties": {
              "kind": {"type": "string", "enum": ["required", "preferred", "duty", "inferred"]},
              "title": text("本项要求的简洁概括"), "quote": text("旧版无句段编号时使用的原文引文"),
              "segment_ids": {"type": "array", "items": text("JD 句段编号，优先单段，例如 J1"), "minItems": 1, "maxItems": 5},
              "keywords": {"type": "array", "items": {"type": "string"}},
          }, "required": ["kind", "title", "keywords"], "additionalProperties": False}}}, ("requirements",)),
    Skill("read_resume", "读取用户提供的现有简历，判断是否直接复用。", {}),
    Skill("find_evidence", "从已确认档案查找候选。多项 JD 要求可一次传 requirement_ids（如 [R1,R2]）；单项传 requirement_id。仅传关键词不能用于逐项评估。",
          {"keywords": text("职责或技术关键词，多个词用空格分隔"),
           "requirement_id": text("已登记的 R 编号"),
           "requirement_ids": {"type": "array", "items": text("已登记的 R 编号"), "minItems": 1, "maxItems": 8}}),
    Skill("evidence_assess", "先用相同的 requirement_id 调用 find_evidence，再记录这项 JD 的直接证据、相关经历或证据缺口。只引用本项召回的事实。",
          ASSESSMENT_FIELDS, tuple(ASSESSMENT_FIELDS)),
    Skill("assess_evidence_batch", "一次提交多项独立判断，每项都按 evidence_assess 的规则引用本项候选。档案为空时可提交 missing 和空引用。",
          {"assessments": {"type": "array", "minItems": 1, "maxItems": 8, "items": {
              "type": "object", "properties": ASSESSMENT_FIELDS, "required": list(ASSESSMENT_FIELDS),
              "additionalProperties": False}}}, ("assessments",)),
    Skill("ask_user", "岗位要求匹配较弱或需要澄清时询问用户，并等待用户回复。",
          {"question": text("具体缺口，以及希望用户决定的事情")}, ("question",)),
    Skill("ask_to_continue", "核心要求缺直接证据但可能仍想生成时，请用户明确确认是否继续。",
          {"question": text("缺少的核心要求与可使用的相关经历")}, ("question",)),
    Skill("finish_research", "本任务只保留岗位研究时，提交明确理由。会撤回任何尚未确认的材料。",
          {"reason": text("只保留岗位研究的理由")}, ("reason",)),
    Skill("propose_reuse", "建议沿用原版简历，不修改原文。",
          {"reason": text("复用依据")}, ("reason",)),
    Skill("propose_draft", "提交一版改写草稿交事实校验，每条需要引用已确认事实编号。",
          {"claims": {"type": "array", "items": {"type": "object", "properties": {
              "text": text("拟写内容"), "fact_ids": {"type": "array", "items": {"type": "string"}},
              "requirement_ids": {"type": "array", "items": text("与本条共享引用事实的已评估 R 编号")},
              "reason": text("为什么选这条已确认经历，以及它与岗位的关系"),
          }, "required": ["text", "fact_ids"], "additionalProperties": False}}}, ("claims",)),
    Skill("propose_greeting", "提交约 50 字的中文 BOSS 直聘或邮件招呼语。本人经历须引用事实编号。",
          {"channel": {"type": "string", "enum": ["boss", "email"]}, "text": text("单段招呼话术"),
           "fact_ids": {"type": "array", "items": {"type": "string"}}}, ("channel", "text", "fact_ids")),
)


def load_skill(path):
    if (path / "skill.json").stat().st_size > 16_000 or (path / "SKILL.md").stat().st_size > 30_000:
        raise ValueError("Skill 文件超出大小限制。")
    config = json.loads((path / "skill.json").read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError("skill.json 必须是对象。")
    name, description = config.get("id"), config.get("description")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,47}", name):
        raise ValueError("Skill ID 使用小写字母、数字和下划线。")
    if not isinstance(description, str) or not 0 < len(description.strip()) <= 500:
        raise ValueError("Skill 需要 1–500 字的能力说明。")
    inputs = config.get("inputs", ["job"])
    parameters = config.get("parameters", {})
    required = config.get("required", [])
    if not isinstance(inputs, list) or any(not isinstance(key, str) or key not in FIELDS for key in inputs):
        raise ValueError("Skill inputs 支持 job、resume、facts、research、requirements、assessments。")
    if not isinstance(parameters, dict) or len(parameters) > 12:
        raise ValueError("Skill 参数定义必须为最多含 12 个参数的对象。")
    for key, schema in parameters.items():
        if (not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,47}", key) or not isinstance(schema, dict)
                or not isinstance(schema.get("type"), str) or schema["type"] not in {"string", "integer", "boolean"}
                or ("description" in schema and not isinstance(schema["description"], str))
                or schema.keys() - {"type", "description"}):
            raise ValueError("用户 Skill 参数支持 string、integer、boolean 和文字说明。")
    if not isinstance(required, list) or any(not isinstance(key, str) or key not in parameters for key in required):
        raise ValueError("required 必须引用已声明的参数。")
    instructions = (path / "SKILL.md").read_text(encoding="utf-8-sig").strip()
    if not instructions:
        raise ValueError("SKILL.md 需要包含执行说明。")
    return Skill(name, description, parameters, tuple(required), tuple(inputs), instructions)


def registry(home):
    result = {skill.name: skill for skill in BUILTINS}
    for path in sorted(home.glob("*/skill.json")):
        skill = load_skill(path.parent)
        if skill.name in result or skill.name != path.parent.name:
            raise ValueError(f"Skill ID 重复或与目录不一致：{skill.name}")
        result[skill.name] = skill
    return result


def import_skill(source, home):
    skill = load_skill(source)
    if skill.name in registry(home):
        raise ValueError(f"Skill 已存在：{skill.name}")
    home.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=home.parent) as staging:
        package = Path(staging) / skill.name
        package.mkdir()
        for filename in ("skill.json", "SKILL.md"):
            shutil.copyfile(source / filename, package / filename)
        package.rename(home / skill.name)
    return skill.name
