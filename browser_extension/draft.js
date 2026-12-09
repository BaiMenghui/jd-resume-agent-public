export const metadataLimits = { title: 200, company: 200, location: 120, job_number: 120 };
export const textLength = (value) => Array.from(value).length;

// Retain the actual job URL, including query parameters, without keeping credentials.
export function publicSource(value) {
  const input = value?.trim() || "";
  if (!/^https?:\/\//.test(input)) return "";

  try {
    const url = new URL(input);
    const host = url.hostname.replace(/\.$/, "");
    const secret = /^(?:access[_-]?token|refresh[_-]?token|id[_-]?token|token|api[_-]?key|authorization|session[_-]?(?:id|token)|password)$/i;
    const fragment = new URLSearchParams(url.hash.slice(1).split("?").at(-1));
    const local = /^(?:localhost|.*\.(?:localhost|local))$/i.test(host) ||
      /^(?:127\.|0\.|10\.|192\.168\.|169\.254\.|172\.(?:1[6-9]|2\d|3[01])\.)/.test(host) ||
      (host.startsWith("[") ? !/^\[[23][0-9a-f]{3}:/i.test(host) : !host.includes("."));
    if (local || url.username || url.password ||
        [...url.searchParams.keys(), ...fragment.keys()].some((key) => secret.test(key))) {
      return "";
    }
    return url.href.length <= 2048 ? url.href : "";
  } catch {
    return "";
  }
}

export function validateDraft(draft) {
  if (!publicSource(draft.source_url)) return "请提供公开的 HTTP 或 HTTPS 岗位详情链接，保留岗位定位参数。";
  const length = textLength(draft.jd_text.trim());
  if (length < 30) return "JD 正文至少需要 30 字。";
  if (length > 15000) return "JD 正文最多 15,000 字，请删减后再继续。";
  for (const [field, limit] of Object.entries(metadataLimits)) {
    if (textLength(draft[field] || "") > limit) return `岗位信息字段最多 ${limit} 字，请缩短后再继续。`;
  }
  return "";
}

export function makeDraft(result, now = new Date()) {
  const draft = {
    schema_version: 1,
    source_type: "browser_page",
    source_url: publicSource(result.url),
    captured_at: now.toISOString(),
    method: result.method,
    jd_text: result.text.trim(),
    edited: !!result.edited,
  };
  for (const [field, limit] of Object.entries(metadataLimits)) {
    const value = result[field]?.trim();
    if (value && textLength(value) <= limit) draft[field] = value;
  }
  return draft;
}
