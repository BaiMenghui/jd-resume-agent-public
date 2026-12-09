import { validateDraft, textLength } from "./draft.js";
import { agentRequest, connect, downloadMaterial, readConnection, submissionPayload, submitTask, taskEndpoint,
  taskIdPattern, workspaceUrl } from "./local-bridge.js";
import { createTaskView, taskStatuses } from "./task-view.js";
import { currentCapture } from "./panel.js";

const get = (id) => document.getElementById(id);
const pairForm = get("agent-pair");
const submitForm = get("agent-submit");
const confirmJD = get("agent-confirm-jd");
const resumeField = get("agent-resume-fields");
const resumeText = get("agent-resume-text");
const resumeSelect = get("agent-resume-select");
const taskSelect = get("agent-task-select");
const newTask = get("agent-new-task");
const portInput = get("agent-port");
const localId = get("agent-extension-id");
const resumeMode = () => resumeField.querySelector('input[name="resume-mode"]:checked')?.value;
let connection;
let authenticated = false;
let resumes = [];
let activeId = "";
let selectionRevision = 0;
let poll;
let submitting = false;
let forceNew = false;
let connectionRevision = 0;
let refreshing = false;

localId.value = chrome.runtime.id;
localId.addEventListener("focus", () => localId.select());

function message(id, text = "", error = false) {
  const target = get(id);
  target.textContent = text;
  target.dataset.error = error;
}

function setConnectionState(state) {
  authenticated = state === "已连接";
  get("agent-status").textContent = state;
  get("agent-connected").hidden = !connection;
  if (!authenticated) clearTimeout(poll);
  get("agent-tasks").hidden = !authenticated && !activeId;
  get("agent-task-link").hidden = get("agent-tasks").hidden;
  get("agent-task").hidden = !authenticated || !activeId;
  get("agent-load-tasks").disabled = !connection || refreshing;
  taskSelect.disabled = !authenticated;
  get("agent-submit-prompt").hidden = authenticated && !!currentCapture();
  get("agent-submit-prompt").textContent = authenticated
    ? "读取或导入一份 JD，即可核对并提交。"
    : "连接本机 Agent 后可提交岗位草稿。";
  submitForm.hidden = !authenticated || !currentCapture();
}

function connectionFailure(error, requestConnection = connection) {
  if (requestConnection !== connection) return;
  if (error.status === 401 || error.status === 403) {
    setConnectionState("需要重新配对");
    pairForm.hidden = false;
    get("agent-connection").open = true;
    message("agent-feedback", "配对已失效或未获工作台授权。请核对端口与扩展 ID，并生成新的配对码。", true);
  } else if (error.offline || error.status === 404 && !authenticated) {
    setConnectionState("连接中断");
    get("agent-connection").open = true;
    message("agent-feedback", error.message, true);
  }
}

function updateWorkspaceLink() {
  try { get("agent-workspace").href = workspaceUrl(portInput.value) + "/"; }
  catch { get("agent-workspace").removeAttribute("href"); }
}

function resetConfirmation() {
  confirmJD.checked = false;
  newTask.hidden = true;
  forceNew = false;
}

function updateResumeFields() {
  const selected = resumeMode();
  resumeSelect.hidden = selected !== "shared";
  resumeText.hidden = selected !== "paste";
}

function renderResumes() {
  const last = resumeSelect.value;
  resumeSelect.replaceChildren(new Option("选择已授权的任务原简历", ""), ...resumes.map((item) => new Option(item.label, item.task_id)));
  resumeSelect.value = resumes.some((item) => item.task_id === last) ? last : "";
  const shared = resumeField.querySelector('[value="shared"]');
  shared.disabled = !resumes.length;
  if (shared.checked && !resumeSelect.value) {
    if (!resumes.length) shared.checked = false;
    resetConfirmation();
  }
  updateResumeFields();
}

