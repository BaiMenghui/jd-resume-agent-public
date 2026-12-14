"""Credential-free, extractive comparison for a fresh task."""
import re

from .agent import Agent, PLANNED_OR_UNDONE
from .matching import canonical, job_segments, rank_candidates
from .providers import ProviderError


class LocalMatch(Agent):
    def __init__(self, ask):
        super().__init__(None, None, {}, ask)

    def verify_claims(self, run, claims, greeting=False):
        facts = {fact["id"]: fact["text"] for fact in run.facts}
        if greeting or any(claim["text"] not in [facts.get(key) for key in claim["fact_ids"]]
                           for claim in claims):
            raise ValueError("本地匹配仅支持勾选已确认的事实原文。改写后需要模型复核。")
        return super().verify_claims(run, claims)

    def execute(self, run, goal, messages=None, save=None):
        if messages or run.model_session or run.requirements or run.proposal or run.continue_denied:
            raise ProviderError("此任务已进入模型流程。请恢复原模型配置续跑，或新建任务使用本地匹配。")
        run.model_session = {"protocol": "local", "model": "本地关键词匹配"}
        lines = [{"id": f"L{i}", "text": line.strip(), "source": f"原简历第 {i} 行（待本人复核）"}
                 for i, line in enumerate(run.resume.splitlines(), 1) if len(line.strip()) >= 3]
        chosen = {}
        omitted = False
        for start, end in job_segments(run.job).values():
            text = run.job[start:end].strip()
            if len(canonical(text)) < 3 or text.rstrip("：:") in {"工作职责", "岗位职责", "任职要求", "任职资格", "岗位要求"}:
                continue
            if len(run.requirements) == 32:
                omitted = True
                break
            if len(text) > 400:
                omitted = True
                text = text[:400]
            if len(canonical(text)) < 3:
                continue
            kind = "preferred" if re.search("优先|加分", text) else "inferred"
            item = {"kind": kind, "title": text[:100], "quote": text, "keywords": []}
            req = self.analyze(run, [item])["requirements"][0]
            key = req["id"]
            if key in run.assessments:
                continue
            facts = self.evidence(run, requirement_id=key)["facts"]
            hits = rank_candidates(req, lines)
            citations = [{"fact_id": f["id"], "quote": f["text"][:400], "source": f["source"],
                          "fact_text": f["text"]} for f in (facts[:2] + hits[:2])]
            row = {"status": "review" if citations else "missing", "label": "待复核" if citations else "未找到关键词",
                   "reason": "仅有关键词重合，请核对原文。" if citations else "未找到对应原文，请补充或手动核对。",
                   "citations": citations}
            run.assessments[key] = row
            for fact in facts[:2]:
                body = fact["text"]
                if (len(body) > 400 or "\n" in body or PLANNED_OR_UNDONE.search(body)
                        or len(canonical(body)) < 3 or canonical(body) in canonical(run.resume)):
                    continue
                if len(chosen) < 18:
                    chosen.setdefault(body, {"text": body, "fact_ids": [fact["id"]], "requirement_ids": [key],
                                             "reason": "已确认档案原文与 JD 有关键词重合，请审核后选用。"})
        summary = "本地关键词匹配，未调用大模型或联网调研。请逐项核对 JD 与经历，匹配结果仅供参考。"
        if omitted:
            summary += "部分长句或超出 32 项的内容未参与对照，请查看完整 JD。"
        if chosen:
            self.draft(run, list(chosen.values()))
            run.decision["reason"] = "仅列出档案原文供勾选，未判断是否满足硬性要求。"
        else:
            self.finish_research(run, "可下载对照报告。上传简历可导出原文 Word，确认档案后可新建任务筛选原文。")
        return summary
