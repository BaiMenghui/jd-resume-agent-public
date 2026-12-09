import { publicSource } from "./draft.js";

export const taskStatuses = {
  running: "调研中", paused: "已暂停", question: "等待回复", complete: "已完成", archived: "历史报告",
};
const assessmentLabels = { direct: "直接证据", related: "相关经历", missing: "证据缺口", review: "待复核" };
const requirementLabels = { required: "硬性要求", preferred: "加分项", duty: "岗位职责", inferred: "推断要求" };
const researchLabels = { not_started: "待检索", failed: "检索失败", empty: "未找到来源", available: "已保留来源" };
const decisionLabels = { reuse: "建议复用原简历", draft: "候选定向稿", research: "仅保留岗位调研" };

const get = (id) => document.getElementById(id);

function el(tag, className, ...children) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  item.append(...children);
  return item;
}

function button(label, action, className = "") {
  const item = el("button", className, label);
  item.type = "button";
  item.addEventListener("click", action);
  return item;
}

function status(item, message = "", error = false) {
  item.textContent = message;
  item.dataset.error = error;
}

function liveStatus() {
  const item = el("p", "status");
  item.setAttribute("role", "status");
  return item;
}

function details(label, ...contents) {
  return el("details", "task-detail", el("summary", "", label), ...contents);
}

function link(title, url) {
  const source = publicSource(url);
  if (!source) return el("span", "", title);
  const item = el("a", "", title);
  item.href = source;
  item.target = "_blank";
  item.rel = "noopener noreferrer";
  return item;
}

function factView(fact) {
  const shown = fact.quote || fact.text || "";
  const item = el("div", "task-fact", el("p", "", shown),
    el("small", "", [fact.fact_id || fact.id, fact.source].filter(Boolean).join(" · ")));
  if (fact.fact_text && fact.fact_text !== shown) item.append(details("完整事实", el("p", "", fact.fact_text)));
  return item;
}

function taskEvidence(task) {
  if (!task.requirements?.length) return [el("p", "hint", "当前任务尚未登记岗位要求。")];
  return task.requirements.map((requirement) => {
    const match = task.assessments?.[requirement.id];
    const summary = `${requirement.id} · ${requirement.title} · ${assessmentLabels[match?.status] || "待评估"}`;
    const item = details(summary, el("p", "hint", requirementLabels[requirement.kind] || requirement.kind),
      el("blockquote", "", requirement.quote), el("p", "", match?.reason || "尚未评估个人证据。"),
      ...(match?.citations || []).map(factView));
    item.id = "task-requirement-" + requirement.id;
    return item;
  });
}

function taskSources(task) {
  const sections = [];
  if (task.job_capture?.source_url) sections.push(el("p", "source-link",
    link("查看原始岗位网页", task.job_capture.source_url)));
  for (const [category, label] of [["requirements", "岗位要求"], ["interview", "面试经验"]]) {
    const result = task.research_status?.[category];
    const group = el("div", "research-topic", el("h3", "", label),
      el("p", "hint", researchLabels[result?.status] || "待检索"));
    if (result?.error) group.append(el("p", "status", result.error));
    const entries = (task.research || []).filter((entry) => entry.category === category);
    for (const entry of entries) {
      const rows = entry.sources.map((source) => el("li", "",
        link(`[${source.id}] ${source.title}`, source.url),
        ...(source.excerpt ? [el("small", "", source.excerpt)] : [])));
      group.append(el("p", "hint", entry.query), rows.length ? el("ul", "source-list", ...rows) :
        el("p", "hint", "本次检索未返回来源。"));
    }
    sections.push(group);
  }
  if (task.result) sections.push(details("查看调研结论", el("pre", "", task.result)));
  return sections;
}