const view = createTaskView({
  async resume(id, body) {
    const current = connection;
    try {
      await agentRequest(current, taskEndpoint(id, "resume"), body);
      if (activeId === id && connection === current) await refreshTask();
    } catch (error) {
      connectionFailure(error, current);
      if (activeId === id && connection === current && [400, 409].includes(error.status)) await refreshTask();
      throw error;
    }
  },
  async download(id, kind, body) {
    const current = connection;
    try { await downloadMaterial(current, id, kind, body); }
    catch (error) {
      connectionFailure(error, current);
      throw error;
    }
  },
  refresh: refreshTask,
});

function taskPreference(current = connection) {
  return `agent:active-task:${current.port}`;
}

function setActiveId(id) {
  if (activeId !== id) {
    activeId = id;
    selectionRevision++;
    view.clear();
    clearTimeout(poll);
  }
  get("agent-task-id").textContent = id ? `任务编号 ${id}` : "";
}

async function refreshTask() {
  if (!activeId || !authenticated) return;
  clearTimeout(poll);
  const current = connection;
  const id = activeId;
  const generation = ++selectionRevision;
  try {
    const task = await agentRequest(current, taskEndpoint(id, "state"));
    if (generation !== selectionRevision || current !== connection || !authenticated) return;
    view.render(task);
    get("agent-task").hidden = false;
    const option = [...taskSelect.options].find((choice) => choice.value === id);
    if (option) option.textContent = `${option.dataset.title} · ${taskStatuses[task.status] || task.status}`;
    message("agent-task-feedback");
    if (task.status === "running") poll = setTimeout(refreshTask, 2500);
  } catch (error) {
    if (generation !== selectionRevision || current !== connection) return;
    connectionFailure(error, current);
    message("agent-task-feedback", error.message, true);
  }
}

async function refreshConnection() {
  if (!connection || refreshing) return;
  refreshing = true;
  const current = connection;
  const generation = ++connectionRevision;
  get("agent-refresh").disabled = get("agent-load-tasks").disabled = true;
  message("agent-feedback", "正在检查本机连接…");
  try {
    const [list, history, preferences] = await Promise.all([
      agentRequest(current, "resumes"), agentRequest(current, "tasks/list"),
      chrome.storage.local.get(taskPreference(current)),
    ]);
    if (generation !== connectionRevision) return;
    setConnectionState("已连接");
    message("agent-feedback");
    pairForm.hidden = true;
    get("agent-connected-url").href = workspaceUrl(current.port) + "/";
    resumes = list.resumes;
    renderResumes();
    const selected = activeId || preferences[taskPreference(current)];
    const tasks = history.tasks;
    taskSelect.replaceChildren(new Option(tasks.length ? "选择任务" : "暂无扩展任务", ""));
    for (const task of tasks) {
      const option = new Option(`${task.title} · ${taskStatuses[task.status] || task.status}`, task.id);
      option.dataset.title = task.title;
      taskSelect.append(option);
    }
    if (selected && !tasks.some(({ id }) => id === selected)) {
      const option = new Option(selected, selected);
      option.dataset.title = selected;
      taskSelect.append(option);
    }
    taskSelect.value = selected || "";
    setActiveId(taskSelect.value);
    await refreshTask();
  } catch (error) {
    if (generation !== connectionRevision) return;
    connectionFailure(error, current);
    if (error.status === 404) {
      setConnectionState("浏览器接入未启用");
      get("agent-connection").open = true;
    }
    message("agent-feedback", error.message, true);
    message("agent-task-feedback", error.message, true);
  } finally {
    if (generation === connectionRevision) {
      refreshing = false;
      get("agent-refresh").disabled = get("agent-load-tasks").disabled = false;
    }
  }
}

portInput.addEventListener("input", updateWorkspaceLink);
pairForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const code = get("agent-code");
  const pairButton = pairForm.querySelector("button");
  if (pairButton.disabled) return;
  pairButton.disabled = true;
  message("agent-feedback", "正在配对本机 Agent…");
  try {
    const previousPort = connection?.port;
    const next = await connect(portInput.value, code.value.trim());
    connectionRevision++;
    refreshing = false;
    connection = next;
    portInput.value = next.port;
    code.value = "";
    if (previousPort !== next.port) {
      setActiveId("");
      resetConfirmation();
      resumeText.value = "";
      resumes = [];
      renderResumes();
    }
    updateWorkspaceLink();
    await refreshConnection();
  } catch (error) { message("agent-feedback", error.message, true); }
  finally { pairButton.disabled = false; }
});

