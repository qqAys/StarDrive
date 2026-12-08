# 文本行号第一阶段验证

范围：输入基线 1b7d94c，分支 ai/feat/text-preview-navigation-s1。仅实现行号，不实现下一阶段正文查找。前轮记录的初始工作树干净。本轮 HEAD 仍等于输入基线，暂存区已有前轮实现与运行器版本改动，继续复用；本机 main 仍为 541222b，不用其历史差异覆盖输入基线。

NiceGUI 锁定 3.11.1。使用既有原生 switch、row 和预览 HTML。原生组件没有能同时保留当前 highlight.js、完整 code 正文及软换行行号的只读控件，因此在既有 HTML 中增加 aria-hidden、不可选中的布局镜像和 CSS 计数器；不新增依赖或持久化状态；正文复制使用下述元素局部监听。开关沿用既有换行开关的元素局部 class 切换。重开时内容重建，无跨客户端共享状态。冻结构造函数、读取函数和服务契约未变。

保留完整正文而非逐行拆开 code，避免改变多行高亮及复制语义；辅助层按 CRLF/CR/LF 分逻辑行，空文本和末尾空行均计数，软换行沿用相同字体、宽度与换行规则。隐藏行号保留原始文本预览布局。读取失败继续由现有调用方反馈。

新增真实 NiceGUI 元素构造回归：空文本、末尾换行、CRLF、Unicode/转义、超长行、截断提示、默认开关状态、重复渲染及读取失败。既有文件列表测试继续覆盖按钮/空格共享入口及防重入。

本地执行 `UV_CACHE_DIR=/private/tmp/stardrive-uv-cache uv run --locked --offline pytest tests/test_media_preview.py -q`，依赖缓存缺少 requests==2.34.2，测试未启动。依赖安装、Black、完整非 external pytest 和 Babel 交由运行器，未宣称通过。

浏览器/体验指标未测：当前未安装浏览器与完整锁定依赖。运行器验收使用 /private/tmp/stardrive-model-s13aycwk 合成数据，桌面与 390px 窄屏分别经眼睛按钮、选中后空格打开；样本含空行、CRLF、Unicode、长行和超过读取上限的文本。检查开关、软换行对齐、末尾空行、滚动、正文复制一致、键盘关闭与重开、两个客户端隔离及断线重连；拒绝场景使用合成读取失败，再次打开可恢复。记录每条完成率、打开及开关等待、失败后重开耗时。目标：打开后一次开关即可隐藏/显示行号，编号及复制内容全部正确；交互等待和恢复时间以实测记录，不用测试时长代替。

实际部署、真实 OSS/S3、移动设备、Docker 及业务验收未执行。不修改数据、存储授权、SQLite 或单活后端架构；统一挂载仍是独立长期目标。

## 本轮失败修复与核验

读取输入指定的前轮 summary.md 与 tests.log：前轮在自动格式化后的差异检查因 CHANGELOG 末尾空行退出，尚未执行测试。本轮删除该空行，并把功能说明放入未发布条目；保留运行器已有版本变更，不自行再分配版本。

检查现有实现时修复 CSS 选择器错接，恢复文本与 Markdown 共用的边框、背景规则；提高行号正文 padding 规则的选择器优先级，防止被后置基础 padding 覆盖。补充解析 CSS 规则的回归，检查共享样式及行号留白规则。冻结函数和预览服务契约未修改。

本轮指定合成目录为 `/private/tmp/stardrive-model-s13aycwk`，通过 `STARDIVE_APP_DATA_DIR` 传入。虚拟环境直接执行 pytest 和 Black 均因缺少模块未启动；使用独立缓存执行 `uv run --locked --offline pytest tests/test_media_preview.py -q` 因缺少锁定的 pytest==9.1.1 缓存失败。依赖安装、Python 自动格式化、完整门禁及独立复核交由运行器；未削弱断言或改变 external 标记。浏览器、窄屏、复制、实际操作成功率、交互等待与故障恢复耗时仍未测，沿用上面的合成样本验收方法，不以静态检查代替体验测量。

## 本轮独立复核修复（repair-1）

读取本轮指定 review.json、tests.log 和现有差异。前轮运行器回执为 366 项非外部测试、Black、Babel 成功，仅代表修复前候选；本轮尚无通过回执。输入未提供 item.product.metrics，以下是阶段验收方法，不是已测结果。

行号镜像最多 2,000 个逻辑行节点、256 KiB UTF-8 序列化内容（含标签和转义）。达到行数上限仍支持，超过任一预算则不创建逐行镜像，默认禁用行号开关并提示，保留完整已加载正文、换行、下载及原有读取/高亮限制。选择降级而非截断正文或逐行拆分 code，是为了保留复制内容和多行高亮契约。冻结构造、读取函数和服务端契约不变；无迁移和持久化改动。

