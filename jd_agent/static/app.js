"use strict";

const byId = (id) => document.getElementById(id);
const statuses = {
  running: "调研中",
  paused: "已暂停",
  question: "等待回复",
  complete: "调研完成",
  archived: "历史报告",
};
const labels = {direct: "直接证据", related: "相关经历", missing: "证据缺口", review: "待复核"};
const kinds = {required: "硬性要求", preferred: "加分项", duty: "岗位职责", inferred: "推断要求"};
const decisions = {reuse: "建议复用", draft: "候选定向稿", research: "仅保留岗位研究"};
const researchLabels = {not_started: "未检索", failed: "检索失败", empty: "未找到来源", available: "已保留来源"};
const jobForm = byId("job-form");
const jobText = byId("job-text");
const resumeText = byId("resume-text");
const taskPath = (id) => "/api/tasks/" + encodeURIComponent(id);
const resumeFile = byId("resume-file");
const startButton = byId("start");
const inputBusy = {job: false, resume: false, submit: false};
const emptyPanels = ["requirements", "sources", "material-downloads", "review-content"].map((id) =>
  [id, byId(id).firstElementChild.cloneNode(true)]);
let currentTask = null;
let displayedTask = null;
let loadVersion = 0;
let pollTimer;
let filter = "";
let previousView;
let previewSource = "";
let resumeName = "";
let reviewView;
const pendingExports = new Set();

function node(tag, className, ...children) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.append(...children);
  return element;
}

function button(label, className, action) {
  const element = node("button", className, label);
  element.type = "button";
  element.addEventListener("click", action);
  return element;
}

function feedback(element, message = "", error = false) {
  element.textContent = message;
  element.classList.toggle("error", error);
}

function syncInputControls() {
  byId("preview-button").disabled = inputBusy.job || inputBusy.submit;
  jobForm.querySelector(".source-group").disabled = inputBusy.job;
  byId("upload-resume").disabled = inputBusy.resume || inputBusy.submit;
  startButton.disabled = inputBusy.job || inputBusy.resume || inputBusy.submit;
}

function changeWorkspace() {
  clearTimeout(pollTimer);
  loadVersion += 1;
  for (const key of Object.keys(inputBusy)) inputBusy[key] = false;
  syncInputControls();
  return loadVersion;
}

async function request(path, data, binary = false) {
  const options = data === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(data),
  };
  const response = await fetch(path, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw Object.assign(new Error(error.error || `请求失败（${response.status}），请重试。`),
      {status: response.status});
  }
  return binary ? response : response.json();
}

async function downloadResponse(response, fallback) {
  const disposition = response.headers.get("Content-Disposition") || "";
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  let filename = disposition.match(/filename="([^"]+)"/i)?.[1]
    || disposition.match(/filename=([^;\s]+)/i)?.[1] || fallback;
  if (encoded) {
    try { filename = decodeURIComponent(encoded); } catch { /* Keep the fallback filename. */ }
  }
  const url = URL.createObjectURL(await response.blob());
  const download = node("a");
  download.href = url;
  download.download = filename;
  download.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function step(id, scroll = false) {
  for (const link of document.querySelectorAll(".workflow a")) {
    if (link.hash === "#" + id) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  }
  if (scroll) byId(id).scrollIntoView({block: "start"});
}

for (const link of document.querySelectorAll(".workflow a")) {
  link.addEventListener("click", () => step(link.hash.slice(1)));
}

function sourceMode() {
  const mode = jobForm.elements.source.value;
  byId("url-source").hidden = mode !== "url";
  byId("image-source").hidden = mode !== "image";
  byId("preview-button").hidden = mode === "text";
  byId("job-label").firstChild.textContent = mode === "text" ? "JD 内容 " : "核对 JD 内容 ";
  jobText.placeholder = mode === "text"
    ? "粘贴公司、岗位标题、岗位职责和任职要求。"
    : "读取后可在这里核对或修正识别内容。";
}

jobForm.querySelector(".source-group").addEventListener("change", () => {
  sourceMode();
  feedback(byId("input-feedback"));
});
byId("job-url").addEventListener("input", () => { previewSource = ""; });
byId("job-image").addEventListener("change", () => { previewSource = ""; });

function fileData(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => resolve(reader.result.split(",")[1]));
    reader.addEventListener("error", () => reject(new Error("无法读取所选文件。")));
    reader.readAsDataURL(file);
  });
}

byId("preview-button").addEventListener("click", async () => {
  const output = byId("input-feedback");
  const source = jobForm.elements.source.value;
  const originalJob = jobText.value;
  const version = loadVersion;
  inputBusy.job = true;
  syncInputControls();
  feedback(output, "正在读取 JD…");
  try {
    const data = {source};
    if (source === "url") {
      const url = byId("job-url");
      if (!url.value.trim() || !url.checkValidity()) throw new Error("请输入有效的公开岗位链接。");
      data.url = url.value.trim();
    } else {
      const file = byId("job-image").files[0];
      if (!file || !file.size || file.size > 8_000_000) throw new Error("请选择不超过 8 MB 的岗位截图。");
      data.suffix = file.name.slice(file.name.lastIndexOf("."));
      data.image = await fileData(file);
    }
    if (version !== loadVersion) return;
    const {job} = await request("/api/preview", data);
    if (version !== loadVersion) return;
    if (jobText.value === originalJob) {
      jobText.value = job;
      previewSource = source;
      feedback(output, "请核对并修正 JD，再开始调研。");
      jobText.focus();
    } else {
      feedback(output, "JD 输入已变化，当前内容已保留。可重新读取。");
    }
  } catch (error) {
    if (version === loadVersion) feedback(output, error.message, true);
  } finally {
    if (version === loadVersion) {
      inputBusy.job = false;
      syncInputControls();
    }
  }
});

