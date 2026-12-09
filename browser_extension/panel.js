import { capturePage } from "./capture.js";
import { makeDraft, publicSource, textLength, validateDraft } from "./draft.js";

const byId = (id) => document.getElementById(id);
const readPage = byId("read-page");
const readSelection = byId("read-selection");
const captureStatus = byId("capture-status");
const draftFeedback = byId("draft-feedback");
const jdText = byId("jd-text");
const copy = byId("copy-jd");
const download = byId("export-draft");
const replacement = byId("replacement");
const fields = [...document.querySelectorAll("[data-field]")];

const failures = {
  blocked: "当前网页无法读取。可以打开公开岗位页，或手动粘贴原文与链接。",
  incomplete: "还未找到完整的岗位职责和任职要求。可等页面加载或展开正文后重试，也可选中原文导入。",
  multiple: "检测到多个岗位详情。请在网页中只选中目标岗位的正文，再导入。",
  selection: "没有读到当前页的选区。请先选中页面正文；子框架或图片可用手动粘贴。",
};

let windowId;
let storageKey;
let activeTab;
let revision = 0;
let tabQuery = 0;
let reading = false;
let currentDraft;
let pendingDraft;

export const currentCapture = () => currentDraft?.data;

function status(element, message, error = false) {
  element.textContent = message;
  element.dataset.error = error;
}

function currentTab() {
  return chrome.tabs.query({ active: true, windowId }).then(([tab]) => tab);
}

function showSource(element, value, fallback) {
  element.textContent = value || fallback;
}

function renderSources() {
  const currentUrl = publicSource(activeTab?.url);
  const draft = currentDraft?.data;
  showSource(byId("current-page"), currentUrl, activeTab?.url ? "此页面不可直接读取" : "待授权");
  showSource(byId("draft-source"), draft?.source_url, "—");
  const note = byId("draft-note");
  const canMatchSource = draft && currentUrl === draft.source_url;
  const knownDifferent = draft && ((currentDraft.tabId != null && currentDraft.tabId !== activeTab?.id) ||
    (currentUrl && !canMatchSource) || (!currentUrl && activeTab?.url));
  note.hidden = !draft || (canMatchSource && !knownDifferent);
  note.textContent = knownDifferent
    ? "当前网页已切换。下方仍是原草稿，编辑和来源已保留。"
    : "待核对当前网页。下方保留已有草稿和来源。";
  readPage.disabled = readSelection.disabled = reading || !activeTab;
}

function renderDraft() {
  const draft = currentDraft?.data;
  byId("empty-draft").hidden = !!draft;
  byId("draft-editor").hidden = !draft;
  const badge = byId("draft-state");
  badge.hidden = !draft;
  if (draft) {
    jdText.value = draft.jd_text;
    for (const field of fields) field.value = draft[field.dataset.field] || "";
    byId("metadata").open = fields.some((field) => field.value);
    validateEditor();
  }
  renderSources();
}

function validateEditor(message = "", error = false) {
  const draft = currentDraft.data;
  const count = textLength(draft.jd_text.trim());
  byId("draft-state").textContent = draft.edited ? "已编辑" : draft.method === "dom" ? "网页读取" : "原文导入";
  byId("character-count").textContent = `${count.toLocaleString("zh-CN")} 字`;
  const issue = validateDraft(draft);
  copy.disabled = download.disabled = !!issue;
  jdText.setAttribute("aria-invalid", String(count < 30 || count > 15000));
  status(draftFeedback, issue || message, !!issue || error);
}

function save() {
  document.dispatchEvent(new CustomEvent("jd:change", { detail: currentDraft?.data }));
  chrome.storage.session.set({ [storageKey]: currentDraft }).catch(() => {
    status(draftFeedback, "浏览器暂时无法保留草稿，关闭侧栏前可复制或下载。", true);
  });
}

function setDraft(candidate) {
  currentDraft = candidate;
  renderDraft();
  save();
  status(captureStatus, "已导入，请核对岗位信息和正文。");
}

function offerDraft(result, tabId) {
  const data = makeDraft(result);
  const issue = validateDraft(data);
  if (issue) {
    status(captureStatus, issue + " 也可改用选区或手动粘贴。", true);
    return false;
  }
  const candidate = { data, tabId };
  if (currentDraft?.data.edited) {
    pendingDraft = candidate;
    byId("replacement-source").textContent = data.source_url;
    replacement.returnValue = "";
    replacement.showModal();
  } else {
    setDraft(candidate);
  }
  return true;
}

replacement.addEventListener("close", () => {
  if (replacement.returnValue === "replace" && pendingDraft) setDraft(pendingDraft);
  else status(captureStatus, "已保留原草稿。");
  pendingDraft = null;
});