新增 `tests/test_media_preview.py::test_text_read_limits_line_budget_and_switch_events`：真实本地文件和合成流式读取的字节上限、截断与非截断路径、行数边界、转义扩张预算、原生开关注册回调、文本读取失败后恢复及同实例重开重置。原正文样本改为非截断，覆盖实际高亮分支选择。

新增 external 专项 `tests/test_text_preview_browser.py::test_text_preview_browser`，保留原图片 external 节点与普通门禁约定。专项需要受信环境提供 `STARDRIVE_BROWSER_TOOLS_PYTHON`（固定 Playwright/Chromium）、`STARDRIVE_BROWSER_APP_PYTHON`（锁定应用依赖），可选 `STARDRIVE_BROWSER_CHROMIUM`。缺少工具时明确失败，不跳过。临时 HOME 由运行器提供；本轮数据目录必须是 `/private/tmp/stardrive-model-5fcbe76n`，通过既有 `STARDIVE_APP_DATA_DIR` 环境变量传入。运行器是否支持自动调度该新增精确节点待复核，不修改运行器。

浏览器方法：回环组件页面，1440×900 与 390×844；空文本、CRLF/Unicode/空行/长行/末尾换行、多空行超读取上限、单长行超读取上限，打开→切换行号→换行→选择及复制 code 正文→Escape→重开；合成缺失文件失败后再次打开成功文件，双页面状态隔离。断言 DOM 行数、正文、剪贴板、逐行位置、降级提示和重置。外部请求被阻断，验证离线高亮回退布局；真实 CDN 高亮布局、完整文件列表两入口浏览器流程及重连仍待验，既有两入口单元回归保留，不能据此宣称浏览器通过。

结果文件 `text-preview-results.json` 逐场景记录 open_seconds、toggle_roundtrip_seconds、task_seconds 及 recovery_seconds；截图 `text-preview-1440.png` / `text-preview-390.png`，日志 `text-preview-browser.log` / `text-preview-acceptance.log` 均在指定临时目录。完成率以成功记录数/10 计算，开关操作为一次隐藏、一次显示，失败恢复为失败提示后一次成功打开。目标为全部场景通过，等待时间实测后建立基线，不预设或编造数值。

本轮执行：离线 `uv run --locked --offline pytest tests/test_media_preview.py -q` 使用 `/private/tmp/stardrive-uv-cache`，缺少 nicegui==3.11.1 缓存，测试未启动。未安装依赖，不访问运行器的其他虚拟环境。格式化、完整非 external 门禁、Babel 与新增浏览器专项由受信运行器执行。当前完成率、首屏/交互等待、失败恢复耗时均未测；缺少本机锁定依赖和浏览器工具。未访问实际部署、真实数据或凭据，未提交、推送或操作 GitHub。


## 2026-12-04 开关专项失败续修

本轮只处理第一阶段。已读取输入指定的前轮 review.json、repair-1/review.json、文本浏览器日志及 risk-run.log。前轮 Chromium 在 `numbered.uncheck()` 报“点击后状态未改变”；锁定 NiceGUI 3.11.1 的 loopback 开关需等待服务端回传，Playwright check/uncheck 的点击后即时判断不能作为最终状态。本树已有修复草稿继续保留：改为原生 click，再分别等待 ARIA checked 状态及正文 class；未删除或弱化状态、布局断言。本轮补充原生 Space 键两次切换，同样核对状态和布局，桌面及窄屏均执行。

保留完整 code 正文和既有读取契约。已有草稿在正文 HTML 元素上监听 copy：仅单个选区且起止都位于 code 内时，以 Range 文本写入剪贴板，保留选区中的末尾换行；其他选择交回浏览器默认行为。原生组件没有配置精确选区复制的接口，因此使用元素局部 JavaScript；不注册全局监听，不发送正文到服务端，元素删除时随之清理。浏览器专项继续检查真实剪贴板全文及前五字符的局部选择，不能用 Range 断言代替剪贴板断言。此修复尚待实际 Chromium 回执验证。

本轮唯一合成数据目录为 `/private/tmp/stardrive-model-8owgscly`，此前各节目录仅为历史记录。执行 `STARDIVE_APP_DATA_DIR=/private/tmp/stardrive-model-8owgscly UV_CACHE_DIR=/private/tmp/stardrive-uv-cache uv run --locked --offline pytest tests/test_media_preview.py tests/test_file_browser_table.py -q`，因缺少 dnspython==2.8.0 缓存，测试未启动；当前虚拟环境也缺少 NiceGUI。不安装或访问运行器其他环境。锁定依赖安装、Black、完整非 external pytest、Babel 以及文本和图片 Chromium 精确节点交由受信运行器。external 标记与必需节点保持不变。