byId("upload-resume").addEventListener("click", () => resumeFile.click());
resumeFile.addEventListener("change", async () => {
  const file = resumeFile.files[0];
  resumeFile.value = "";
  if (!file) return;
  const output = byId("resume-feedback");
  const version = loadVersion;
  const originalResume = resumeText.value;
  if (/\.doc$/i.test(file.name)) {
    feedback(output, "旧版 .doc 请先另存为 .docx，再上传。", true);
    return;
  }
  if (!/\.(pdf|docx|png|jpe?g|webp|txt|md)$/i.test(file.name) || !file.size || file.size > 8_000_000) {
    feedback(output, "请选择支持的格式和不超过 8 MB 的非空文件，也可以手动粘贴简历。", true);
    return;
  }
  inputBusy.resume = true;
  syncInputControls();
  feedback(output, `正在读取 ${file.name}…`);
  try {
    const content = await fileData(file);
    if (version !== loadVersion) return;
    const result = await request("/api/resume/preview", {filename: file.name, content});
    if (version !== loadVersion) return;
    if (resumeText.value !== originalResume) {
      feedback(output, "已保留您刚编辑的简历。如需使用文件文字，请重新上传。");
      return;
    }
    resumeText.value = result.resume;
    resumeName = result.name;
    const pages = result.ocr_pages.length ? `第 ${result.ocr_pages.join("、")} 页使用了 OCR。` : "";
    const limit = result.truncated ? "本次显示前 20,000 字。" : "";
    feedback(output, `已读取《${result.name}》。${pages}${limit}请核对后再开始调研。`);
    if (!document.querySelector("dialog[open]")) resumeText.focus();
  } catch (error) {
    if (version === loadVersion) {
      feedback(output, `${error.message} 已保留已有文本，可继续手动粘贴。`, true);
    }
  } finally {
    if (version === loadVersion) {
      inputBusy.resume = false;
      syncInputControls();
    }
  }
});

jobForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (startButton.disabled) return;
  const output = byId("input-feedback");
  const source = jobForm.elements.source.value;
  if (source !== "text" && previewSource !== source) {
    feedback(output, "请先读取所选来源并核对 JD 内容。", true);
    byId("preview-button").focus();
    return;
  }
  const version = loadVersion;
  inputBusy.submit = true;
  syncInputControls();
  feedback(output, "正在创建任务…");
  try {
    const {id} = await request("/api/tasks", {
      job: jobText.value,
      resume: resumeText.value,
      goal: byId("goal").value,
    });
    if (version !== loadVersion) return;
    feedback(output, "已创建任务。可在任务历史中再次打开。");
    inputBusy.submit = false;
    syncInputControls();
    await showTask(id, true).catch((error) => {
      if (currentTask === id) feedback(output, error.message, true);
    });
  } catch (error) {
    if (version === loadVersion) feedback(output, error.message, true);
  } finally {
    if (version === loadVersion) {
      inputBusy.submit = false;
      syncInputControls();
    }
  }
});

function factView(fact) {
  const exact = fact.quote || fact.text;
  const element = node("div", "fact", node("p", "", exact),
    node("small", "", `${fact.fact_id || fact.id} · ${fact.source}`));
  if (fact.fact_text && fact.fact_text !== exact) {
    element.append(node("details", "", node("summary", "", "查看完整事实"), node("p", "", fact.fact_text)));
  }
  return element;
}

function evidenceField(title, ...values) {
  return node("div", "", node("dt", "", title), node("dd", "", ...values));
}