get("agent-refresh").addEventListener("click", refreshConnection);
get("agent-load-tasks").addEventListener("click", refreshConnection);
get("agent-task-link").addEventListener("click", (event) => {
  event.preventDefault();
  get("agent-task-title").focus();
});
get("agent-repair").addEventListener("click", () => {
  pairForm.hidden = false;
  get("agent-code").focus();
});

document.addEventListener("jd:change", () => {
  resetConfirmation();
  submitForm.hidden = !authenticated || !currentCapture();
  get("agent-submit-prompt").hidden = authenticated && !!currentCapture();
});
resumeField.addEventListener("input", () => { resetConfirmation(); updateResumeFields(); });

newTask.addEventListener("click", () => {
  forceNew = true;
  newTask.hidden = true;
  confirmJD.checked = false;
  confirmJD.focus();
  message("agent-submit-feedback", "再次确认后将用相同内容创建新的任务。");
});

submitForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submitting || !authenticated) return;
  const capture = currentCapture();
  const mode = resumeMode();
  const resume = mode === "paste" ? resumeText.value : resumeSelect.value;
  const issue = !capture ? "请先获取一份 JD 草稿。" : validateDraft(capture) ||
    (!mode ? "请选择简历来源。" :
      mode === "shared" && !resume ? "请选择一份已授权的原简历。" :
      mode === "paste" && (!resume.trim() || textLength(resume.trim()) > 20000) ? "请输入 1–20,000 字的原简历。" :
      !confirmJD.checked ? "请先核对并确认 JD 和简历来源。" : "");
  if (issue) { message("agent-submit-feedback", issue, true); return; }
  const body = submissionPayload(capture, mode, resume);
  const current = connection;
  const button = submitForm.querySelector('[type="submit"]');
  submitting = button.disabled = true;
  resumeField.disabled = true;
  confirmJD.disabled = true;
  message("agent-submit-feedback", "正在提交到本机 Agent…");
  try {
    const id = await submitTask(current, body, { newTask: forceNew, onReserved: () => { forceNew = false; } });
    if (connection !== current) return;
    await chrome.storage.local.set({ [taskPreference(current)]: id });
    setActiveId(id);
    confirmJD.checked = false;
    const latestCapture = currentCapture();
    newTask.hidden = !latestCapture ||
      JSON.stringify(submissionPayload(latestCapture, mode, resume).capture) !== JSON.stringify(body.capture);
    message("agent-submit-feedback", `已取得任务编号 ${id}。`);
    get("agent-tasks").hidden = false;
    if (refreshing) await refreshTask();
    else await refreshConnection();
    get("agent-task-title").focus();
  } catch (error) {
    connectionFailure(error, current);
    const retry = error.offline || error.status >= 500 ? " 使用同一份输入重试会沿用原请求。" : "";
    message("agent-submit-feedback", error.message + retry, true);
  } finally {
    submitting = button.disabled = resumeField.disabled = confirmJD.disabled = false;
  }
});

taskSelect.addEventListener("change", async () => {
  setActiveId(taskSelect.value);
  get("agent-task").hidden = !activeId;
  message("agent-task-feedback");
  await chrome.storage.local.set({ [taskPreference()]: activeId });
  await refreshTask();
});

async function init() {
  connection = await readConnection();
  if (!connection) { setConnectionState("未配对"); return; }
  portInput.value = connection.port;
  updateWorkspaceLink();
  pairForm.hidden = true;
  const key = taskPreference(connection);
  const saved = (await chrome.storage.local.get(key))[key];
  if (taskIdPattern.test(saved || "")) setActiveId(saved);
  setConnectionState("正在连接");
  await refreshConnection();
}

init().catch((error) => message("agent-feedback", error.message, true));