输入没有 item.product.metrics。沿用上述两视口、四样本及故障恢复的十项合成场景方法，目标为 10/10；打开、指针开关往返、场景完成、故障恢复时间由结果 JSON 实测。本轮完成率、首屏/交互等待与恢复时间均未测；依赖与浏览器环境缺失，不以静态检查代替体验数据。键盘切换为额外两次操作，不计入已有指针开关往返计时。完整登录后的两入口、重连、真实高亮、移动设备与真实后端仍待验。

本地 main 引用仍是 541222b，HEAD 为输入基线 1b7d94c；未联网更新，未把本地旧 main 当作当前远端状态。历史审计与单活后端说明仅解释现状；本轮不涉及统一挂载、单进程、SQLite 或迁移。未提交、推送、部署或操作 GitHub。


## 2026-12-04 repair-1 高亮路径覆盖修复

本轮读取指定 repair-1/review.json 和 tests.log，阻断项为真实 highlight.js 成功路径缺少浏览器覆盖。前轮 367 项非 external、Black、Babel 成功只代表前轮候选。本轮仅修改浏览器专项及交接文档，不改变冻结构造、读取、服务契约或第二阶段范围，保留现有暂存改动和版本。

同一 external 节点现在分别运行 loaded/failed 两种模式，每种模式覆盖 1440×900、390×844 和原四样本加故障恢复，共 20 条记录。loaded 模式仅将应用请求的两个精确 CDN URL 从本地资源履行，不发起 CDN 网络请求；failed 模式阻断它们。其他非回环请求均拒绝。必须等待真实 `hljs.versionString == 11.11.1`、`data-highlighted=yes`、`.hljs-string` 节点及主题 stylesheet 规则加载成功，再检查正文、软换行逐行位置和总高度、真实剪贴板全文及前 12 字符。局部选区跨 DOM 文本节点创建，兼容高亮拆分；不使用伪 highlighter。失败模式确认 window.hljs 不存在且没有高亮节点。原开关、键盘、重开、隔离、截断及拒绝恢复断言保留。

受信运行器需要在工具准备环节提供 highlight.js **11.11.1** 的原版 `highlight.min.js` 与 `styles/github.min.css`（目录中命名为 `github.min.css`），通过 `STARDRIVE_BROWSER_HIGHLIGHT_ASSETS` 指向包含两文件的绝对目录。来源为应用现用 `https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.11.1/` 的对应资源。专项不自行下载，不在应用运行依赖或 CI 增加包；缺失文件明确失败，不跳过、不退化为模拟高亮。资源版本及 SHA-256 写入 `text-preview-highlight-assets.json`，结果增加 highlight_mode，截图按模式和视口分别保存。执行节点仍为 `tests/test_text_preview_browser.py::test_text_preview_browser`，并保留 `tests/test_image_preview_browser.py::test_image_preview_browser` 回归及 external 标记。新增本地资源准备要求需要运行器提供；本任务未修改运行器。

本轮唯一合成目录为 `/private/tmp/stardrive-model-limun1g1`。使用该目录和独立 uv 缓存离线执行媒体及文件列表专项，因为缺少锁定 passlib==1.7.4 缓存未启动；当前 .venv 也缺少 NiceGUI。固定资源获取因 DNS 不可用失败，未获得或伪造资源。本地 Python AST 解析通过；差异空白检查已执行。Black、完整非 external 门禁、Babel、两个 external 浏览器节点交由受信运行器，不能沿用旧通过结果。

输入没有 item.product.metrics。沿用前述操作及计时方法，20/20 为验收目标；按高亮模式分别记录打开等待、指针开关往返、场景完成、故障恢复耗时和成功率。本轮这些体验指标全部未测，缺少锁定依赖、固定高亮资源和浏览器工具，静态解析不代表浏览器验收。完整文件列表两入口、重连、移动设备及真实后端仍未验收。无提交、推送、部署或 GitHub 操作。


## 2026-12-04 本轮续修（20261204T091109）

本轮输入指定第一阶段“为文本预览增加可切换行号”。HEAD 为输入基线 `1b7d94c`，当前分支 `ai/feat/text-preview-navigation-s1`；暂存区及工作区已有候选全部保留。已读取指定 repair-2/review.json、tests.log、risk-run.log 和开发/复核记录。前轮普通门禁 367 项通过，专项 21 项通过；图片 Chromium 通过，文本 Chromium 因缺少 `STARDRIVE_BROWSER_HIGHLIGHT_ASSETS` 明确失败。这些是历史结果，不是本轮通过证据。输入的信号 15 也不代表浏览器验收成功。