function renderEvidence(task) {
  const grid = byId("metrics");
  const list = byId("requirements");
  const previousRows = list.dataset.task === task.id ? [...list.querySelectorAll(".requirement")] : [];
  const sameFilter = list.dataset.filter === filter;
  list.dataset.task = task.id;
  list.dataset.filter = filter;
  const previousIds = new Set(previousRows.map((item) => item.id));
  const openIds = new Set(previousRows.filter((item) => item.open).map((item) => item.id));
  const focused = document.activeElement;
  const focusedFilter = grid.contains(focused) ? focused.dataset.filter : "";
  const focusedRow = list.contains(focused) && focused.matches(".requirement > summary")
    ? focused.parentElement.id : "";
  const requirements = task.requirements || [];
  const assessments = task.assessments || {};
  grid.hidden = requirements.length === 0;
  grid.replaceChildren();
  for (const [status, label] of Object.entries(labels)) {
    const count = requirements.filter((item) => assessments[item.id]?.status === status).length;
    const metric = button("", "metric " + status, () => {
      filter = filter === status ? "" : status;
      renderEvidence(task);
    });
    metric.dataset.filter = status;
    metric.setAttribute("aria-pressed", String(filter === status));
    metric.setAttribute("aria-controls", "requirements");
    metric.append(node("span", "", label), node("strong", "", String(count)));
    grid.append(metric);
  }
  if (focusedFilter) grid.querySelector(`[data-filter="${focusedFilter}"]`)?.focus({preventScroll: true});
  const rows = requirements.filter((item) => !filter || assessments[item.id]?.status === filter);
  list.replaceChildren();
  if (!rows.length) {
    const message = filter ? "当前筛选没有对应要求。再次选择该分类可以显示全部。" :
      task.status === "running" ? "Agent 正在分析 JD，已登记的要求会陆续显示。" : "当前任务尚未登记岗位要求。";
    list.append(node("p", "empty", message));
    return;
  }
  const table = node("div", "evidence-table");
  const columns = node("div", "evidence-columns",
    node("span", "requirement-number", "#"), node("span", "", "岗位要求"),
    node("span", "", "匹配类型"), node("span", "requirement-outcome", "结论"));
  columns.setAttribute("aria-hidden", "true");
  table.append(columns);
  const sameView = rows.some((item) => previousIds.has("requirement-" + item.id));
  const hasOpenRow = rows.some((item) => openIds.has("requirement-" + item.id));
  for (const [index, item] of rows.entries()) {
    const assessment = assessments[item.id];
    const status = assessment?.status || "unassessed";
    const tag = node("span", "tag " + status, labels[status] || "待评估");
    const title = node("span", "requirement-title", item.title,
      node("small", "", kinds[item.kind] || item.kind));
    const reason = assessment?.reason || "尚未评估个人证据。";
    const fields = node("dl", "evidence-fields", evidenceField("JD 原文", node("blockquote", "", item.quote)),
      evidenceField("匹配判断", reason));
    if (assessment?.citations.length) {
      fields.append(evidenceField("事实与出处", ...assessment.citations.map(factView)));
    }
    const details = node("details", "requirement", node("summary", "",
      node("span", "requirement-number", item.id), title, tag,
      node("span", "requirement-outcome", reason)), fields);
    details.id = "requirement-" + item.id;
    details.open = openIds.has(details.id) || (!hasOpenRow && (!sameView || !sameFilter) && index === 0);
    table.append(details);
  }
  list.append(table);
  if (focusedRow) byId(focusedRow)?.querySelector("summary")?.focus({preventScroll: true});
}

function renderResearch(task) {
  const area = byId("sources");
  area.replaceChildren();
  if (task.result) area.append(node("pre", "result-text", task.result));
  const columns = node("div", "research-columns");
  for (const [category, name] of [["interview", "面试经验"], ["requirements", "岗位要求"]]) {
    const searches = (task.research || []).filter((entry) => entry.category === category);
    const group = node("div", "research-group", node("h3", "", name));
    const researchState = task.research_status?.[category];
    if (researchState) {
      const {status, sources, error} = researchState;
      const label = status === "available" ? `已保留 ${sources} 条来源` : researchLabels[status];
      if (label) group.append(node("p", "research-state", label));
      if (error) {
        group.append(node("p", "feedback error", status === "available" ? `追加检索失败：${error}` : error));
      }
    } else if (!searches.length) {
      group.append(node("p", "review-note", "暂未取得检索记录。"));
    }
    for (const entry of searches) {
      if (!entry.sources.length) group.append(node("p", "review-note", `${entry.query}：未返回来源。`));
      const entries = node("ul");
      for (const source of entry.sources) {
        const title = `[${source.id}] ${source.title}`;
        let link = node("span", "", title);
        try {
          const address = new URL(source.url);
          if (["http:", "https:"].includes(address.protocol)) {
            link = node("a", "", title);
            link.href = address.href;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
          }
        } catch {
          // Keep an unverifiable source title readable without a link.
        }
        const row = node("li", "", link);
        if (source.excerpt) row.append(node("small", "", source.excerpt));
        entries.append(row);
      }
      if (entries.childElementCount) group.append(entries);
    }
    columns.append(group);
  }
  area.append(columns);
}

function renderTaskAction(task) {
  const area = byId("run-action");
  area.replaceChildren();
  if (!["paused", "question"].includes(task.status)) return;
  const output = node("p", "feedback");
  output.setAttribute("role", "status");
  const form = node("form", "run-box");
  const actions = node("div", "actions");
  const question = task.question;
  if (question && task.pause_reason) form.append(node("p", "feedback error", task.pause_reason));
  async function continueTask(answer) {
    const controls = [...actions.querySelectorAll("button")];
    controls.forEach((control) => { control.disabled = true; });
    feedback(output, "正在继续任务…");
    try {
      await request(taskPath(task.id) + "/resume", question ? {question_id: question.id, answer} : {});
      if (currentTask === task.id) await showTask(task.id, false, true);
    } catch (error) {
      feedback(output, error.message, true);
    } finally {
      controls.forEach((control) => { control.disabled = false; });
    }
  }
  if (question?.confirmation) {
    form.append(node("p", "", question.text));
    if (question.gaps?.length) {
      const list = node("ul", "gap-list", ...question.gaps.map(({id, title}) => node("li", "", `${id} · ${title}`)));
      form.append(node("h3", "gap-title", "硬性要求的证据缺口"), list);
    }
    actions.append(button("继续生成", "primary", () => continueTask("YES")),
      button("仅保留调研", "secondary", () => continueTask("NO")));
  } else if (question) {
    const input = node("textarea");
    input.id = "answer";
    input.rows = 3;
    input.maxLength = 2000;
    input.required = true;
    const label = node("label", "", question.text);
    label.htmlFor = input.id;
    const submit = node("button", "primary", "提交回复");
    submit.type = "submit";
    form.append(label, input);
    actions.append(submit);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (input.value.trim()) continueTask(input.value);
      else feedback(output, "请填写回复。", true);
    });
  } else {
    form.append(node("p", "", task.pause_reason || "任务已保存，可以继续调研。"));
    actions.append(button("继续任务", "primary", () => continueTask()));
  }
  form.append(actions, output);
  area.append(form);
}

