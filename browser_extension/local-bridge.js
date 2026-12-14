const connectionKey = "agent:connection";
export const taskIdPattern = /^\d{8}-\d{6}-[0-9a-f]{6}$/;

export function workspaceUrl(port) {
  const value = String(port);
  if (!/^[1-9]\d{0,4}$/.test(value) || Number(value) > 65535) throw new Error("请输入有效的工作台端口。");
  return `http://127.0.0.1:${value}`;
}

export async function readConnection() {
  const saved = (await chrome.storage.local.get(connectionKey))[connectionKey];
  if (saved) return saved;
  // Only a locally prepared copy contains this short-lived, single-use grant.
  try {
    const response = await fetch(chrome.runtime.getURL("local-pair.json"), { cache: "no-store" });
    if (!response.ok) return undefined;
    const grant = await response.json();
    if (grant.owner !== chrome.runtime.id || !/^[A-Za-z0-9_-]{24}$/.test(grant.code)) return undefined;
    return await connect(grant.port, grant.code);
  } catch {
    return undefined;
  }
}

async function post(port, path, data, { token, binary = false } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = "Bearer " + token;
  let response;
  try {
    response = await fetch(workspaceUrl(port) + "/api/browser/" + path, {
      method: "POST", headers, body: JSON.stringify(data),
      credentials: "omit", redirect: "error", cache: "no-store",
      signal: AbortSignal.timeout(binary ? 120000 : 20000),
    });
  } catch {
    throw Object.assign(new Error("暂时无法连接本机 Agent。请检查工作台是否运行、端口是否一致，然后重试。"), { offline: true });
  }
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw Object.assign(new Error(error.error || `本机 Agent 请求失败（${response.status}）。`), { status: response.status });
  }
  return binary ? response : response.json();
}

export async function connect(port, code) {
  const { token } = await post(port, "pair", { code });
  if (!/^[A-Za-z0-9_-]{22,64}$/.test(token || "")) throw new Error("工作台返回了无效的配对结果。");
  const connection = { port: String(port), token };
  await chrome.storage.local.setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" });
  await chrome.storage.local.set({ [connectionKey]: connection });
  return connection;
}

export function agentRequest(connection, path, data = {}, binary = false) {
  if (!connection) throw new Error("请先配对本机 Agent。");
  return post(connection.port, path, data, { token: connection.token, binary });
}

export function taskEndpoint(id, action) {
  if (!taskIdPattern.test(id)) throw new Error("本机任务编号无效。");
  return `tasks/${id}/${action}`;
}

export function submissionPayload(capture, mode, resume) {
  const body = { capture: { ...capture, jd_text: capture.jd_text.trim() }, confirmed: true };
  if (mode === "shared") body.resume_task_id = resume;
  if (mode === "paste") body.resume = resume.trim();
  return body;
}

function ordered(value) {
  return Object.fromEntries(Object.keys(value).sort().map((key) => [
    key, key === "capture" ? ordered(value[key]) : value[key],
  ]));
}

export async function submissionRecord(port, body) {
  const input = new TextEncoder().encode(JSON.stringify(ordered(body)));
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", input));
  return `agent:submission:${port}:${Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
}

export async function submitTask(connection, body, { newTask = false, onReserved } = {}) {
  const record = await submissionRecord(connection.port, body);
  return navigator.locks.request(record, async () => {
    let saved = (await chrome.storage.local.get(record))[record];
    if (!saved || (newTask && saved.id)) {
      saved = { key: crypto.randomUUID() };
      await chrome.storage.local.set({ [record]: saved });
    }
    onReserved?.();
    const { id } = await agentRequest(connection, "tasks", { ...body, key: saved.key });
    if (!taskIdPattern.test(id || "")) throw new Error("工作台返回了无效的本机任务编号。");
    await chrome.storage.local.set({ [record]: { key: saved.key, id } });
    return id;
  });
}

export async function downloadMaterial(connection, id, kind, data) {
  const response = await agentRequest(connection, taskEndpoint(id, kind), data, true);
  const disposition = response.headers.get("Content-Disposition") || "";
  const extension = { original: "docx", research: "md", application: "zip" }[kind];
  const fallback = `${kind}-${id}.${extension}`;
  let filename = fallback;
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  if (encoded) {
    try { filename = decodeURIComponent(encoded); } catch { /* Use the generated filename. */ }
  } else {
    filename = disposition.match(/filename="([^"]+)"/i)?.[1] || fallback;
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.download = filename.replace(/[\\/:*?"<>|\u0000-\u001f]/g, "-");
  link.href = url;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
