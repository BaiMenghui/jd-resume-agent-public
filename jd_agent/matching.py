import re
import unicodedata


REQUIREMENT_KINDS = {"required": "硬性要求", "preferred": "加分项", "duty": "岗位职责", "inferred": "推断要求"}
MATCH_STATUSES = {"direct": "直接证据", "related": "相关经历", "missing": "暂无直接证据", "review": "待复核"}
TERM_PATTERN = re.compile(r"[a-z0-9+#.]+|[\u3400-\u9fff]+")
GENERIC_TERMS = {"使用", "参与", "负责", "要求", "熟悉", "掌握", "了解", "完成", "开展", "开发", "构建", "任务", "实习"}


def clean_line(value, field, maximum):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= maximum:
        raise ValueError(f"{field} 需要 1–{maximum} 字。")
    return " ".join(value.split())


def canonical(value):
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def source_quote(value, source, field):
    quote = clean_line(value, field, 400)
    if len(canonical(quote)) < 3 or canonical(quote) not in canonical(source):
        raise ValueError(f"{field} 必须连续引用提供的原文，避免拼接或补写。")
    return quote


def job_segments(job):
    segments = []
    for match in re.finditer(r"[^\n。！？；!?;]+[。！？；!?;]?", job):
        if match.group().strip():
            segments.append((match.start(), match.end()))
    return {f"J{index}": span for index, span in enumerate(segments, 1)}


def normalize_requirements(items, job, existing):
    if not 0 < len(items) <= 16:
        raise ValueError("每次提交 1–16 项岗位要求。")
    known = {canonical(item["quote"]): item for item in existing}
    additions = []
    resolved = []
    segments = job_segments(job)
    base_fields = {"kind", "title", "keywords"}
    for item in items:
        if (not isinstance(item, dict) or not base_fields <= item.keys()
                or item.keys() - base_fields - {"quote", "segment_ids"}
                or not item.keys() & {"quote", "segment_ids"}):
            raise ValueError("每项要求需提供 kind、title、keywords，以及 segment_ids 或 JD 原文引用。")
        kind = item["kind"]
        if not isinstance(kind, str) or kind not in REQUIREMENT_KINDS:
            raise ValueError("岗位要求类型无效。")
        title = clean_line(item["title"], "要求描述", 150)
        ids = item.get("segment_ids")
        if "segment_ids" in item:
            if (not isinstance(ids, list) or not 1 <= len(ids) <= 5
                    or any(not isinstance(key, str) or key not in segments for key in ids)):
                available = "、".join(segments) if len(segments) <= 12 else f"J1 至 J{len(segments)}"
                raise ValueError(f"请选择 1–5 个有效的 JD 句段编号。本任务可用编号：{available or '无'}。"
                                 "请调用 read_jd_segments 核对，或提供该要求的连续原文引文。")
            indexes = [int(key[1:]) for key in ids]
            if indexes != list(range(indexes[0], indexes[0] + len(ids))):
                raise ValueError(f"JD 句段须按原文顺序连续选择，收到 {', '.join(ids)}。"
                                 "请把不连续的内容拆成独立要求，每项只选一个 J 编号后再提交。")
            quote = source_quote(job[segments[ids[0]][0]:segments[ids[-1]][1]], job, "JD 引文")
        else:
            quote = source_quote(item.get("quote"), job, "JD 引文")
        keywords = item["keywords"]
        if not isinstance(keywords, list) or len(keywords) > 8:
            raise ValueError("每项要求最多声明 8 个关键词。")
        keywords = [clean_line(term, "关键词", 50) for term in keywords]
        key = canonical(quote)
        if key not in known:
            if len(known) >= 32:
                raise ValueError("每次任务最多保留 32 项岗位要求。")
            requirement = {"id": f"R{len(known) + 1}", "kind": kind, "title": title,
                           "quote": quote, "keywords": keywords}
            if ids is not None:
                requirement["segment_ids"] = ids
            known[key] = requirement
            additions.append(requirement)
        if known[key] not in resolved:
            resolved.append(known[key])
    return additions, resolved


def terms(value):
    return TERM_PATTERN.findall(unicodedata.normalize("NFKC", value).casefold())


def rank_candidates(requirement, facts, extra_keywords=""):
    explicit = set(terms(" ".join([*requirement["keywords"], extra_keywords])))
    inferred = set(terms(requirement["title"] + " " + requirement["quote"])) - explicit
    query_terms = (explicit | inferred) - GENERIC_TERMS
    han_terms = [term for term in query_terms if "\u3400" <= term[0] <= "\u9fff"]
    fragments = {term[index:index + 2] for term in han_terms for index in range(len(term) - 1)} - GENERIC_TERMS
    ranked = []
    for fact in facts:
        tokens = set(terms(fact["text"]))
        source = canonical(fact["text"])
        matched = {term for term in query_terms if term in tokens or (term in han_terms and len(term) >= 2 and term in source)}
        matched_fragments = {fragment for fragment in fragments if fragment in source}
        if not matched and not matched_fragments:
            continue
        score = 4 * len(explicit & matched) + 2 * len(inferred & matched) + min(len(matched_fragments), 4)
        ranked.append((score, {**fact, "matched_terms": sorted(matched or matched_fragments)}))
    ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
    return [item for _, item in ranked[:8]]
