import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from jd_agent.__main__ import save_report
from jd_agent.agent import Agent, Run
from jd_agent.providers import ProviderError
from jd_agent.matching import rank_candidates
from jd_agent.skills import registry


JOB = "硬性要求：使用 Spark SQL 构建批处理任务。\n加分项：完成 Hudi 和 Hive 性能对照。\n职责：参与 Flink 实时风控。"
FACTS = [
    {"id": "F1", "text": "使用 Spark SQL 构建批处理任务，负责订单校验。", "source": "演示事实 A"},
    {"id": "F2", "text": "使用 Hudi 设计分层。和 Hive 的性能对照尚未开展。", "source": "演示事实 B"},
    {"id": "F3", "text": "维护校园事务页面，完成无障碍检查。", "source": "演示事实 C"},
]
REQUIREMENTS = [
    {"kind": "required", "title": "批处理开发", "quote": "使用 Spark SQL 构建批处理任务", "keywords": ["Spark SQL", "批处理"]},
    {"kind": "preferred", "title": "完成 Hudi/Hive 对照", "quote": "完成 Hudi 和 Hive 性能对照", "keywords": ["Hudi", "Hive"]},
    {"kind": "duty", "title": "Flink 实时风控", "quote": "参与 Flink 实时风控", "keywords": ["Flink", "实时风控"]},
]


class PassingVerifier:
    def reply(self, messages, tools=None):
        if messages[0]["content"].startswith("你是独立的逐项证据审查器"):
            return {"content": json.dumps(dict.fromkeys(json.loads(messages[1]["content"]), "PASS"))}
        return {"content": "PASS"}


class MatchingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.agent = Agent(PassingVerifier(), None, registry(self.directory), ask=lambda _: "YES")
        self.run_state = Run(JOB, facts=FACTS, matching_enabled=True)

    def analyze(self):
        return self.agent.invoke(self.run_state, "jd_analyze", {"requirements": REQUIREMENTS})["requirements"]

    def search(self, key):
        return self.agent.invoke(self.run_state, "find_evidence", {"requirement_id": key})["facts"]

    def assess(self, key, status, citations):
        return self.agent.invoke(self.run_state, "evidence_assess", {"requirement_id": key,
            "status": status, "reason": "样例判断理由", "citations": citations})

    def test_invalid_job_quote_rejects_entire_batch(self):
        bad = {**REQUIREMENTS[1], "quote": "Hudi 让性能提升三倍"}
        with self.assertRaisesRegex(ValueError, "JD 引文"):
            self.agent.invoke(self.run_state, "jd_analyze", {"requirements": [REQUIREMENTS[0], bad]})
        self.assertEqual(self.run_state.requirements, [])

    def test_requirement_ids_are_stable_and_ranking_separates_cases(self):
        reqs = self.analyze()
        self.assertEqual(reqs, self.analyze())
        self.assertEqual(len(self.run_state.requirements), 3)
        self.assertEqual(self.search("R1")[0]["id"], "F1")
        self.assertEqual(self.search("R2")[0]["id"], "F2")
        self.assertEqual(self.search("R3"), [])
        similar_names = [{"id": "X", "text": "熟悉 NoSQL 数据库", "source": "测试"}]
        req = {"title": "SQL", "quote": "SQL", "keywords": ["SQL"]}
        self.assertEqual(rank_candidates(req, similar_names), [])

    def test_report_shows_direct_related_missing_and_actual_quotes(self):
        self.analyze()
        for key in ("R1", "R2", "R3"):
            self.search(key)
        self.assess("R1", "direct", [{"fact_id": "F1", "quote": "使用 Spark SQL 构建批处理任务"}])
        self.assess("R2", "related", [{"fact_id": "F2", "quote": "和 Hive 的性能对照尚未开展"}])
        self.assess("R3", "missing", [])
        save_report(self.directory, JOB, self.run_state, "测试摘要")
        report = (self.directory / "岗位研究.md").read_text(encoding="utf-8")
        for text in ("直接证据", "相关经历", "暂无直接证据", "演示事实 A", "尚未开展"):
            self.assertIn(text, report)
        record = json.loads((self.directory / "运行记录.json").read_text(encoding="utf-8"))
        self.assertEqual(record["assessments"]["R2"]["status"], "related")

    def test_assessment_rejects_fake_and_cross_requirement_quotes(self):
        self.analyze()
        self.search("R1")
        with self.assertRaisesRegex(ValueError, "本项召回"):
            self.assess("R1", "direct", [{"fact_id": "F2", "quote": "使用 Hudi 设计分层"}])
        with self.assertRaisesRegex(ValueError, "事实引文"):
            self.assess("R1", "direct", [{"fact_id": "F1", "quote": "Spark SQL 鉴权集群维护"}])
        self.assertEqual(self.run_state.assessments, {})

    def test_batch_keeps_requirements_separate_and_handles_an_empty_archive(self):
        self.analyze()
        groups = self.agent.invoke(self.run_state, "find_evidence", {"requirement_ids": ["R1", "R2"]})["items"]
        self.assertEqual([item["facts"][0]["id"] for item in groups], ["F1", "F2"])
        rows = [{"requirement_id": key, "status": "direct", "reason": "原文支持", "citations": [
            {"fact_id": "F1", "quote": FACTS[0]["text"]}]} for key in ("R1", "R2")]
        with self.assertRaisesRegex(ValueError, "本项召回"):
            self.agent.invoke(self.run_state, "assess_evidence_batch", {"assessments": rows})
        self.assertEqual(self.run_state.assessments, {})
        self.run_state.facts = []
        self.run_state.candidates.clear()
        gaps = [{**row, "status": "missing", "reason": "档案为空", "citations": []} for row in rows]
        self.agent.invoke(self.run_state, "assess_evidence_batch", {"assessments": gaps})
        self.assertEqual(set(self.run_state.assessments), {"R1", "R2"})

    def test_draft_requires_consent_for_the_identified_hard_gap(self):
        self.analyze()
        self.search("R1")
        args = {"claims": [{"text": "负责订单校验", "fact_ids": ["F1"]}]}
        with self.assertRaisesRegex(ValueError, "评估岗位要求"):
            self.agent.invoke(self.run_state, "propose_draft", args)
        with self.assertRaisesRegex(ValueError, "先登记并评估"):
            self.agent.invoke(self.run_state, "ask_to_continue", {"question": "是否继续？"})
        self.assess("R1", "missing", [])
        self.search("R2")
        self.assess("R2", "missing", [])
        self.search("R3")
        self.assess("R3", "missing", [])
        with self.assertRaisesRegex(ValueError, "询问本人"):
            self.agent.invoke(self.run_state, "propose_draft", args)
        self.run_state.resume = "原简历"
        with self.assertRaisesRegex(ValueError, "询问本人"):
            self.agent.invoke(self.run_state, "propose_reuse", {"reason": "复用"})
        self.agent.invoke(self.run_state, "ask_to_continue", {"question": "该硬性要求暂无直接证据，是否继续？"})
        with self.assertRaisesRegex(ValueError, "不能推荐原简历直接复用"):
            self.agent.invoke(self.run_state, "propose_reuse", {"reason": "复用"})
        self.assertEqual(self.agent.invoke(self.run_state, "propose_draft", args)["type"], "draft")
        self.agent.assess(self.run_state, "R1", "missing", "变化后的缺口", [])
        self.assertIsNone(self.run_state.proposal)
        with self.assertRaisesRegex(ValueError, "询问本人"):
            self.agent.invoke(self.run_state, "propose_draft", args)

    def test_jd_segments_are_backfilled_and_discontinuous_segments_fail(self):
        entry = {"title": "批处理", "kind": "required", "keywords": ["Spark SQL"]}
        result = self.agent.analyze(self.run_state, [{**entry, "segment_ids": ["J1"], "quote": "模型多填的错误引文"}])
        self.assertIn("使用 Spark SQL", result["requirements"][0]["quote"])
        with self.assertRaisesRegex(ValueError, "连续"):
            self.agent.analyze(self.run_state, [{**entry, "segment_ids": ["J1", "J3"]}])

    def test_repeated_requirement_registration_points_to_saved_ids(self):
        registered = self.analyze()
        repeated = self.agent.analyze(self.run_state, REQUIREMENTS)
        self.assertEqual(repeated["requirements"], registered)
        self.assertEqual(repeated["added_count"], 0)
        self.assertIn("requirement_ids", repeated["feedback"])

    def test_reuse_checks_evidence_against_the_original_resume(self):
        quote = "使用 Spark SQL 构建批处理任务"
        run = Run("需要 Spark SQL", resume="示例候选人，参与数据开发。", matching_enabled=True,
                  requirements=[{"id": "R1", "kind": "required"}],
                  assessments={"R1": {"verification": "verified", "citations": [{"quote": quote}]}})
        with self.assertRaisesRegex(ValueError, "原简历未找到"):
            self.agent.reuse(run, "档案有证据")
        run.resume += quote
        self.assertEqual(self.agent.reuse(run, "原简历已有事实")["type"], "reuse")

    def test_direct_evidence_requires_semantic_verdict(self):
        self.analyze()
        self.search("R2")
        row = self.assess("R2", "direct", [{"fact_id": "F2", "quote": "和 Hive 的性能对照尚未开展"}])
        self.assertEqual(row["status"], "review")

        self.agent.model = Mock()
        self.agent.model.reply.return_value = {"content": '{"R2":"REVIEW"}'}
        row = self.assess("R2", "direct", [{"fact_id": "F2", "quote": "使用 Hudi 设计分层"}])
        self.assertEqual(row["status"], "review")
        self.search("R1")
        self.agent.model = Mock()
        self.agent.model.reply.side_effect = ProviderError("模拟核验服务中断")
        row = self.assess("R1", "direct", [{"fact_id": "F1", "quote": "使用 Spark SQL 构建批处理任务"}])
        self.assertEqual(row["status"], "review")

    def test_direct_evidence_accepts_only_a_complete_fenced_json_verdict(self):
        self.analyze()
        self.search("R1")
        self.agent.model = Mock()
        fenced = chr(96) * 3
        self.agent.model.reply.return_value = {"content": f'{fenced}json\n{{"R1":"PASS"}}\n{fenced}'}
        citation = [{"fact_id": "F1", "quote": "使用 Spark SQL 构建批处理任务"}]
        self.assertEqual(self.assess("R1", "direct", citation)["status"], "direct")
        self.agent.model.reply.return_value["content"] += "\n额外说明。"
        self.assertEqual(self.assess("R1", "direct", citation)["status"], "review")

    def test_research_status_distinguishes_empty_and_failure(self):
        self.agent.searcher = Mock()
        self.agent.searcher.search.side_effect = [[], ProviderError("模拟超时")]
        with self.assertRaisesRegex(ValueError, "岗位 JD"):
            self.agent.search(self.run_state, "interview", "unrelated-private-value")
        self.agent.search(self.run_state, "interview", "Spark SQL")
        with self.assertRaises(ProviderError):
            self.agent.search(self.run_state, "requirements", "Spark SQL")
        self.assertEqual(self.run_state.research_status()["interview"]["status"], "empty")
        self.assertEqual(self.run_state.research_status()["requirements"]["status"], "failed")

    def test_agent_run_requires_jd_quotes_before_finishing_and_records_matching(self):
        def action(name, **arguments):
            return {"tool_calls": [{"id": name, "type": "function", "function": {
                "name": name, "arguments": json.dumps(arguments),
            }}]}

        model = Mock()
        model.reply.side_effect = [
            action("search_job_web", category="requirements", keywords="Spark SQL"),
            action("search_job_web", category="interview", keywords="Spark SQL"),
            {"content": "过早结束 [S1]。"},
            action("jd_analyze", requirements=[REQUIREMENTS[0]]),
            action("find_evidence", requirement_id="R1"),
            action("evidence_assess", requirement_id="R1", status="direct", reason="事实有直接依据。",
                   citations=[{"fact_id": "F1", "quote": "使用 Spark SQL 构建批处理任务"}]),
            {"content": '{"R1":"PASS"}'},
            {"content": "岗位要求 [S1]，面试分享 [S2]。"},
            action("finish_research", reason="本次用户目标只核对经历。"),
            {"content": "岗位要求 [S1]，面试分享 [S2]。"},
        ]
        searcher = Mock()
        searcher.search.return_value = [{"title": "测试来源", "url": "https://example.org", "excerpt": "模拟结果"}]
        agent = Agent(model, searcher, registry(self.directory), ask=None)
        result = agent.execute(self.run_state, "核对个人经历")
        self.assertIn("[S2]", result)
        self.assertEqual(self.run_state.assessments["R1"]["status"], "direct")
        self.assertEqual([row["skill"] for row in self.run_state.trace[-4:]],
                         ["jd_analyze", "find_evidence", "evidence_assess", "finish_research"])
        self.assertEqual(self.run_state.decision["type"], "research")