function checkbox(label, checked = false) {
  const input = node("input");
  input.type = "checkbox";
  input.checked = checked;
  return {input, label: node("label", "review-choice", input, node("span", "", label))};
}

function renderMaterials(task) {
  const area = byId("material-downloads");
  if (!task.materials) {
    area.replaceChildren(node("p", "empty compact", "此记录未提供独立材料下载。"));
    return;
  }
  const items = [
    ["original", "原文排版（Word）", "下载原文排版", "原文排版.docx"],
    ["research", "岗位研究（Markdown）", "下载岗位研究", "岗位研究.md"],
    ["application", "投递材料（ZIP）", "查看当前方案", ""],
  ];
  const list = node("ul", "material-list");
  for (const [kind, title, action, fallback] of items) {
    const material = task.materials[kind];
    const available = material?.status === (kind === "application" ? "review" : "available");
    const reason = node("p", "review-note", material?.reason || "当前材料不可用。");
    const notice = node("p", "feedback");
    notice.setAttribute("role", "status");
    const control = button(action, "secondary", async () => {
      if (kind === "application") {
        step("review", true);
        byId("review-title").focus({preventScroll: true});
        return;
      }
      control.disabled = true;
      feedback(notice, "正在准备下载…");
      try {
        const response = await request(taskPath(task.id) + "/materials/" + kind, undefined, true);
        await downloadResponse(response, fallback);
        feedback(notice, "已开始下载。");
      } catch (error) {
        feedback(notice, error.message, true);
      } finally {
        control.disabled = false;
      }
    });
    control.disabled = !available;
    const description = node("div", "", node("h3", "", title), reason, notice);
    list.append(node("li", "material-row", description, control));
  }
  area.replaceChildren(list);
}

function requirementLinks(task, claim) {
  const facts = new Set(claim.evidence.map((fact) => fact.id));
  const linked = (task.requirements || []).filter((item) => claim.requirement_ids
    ? claim.requirement_ids.includes(item.id)
    : task.assessments?.[item.id]?.citations.some((citation) => facts.has(citation.fact_id)));
  if (!linked.length) return [];
  return [node("p", "review-note", claim.requirement_ids ? "对应岗位要求" : "引用同一事实的岗位要求"),
    ...linked.map((item) => {
      const anchor = node("a", "", `${item.id} ${item.title}`);
      anchor.href = "#requirement-" + item.id;
      anchor.addEventListener("click", (event) => {
        event.preventDefault();
        filter = "";
        renderEvidence(task);
        const target = byId("requirement-" + item.id);
        target.open = true;
        target.querySelector("summary").focus();
        target.scrollIntoView({block: "nearest"});
        step("evidence");
      });
      return node("p", "", anchor);
    })];
}