function taskAction(task, resume) {
  const heading = el("p", "task-state", taskStatuses[task.status] || task.status);
  if (!["paused", "question"].includes(task.status)) return [heading];
  const form = el("form", "task-action stack");
  const actions = el("div", "task-buttons");
  const feedback = liveStatus();
  const question = task.question;
  let busy = false;

  async function send(answer) {
    if (busy) return;
    busy = true;
    const controls = [...form.querySelectorAll("button,textarea")];
    controls.forEach((control) => { control.disabled = true; });
    status(feedback, "正在继续原任务…");
    try {
      await resume(task.id, question ? { question_id: question.id, answer } : {});
      status(feedback, "已提交，正在读取任务状态。");
    } catch (error) { status(feedback, error.message, true); }
    finally {
      busy = false;
      controls.forEach((control) => { control.disabled = false; });
    }
  }

  if (task.pause_reason) form.append(el("p", "hint", task.pause_reason));
  if (question?.confirmation) {
    form.append(el("p", "", question.text));
    if (question.gaps?.length) form.append(el("ul", "", ...question.gaps.map(
      ({ id, title }) => el("li", "", `${id} · ${title}`))));
    actions.append(button("仅保留调研", () => send("NO")), button("继续生成", () => send("YES"), "primary"));
  } else if (question) {
    const answer = el("textarea");
    answer.id = "task-answer";
    answer.rows = 3;
    answer.maxLength = 2000;
    answer.required = true;
    const label = el("label", "", question.text);
    label.htmlFor = answer.id;
    const submit = el("button", "primary", "提交回复");
    form.append(label, answer);
    actions.append(submit);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (answer.value.trim()) send(answer.value.trim());
      else status(feedback, "请填写回复。", true);
    });
  } else {
    actions.append(button("继续任务", () => send(), "primary"));
  }
  form.append(actions, feedback);
  return [heading, form];
}

function materialDownloads(task, download) {
  const feedback = liveStatus();
  return [
    ...[["original", "下载原简历 Word"], ["research", "下载岗位调研"]].map(([kind, label]) => {
      const material = task.materials?.[kind];
      const control = button(label, async () => {
        control.disabled = true;
        status(feedback, "正在准备下载…");
        try {
          await download(task.id, kind, {});
          status(feedback, "已发起下载。");
        } catch (error) { status(feedback, error.message, true); }
        finally { control.disabled = false; }
      });
      control.disabled = material?.status !== "available";
      return el("div", "download-line", control, el("p", "hint", material?.reason || "暂未生成。"));
    }),
    feedback,
  ];
}

function choice(text) {
  const input = el("input");
  input.type = "checkbox";
  return { input, label: el("label", "choice", input, text) };
}

function requirementRefs(task, claim) {
  const factIds = new Set(claim.evidence.map((fact) => fact.id));
  const rows = (task.requirements || []).filter((item) => claim.requirement_ids
    ? claim.requirement_ids.includes(item.id)
    : task.assessments?.[item.id]?.citations?.some((citation) => factIds.has(citation.fact_id)));
  return rows.map((row) => el("p", "hint", `${row.id} · ${row.title}`));
}

