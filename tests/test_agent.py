import json
import base64
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from jd_agent.agent import Agent, Run
from jd_agent.__main__ import confirm_export
from jd_agent.checkpoint import Checkpoint
from jd_agent.providers import (ChatModel, FreeGlm, LocalOllama, ProviderDeadlineError, ProviderError,
                                ProviderHttpError, ProviderResponseError, TavilySearch, VisibleText,
                                provider_budget, public_url)
from jd_agent.profile import Profile, read_facts
from jd_agent.skills import import_skill, registry


ROOT = Path(__file__).resolve().parents[1]


def call(name, **args):
    return {"role": "assistant", "tool_calls": [{"id": f"test-{name}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}]}


class ScriptedModel:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.available = []
        self.history = []

    def reply(self, messages, tools=None):
        self.available.append([tool["function"]["name"] for tool in tools or []])
        self.history.append(list(messages))
        return next(self.responses)


class Searcher:
    def __init__(self):
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        return [{"title": "测试来源", "url": "https://example.org/test", "excerpt": "模拟的返回内容"}]


class AgentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "skills"
        self.searcher = Searcher()

    def agent(self, responses, limit=14):
        model = ScriptedModel(responses)
        return Agent(model, self.searcher, registry(self.home), ask=lambda _: "继续", limit=limit)

    def test_imported_skill_available_in_first_turn_and_research_in_reverse_order(self):
        example = ROOT / "examples" / "skills" / "requirement_check"
        import_skill(example, self.home)
        agent = self.agent([
            call("requirement_check", focus="数据开发"), {"content": "检查完毕。"},
            call("search_job_web", category="requirements", keywords="数据开发 Spark"),
            call("search_job_web", category="interview", keywords="数据开发 Spark"),
            {"content": "岗位要求 [S1]，面试分享 [S2]。"},
        ])
        run = Run(job="数据开发，使用 Spark 构建数据管道和任务调度。")
        self.assertIn("[S2]", agent.execute(run, "分析岗位"))
        self.assertIn("requirement_check", agent.model.available[0])
        self.assertEqual([step["skill"] for step in run.trace],
                         ["requirement_check", "search_job_web", "search_job_web"])
        self.assertIn("岗位职责", self.searcher.queries[0])
        self.assertIn("面经", self.searcher.queries[1])

    def test_returning_without_search_cannot_complete(self):
        agent = self.agent([{"content": "完成"}, {"content": "完成"}], limit=2)
        with self.assertRaisesRegex(ProviderError, "缺少的调研类别"):
            agent.execute(Run(job="JD"), "分析岗位")

    def test_public_search_normalizes_category_labels_without_sending_private_terms(self):
        agent = self.agent([])
        run = Run(job="朗新科技 FDE 前沿部署工程师。", matching_enabled=True)
        self.assertEqual(agent.search(run, "interview", "朗新科技 FDE 面经"),
                         agent.search(run, "interview", "朗新科技 FDE"))
        with self.assertRaisesRegex(ValueError, "JD 中的关键词"):
            agent.search(run, "interview", "朗新科技 求职者姓名 面经")
        self.assertEqual(len(self.searcher.queries), 1)

    def test_batch_assessment_reports_all_missing_retrieval_ids_without_partial_write(self):
        agent = self.agent([])
        run = Run(job="岗位要求：了解 Python。熟悉 SQL。",
                  requirements=[{"id": "R1"}, {"id": "R2"}],
                  facts=[{"id": "A1", "text": "使用 Python 与 SQL。"}])
        batch = [{"requirement_id": key, "status": "missing", "reason": "暂无证据", "citations": []}
                 for key in ("R1", "R2")]
        with self.assertRaisesRegex(ValueError, 'requirement_ids": \\["R1", "R2"\\]'):
            agent.assess_batch(run, batch)
        self.assertEqual(run.assessments, {})

    def test_reuse_does_not_call_rewrite(self):
        agent = self.agent([
            call("search_job_web", category="interview", keywords="数据开发 Spark"),
            call("read_resume"),
            call("search_job_web", category="requirements", keywords="数据开发 Spark"),
            call("propose_reuse", reason="有直接证据"), {"content": "建议复用，岗位来源 [S2]。"},
        ])
        run = Run(job="JD", resume="已经确认的现有简历")
        agent.execute(run, "评估简历")
        self.assertEqual(run.proposal["text"], run.resume)
        self.assertNotIn("propose_draft", [step["skill"] for step in run.trace])

    def test_unknown_citations_require_correction(self):
        agent = self.agent([
            call("search_job_web", category="interview", keywords="数据开发"),
            call("search_job_web", category="requirements", keywords="数据开发"),
            {"content": "查看虚构来源 [S99]。"}, {"content": "面经 [S1]；岗位要求 [S2]。"},
        ])
        self.assertNotIn("S99", agent.execute(Run(job="JD"), "研究岗位"))
        self.assertIn("删除未知来源", agent.model.history[-1][-1]["content"])

    def test_simulated_customer_visit_requires_the_original_qualifier(self):
        simulation = "在模拟客户现场跟岗，通过访谈识别需求。"
        run = Run(job="客户部署岗位", facts=[{"id": "A1", "text": simulation, "source": "合成档案"}])
        agent = self.agent([])
        with self.assertRaisesRegex(ValueError, "保留原始限定词"):
            agent.verify_claims(run, [{"text": "曾在客户现场跟岗，通过访谈识别需求。", "fact_ids": ["A1"]}])
        self.assertEqual(agent.verify_claims(run, [{"text": simulation, "fact_ids": ["A1"]}])[0]["text"],
                         simulation)

    def test_draft_rejects_new_numbers_and_unconfirmed_fact_ids(self):
        run = Run(job="JD", facts=[{"id": "A1", "text": "验证覆盖 13,951 条记录。", "source": "测试记录"}])
        agent = self.agent([{"content": "PASS"}])
        for claim in [{"text": "性能快 33%", "fact_ids": ["A1"]},
                      {"text": "验证覆盖 13951 条记录", "fact_ids": ["missing"]}]:
            with self.assertRaises(ValueError):
                agent.invoke(run, "propose_draft", {"claims": [claim]})
        agent.invoke(run, "propose_draft", {"claims": [{"text": "验证覆盖 13951 条记录", "fact_ids": ["A1"]}]})
        self.assertEqual(run.proposal["type"], "draft")

    def test_search_failure_remains_incomplete(self):
        agent = self.agent([call("search_job_web", category="interview", keywords="数据开发"),
                            {"content": "失败"}], limit=2)
        run = Run(job="JD")
        with patch.object(self.searcher, "search", side_effect=ProviderError("测试失败")):
            with self.assertRaises(ProviderError):
                agent.execute(run, "分析岗位")
        self.assertEqual(run.trace[0]["status"], "error")
        self.assertEqual(run.research, [])

    def test_greeting_verifies_personal_claims(self):
        agent = self.agent([{"content": "PASS"}])
        facts = [{"id": "A1", "text": "使用 Python 清洗示例订单。", "source": "验证记录"}]
        run = Run(job="数据开发，参与清洗与管道构建。", facts=facts)
        greeting = "您好，我对数据开发岗位很感兴趣，做过使用 Python 清洗订单的练习项目，希望能有机会进一步交流。"
        agent.invoke(run, "propose_greeting", {"channel": "boss", "text": greeting, "fact_ids": ["A1"]})
        self.assertEqual(run.greeting["channel"], "BOSS 直聘")
        self.assertEqual(run.greeting["evidence"], facts)

    def test_declining_clears_drafts_and_rejects_follow_on_proposals(self):
        agent = self.agent([])
        run = Run(job="JD", resume="原始简历", proposal={"type": "reuse"}, greeting={"text": "待确认"})
        self.assertFalse(agent.invoke(run, "ask_to_continue", {"question": "是否继续？"})["approved"])
        self.assertIsNone(run.proposal)
        self.assertIsNone(run.greeting)
        with self.assertRaisesRegex(ValueError, "只保留岗位研究"):
            agent.invoke(run, "propose_reuse", {"reason": "已有简历"})

    def test_declining_completes_saved_research_without_another_model_call(self):
        agent = self.agent([])
        agent.ask = lambda _: "NO"
        run = Run(job="数据开发岗位", matching_enabled=True,
                  requirements=[{"id": "R1", "title": "Flink", "kind": "required"}],
                  assessments={"R1": {"status": "missing"}},
                  research=[{"category": key, "sources": []} for key in ("interview", "requirements")])
        history = [call("ask_to_continue", question="没有 Flink 经历，是否继续？")]
        self.assertIn("保留岗位调研", agent.execute(run, "岗位分析", history))
        self.assertTrue(run.continue_denied)
        self.assertEqual(run.decision["type"], "research")
        self.assertEqual(agent.model.history, [])


class ProfileTests(unittest.TestCase):
    def test_import_idempotent_with_atomic_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Profile(Path(directory) / "data" / "profile.sqlite3")
            facts = read_facts(ROOT / "examples" / "facts.json")
            self.assertEqual(profile.list_facts(), [])
            self.assertEqual(profile.import_facts(facts), 1)
            self.assertEqual(profile.import_facts(facts), 0)
            self.assertEqual(profile.list_facts(), facts)
            batch = [{**facts[0], "id": "NEW"}, {**facts[0], "text": "冲突的事实"}]
            with self.assertRaisesRegex(ValueError, "此批次没有导入"):
                profile.import_facts(batch)
            self.assertEqual(profile.list_facts(), facts)


class ExportTests(unittest.TestCase):
    def test_reused_resume_and_greeting_only_written_after_confirmation(self):
        run = Run(job="JD", proposal={"type": "reuse", "text": "现有简历", "reason": "匹配"},
                  greeting={"channel": "BOSS 直聘", "text": "您好，希望进一步交流。", "evidence": []})
        with tempfile.TemporaryDirectory() as directory, patch("sys.stdout", new_callable=StringIO):
            path = Path(directory)
            with patch("builtins.input", return_value=""):
                confirm_export(path, run)
            self.assertEqual(list(path.iterdir()), [])
            with patch("builtins.input", return_value="YES"):
                confirm_export(path, run)
            self.assertEqual((path / "复用简历.txt").read_text(encoding="utf-8"), "现有简历\n")
            self.assertEqual((path / "招呼话术.txt").read_text(encoding="utf-8"), "您好，希望进一步交流。\n")


class CheckpointTests(unittest.TestCase):
    def test_local_truncation_retries_from_saved_facts_without_replaying_search(self):
        class TruncatedOnce(ScriptedModel):
            protocol = "ollama"
            name = "local-test"

            def reply(self, messages, tools=None):
                if not self.history:
                    self.history.append(messages)
                    raise ProviderResponseError("truncated", "模拟截断。")
                return super().reply(messages, tools)

        model = TruncatedOnce([{"content": "保留岗位调研 [S1]。"}])
        search = Searcher()
        agent = Agent(model, search, registry(Path("unused")), ask=None)
        run = Run("数据工程岗位", matching_enabled=True,
                  requirements=[{"id": "R1", "kind": "required"}],
                  assessments={"R1": {"status": "missing"}},
                  research=[{"category": "interview", "sources": [{"id": "S1", "title": "面经"}]},
                            {"category": "requirements", "sources": []}],
                  approved_gaps=["R1"], decision={"type": "research"})
        history = [{"role": "user", "content": "此前的完整会话"}]
        asked = call("ask_user", question="投递话术使用哪个渠道？")
        history.extend([asked, {"role": "tool", "tool_call_id": asked["tool_calls"][0]["id"],
                                "content": json.dumps({"reply": "BOSS 直聘", "user_provided": True})}])
        self.assertEqual(agent.execute(run, "只保留调研。", history), "保留岗位调研 [S1]。")
        self.assertEqual(history[0]["content"], "此前的完整会话")
        self.assertIn('"approved_gaps": ["R1"]', model.history[-1][1]["content"])
        self.assertIn("BOSS 直聘", model.history[-1][1]["content"])
        self.assertEqual(search.queries, [])

    def test_large_web_tool_results_shrink_only_in_local_model_history(self):
        history = []
        for index in range(4):
            selected = call("read_web_page", offset=index * 4500)
            call_id = f"page-{index}"
            selected["tool_calls"][0]["id"] = call_id
            history.extend([selected, {"role": "tool", "tool_call_id": call_id, "content": json.dumps(
                {"text": "页" * 4500, "offset": index * 4500, "next_offset": (index + 1) * 4500})}])
        pages = [json.loads(row["content"]) for row in Agent.model_history(history, compact_evidence=True)
                 if row["role"] == "tool"]
        self.assertEqual([len(item["text"]) for item in pages], [160, 160, 160, 1400])
        self.assertEqual(pages[-1]["next_offset"], 14900)
        self.assertEqual(len(json.loads(history[-1]["content"])["text"]), 4500)
        self.assertEqual(Agent.model_history(history), history)

    def test_local_evidence_context_preserves_quotes_and_full_saved_candidates(self):
        selected = call("find_evidence", requirement_id="R1")
        facts = [{"id": str(i), "text": f"档案原文 {i}", "source": "示例", "matched_terms": ["档案"]} for i in range(7)]
        history = [selected, {"role": "tool", "tool_call_id": selected["tool_calls"][0]["id"],
                              "content": json.dumps({"facts": facts})}]
        compact = Agent.model_history(history, compact_evidence=True)
        result = json.loads(compact[-1]["content"])["facts"]
        self.assertEqual([row["text"] for row in result], [row["text"] for row in facts[:4]])
        self.assertNotIn("matched_terms", result[0])
        self.assertEqual(json.loads(history[-1]["content"])["facts"], facts)

    def test_resume_skips_changed_pending_skill_and_preserves_its_call_reference(self):
        saved_call = call("search_job_web", category="interview", keywords="数据开发")
        result = {"content": "无新增结果。"}
        with tempfile.TemporaryDirectory() as directory, patch.object(Agent, "search") as search:
            agent = Agent(ScriptedModel([result]), Searcher(), registry(Path(directory)), ask=None)
            run = Run("数据开发", tool_versions={"search_job_web": "old-fingerprint"}, research=[
                {"category": "interview", "query": "job", "sources": []},
                {"category": "requirements", "query": "job", "sources": []}])
            history = [saved_call]
            self.assertEqual(agent.execute(run, "核对", history), result["content"])
            search.assert_not_called()
            self.assertEqual(history[1]["tool_call_id"], saved_call["tool_calls"][0]["id"])
            self.assertIn("契约已变更", json.loads(history[1]["content"])["error"])

    def test_resume_only_executes_unfinished_call_in_same_model_turn(self):
        job = "数据开发实习生，熟悉 Spark 和 Hive。"
        goal = "只做岗位研究"
        interviews = call("search_job_web", category="interview", keywords="数据开发 Spark")["tool_calls"][0]
        requirements = call("search_job_web", category="requirements", keywords="数据开发 Spark")["tool_calls"][0]
        interviews["id"], requirements["id"] = "interview-1", "requirements-1"
        model = ScriptedModel([{"tool_calls": [interviews, requirements]}])
        first_source = [{"title": "测试面经", "url": "https://example.org/interview", "excerpt": "模拟面经"}]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checkpoint = Checkpoint(root)
            skills = registry(root / "skills")
            run = Run(job)
            searcher = Searcher()
            agent = Agent(model, searcher, skills, ask=None)
            with checkpoint.locked(), patch.object(searcher, "search", side_effect=[first_source, ProviderError("临时错误")]):
                with self.assertRaisesRegex(ProviderError, "临时错误"):
                    agent.execute(run, goal, save=lambda history: checkpoint.write(run, goal, history))
            recovered, _, history, result = checkpoint.read()
            self.assertIsNone(result)
            self.assertEqual([item["category"] for item in recovered.research], ["interview"])
            self.assertEqual([step["status"] for step in recovered.trace], ["ok", "error"])
            next_model = ScriptedModel([{"content": "面经 [S1]；岗位要求 [S2]。"}])
            next_searcher = Searcher()
            next_agent = Agent(next_model, next_searcher, skills, ask=None)
            self.assertIn("[S2]", next_agent.execute(recovered, goal, messages=history))
            self.assertEqual(len(next_searcher.queries), 1)
            self.assertIn("岗位职责", next_searcher.queries[0])

    def test_task_lock_is_released_after_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = Checkpoint(Path(directory))
            with self.assertRaises(KeyboardInterrupt), checkpoint.locked():
                with self.assertRaisesRegex(ValueError, "已在另一处运行"), checkpoint.locked():
                    self.fail("并发续跑应受锁保护")
                raise KeyboardInterrupt
            with checkpoint.locked():
                checkpoint.write(Run("测试岗位"), "分析", [], "已完成")
            self.assertEqual(checkpoint.read()[-1], "已完成")


class IntakeTests(unittest.TestCase):
    def test_visible_html_keeps_job_and_ignores_script(self):
        parser = VisibleText()
        parser.feed("<nav>导航</nav><h1>大数据开发</h1><script>脚本内容</script><p>任职要求 Spark SQL</p>")
        self.assertEqual(parser.extract(), "大数据开发\n任职要求 Spark SQL")

    def test_private_link_is_rejected(self):
        with self.assertRaises(ValueError):
            public_url("http://127.0.0.1/job")

    def test_image_payload_and_auto_tool_choice(self):
        responses = [{"choices": [{"message": {"content": "岗位描述"}}]},
                     {"choices": [{"message": {"content": "不调用"}}]}]
        model = ChatModel("https://api.example.org/v1", "test", "demo")
        with tempfile.TemporaryDirectory() as directory, patch("jd_agent.providers.provider_json", side_effect=responses) as request:
            photo = Path(directory) / "job.png"
            photo.write_bytes(b"unit-test-only")
            self.assertEqual(model.read_image(photo), "岗位描述")
            self.assertTrue(request.call_args.args[2]["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
            model.reply([], [registry(Path(directory))["read_resume"].definition()])
            self.assertEqual(request.call_args.args[2]["tool_choice"], "auto")


class FreeProviderTests(unittest.TestCase):
    def test_nonretryable_429s_and_response_termination_are_classified(self):
        for code, kind in [("1113", "billing"), ("1308", "quota")]:
            with self.subTest(code=code), patch("jd_agent.providers.provider_json", side_effect=ProviderHttpError(
                    "open.bigmodel.cn", 429, code)) as request:
                with self.assertRaises(ProviderHttpError) as error:
                    FreeGlm("key").reply([])
                self.assertEqual(error.exception.kind, kind)
                request.assert_called_once()
        for finish, message, kind in [("length", {"content": "部分内容"}, "truncated"),
                                      ("content_filter", {"content": ""}, "filtered"),
                                      ("stop", {"content": " "}, "empty"),
                                      ("tool_calls", {"tool_calls": [{"id": "1", "function": {
                                          "name": "read_resume", "arguments": "{"}}]}, "invalid_tool_calls")]:
            response = {"choices": [{"finish_reason": finish, "message": message}]}
            with self.subTest(kind=kind), patch("jd_agent.providers.provider_json", return_value=response):
                with self.assertRaises(ProviderResponseError) as error:
                    FreeGlm("key").reply([], [])
                self.assertEqual(error.exception.kind, kind)

    def test_budget_stops_retry_before_sleep(self):
        busy = ProviderHttpError("open.bigmodel.cn", 429, "1302")
        with provider_budget(1), patch("jd_agent.providers.provider_json", side_effect=busy) as request, \
                patch("jd_agent.providers.time.sleep") as sleeper:
            with self.assertRaises(ProviderDeadlineError):
                FreeGlm("key").reply([])
            request.assert_called_once()
            sleeper.assert_not_called()

    def test_cross_provider_history_keeps_tool_ids_and_excludes_foreign_reasoning(self):
        calls = call("read_resume")["tool_calls"]
        stored = [{"role": "assistant", "content": None, "tool_calls": calls, "reasoning_content": "测试字段",
                   "_model": ["glm", FreeGlm.text_name]},
                  {"role": "tool", "tool_call_id": calls[0]["id"], "content": "已保存结果"}]
        response = {"choices": [{"finish_reason": "stop", "message": {"content": "接续完成"}}]}
        with patch("jd_agent.providers.provider_json", return_value=response) as request:
            LocalOllama().reply(stored)
        url, key, payload = request.call_args.args
        self.assertEqual(url, "http://127.0.0.1:11434/v1/chat/completions")
        self.assertIsNone(key)
        self.assertNotIn("reasoning_content", payload["messages"][0])
        self.assertNotIn("_model", payload["messages"][0])
        self.assertEqual(payload["messages"][0]["tool_calls"], calls)
        self.assertEqual(payload["messages"][1], stored[1])
        self.assertIn("reasoning_content", FreeGlm("key").wire_history(stored)[0])

    def test_local_tools_decode_json_containers_using_their_declared_types(self):
        tool = registry(Path("unused"))["jd_analyze"]
        entry = {"kind": "required", "title": "验证 [1]", "keywords": '["SQL"]', "segment_ids": "[\"J1\"]"}
        response = {"choices": [{"finish_reason": "tool_calls", "message": {
            "tool_calls": call("jd_analyze", requirements=json.dumps([entry]))["tool_calls"],
        }}]}
        with patch("jd_agent.providers.provider_json", return_value=response):
            message = LocalOllama().reply([{"role": "user", "content": "测试"}], [tool.definition()])
        arguments = json.loads(message["tool_calls"][0]["function"]["arguments"])
        self.assertEqual(arguments["requirements"], [{**entry, "keywords": ["SQL"], "segment_ids": ["J1"]}])
        tool.validate(arguments)
        schema = tool.parameters["requirements"]
        missing_closing_bracket = json.dumps([entry])[:-1]
        self.assertEqual(LocalOllama.decode_container(missing_closing_bracket, schema), arguments["requirements"])
        broken_object = '[{"kind": "required"'
        self.assertEqual(LocalOllama.decode_container(broken_object, schema), broken_object)

    def test_local_batch_tool_alias_uses_registered_contract(self):
        tool = registry(Path("unused"))["assess_evidence_batch"]
        arguments = [{"requirement_id": "R1", "status": "missing", "reason": "缺少事实", "citations": []}]
        response = {"choices": [{"finish_reason": "tool_calls", "message": {
            "tool_calls": call("evidence_assess_batch", assessments=json.dumps(arguments))["tool_calls"],
        }}]}
        with patch("jd_agent.providers.provider_json", return_value=response):
            message = LocalOllama().reply([{"role": "user", "content": "测试"}], [tool.definition()])
        function = message["tool_calls"][0]["function"]
        self.assertEqual(function["name"], tool.name)
        self.assertEqual(json.loads(function["arguments"]), {"assessments": arguments})
        tool.validate(json.loads(function["arguments"]))

    def test_busy_text_model_switches_once_with_the_same_tool_history(self):
        busy = ProviderHttpError("open.bigmodel.cn", 429, "1305")
        reply = {"tool_calls": [{"id": "b1", "function": {"name": "read_resume", "arguments": "{}"}}]}
        response = {"choices": [{"message": reply}]}
        messages = [{"role": "tool", "tool_call_id": "a1", "content": "saved result"}]
        tools = [{"type": "function", "function": {"name": "read_resume"}}]
        with patch("jd_agent.providers.provider_json", side_effect=[busy, response, response]) as request:
            model = FreeGlm("key")
            self.assertEqual(model.reply(messages, tools), reply)
            self.assertEqual(model.reply(messages, tools), reply)
        primary, fallback, followup = [call.args[2] for call in request.call_args_list]
        self.assertEqual(primary["model"], FreeGlm.text_name)
        self.assertEqual(fallback, {**primary, "model": FreeGlm.backup_text_name})
        self.assertEqual(followup, fallback)

    def test_backup_does_not_cycle_and_vision_does_not_switch(self):
        busy = ProviderHttpError("open.bigmodel.cn", 429, "1305")
        for vision in (False, True):
            with self.subTest(vision=vision), patch("jd_agent.providers.provider_json", side_effect=busy) as request, \
                    patch("jd_agent.providers.time.sleep"):
                with self.assertRaises(ProviderHttpError):
                    FreeGlm("key", vision=vision).reply([])
                names = [call.args[2]["model"] for call in request.call_args_list]
                expected = [FreeGlm.vision_name] * 4 if vision else [FreeGlm.text_name] + [FreeGlm.backup_text_name] * 4
                self.assertEqual(names, expected)

    def test_domestic_free_model_retries_temporary_rate_limit(self):
        limited = ProviderHttpError("open.bigmodel.cn", 429, "1302")
        response = {"choices": [{"message": {"content": "连通"}}]}
        with patch("jd_agent.providers.provider_json", side_effect=[limited, response]) as request, patch("jd_agent.providers.time.sleep") as sleep:
            self.assertEqual(FreeGlm("key").reply([])["content"], "连通")
            self.assertEqual(request.call_count, 2)
            self.assertEqual(request.call_args_list[0].args[2], request.call_args_list[1].args[2])
            sleep.assert_called_once_with(3)

    def test_domestic_models_are_fixed_and_vision_uses_raw_base64(self):
        response = {"choices": [{"message": {"content": "岗位描述"}}]}
        with tempfile.TemporaryDirectory() as directory, patch("jd_agent.providers.provider_json", return_value=response) as request:
            tools = [registry(Path(directory))["read_resume"].definition()]
            FreeGlm("key").reply([], tools)
            url, _, payload = request.call_args.args
            self.assertEqual(url, "https://open.bigmodel.cn/api/paas/v4/chat/completions")
            self.assertEqual(payload["model"], "glm-4.7-flash")
            self.assertEqual(payload["tool_choice"], "auto")
            photo = Path(directory) / "job.png"
            photo.write_bytes(b"image-placeholder")
            FreeGlm("key", vision=True).read_image(photo)
            payload = request.call_args.args[2]
            self.assertEqual(payload["model"], "glm-4.6v-flash")
            image = payload["messages"][0]["content"][1]["image_url"]["url"]
            self.assertEqual(base64.b64decode(image, validate=True), b"image-placeholder")

    def usage(self, **changes):
        return {"account": {"current_plan": "Researcher", "plan_limit": 1000, "plan_usage": 999,
                            "paygo_limit": None, "paygo_usage": 0, **changes},
                "key": {"limit": None, "usage": 0}}

    def test_free_basic_search_checks_usage_before_sending_query(self):
        with patch("jd_agent.providers.provider_json", side_effect=[self.usage(), {"results": []}]) as request:
            self.assertEqual(TavilySearch("key").search("测试岗位 面经"), [])
            self.assertEqual(request.call_args_list[0].args, ("https://api.tavily.com/usage", "key"))
            payload = request.call_args_list[1].args[2]
            self.assertEqual(payload["search_depth"], "basic")
            self.assertIs(payload["auto_parameters"], False)

    def test_paid_unknown_and_exhausted_plans_never_send_search(self):
        for usage in [self.usage(current_plan="Project"), self.usage(paygo_limit=100),
                      self.usage(plan_usage=1000), {"account": {}}]:
            with self.subTest(usage=usage), patch("jd_agent.providers.provider_json", return_value=usage) as request:
                with self.assertRaises(ProviderError):
                    TavilySearch("key").search("测试岗位 面经")
                self.assertEqual(request.call_count, 1)
                self.assertTrue(request.call_args.args[0].endswith("/usage"))