function renderReview(task) {
  const area = byId("review-content");
  const notice = byId("review-notice");
  const application = task.materials?.application;
  const version = application?.status === "review" ? application.version : null;
  const editable = typeof version === "string" && version.length > 0;
  const previous = reviewView?.id === task.id ? reviewView : null;
  const activeEdit = previous?.claims.find(({edit}) => edit === document.activeElement);
  if (!previous) feedback(notice);
  else if (previous.version && previous.version !== version) {
    feedback(notice, editable ? "投递方案有更新，请核对当前内容后重新勾选确认。"
      : "投递方案有变化，先前的确认已取消。");
  }
  const view = {id: task.id, version, claims: [], stale: false};
  reviewView = view;
  area.replaceChildren();
  const {proposal, greeting} = task;
  const decision = task.decision;
  if (decision && decisions[decision.type]) {
    const summary = node("p", "review-decision", node("strong", "", decisions[decision.type]));
    if (decision.reason) summary.append(node("span", "", decision.reason));
    area.append(summary);
  }
  const legacy = !editable && (!application || application.status === "review")
    && task.status === "complete" && (proposal || greeting);
  if ((!editable && !legacy) || (!proposal && !greeting)) {
    const text = application?.reason || "此记录没有可审阅的投递材料。";
    area.append(node("p", "empty compact", text));
    return;
  }
  if (legacy) area.append(node("p", "review-note", "历史方案仅供查看。"));
  const form = node("form");
  const reuse = proposal?.type === "reuse" ? checkbox("采纳复用建议") : null;
  const includeGreeting = greeting ? checkbox(`采纳${greeting.channel}招呼话术`) : null;
  const claims = view.claims;
  if (proposal) {
    const original = node("div", "review-col original", node("h3", "", "原简历（对照）"),
      node("pre", "content", task.resume || "本次未提供原简历。"));
    const candidate = node("div", "content");
    const heading = reuse ? "复用建议" : "定向简历（候选条目）";
    if (reuse) {
      if (editable) candidate.append(reuse.label);
      if (proposal.reason && proposal.reason !== decision?.reason) candidate.append(node("p", "review-note", proposal.reason));
      candidate.append(node("pre", "", proposal.text));
    } else {
      for (const [index, claim] of proposal.claims.entries()) {
        const number = index + 1;
        const selection = checkbox(`采纳条目 ${number}`);
        const edit = node("textarea");
        edit.rows = 2;
        edit.maxLength = 400;
        edit.setAttribute("aria-label", `改写条目 ${number}`);
        const key = JSON.stringify([claim.text, claim.evidence, claim.requirement_ids]);
        const old = previous?.claims[index];
        edit.value = old?.key === key ? old.edit.value : claim.text;
        const details = node("details", "", node("summary", "", "修改依据与事实出处"));
        if (claim.reason) details.append(node("p", "", claim.reason));
        details.append(...claim.evidence.map(factView), ...requirementLinks(task, claim));
        candidate.append(editable ? node("div", "claim", selection.label, edit, details)
          : node("div", "claim", node("p", "", claim.text), details));
        claims.push({index, key, input: selection.input, edit});
      }
      if (editable) candidate.append(node("p", "review-note", "勾选要采纳的条目。编辑后的内容须通过事实复核才能导出。"));
    }
    form.append(node("div", "review-grid", node("div", "review-col", node("h3", "", heading), candidate), original));
    if (task.diff?.length) {
      const diff = node("details", "line-diff", node("summary", "", "查看原简历与初始条目的行差异"));
      for (const line of task.diff) diff.append(node("p", line[0], line[1]));
      form.append(diff);
    }
  }
  if (includeGreeting) {
    const details = node("details", "", node("summary", "", "事实出处"), ...greeting.evidence.map(factView));
    if (!greeting.evidence.length) details.hidden = true;
    form.append(node("div", "greeting",
      editable ? includeGreeting.label : node("h3", "", `${greeting.channel}招呼话术`),
      node("p", "", greeting.text), details));
  }
  if (!editable) {
    area.append(form);
    return;
  }
  const confirmed = checkbox("我已核对选中的投递材料");
  const submit = node("button", "primary", "复核并导出");
  submit.type = "submit";
  submit.disabled = pendingExports.has(task.id);
  view.submit = submit;
  view.confirmed = confirmed.input;
  const output = node("p", "feedback");
  output.setAttribute("role", "status");
  form.append(node("div", "actions", confirmed.label, submit), output);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (view.stale || pendingExports.has(task.id)) return;
    if (!confirmed.input.checked) {
      feedback(output, "请先核对并确认选中的投递材料。", true);
      confirmed.input.focus();
      return;
    }
    const selected = claims.filter(({input}) => input.checked).map(({index, edit}) => ({index, text: edit.value}));
    const data = {confirmed: true, version};
    if (reuse?.input.checked) data.reuse = true;
    if (includeGreeting?.input.checked) data.greeting = true;
    if (selected.length) data.claims = selected;
    if (!data.reuse && !data.greeting && !data.claims) {
      feedback(output, "请至少选中一项要导出的材料。", true);
      return;
    }
    const controls = [...form.querySelectorAll("button, input, textarea")];
    pendingExports.add(task.id);
    controls.forEach((control) => { control.disabled = true; });
    feedback(output, "正在复核并准备文件…");
    try {
      const response = await request(taskPath(task.id) + "/materials/application", data, true);
      await downloadResponse(response, "投递材料.zip");
      feedback(output, "已导出并保存到该任务的本地目录。");
    } catch (error) {
      if (error.status === 409 && currentTask === task.id) {
        view.stale = true;
        if (reviewView?.id === task.id && reviewView.confirmed) reviewView.confirmed.checked = false;
        feedback(notice, error.message, true);
        feedback(output);
        try {
          await showTask(task.id, false, true);
        } catch (refreshError) {
          if (currentTask === task.id) feedback(notice, `${error.message} 刷新任务失败，请重新加载页面。`, true);
        }
      } else {
        feedback(output, error.message, true);
      }
    } finally {
      pendingExports.delete(task.id);
      controls.forEach((control) => { control.disabled = false; });
      submit.disabled = view.stale;
      confirmed.input.disabled = view.stale;
      if (reviewView?.id === task.id && reviewView.submit) {
        reviewView.submit.disabled = reviewView.stale;
      }
    }
  });
  form.addEventListener("input", (event) => {
    if (event.target !== confirmed.input) confirmed.input.checked = false;
    else if (confirmed.input.checked && !view.stale) feedback(notice);
  });
  area.append(form);
  if (activeEdit) {
    const replacement = claims[activeEdit.index];
    if (replacement?.key === activeEdit.key) {
      replacement.edit.focus({preventScroll: true});
      replacement.edit.setSelectionRange(activeEdit.edit.selectionStart, activeEdit.edit.selectionEnd);
    }
  }
}

