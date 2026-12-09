import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { makeDraft, publicSource, validateDraft } from "../browser_extension/draft.js";
import { submitTask, submissionPayload, workspaceUrl } from "../browser_extension/local-bridge.js";

const url = "https://longshine1.zhiye.com/campus/detail?jobAdId=4ed827f7-210f-4e6b-820f-a91685ea9825";

test("draft exports only v1 fields and preserves the exact job link", () => {
  const draft = makeDraft({
    url,
    method: "dom",
    text: "  " + "工作职责和任职资格".repeat(5) + "  ",
    title: " 前沿部署工程师 ",
    company: " ",
    job_number: "J16223",
    data: "unexpected",
  }, new Date("2026-12-07T03:00:00Z"));
  assert.deepEqual(draft, {
    schema_version: 1,
    source_type: "browser_page",
    source_url: url,
    captured_at: "2026-12-07T03:00:00.000Z",
    method: "dom",
    jd_text: "工作职责和任职资格".repeat(5),
    edited: false,
    title: "前沿部署工程师",
    job_number: "J16223",
  });
  assert.equal(validateDraft(draft), "");
});

test("only public web URLs can be retained as the draft source", () => {
  for (const source of [
    "edge://settings/profiles",
    "http://127.0.0.1:8765/",
    "http://dev.local/job",
    "http://[::1]/",
    "https://user:password@example.test/job",
    "https://example.test/job?%61ccess_token=secret",
    "https://example.test/job#/?session_id=secret",
  ]) assert.equal(publicSource(source), "");
  assert.equal(publicSource(url + "#duties"), url + "#duties");
});

test("text limits use Unicode code points and disallow blank drafts", () => {
  const issue = (jd_text, title) => validateDraft({ source_url: url, jd_text, title });
  assert.match(issue("𠮷".repeat(29)), /至少/);
  assert.equal(issue("𠮷".repeat(30)), "");
  assert.equal(issue("字".repeat(15000), "𠮷".repeat(200)), "");
  assert.match(issue("字".repeat(15001)), /最多/);
  assert.match(issue("字".repeat(30), "𠮷".repeat(201)), /岗位信息/);
  assert.match(issue("\n ".repeat(35)), /至少/);
});

test("the extension has no standing access to public recruitment hosts", () => {
  const manifest = JSON.parse(readFileSync(new URL("../browser_extension/manifest.json", import.meta.url)));
  assert.deepEqual(manifest.permissions.sort(), ["activeTab", "scripting", "sidePanel", "storage"]);
  assert.deepEqual(manifest.host_permissions, ["http://127.0.0.1/*"]);
  assert.equal(manifest.content_scripts, undefined);
});

test("the bridge is restricted to the selected loopback port", () => {
  assert.equal(workspaceUrl("8765"), "http://127.0.0.1:8765");
  for (const port of ["http://example.org", "8765/path", "0", "65536"]) {
    assert.throws(() => workspaceUrl(port), /端口/);
  }
});

test("lost responses keep the same key and explicit new tasks reserve a fresh key", async (context) => {
  const saved = {};
  const requests = [];
  context.mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(url, "http://127.0.0.1:8765/api/browser/tasks");
    assert.equal(options.redirect, "error");
    requests.push(JSON.parse(options.body));
    if (requests.length === 1) throw new TypeError("response lost");
    return new Response(JSON.stringify({ id: "20261207-110000-abcdef" }), { status: 202 });
  });
  const previous = Object.getOwnPropertyDescriptor(navigator, "locks");
  Object.defineProperty(navigator, "locks", { configurable: true, value: { request: (_, callback) => callback() } });
  globalThis.chrome = { storage: { local: {
    get: async (key) => ({ [key]: saved[key] }),
    set: async (values) => Object.assign(saved, values),
  } } };
  context.after(() => {
    if (previous) Object.defineProperty(navigator, "locks", previous);
    else delete navigator.locks;
    delete globalThis.chrome;
  });
  const capture = makeDraft({ url, text: "字".repeat(32), method: "selection" });
  const body = submissionPayload(capture, "paste", " 示范简历 ");
  await assert.rejects(submitTask({ port: "8765" }, body), /无法连接/);
  await submitTask({ port: "8765" }, body, { newTask: true });
  await submitTask({ port: "8765" }, body);
  await submitTask({ port: "8765" }, body, { newTask: true });
  assert.equal(requests[0].key, requests[1].key);
  assert.equal(requests[1].key, requests[2].key);
  assert.notEqual(requests[2].key, requests[3].key);
  assert.equal(requests[0].resume, "示范简历");
  assert.ok(!JSON.stringify(saved).includes("示范简历"));
});
