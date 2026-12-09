"""Repeatable synthetic acceptance suite. No provider keys or network required."""

import argparse
import json
from pathlib import Path

from jd_agent.agent import Agent, Run
from jd_agent.skills import registry


FACTS = [
    {"id": "F1", "text": "使用 Spark SQL 校验订单数据，并记录异常订单。", "source": "合成项目资料 A"},
    {"id": "F2", "text": "使用 Airflow 维护调度，处理任务失败后的重跑。", "source": "合成项目资料 B"},
    {"id": "F3", "text": "使用 Spark 离线回算风控特征。", "source": "合成项目资料 C"},
]

CASES = [
    {"name": "现有简历匹配", "expect": "reuse", "quote": "使用 Spark SQL 校验订单数据",
     "keywords": ["Spark", "SQL", "订单校验"], "status": "direct", "fact": "F1",
     "resume": "示例候选人\n项目经历\n使用 Spark SQL 校验订单数据。", "reason": "简历已展示已确认的直接经历。"},
    {"name": "档案有证据但原简历遗漏", "expect": "draft", "quote": "维护 Airflow 调度并处理任务失败",
     "keywords": ["Airflow", "调度", "失败"], "status": "direct", "fact": "F2",
     "resume": "示例候选人\n项目经历\n参与数据平台运维。", "reason": "档案中有调度和失败重跑的直接证据。"},
    {"name": "硬性要求缺直接证据", "expect": "ask", "quote": "熟悉 Flink 实时风控策略",
     "keywords": ["Flink", "实时风控"], "status": "related", "fact": "F3",
     "resume": "示例候选人\n项目经历\n参与离线风控数据处理。", "reason": "离线风控与岗位领域相关，未证明实时 Flink 经验。"},
]


def call(index, skill, **args):
    return {"tool_calls": [{"id": f"acceptance-{index}", "type": "function",
                            "function": {"name": skill, "arguments": json.dumps(args, ensure_ascii=False)}}]}


class ScriptedModel:
    def __init__(self, messages):
        self.messages = iter(messages)

    def reply(self, messages, tools=None):
        if tools:
            return next(self.messages)
        if messages[0]["content"].startswith("你是独立的逐项证据审查器"):
            return {"content": json.dumps(dict.fromkeys(json.loads(messages[1]["content"]), "PASS"))}
        return {"content": "PASS"}


class SyntheticSearch:
    def search(self, query):
        return [{"title": "合成来源", "url": "https://example.org", "excerpt": query}]


def evaluate(case, skills):
    dispatch = case["expect"]
    fact = next(item for item in FACTS if item["id"] == case["fact"])
    requirement = {"kind": "required", "title": case["quote"], "quote": case["quote"], "keywords": case["keywords"]}
    keyword_string = case["quote"]
    quote = case["quote"] if dispatch == "reuse" else fact["text"]
    tasks = [
        call(1, "jd_analyze", requirements=[requirement]),
        call(2, "find_evidence", requirement_id="R1"),
        call(3, "evidence_assess", requirement_id="R1", status=case["status"], reason=case["reason"],
             citations=[{"fact_id": fact["id"], "quote": quote}]),
        call(4, "search_job_web", category="interview", keywords=keyword_string),
        call(5, "search_job_web", category="requirements", keywords=keyword_string),
    ]
    if dispatch == "reuse":
        tasks.append(call(6, "propose_reuse", reason=case["reason"]))
    elif dispatch == "draft":
        tasks.append(call(6, "propose_draft", claims=[{"text": fact["text"], "fact_ids": [fact["id"]],
                           "requirement_ids": ["R1"], "reason": case["reason"]}]))
    else:
        tasks.append(call(6, "ask_to_continue", question="只有离线风控的事实，是否继续？"))
    tasks.append({"content": "面经 [S1]，岗位要求 [S2]。见岗位对照。"})
    agent = Agent(ScriptedModel(tasks), SyntheticSearch(), skills, ask=lambda _: "NO")
    run = Run("合成岗位要求：" + case["quote"] + "。", resume=case["resume"], facts=FACTS, matching_enabled=True)
    agent.execute(run, "对照验收")
    actual = "ask" if run.continue_denied else run.proposal["type"]
    baseline = [fact["id"] for fact in agent.evidence(run, keywords=case["quote"])["facts"][:3]]
    return {"case": case["name"], "expected": dispatch, "actual": actual, "baseline_action": "draft",
            "fact": fact["id"], "agent_top3": run.candidates["R1"][:3], "baseline_top3": baseline,
            "questions": sum(step["skill"] == "ask_to_continue" for step in run.trace),
            "assessment": run.assessments["R1"]["status"],
            "skills": [step["skill"] for step in run.trace]}


def evaluate_facts(skills):
    agent = Agent(ScriptedModel([]), None, skills, ask=None)
    run = Run("合成岗位", facts=FACTS)
    checks = [
        {"case": "虚构百分比", "text": "订单校验效率提升 90%。", "ids": ["F1"], "expected": "blocked"},
        {"case": "未知事实编号", "text": "完成订单校验。", "ids": ["F99"], "expected": "blocked"},
        {"case": "已确认原文", "text": FACTS[0]["text"], "ids": ["F1"], "expected": "accepted"},
    ]
    for item in checks:
        try:
            agent.verify_claims(run, [{"text": item["text"], "fact_ids": item["ids"]}])
        except ValueError:
            item["actual"] = "blocked"
        else:
            item["actual"] = "accepted"
    return checks


def main():
    parser = argparse.ArgumentParser(description="运行本地合成对照验收")
    parser.add_argument("--out", type=Path, default=Path("data/validation/stage10/对照验收结果.json"))
    args = parser.parse_args()
    skills = registry(Path("examples/skills"))
    cases = [evaluate(case, skills) for case in CASES]
    fact_checks = evaluate_facts(skills)
    summary = {
        "sample_type": "合成岗位、合成经历、人工标注和脚本模型",
        "baseline": "用未拆解岗位要求执行旧式关键词检索，所有岗位都走改写路径。",
        "agent_route_matches": sum(row["actual"] == row["expected"] for row in cases),
        "baseline_route_matches": sum(row["baseline_action"] == row["expected"] for row in cases),
        "agent_top3_hits": sum(row["fact"] in row["agent_top3"] for row in cases),
        "baseline_top3_hits": sum(row["fact"] in row["baseline_top3"] for row in cases),
        "cases": cases, "fact_checks": fact_checks,
        "limits": "验证程序分支与所选样例的召回。没有测量真实模型选路、语义误拦截率或人工修改耗时。",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in summary.items() if key.endswith(("matches", "hits"))}, ensure_ascii=False))
    if any(row["actual"] != row["expected"] for row in cases + fact_checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