function updateTask(task) {
  const status = byId("run-status");
  const label = statuses[task.status] || task.status;
  if (status.textContent !== label) status.textContent = label;
  status.dataset.state = task.status;
  byId("fact-notice").hidden = task.confirmed_fact_count !== 0;
  const application = task.materials?.application;
  const materialSummary = task.materials && Object.values(task.materials).map(({status, reason}) => [status, reason]);
  const changes = [
    [renderEvidence, [task.id, task.requirements, task.assessments, task.status]],
    [renderTaskAction, [task.id, task.status, task.question, task.pause_reason]],
    [renderResearch, [task.id, task.research, task.research_status, task.result]],
    [renderMaterials, [task.id, materialSummary]],
    [renderReview, application
      ? [task.id, application, task.decision]
      : [task.id, task.status, task.proposal, task.greeting, task.decision, task.diff]],
  ];
  changes.forEach(([render, values], index) => {
    const snapshot = JSON.stringify(values);
    if (snapshot !== previousView?.[index]) {
      previousView ||= [];
      previousView[index] = snapshot;
      render(task);
    }
  });
  const trace = task.trace || [];
  byId("trace").hidden = !trace.length;
  byId("trace-items").replaceChildren(...trace.map((item) => node("li", "",
    `${item.skill} · ${item.status === "ok" ? "完成" : item.detail || "失败"}`)));
}

async function showTask(id, scroll = false, retryInitial = false) {
  let needsHydration = displayedTask !== id;
  currentTask = id;
  if (needsHydration) filter = "";
  const version = changeWorkspace();
  async function refresh(retry = false) {
    let task;
    try {
      task = await request(taskPath(id));
    } catch (error) {
      if (version !== loadVersion) return;
      if (!retry) throw error;
      if (error.status >= 400 && error.status < 500) {
        byId("run-status").textContent = error.message;
        return;
      }
      byId("run-status").textContent = "暂时无法读取状态，正在重试";
      pollTimer = setTimeout(() => refresh(true), 2500);
      return;
    }
    if (version !== loadVersion) return;
    if (needsHydration) {
      jobText.value = task.job || "";
      resumeText.value = task.resume || "";
      byId("goal").value = task.goal || "";
      resumeName = "";
      feedback(byId("resume-feedback"));
      jobForm.elements.source.value = "text";
      previewSource = "";
      sourceMode();
      const address = new URL(location.href);
      address.searchParams.set("task", id);
      history.replaceState(null, "", address);
      step("evidence", scroll);
      displayedTask = id;
      needsHydration = false;
    }
    updateTask(task);
    if (task.status === "running") pollTimer = setTimeout(() => refresh(true), 1500);
  }
  await refresh(retryInitial);
}

byId("new-session").addEventListener("click", () => {
  changeWorkspace();
  currentTask = null;
  displayedTask = null;
  previousView = undefined;
  reviewView = undefined;
  filter = "";
  previewSource = "";
  resumeName = "";
  jobForm.reset();
  jobForm.querySelector(".task-options").open = false;
  sourceMode();
  feedback(byId("input-feedback"));
  feedback(byId("resume-feedback"));
  feedback(byId("review-notice"));
  byId("fact-notice").hidden = true;
  const status = byId("run-status");
  status.textContent = "等待输入";
  delete status.dataset.state;
  byId("run-action").replaceChildren();
  byId("metrics").replaceChildren();
  byId("metrics").hidden = true;
  byId("trace-items").replaceChildren();
  byId("trace").open = false;
  byId("trace").hidden = true;
  for (const [id, template] of emptyPanels) byId(id).replaceChildren(template.cloneNode(true));
  const address = new URL(location.href);
  address.searchParams.delete("task");
  address.hash = "";
  history.replaceState(null, "", address);
  step("input", true);
  jobText.focus({preventScroll: true});
});

byId("open-history").addEventListener("click", async () => {
  const dialog = byId("history");
  const list = byId("history-items");
  list.replaceChildren(node("p", "feedback", "正在读取任务…"));
  dialog.showModal();
  try {
    const tasks = await request("/api/tasks");
    if (!tasks.length) {
      list.replaceChildren(node("p", "empty compact", "还没有保存的岗位调研。"));
      return;
    }
    list.replaceChildren(...tasks.map((task) => {
      const control = button("", "history-row", async () => {
        dialog.close();
        try {
          await showTask(task.id, true);
        } catch (error) {
          feedback(byId("input-feedback"), error.message, true);
        }
      });
      control.append(node("span", "", task.title, node("small", "", task.id)),
        node("small", "", statuses[task.status] || task.status));
      return control;
    }));
  } catch (error) {
    list.replaceChildren(node("p", "feedback error", error.message));
  }
});

const pairingDialog = byId("browser-pairing");
const browserAdmin = byId("browser-admin-form");
const browserOwner = byId("browser-extension-id");
const browserTask = byId("browser-resume-task");
const browserCode = byId("browser-pair-code");
const browserFeedback = byId("browser-admin-feedback");
const revokeConfirmed = byId("browser-revoke-confirm");
let pairingTimer;

function hidePairingCode() {
  clearInterval(pairingTimer);
  browserCode.value = "";
  byId("browser-code-block").hidden = true;
}