function review(task, download, onStale) {
  const { proposal, greeting, decision } = task;
  const application = task.materials?.application;
  const version = application?.status === "review" ? application.version : "";
  const area = get("task-review");
  area.replaceChildren();
  if (decisionLabels[decision?.type]) area.append(el("p", "task-state", decisionLabels[decision.type]),
    ...(decision.reason ? [el("p", "hint", decision.reason)] : []));
  if (!version || (!proposal && !greeting)) {
    area.append(el("p", "hint", application?.reason || "暂无可审阅的投递材料。"));
    return;
  }
  const form = el("form", "stack review-form");
  const reuse = proposal?.type === "reuse" ? choice("采纳复用建议") : null;
  const greet = greeting ? choice(`采纳${greeting.channel}招呼话术`) : null;
  const confirm = choice("我已核对所选投递材料");
  const submit = el("button", "primary", "复核并下载 ZIP");
  const feedback = liveStatus();
  let stale = false;
  let busy = false;
  const claims = [];

  if (proposal) {
    form.append(details("对照原简历", el("pre", "", task.resume || "本次未提供原简历。")));
    if (task.diff?.length) {
      form.append(details("查看原简历与候选的行差异", ...task.diff.map(
        ([kind, line]) => el("pre", `diff-line ${["add", "remove", "same"].includes(kind) ? kind : ""}`, line))));
    }
    if (reuse) form.append(reuse.label, el("pre", "candidate", proposal.text));
    else if (proposal.type === "draft") for (const [index, claim] of proposal.claims.entries()) {
      const selected = choice(`采纳条目 ${index + 1}`);
      const edit = el("textarea");
      edit.setAttribute("aria-label", `改写条目 ${index + 1}`);
      edit.value = claim.text;
      edit.maxLength = 400;
      edit.rows = 3;
      const citations = details("修改依据与事实出处", el("p", "", claim.reason || ""),
        ...claim.evidence.map(factView), ...requirementRefs(task, claim));
      form.append(el("div", "candidate stack", selected.label, edit, citations));
      claims.push({ index, selected, edit });
    }
  }
  if (greet) form.append(el("div", "candidate stack", greet.label, el("p", "", greeting.text),
    ...(greeting.evidence?.length ? [details("话术事实出处", ...greeting.evidence.map(factView))] : [])));
  form.append(confirm.label, submit, feedback);
  form.addEventListener("input", (event) => {
    if (event.target !== confirm.input) confirm.input.checked = false;
    else if (confirm.input.checked && !stale) status(get("task-review-notice"));
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || stale) return;
    if (!confirm.input.checked) {
      status(feedback, "请重新核对并确认所选内容。", true);
      confirm.input.focus();
      return;
    }
    const selected = claims.filter((entry) => entry.selected.input.checked).map(
      ({ index, edit }) => ({ index, text: edit.value.trim() }));
    const body = { confirmed: true, version };
    if (reuse?.input.checked) body.reuse = true;
    if (greet?.input.checked) body.greeting = true;
    if (selected.length) body.claims = selected;
    if (!body.reuse && !body.greeting && !body.claims || selected.some((entry) => !entry.text)) {
      status(feedback, "请选择至少一项材料，勾选的简历条目需填写正文。", true);
      return;
    }
    busy = true;
    const controls = [...form.querySelectorAll("button,input,textarea")];
    controls.forEach((control) => { control.disabled = true; });
    status(feedback, "正在复核并准备下载…");
    try {
      await download(task.id, "application", body);
      status(feedback, "已发起投递材料下载。");
    } catch (error) {
      if (error.status === 409) {
        stale = true;
        confirm.input.checked = false;
        await onStale(task.id);
      } else status(feedback, error.message, true);
    } finally {
      busy = false;
      controls.forEach((control) => { control.disabled = stale; });
    }
  });
  area.append(form);
}

export function createTaskView({ resume, download, refresh }) {
  let current;
  let keys = {};

  function update(name, area, value, children) {
    const key = JSON.stringify(value);
    if (keys[name] === key) return;
    keys[name] = key;
    const target = get(area);
    const open = [...target.querySelectorAll("details[open][id]")].map((row) => row.id);
    target.replaceChildren(...children());
    for (const id of open) if (get(id)) get(id).open = true;
  }

  async function staleReview(id) {
    if (current?.id !== id) return;
    status(get("task-review-notice"), "先前的确认已取消，正在刷新候选，请重新审阅。", true);
    delete keys.review;
    await refresh();
  }

  function render(task) {
    if (current?.id === task.id && current.materials?.application?.version &&
        current.materials.application.version !== task.materials?.application?.version) {
      status(get("task-review-notice"), "已更新候选材料。请重新勾选并核对当前版本。");
      get("task-review-section").open = true;
    }
    current = task;
    update("action", "task-action", [task.status, task.question, task.pause_reason], () => taskAction(task, resume));
    update("materials", "task-materials", [task.materials?.original, task.materials?.research],
      () => materialDownloads(task, download));
    update("sources", "task-sources", [task.job_capture, task.research, task.research_status, task.result],
      () => taskSources(task));
    update("evidence", "task-evidence", [task.requirements, task.assessments], () => taskEvidence(task));
    const key = JSON.stringify([task.materials?.application, task.decision]);
    if (keys.review !== key) {
      keys.review = key;
      review(task, download, staleReview);
    }
  }

  return {
    render,
    clear() {
      current = undefined;
      keys = {};
      status(get("task-review-notice"));
      get("task-review-section").open = false;
      for (const id of ["task-action", "task-materials", "task-sources", "task-evidence", "task-review"]) {
        get(id).replaceChildren();
      }
    },
  };
}