保留工作区已有的跨域样式检查修复：本地 route.fulfill 不改变 CDN URL 的源，直接读取 link.sheet.cssRules 会受浏览器同源策略限制。改为等待真实 highlight.js 字符串节点的计算颜色 `rgb(3, 47, 98)`，本轮补充固定 11.11.1 github.min.css 的 href 断言；仍要求真实版本、生成高亮节点，并继续执行对齐、复制、键盘、降级与恢复检查。没有删除断言、伪造高亮器或放开外网。保留完整正文、布局镜像和原生开关方案，不改冻结构造、读取函数、存储契约或下一阶段正文查找。

本轮仅使用指定合成目录 `/private/tmp/stardrive-model-1l_srg_k`。执行 `STARDIVE_APP_DATA_DIR=/private/tmp/stardrive-model-1l_srg_k UV_CACHE_DIR=/private/tmp/stardrive-uv-cache uv run --locked --offline pytest tests/test_media_preview.py tests/test_file_browser_table.py -q`，因为缺少锁定 nicegui==3.11.1 缓存未启动。五个相关 Python 文件 AST 解析及 `git diff --check` 通过。依赖安装、Black、完整非 external pytest、Babel 交由受信运行器；文本和图片浏览器精确节点及 external 标记保留，不能以跳过代替成功。

输入无 item.product.metrics。本轮 20 场景成功率、打开等待、开关往返等待、场景完成和失败恢复时间均未测，原因是缺少锁定依赖及受管浏览器/固定高亮资源。运行器应在上述唯一目录按 loaded/failed × 两视口 × 四样本与恢复场景执行既定方法，读取 text-preview-results.json 和截图后报告实际数据；目标为 20/20，不能以单元测试耗时充当体验指标。完整登录后的两入口、重连、真实移动设备、OSS/S3、Docker 和业务验收仍未完成。

无提交、推送、GitHub 操作或部署；未读取真实应用数据或凭据。历史单活档案不覆盖统一挂载的长期目标，本阶段不改变单进程、SQLite 或多后端架构。

## 2026-12-08 合并冲突续修（20261208T090322）

本轮仅处理第一阶段及输入 repair_feedback 指定的合并失败。分支为 `ai/feat/text-preview-navigation-s1`，HEAD 为 `dde6984`；当前主分支依据输入提供的 `5ea9b73` 本地对象核对，未联网更新。已读取指定开发日志，历史失败分别涉及 TOML 解析及 CHANGELOG 冲突标记，不作为当前测试结论。

清除 README、CHANGELOG、pyproject.toml、uv.lock 和三个 Babel 字典中的冲突标记。保留输入 main 的管理员变更及 `2026.12.7` 版本，不分配新版本；文本行号变更置于未发布条目，历史版本记录保留。翻译合并保留行号与最后管理员两组消息，并补齐 POT 中行号预算提示的空 msgstr。保留既有正文、原生开关及辅助布局实现，不修改冻结函数、服务契约或下一阶段查找；不更改暂存区及其已有业务代码。

使用输入指定的锁定开发解释器：媒体、文件列表及管理员相关专项 104 项通过；完整非 external 回归在 `STARDIVE_APP_DATA_DIR=/private/tmp/stardrive-model-z0b5c6ok`、`--basetemp=/private/tmp/stardrive-model-z0b5c6ok/pytest` 下执行，396 passed、1 skipped、6 deselected。跳过不计为通过；外层运行器仍需独立完整门禁。Black 检查 147 个文件通过，Babel 编译通过，git diff --check HEAD 通过。另以 tomllib 解析项目及锁文件并断言项目版本一致；Babel 严格解析三个目录文件（各 508 条消息），核对行号和管理员消息同时存在，防止冲突消解丢失任一功能文案。

输入无 item.product.metrics。受管文本浏览器精确节点仍需执行 loaded/failed × 两视口 × 四样本与恢复场景，共 20 场景；唯一合成数据目录为 `/private/tmp/stardrive-model-z0b5c6ok`，历史章节目录不适用于本轮。沿用既定打开、指针/键盘开关、换行、全文及局部复制、关闭重开、隔离与拒绝恢复步骤；目标 20/20，操作步骤及打开等待、开关往返等待、失败恢复时间由 text-preview-results.json 实测。本轮未运行浏览器，成功率和等待指标均未测，原因是浏览器及固定真实高亮资源由受信运行器提供。文本和图片 external 标记及精确节点均保留。实际部署、真实后端、移动设备、Docker 与业务验收未执行。未提交、推送或操作 GitHub。
