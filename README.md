# JD 定向简历 Agent

输入岗位截图或公开链接，Agent 读取 JD、搜索岗位要求和面试经验，并根据现有简历与已确认的事实决定是否复用、修改或向用户提问。模型通过 Function Calling 自主选择 Skill。程序检查参数、事实和最终确认。

## 无密钥试用

Windows 安装 Python 3.12 后，双击根目录的 `start-local.cmd`。首次运行会创建独立环境并安装依赖。浏览器打开 `http://127.0.0.1:8765/`，保持启动窗口运行。直接粘贴 JD 和简历即可下载关键词对照报告与原文排版 Word。已手动确认入库的经历可按匹配结果勾选原句导出。关键词重合只提示人工复核，不能证明满足岗位要求。

在 `chrome://extensions` 或 `edge://extensions` 开启开发者模式，加载本机 `data/extension-chrome` 或 `data/extension-edge`，五分钟内打开侧栏完成自动配对。首次配对超时可重启启动器，重开侧栏。手动配对入口仍可用。只分发源码，`data/` 中含本机专属信息。

全新安装无须填写 `.env`。本机 Ollama 可在无云端密钥时使用模型及 Skill，需先安装模型并按下文配置。未配置 Tavily 时无法获取实时面经或岗位来源。完整调研需使用自己的搜索账户，云端文本与视觉能力需另行配置。已有 `.env` 的用户启动时沿用所选服务。

## 数据与隐私

示例档案使用虚构经历。建议把个人简历、截图和档案放在 Git 忽略的 `data/` 目录或仓库外，密钥填入本机 `.env`。避免在公开的 Issue、PR 或截图中贴出原简历、配对码、任务记录或密钥。

选择本地 Ollama 时，文本模型请求只发往本机。使用智谱文本或视觉功能时，所选任务所需的文字或图片会发送给智谱。Tavily 接收用于检索公开岗位信息的查询词。

## 本地网页工作台

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m jd_agent.web --port 8767
```

浏览器打开 [本地工作台](http://127.0.0.1:8767)。可以用 `--port` 更换端口。服务仅监听本机，与命令行共用 `.env`、SQLite 经历档案、用户 Skill 和 `exports/`，沿用智谱和 Tavily 免费配置。

深色工作台在桌面并排展示岗位输入和调研结果。证据列表可按匹配类型筛选，展开后可核对 JD 原文和事实出处。窄屏按流程纵向排列，并支持系统的「减少动态效果」设置。

可以独立下载已保存的原文排版 Word 和岗位研究 Markdown，任务暂停或等待回复时也可使用。原文排版取自已读取的简历文字。投递方案随候选版本单独审阅，版本变更后须重新核对和确认。

岗位链接支持静态公开职位页和北森 `zhiye.com` 校招详情页。Windows 岗位截图优先使用本机 OCR，本机没有可用结果时回退到智谱免费视觉模型。截图可能有错字，请在启动调研前核对岗位标题、编号、职责和任职资格。

1. 粘贴 JD，或读取公开链接、截图后核对识别文本。可粘贴原简历，或上传 PDF、DOCX、PNG、JPEG、WebP、TXT、Markdown 后核对文字。文件最多 8 MB，PDF 最多 12 页。旧版 DOC 请先另存为 DOCX。
2. 查看 JD 原文、匹配判断、事实出处和公开来源。点击「新建会话」可清空当前页面并开始另一个任务，已有任务可通过「任务历史」打开。暂停后可继续，Agent 需要补充信息时可在网页回复。
3. 对照原简历和候选条目，展开改写依据并选择采纳或编辑。修改后的条目会按原引用事实重新校验。确认后下载 ZIP，文件副本保存在任务目录。工作台不会自动发送投递材料。
4. 打开「个人数据档案」管理经历。从当前简历复制或直接粘贴材料，选择免费模型整理或手动挑选原文行。草稿可以稍后继续审核。只有勾选确认的事实才入库，供新任务检索。
确认生成定向简历时，ZIP 含 Word 投递稿、已确认条目及文本对照。Word 保留输入的原简历内容，优先显示所选的岗位相关经历，适合复制投递。未输入原简历时，Word 只导出已确认的简历要点。选择复用时同时保留原始 TXT 和 Word 排版版。

Agent 推荐直接复用前，会检查各项已登记的硬性要求是否有直接证据及对应的原简历引文。如果证据只出现在个人档案里，模型可改为提议有事实支持的定向条目。用户同意带着硬性缺口继续时，仍然可以审阅定向稿。

如果引用的现场或驻场经历只有模拟、仿真或演练记录，候选生成和确认导出都会检查正文是否保留该限定。已保存的候选同样接受导出检查。

## 运行

需要 Python 3.12。在 PowerShell 中执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m jd_agent skills
```