function showPairingCode(code, seconds) {
  const expires = Date.now() + seconds * 1000;
  browserCode.value = code;
  byId("browser-code-block").hidden = false;
  const tick = () => {
    const remaining = Math.max(0, Math.ceil((expires - Date.now()) / 1000));
    if (!remaining) {
      hidePairingCode();
      feedback(browserFeedback, "配对码已到期，可重新生成。");
      return;
    }
    byId("browser-code-expiry").textContent = `· 剩余 ${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")}`;
  };
  pairingTimer = setInterval(tick, 1000);
  tick();
}

byId("open-browser-pairing").addEventListener("click", async () => {
  pairingDialog.showModal();
  feedback(browserFeedback);
  browserTask.replaceChildren(new Option("正在读取任务…", ""));
  try {
    const tasks = await request("/api/tasks");
    browserTask.replaceChildren(new Option(tasks.length ? "选择原简历所在的任务" : "暂无历史任务", ""),
      ...tasks.map((task) => new Option(`${task.title} · ${task.id}`, task.id)));
  } catch (error) {
    browserTask.replaceChildren(new Option("暂时无法读取任务", ""));
    feedback(browserFeedback, error.message, true);
  }
});

pairingDialog.addEventListener("close", () => {
  hidePairingCode();
  revokeConfirmed.checked = false;
});
browserOwner.addEventListener("input", () => {
  hidePairingCode();
  revokeConfirmed.checked = false;
  feedback(browserFeedback);
});

byId("browser-copy-code").addEventListener("click", async () => {
  if (!browserCode.value) return;
  try {
    await navigator.clipboard.writeText(browserCode.value);
    feedback(browserFeedback, "配对码已复制。");
  } catch {
    browserCode.focus();
    browserCode.select();
    feedback(browserFeedback, "配对码已选中，按 Ctrl+C 复制。");
  }
});

browserAdmin.addEventListener("submit", async (event) => {
  event.preventDefault();
  const action = event.submitter?.value;
  if (!action) return;
  const data = { action, extension_id: browserOwner.value.trim() };
  if (action === "revoke" && !revokeConfirmed.checked) {
    feedback(browserFeedback, "请先确认撤销配对和全部原简历授权。", true);
    revokeConfirmed.focus();
    return;
  }
  if (action === "share_resume" || action === "unshare_resume") {
    if (!browserTask.value) {
      feedback(browserFeedback, "请先选择对应的历史任务。", true);
      browserTask.focus();
      return;
    }
    data.task_id = browserTask.value;
  }
  const controls = byId("browser-admin-controls");
  if (controls.disabled) return;
  controls.disabled = true;
  feedback(browserFeedback, "正在保存…");
  if (action === "issue") hidePairingCode();
  try {
    const result = await request("/api/browser/admin", data);
    if (!pairingDialog.open) return;
    if (action === "issue") {
      showPairingCode(result.code, result.expires_in);
      feedback(browserFeedback, "配对码已生成，请在扩展侧栏输入。");
    } else if (action === "revoke") {
      hidePairingCode();
      revokeConfirmed.checked = false;
      feedback(browserFeedback, "已撤销扩展配对及其原简历授权。");
    } else {
      feedback(browserFeedback, result.shared ? "已授权。刷新扩展侧栏即可选择此原简历。" : "已撤销所选原简历的授权。");
    }
  } catch (error) {
    feedback(browserFeedback, error.message, true);
  } finally {
    controls.disabled = false;
  }
});

const profileDialog = byId("profile");
const profileOutput = byId("profile-feedback");
const materialName = byId("material-name");
const materialText = byId("material-text");
const draftPath = (id) => "/api/profile/drafts/" + encodeURIComponent(id);
const starLabels = {situation: "背景", task: "任务", action: "行动", result: "结果", unclassified: "手动选行"};
let profileDraft = null;
let profileBusy = false;

function syncProfileControls() {
  byId("profile-material-controls").disabled = profileBusy;
  byId("confirm-controls").disabled = profileBusy;
  for (const control of byId("profile-drafts").querySelectorAll("button")) control.disabled = profileBusy;
}

async function profileOperation(message, action) {
  if (profileBusy) return;
  profileBusy = true;
  syncProfileControls();
  feedback(profileOutput, message);
  try {
    await action();
  } catch (error) {
    feedback(profileOutput, error.message, true);
  } finally {
    profileBusy = false;
    syncProfileControls();
  }
}

async function refreshProfile() {
  const {facts, drafts} = await request("/api/profile");
  byId("fact-count").textContent = `(${facts.length})`;
  byId("profile-facts").replaceChildren(...(facts.length ? facts.map((fact) =>
    node("div", "profile-item", factView(fact))
  ) : [node("p", "empty compact", "还没有已入库事实。")]));
  byId("profile-drafts").replaceChildren(...(drafts.length ? drafts.map((record) => {
    const entry = button("", "profile-record", () => profileOperation("正在读取草稿…", async () => {
      renderDraft(await request(draftPath(record.id)));
      feedback(profileOutput);
    }));
    entry.dataset.draftId = record.id;
    entry.setAttribute("aria-pressed", String(profileDraft?.id === record.id));
    entry.append(record.id, node("small", "", new Date(record.modified_at * 1000).toLocaleString("zh-CN")));
    return entry;
  }) : [node("p", "empty compact", "还没有保存的草稿。")]));
  syncProfileControls();
}

