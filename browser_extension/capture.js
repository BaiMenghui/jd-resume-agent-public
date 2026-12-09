// Chromium serializes this function into the current page's isolated world.
export function capturePage(method) {
  const result = { url: location.href, method };
  if (!/^https?:$/.test(location.protocol)) return { ...result, failure: "blocked" };

  const read = (element) => element?.innerText?.replace(/\r\n?/g, "\n").trim() || "";
  const visible = (element) => element?.getClientRects().length &&
    element.checkVisibility({ opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true }) &&
    !element.closest('[aria-hidden="true"], [inert]');

  if (method === "selection") {
    const selection = window.getSelection();
    const anchor = selection?.anchorNode;
    const element = anchor?.nodeType === Node.ELEMENT_NODE ? anchor : anchor?.parentElement;
    const text = visible(element) ? selection.toString().trim() : "";
    return text ? { ...result, text } : { ...result, failure: "selection" };
  }

  const headings = {
    duties: /^(?:工作职责|岗位职责|职位职责|主要职责|工作内容|职责描述|工作描述|职位描述|Responsibilities|Job Responsibilities)\s*[：:]?$/i,
    requirements: /^(?:任职资格|任职要求|岗位要求|职位要求|资格要求|招聘要求|Qualifications|Requirements|Job Requirements)\s*[：:]?$/i,
  };
  const excluded = "header, nav, footer, aside, [role=navigation], [role=complementary]";
  const candidates = [...document.querySelectorAll("h1,h2,h3,h4,h5,h6,[role=heading],strong,b,summary,dt,div,p,span,label")]
    .filter((element) => {
      if (element.textContent.length > 65 || element.closest(excluded) || !visible(element)) return false;
      const label = read(element);
      return Object.values(headings).some((pattern) => pattern.test(label));
    })
    .filter((element, _, matches) => !matches.some((child) => child !== element && element.contains(child)));
  const duties = candidates.filter((element) => headings.duties.test(read(element)));
  const requirements = candidates.filter((element) => headings.requirements.test(read(element)));
  if (duties.length > 1 || requirements.length > 1) return { ...result, failure: "multiple" };
  if (duties.length !== 1 || requirements.length !== 1) return { ...result, failure: "incomplete" };

  const [duty] = duties;
  const [requirement] = requirements;
  if (duty.closest("article") !== requirement.closest("article")) return { ...result, failure: "multiple" };
  const zhiye = /(^|\.)zhiye\.com$/i.test(location.hostname) &&
    new URLSearchParams(location.search).has("jobAdId");
  const dutyBlock = zhiye && duty.closest('[class*="STDutyContainer-"]');
  const requirementBlock = zhiye && requirement.closest('[class*="STDutyContainer-"]');
  const zhiyeNames = dutyBlock && requirementBlock
    ? [...document.querySelectorAll('[class*="STJobNameLeft-"]')].filter(visible)
    : [];
  if (zhiyeNames.length > 1) return { ...result, failure: "multiple" };

  let root = duty;
  while (root && !root.contains(requirement)) root = root.parentElement;
  if (!root || root === document.body) return { ...result, failure: "incomplete" };
  const container = root.closest("article,main,[role=main]") || root;
  const titles = [...container.querySelectorAll("h1")].filter(visible);
  if (titles.length > 1) return { ...result, failure: "multiple" };

  const name = read(zhiyeNames[0] || titles[0]);
  const jobNumber = name.match(/[（(]([A-Za-z][A-Za-z0-9-]*\d[A-Za-z0-9-]*)[）)]$/)?.[1];
  const sections = dutyBlock && requirementBlock ? [read(dutyBlock), read(requirementBlock)] : [];
  if (!sections.length) {
    const stop = /^(?:立即申请|立即投递|投递简历|申请职位|收藏|分享|推荐职位|相关职位|相似职位|更多岗位|更多职位|Apply now|Related jobs)\s*[：:]?$/i;
    const lines = read(root).split("\n");
    const first = lines.findIndex((line) => headings.duties.test(line.trim()) || headings.requirements.test(line.trim()));
    if (first < 0) return { ...result, failure: "incomplete" };
    let section = [];
    for (const line of lines.slice(first)) {
      if (stop.test(line.trim())) break;
      if (section.length && Object.values(headings).some((pattern) => pattern.test(line.trim()))) {
        sections.push(section.join("\n").trim());
        section = [];
      }
      section.push(line);
    }
    if (section.length) sections.push(section.join("\n").trim());
  }
  if (sections.length !== 2 || sections.some((section) => [...section.split("\n").slice(1).join("").trim()].length < 8)) {
    return { ...result, failure: "incomplete" };
  }

  const zhiyeHeader = zhiyeNames[0]?.parentElement;
  const headerText = read(zhiyeHeader?.parentElement);
  const locationLabel = headerText.split("\n").find((line) => /^[\u4e00-\u9fff]{2,12}(?:市|区|县)$/.test(line.trim()));
  const companyName = document.title.trim();
  const company = zhiyeNames.length && companyName && read(document.body).split("\n").some((line) =>
    /^©\s*\d{4}/.test(line) && line.includes(companyName)) ? companyName : undefined;
  return {
    ...result,
    text: [name, ...sections].filter(Boolean).join("\n\n"),
    title: jobNumber ? name.replace(/\s*[（(][^（）()]*[）)]$/, "") : name,
    job_number: jobNumber,
    location: locationLabel,
    company,
  };
}