## 免费接口配置

在本地 `.env` 填两项。配置文件和个人档案都留在本地，模型调用时发送当前任务所需的输入给智谱接口。

- `GLM_API_KEY` 使用一个智谱开放平台密钥。默认由 `glm-4.7-flash` 负责文本和 Skill 选择。收到模型繁忙错误 `429 / 1305` 时，本次运行自动切换到免费备选 `glm-4-flash-250414`，沿用已完成的工具结果。截图需要云端识别时使用 `glm-4.6v-flash`。[智谱 API Key](https://bigmodel.cn/usercenter/proj-mgmt/apikeys) · [文本主模型](https://docs.bigmodel.cn/cn/guide/models/free/glm-4.7-flash) · [免费备选](https://docs.bigmodel.cn/cn/guide/models/free/glm-4-flash-250414) · [截图模型](https://docs.bigmodel.cn/cn/guide/models/free/glm-4.6v-flash)
- `TAVILY_API_KEY` 使用 Researcher 免费计划密钥，并保持按量付费关闭。每次检索前检查计划和额度。应用仅发起 Basic 搜索，余额不足、计划不符或无法确认计费状态时暂停检索。[免费计划和计费说明](https://help.tavily.com/articles/8298987937-billing-credits-usage-limits)

```powershell
.\.venv\Scripts\python.exe -m jd_agent doctor
.\.venv\Scripts\python.exe -m jd_agent doctor --live
# 可选：联调一张岗位截图
.\.venv\Scripts\python.exe -m jd_agent doctor --live --image .\data\岗位截图.png
```

`doctor` 只显示配置状态。`--live` 查询搜索额度，检查选定文本模型能否调用工具并在下一轮读取工具结果。添加 `--image` 时另外检查智谱视觉接口。密钥的值不会输出。

## 输入岗位

### 使用本地文本模型试跑

默认仍使用智谱免费文本模型。试跑时在本机启动 Ollama 并拉取 `qwen3.5:4b`。在运行 Agent 的 PowerShell 中设置以下环境变量。端口设为本机 Ollama 的实际监听端口。

```powershell
$env:JD_AGENT_TEXT_PROVIDER = 'ollama'
$env:JD_AGENT_OLLAMA_PORT = '11434'
.\.venv\Scripts\python.exe -m jd_agent doctor --live
.\.venv\Scripts\python.exe -m jd_agent.web --port 8768
```

本地模式的文本请求仅发往 `127.0.0.1`，不需要智谱密钥，也不会自动切换到云端。Tavily 的岗位公开搜索仍需要现有免费配置。图片本机 OCR 不可用时，云端视觉仍需要智谱密钥。模型和调研调用共享每次运行的时间预算，达到预算时可从已有存档续跑。[Ollama 模型页](https://ollama.com/library/qwen3.5:4b) · [接口文档](https://docs.ollama.com/api/openai-compatibility)

恢复旧任务前可切换 `JD_AGENT_TEXT_PROVIDER`。应用沿用工具结果和调用编号，丢弃其他模型专用的推理字段。如果待执行的 Skill 定义较保存时发生变化，Agent 会收到说明并按当前定义重新选择。

### 岗位输入示例

```powershell
# 截图输入
.\.venv\Scripts\python.exe -m jd_agent run --image .\data\岗位截图.png

# 公开岗位链接，可带现有简历和经历档案
.\.venv\Scripts\python.exe -m jd_agent run --url 'https://example.com/jobs/demo' --resume .\data\resume.docx --facts .\data\facts.json

# 链接需登录或主要依赖网页脚本加载时，改用截图或已复制的 JD 文本
.\.venv\Scripts\python.exe -m jd_agent run --jd-text .\data\jd.txt
```

研究 Markdown 和 JSON 记录写入 `exports/`，附查询词、来源链接和 Skill 调用轨迹。网络遇到空结果会单独标注，搜索服务请求失败会保留缺失状态。简历候选条目和约 50 字的 BOSS 直聘或邮件招呼话术通过事实校验后可审阅，用户输入 `YES` 后才会导出。

`--resume` 支持 PDF、Word `.docx`、PNG、JPEG、WebP、UTF-8 TXT 和 Markdown。文字型文档在本地读取。简历图片和扫描 PDF 页优先使用 Windows 已安装的 OCR 语言包，无法本地识别时使用配置的智谱免费视觉接口。单文件上限 8 MB，PDF 上限 12 页。旧版 `.doc` 可用 Word 另存为 `.docx` 后再上传。

本地网页 API 提供 `POST /api/resume/preview` 预览简历，以及 `GET /api/profile`、`POST /api/profile/drafts`、`GET /api/profile/drafts/{id}`、`POST /api/profile/drafts/{id}/confirm` 管理事实档案。预览不会改动档案，草稿需要确认所选编号后才入库。新会话沿用 `POST /api/tasks`，每次创建不同的任务编号和独立上下文。

### JD 要求与个人证据

模型可通过 `jd_analyze` 登记岗位职责、硬性要求、加分项和推断项。每项拥有独立编号和 JD 原文。`find_evidence` 和 `assess_evidence_batch` 可以批量召回和评估，也可单项处理。引用必须出自本项召回的已确认事实。只上传简历也可以供模型判断是否复用原文，定向改写需要先在「个人数据档案」核对并确认经历入库。已创建任务的档案快照固定，入库后可新建任务使用新增事实。

岗位研究中会显示上述对照及缺口。纯岗位研究可只登记要求。生成新简历前先评估已登记的硬性要求，存在非直接匹配时须征得本人同意。当前召回使用关键词和中文字片段，模型负责判断候选与岗位要求的关系。

## 续跑任务

成功读取 JD 后，Agent 将已完成的调研、工具结果和对话状态写入本地续跑存档。遇到模型限流或终端中断时，可用错误提示中的任务编号继续。已完成的搜索会沿用原来源编号。续跑存档包含本次任务的材料和状态，仅保存在 `exports/`。

### 工作台材料接口

`GET /api/tasks/{id}` 返回独立的 `materials`、两类 `research_status`、`confirmed_fact_count` 和 `decision`。暂停任务仍可通过 `GET /api/tasks/{id}/materials/original` 下载用原简历文本排版的 Word，通过 `GET /api/tasks/{id}/materials/research` 下载当前岗位研究。

工作台对接时，投递方案用 `POST /api/tasks/{id}/materials/application`。用户核对后提交 `confirmed: true`、其看到的 `materials.application.version` 和实际选择。版本变化返回 HTTP 409，刷新当前候选后再确认。复用建议、定向改写和招呼话术在已识别的硬性缺口下均需要用户先同意继续。已有原文和研究的下载不依赖这项确认。

`read_jd_segments` 给出 JD 句段编号，模型选取后由服务器回填原文。证据原文核对通过后，直接证据仍需单独核对语义。否定、尚未完成或无法核实的直接证据标为待复核。模型只保留研究时会提交明确原因。

```powershell
.\.venv\Scripts\python.exe -m jd_agent resume 20261205-180000-a1b2c3
```

旧版任务的报告可继续查看。旧版没有续跑存档时，可以用运行记录中的 JD 原文重新发起一次纯文本任务。

## 管理本地经历档案

可以先从 UTF-8 TXT 或 Markdown 材料提取待确认事实。模型选择原文行并给出 STAR 分类，程序保留整行原文与快照。确认时请核对整行及上下文，尤其是本人角色、计划状态和数值。只有明确选中的编号会入库。

```powershell
.\.venv\Scripts\python.exe -m jd_agent profile stage .\data\项目经历.md
# 模型限流时可手动选择材料第 2、4 行，无须联网
.\.venv\Scripts\python.exe -m jd_agent profile stage .\data\项目经历.md --lines 2 4
.\.venv\Scripts\python.exe -m jd_agent profile review '<上一步输出的本地草稿路径>'
.\.venv\Scripts\python.exe -m jd_agent profile confirm '<本地草稿路径>' '<已核对的候选编号>'
```

模型提取模式只提交这次所选材料的可用行，草稿保存在本地 `data/profile-drafts/`。

按照 `examples/facts.json` 的格式录入真实经历，每条填写 `id`、`text`、`source`。确认无误后将 `confirmed` 设为 `true`。

```powershell
.\.venv\Scripts\python.exe -m jd_agent profile import .\data\facts.json
.\.venv\Scripts\python.exe -m jd_agent profile list
```

导入后的已确认事实保存在本地 `data/profile.sqlite3`。默认从该档案检索，`run --facts` 可以为某次任务指定独立档案。重复导入相同事实不会产生重复条目，同一编号内容冲突时整批回滚。

## 导入你的 Skill

```powershell
.\.venv\Scripts\python.exe -m jd_agent import-skill .\examples\skills\requirement_check
.\.venv\Scripts\python.exe -m jd_agent skills
```

用 `skill.json` 声明能力描述、参数及可读取的任务字段，用 `SKILL.md` 描述做法。导入后写入本地 `skills/user/`。模型在每轮的工具清单里可以按需选择该 Skill，顺序由它根据任务和返回结果决定。当前导入接口执行文字说明型 Skill，返回审阅建议。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试替换文本模型与搜索供应商，验证截图消息格式、网页正文提取、用户 Skill 动态选择、岗位双类搜索、简历与话术校验和档案导入。真实服务联调需要配置本地密钥。确认后可以导出 Word、TXT 或 Markdown 条目。

### 复现对照验收

```powershell
.\.venv\Scripts\python.exe -m examples.acceptance
```

使用同一组合成档案与三个岗位，对照未拆解 JD 就检索并固定改写的基线。结果包含复用、改写、询问三个分支，标注事实在前三条的命中情况，以及数字与事实编号的校验。它使用脚本模型，无须 API 密钥，输出保存在本地 `data/validation/stage10/`。真实模型选择质量、语义误拦截和人工耗时需要独立采样。

### 使用真实免费接口联调

```powershell
.\.venv\Scripts\python.exe -m examples.live_acceptance --scenario draft
# 已暂停的验收可用同一任务编号续跑
.\.venv\Scripts\python.exe -m examples.live_acceptance --scenario draft --resume '<验收任务编号>'
```

该脚本通过本地工作台 HTTP 接口和隔离合成档案验收。文本模型由 `JD_AGENT_TEXT_PROVIDER` 选择，岗位调研使用 Tavily 免费配置。用 `--scenario reuse` 或 `--scenario ask` 检查其他场景。弱匹配场景对明确的生成确认回复「仅保留调研」，以检查拒绝后的任务结果。使用 `--job-file` 与 `--fixture` 可搭配公开 JD 和合成简历。JSON 样例需包含带「示例候选人」的 `resume` 及非空字符串数组 `facts`，每条事实单独一行。

合成改写样例可额外传入 `--approve-gap`。脚本仅在 Agent 提出明确的硬性缺口确认时同意一次，便于验证续跑后能否生成定向稿并通过人工导出接口。真人任务里的缺口确认仍由本人操作。

复用、改写样例可加 `--include-greeting`，同时验收 BOSS 直聘招呼话术的展示与导出。弱匹配拒绝样例会核对是否仍有可导出的投递材料。

验收记录包含实际路线、模型、耗时、调用过的 Skill 和 Word 包检查。默认产物目录为 `data/validation/stage13/`，使用 `--out` 可指定新目录。暂停或未达到验收条件时返回非零退出码。

### 在 Chrome 和 Edge 中采集岗位 JD

1. 下载或克隆本仓库。在 Chrome 打开 `chrome://extensions`，或在 Edge 打开 `edge://extensions`，开启「开发人员模式」，选择「加载解压缩的扩展」，再选择仓库内的 [`browser_extension`](browser_extension/) 目录。
2. 打开招聘详情页，从浏览器工具栏的「扩展」菜单点「简历定向 Agent · 岗位采集」。打开侧栏时会授权当前标签页。可固定扩展，切换标签或网站后重新点击图标授权目标网页。
3. 点击「读取当前岗位」。若 JD 仍在加载或折叠，等待或展开后重试。遇到多个岗位，可在网页上只选中目标原文，再点「导入选中原文」。也可以展开「手动粘贴原文」，填写公开的岗位链接和正文。
4. 核对草稿来源、岗位信息和 30–15,000 字的 JD，按需编辑后点「复制 JD」或「下载 JSON」。复制的正文可粘贴到工作台。JSON 使用 [JD 草稿格式 v1](examples/browser_capture/jd-capture-v1.schema.json)，保留原链接的 `jobAdId` 等岗位定位参数。

草稿保存在当前窗口的浏览器会话中，重新打开侧栏可以继续核对。切换网页会保留旧草稿及来源，替换已编辑草稿前需要确认。采集和编辑在浏览器内完成，用户核对并提交后才发送至已配对的本机工作台。

[阶段 20A 验收用例](examples/browser_capture/cases.json)覆盖朗新 FDE、动态加载、正文折叠、同页多岗、切换标签和受限页面。

### 浏览器本机接入（阶段 20B）

用浏览器扩展管理页显示的 32 位扩展 ID 启动工作台。可以重复使用 `--extension-id` 登记多个扩展。

```powershell
.\.venv\Scripts\python.exe -m jd_agent.web --port 8765 --extension-id '<扩展ID>'
```

1. 在 `http://127.0.0.1:8765/` 打开工作台，点「浏览器配对」，填入侧栏显示的扩展 ID 并生成一次性配对码。自定义启动端口时，工作台地址和扩展的端口需一致。
2. 回到侧栏，展开「本机 Agent」，填入配对码连接。需要复用历史任务原简历时，可在工作台为所选任务授权，然后刷新侧栏连接。
3. 核对草稿，明确选用已授权简历、粘贴本次原简历，或只使用已确认的档案事实。勾选确认后启动 Agent。相同内容重试会复用任务编号，确实需要重复创建时可选择「用相同内容另建任务」。
4. 在侧栏「本机任务」查看进度、公开来源与证据，可继续暂停任务或回复问题。原简历和调研独立下载。审阅时仅勾选要导出的条目，核对当前版本后下载 ZIP。候选更新或编辑会撤销原确认。

配对信息、任务编号和重试标识保存在扩展可信上下文。粘贴的原简历只留在当前侧栏输入中，侧栏重开后如需按原内容重试，可再次粘贴相同原文或在任务记录中找回已创建任务。工作台可撤销连接及授权。

同一台电脑的 Chrome 和 Edge 即使显示相同扩展 ID，也可以分别用一次性配对码连接。工作台撤销该 ID 时会同时停止两边的访问，再配对需生成新码。

所有浏览器接口均使用本机回环地址和 POST JSON，无输入时发送空对象。扩展在可信上下文请求 `/api/browser/pair`，其余业务请求携带 `Authorization: Bearer <token>`。令牌只在扩展自己的可信上下文持有。未打开浏览器接入开关时，这些接口关闭。启用后，现有工作台的私人 GET 接口也要求本机同源，非浏览器调用可以显式设置与 Host 一致的 Origin。

| 路径 | 请求与结果 |
| --- | --- |
| `/api/browser/admin` | 仅本机工作台同源。传入 `extension_id` 和 `action`。 `issue` 生成五分钟内有效的单次配对码；`revoke` 撤销令牌及原简历授权。 `share_resume` 和 `unshare_resume` 另传 `task_id` 管理可选原简历。 |
| `/api/browser/pair` | 扩展用 `{"code":"..."}` 换取 `token`。 |
| `/api/browser/resumes` | 返回明确授权的原简历任务编号和标签。 |
| `/api/browser/tasks` | 传已确认的 `capture` 草稿、`confirmed: true`、幂等键 `key`，可选 `goal`。原简历可以填 `resume` 文本，也可以用授权后的 `resume_task_id`。两个简历字段均留空时，只使用已确认的事实档案。不修改档案。 |
| `/api/browser/tasks/list` | 返回当前扩展创建的任务摘要。 |
| `/api/browser/tasks/{id}/state` | 返回任务状态、来源草稿、研究、证据、候选和确认版本。 |
| `/api/browser/tasks/{id}/resume` | 暂停任务可直接继续。回复追问传 `question_id` 和 `answer`，专用确认用 `YES` 或 `NO`。 |
| `/api/browser/tasks/{id}/original` 与 `/research` | 下载对应任务的原简历与现有调研。 |
| `/api/browser/tasks/{id}/application` | 用户确认后传当前版本和实际勾选项，下载投递 ZIP。候选版本变化返回 HTTP 409。 |

首次提交任务返回 HTTP 202。同一扩展用相同幂等键（16–128 位字母、数字、下划线或连字符）和相同内容重试，返回原任务编号和 HTTP 200。相同键用于不同内容返回 409。已验证 Chrome 与 Edge 独立配对及侧栏审阅下载。扩展可通过开发人员模式本地加载。