function renderDraft(draft) {
  profileDraft = draft;
  byId("draft-review").hidden = false;
  byId("confirm-selected").hidden = !draft.candidates.some((candidate) => !candidate.confirmed);
  const rows = draft.candidates.map((candidate) => {
    const description = `第 ${candidate.line} 行 · ${starLabels[candidate.star]} · ${candidate.source}`;
    if (candidate.confirmed) {
      return node("div", "profile-item", node("p", "", candidate.text), node("small", "", description + " · 已入库"));
    }
    const choice = checkbox(candidate.text);
    choice.input.value = candidate.id;
    choice.label.lastElementChild.append(node("small", "", description));
    return node("div", "profile-item", choice.label);
  });
  byId("candidate-items").replaceChildren(...(rows.length ? rows : [node("p", "empty compact", "这份草稿没有候选事实。")]));
  for (const entry of byId("profile-drafts").querySelectorAll("button")) {
    entry.setAttribute("aria-pressed", String(entry.dataset.draftId === draft.id));
  }
  if (profileDialog.open) byId("draft-review-title").focus();
}

byId("open-profile").addEventListener("click", () => {
  profileDialog.showModal();
  profileOperation("正在读取档案…", async () => {
    await refreshProfile();
    feedback(profileOutput);
  });
});
byId("open-facts").addEventListener("click", () => byId("open-profile").click());

function setManualLines(open) {
  byId("manual-lines").hidden = !open;
  byId("choose-lines").setAttribute("aria-expanded", String(open));
  if (!open) byId("line-items").replaceChildren();
}

byId("copy-resume").addEventListener("click", () => {
  if (!resumeText.value.trim()) {
    feedback(profileOutput, "当前简历为空，可直接粘贴经历材料。", true);
    return;
  }
  if (materialText.value.trim() && materialText.value !== resumeText.value) {
    feedback(profileOutput, "经历材料已有内容。清空后可复制当前简历文字。", true);
    return;
  }
  materialText.value = resumeText.value;
  if (!materialName.value.trim()) materialName.value = resumeName || "当前简历";
  setManualLines(false);
  feedback(profileOutput, materialText.value.length > 18000
    ? "已复制当前简历，请先精简至 18,000 字以内。"
    : "已复制当前简历，请核对并整理为经历材料。");
  materialText.focus();
});
materialText.addEventListener("input", () => setManualLines(false));

function readMaterial() {
  if (!materialName.value.trim() || !materialText.value.trim() || materialText.value.length > 18000) {
    feedback(profileOutput, "请输入材料名称和不超过 18,000 字的经历材料。", true);
    return null;
  }
  return {name: materialName.value.trim(), text: materialText.value};
}

byId("choose-lines").addEventListener("click", () => {
  if (!byId("manual-lines").hidden) {
    setManualLines(false);
    return;
  }
  const lines = materialText.value.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/);
  const rows = [];
  for (const [index, line] of lines.entries()) {
    const length = [...line.trim()].length;
    if (length < 3 || length > 500) continue;
    const choice = checkbox(`第 ${index + 1} 行 · ${line}`);
    choice.input.value = index + 1;
    rows.push(node("div", "profile-item", choice.label));
  }
  if (!rows.length) {
    feedback(profileOutput, "材料中没有 3–500 字的可选原文行。", true);
    return;
  }
  feedback(profileOutput);
  byId("line-items").replaceChildren(...rows);
  setManualLines(true);
});

function stageMaterial(data) {
  profileOperation(data.lines ? "正在保存草稿…" : "正在用免费模型整理…", async () => {
    const draft = await request("/api/profile/drafts", data);
    setManualLines(false);
    renderDraft(draft);
    await refreshProfile();
    feedback(profileOutput, "已保存草稿。请勾选已核对的事实，再确认入库。");
  });
}

byId("profile-material").addEventListener("submit", (event) => {
  event.preventDefault();
  const data = readMaterial();
  if (data) stageMaterial(data);
});

byId("save-lines").addEventListener("click", () => {
  const data = readMaterial();
  if (!data) return;
  const lines = [...byId("line-items").querySelectorAll("input:checked")].map((input) => Number(input.value));
  if (!lines.length || lines.length > 24) {
    feedback(profileOutput, "请选择 1–24 行原文。", true);
    return;
  }
  stageMaterial({...data, lines});
});

byId("confirm-facts").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!profileDraft) return;
  const ids = [...byId("candidate-items").querySelectorAll("input:checked")].map((input) => input.value);
  if (!ids.length) {
    feedback(profileOutput, "请先勾选已核对的事实。", true);
    return;
  }
  profileOperation("正在确认入库…", async () => {
    const result = await request(draftPath(profileDraft.id) + "/confirm", {ids, confirmed: true});
    renderDraft(result);
    await refreshProfile();
    feedback(profileOutput, result.added ? `已入库 ${result.added} 条事实。` : "所选事实已在档案中。");
  });
});

const savedTask = new URL(location.href).searchParams.get("task");
if (savedTask) showTask(savedTask).catch((error) => feedback(byId("input-feedback"), error.message, true));