async function capture(method) {
  reading = true;
  const requestRevision = revision;
  renderSources();
  status(captureStatus, method === "dom" ? "正在读取当前网页…" : "正在读取网页选区…");

  try {
    const tab = await currentTab();
    if (!tab || revision !== requestRevision) throw new Error("changed");
    if (!tab.url) throw new Error("permission");
    if (!publicSource(tab.url)) throw new Error("blocked");

    let result;
    try {
      [{ result }] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: capturePage,
        args: [method],
      });
    } catch {
      if (revision !== requestRevision) throw new Error("changed");
      throw new Error(tab.url ? "blocked" : "permission");
    }

    const latest = await currentTab();
    if (revision !== requestRevision || latest?.id !== tab.id || (latest.url && latest.url !== result?.url) ||
      (tab.url && tab.url !== result?.url)) throw new Error("changed");
    if (!result || result.failure) throw new Error(result?.failure || "blocked");
    activeTab = latest;
    offerDraft(result, tab.id);
  } catch (error) {
    const messages = {
      ...failures,
      changed: "读取时网页发生了变化。已有草稿已保留，请在当前页重试。",
      permission: "当前网页尚未授权或不支持读取。请点击工具栏的扩展图标授权，或手动粘贴原文。",
    };
    status(captureStatus, messages[error.message] || failures.blocked, true);
  } finally {
    reading = false;
    renderSources();
  }
}

async function refreshTab(changed = false) {
  if (changed) {
    revision++;
    if (!reading) status(captureStatus, "网页已切换或重新加载，可重新读取或导入选区。");
  }
  const request = ++tabQuery;
  const tab = await currentTab();
  if (request !== tabQuery) return;
  activeTab = tab;
  renderSources();
}

readPage.addEventListener("click", () => capture("dom"));
readSelection.addEventListener("click", () => capture("selection"));
byId("manual-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const source = byId("manual-source");
  const text = byId("manual-text");
  const canonical = publicSource(source.value);
  if (offerDraft({ url: canonical, text: text.value, method: "selection", edited: true }, null)) {
    event.currentTarget.reset();
    byId("manual").open = false;
  } else {
    (canonical ? text : source).focus();
  }
});

jdText.addEventListener("input", () => {
  currentDraft.data.jd_text = jdText.value;
  currentDraft.data.edited = true;
  validateEditor();
  save();
});
for (const field of fields) {
  field.addEventListener("input", () => {
    const value = field.value.trim();
    if (value) currentDraft.data[field.dataset.field] = value;
    else delete currentDraft.data[field.dataset.field];
    currentDraft.data.edited = true;
    validateEditor();
    save();
  });
}

copy.addEventListener("click", async () => {
  const state = currentDraft;
  try {
    await navigator.clipboard.writeText(state.data.jd_text.trim());
    if (currentDraft === state) validateEditor("已复制核对后的 JD。");
  } catch {
    if (currentDraft !== state) return;
    jdText.focus();
    jdText.select();
    validateEditor("自动复制不可用。正文已选中，可按 Ctrl+C 或使用 JSON 下载。", true);
  }
});

download.addEventListener("click", () => {
  const draft = { ...currentDraft.data, jd_text: currentDraft.data.jd_text.trim() };
  const blob = new Blob([JSON.stringify(draft, null, 2) + "\n"], { type: "application/json" });
  const link = document.createElement("a");
  const url = URL.createObjectURL(blob);
  link.href = url;
  link.download = "jd-capture-v1.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
  validateEditor("已发起下载，可在浏览器下载记录中查看。");
});

async function init() {
  ({ id: windowId } = await chrome.windows.getCurrent());
  storageKey = `jd-draft:${windowId}`;
  ({ [storageKey]: currentDraft } = await chrome.storage.session.get(storageKey));
  renderDraft();
  document.dispatchEvent(new CustomEvent("jd:change", { detail: currentDraft?.data }));
  chrome.tabs.onActivated.addListener(({ windowId: changedWindow }) => {
    if (changedWindow === windowId) void refreshTab(true);
  });
  chrome.tabs.onUpdated.addListener((_tabId, change, tab) => {
    if (tab.windowId === windowId && tab.active) {
      const navigated = change.status === "loading" || (change.url && change.url !== activeTab?.url);
      void refreshTab(!!navigated);
    }
  });
  chrome.runtime.onMessage.addListener((message) => {
    if (message.type === "capture:action" && message.windowId === windowId) void refreshTab();
  });
  // Action clicks can grant activeTab without a tabs.onUpdated event.
  window.addEventListener("focus", () => void refreshTab());
  await refreshTab();
}

init().catch(() => status(captureStatus, "侧栏初始化失败，请关闭后重新打开。", true));
