# 浏览器和集成验收

从仓库根目录运行。使用临时 SQLite、独立工作目录、合成文件和专用测试账号。根据差异选择用例，记录源码提交、浏览器版本、视口和结果。普通 `pytest -m 'not external'` 不执行单独标注的浏览器和真实服务用例。

## 手动复验清单

用[隔离部署流程](../../docs/OPERATIONS.md#本机隔离部署)启动当前版本。有首装时从空库开始。浏览器覆盖桌面和窄屏，涉及触摸时补做触屏操作。

| 场景 | 观察结果 |
| --- | --- |
| 首装与账号 | 创建管理员、登录后上传和下载，重启仍能登录。测试普通账号无法访问控制台。旧版数据库兼容与恢复另用副本。 |
| 文件与搜索 | 准备超过一页的条目，包含 Unicode、零字节文件和重复命名的祖先目录。组合名称、类型、MiB 和日期区间，验证空结果、无效输入恢复、选择与分页、切换目录重置及深层导航。递归搜索验证换词、取消、失联与重试。 |
| 预览与下载 | 操作眼睛按钮、键盘预览、双击预览和菜单下载。用长行、Unicode 和末尾换行验证行号与复制；确认不再显示全屏按钮。多选下载后核对归档内容、空目录和摘要。 |
| 分享与会话 | 用另一个浏览器会话验证分享访问码、范围、到期和撤销。账号切换后检查原页面与链接的访问边界，未披露的安全问题走[私下报告](../../SECURITY.md)。 |
| 分享预览 | 运行 `share_controls.py`，用独立访客会话验证访问码、最后一次打开、嵌套目录、隐藏项、图片缩放、文本、PDF 和音频分段。检查停用、跨会话读取、临时缺失后重试及关闭返回。命令行可找到 LibreOffice 时另验超限和 RTF 转 PDF。 |
| 控制台链接管理 | 用普通账号创建两类链接，管理员搜索并筛选，核对访客已打开页面、创建者列表与停用、删除结果。确认删除时撤销管理员权限，检查操作被拒绝且文件保留。 |
| 文件故障回退 | 用隔离样本中断覆盖上传，核对旧文件摘要和暂存清理；断开归档下载，验证可重试。用测试后端核对部分移动或删除失败后的源和目标。 |

对应的常规回归包括 `tests/test_first_run_setup.py`、`tests/test_file_browser_filters.py`、`tests/test_file_browser_table.py`、`tests/test_search_dialog.py`、`tests/test_media_preview.py`、`tests/test_batch_download.py`、`tests/test_archive_backends.py`、`tests/test_local_upload.py` 和 `tests/test_file_operation_feedback.py`。

### 侧栏与快速查看复验

用 `workspace_acceptance.py` 验证逐层展开、深层目录刷新后定位、单分支失败、配额栏位置、预览上下键与关闭后的焦点。阻塞一个上传请求后切目录，核对悬浮按钮和页脚的几何尺寸、分页控件以及原目录的文件内容。S3 浏览器专项在 1280 和 390 像素视口上传多层目录后，从侧栏进入子目录再回到根目录。

### 上传队列复验

1. 分别在桌面和窄屏进入子目录，选择含中文、长文件名、零字节文件、两个子目录中同名文件的文件夹，追加单个文件。确认路径、数量、总大小、移除与清空。点击开始前，目标目录应无新增文件。
2. 在支持目录拖放的浏览器中拖入含空目录、点开头隐藏文件及超过 100 个文件的目录。核对默认跳过提示，切换 **忽略隐藏文件和文件夹** 后核对队列数量、目录层级和文件内容。选择器方式不要求保留空目录。
3. 再次上传同名文件，核对原内容未变。移除一项后确认覆盖，其余同名项才更新。中途停止、模拟网络中断和配额不足，核对已保存项、错误原因、重试和列表刷新。切换账号或档案后旧队列应无法继续写入。

### 文件页布局与触摸复验

1. 用中英文界面分别登录，检查默认主题和 liqi。在 1440、390 和 320 像素宽度检查长文件名、零字节文件、含特殊字符的名称和空目录。确认预览和更多操作按钮在屏内，页脚不会遮挡快捷键，页面和文件列表没有横向溢出。
2. 展开筛选，输入反向大小区间，修正为 0 到 0 并收起，核对按钮计数和匹配项。输入无匹配名称，在空结果处重置。输入框中使用退格和空格，确认目录不变。打开含子目录搜索，验证首条结果可见。
3. 轻触目录名进入，经过重复命名的多层目录后返回。进入批量选择，确认未选择时操作禁用，轻触目录时只更新选择，取消删除后文件仍在。退出多选后验证键盘预览、搜索和新建目录。
4. 控制台切换栏目，窄屏检查高亮、表格宽度和详情入口。账户页检查语言与密码控件，短窗口下检查登录表单可以滚动到提交按钮。

## 工作区专项

先按下方步骤建立工具环境，另装采样用的 psutil。下列脚本从仓库根目录执行，每次传入不存在的新目录。脚本启动回环地址的应用和独立 SQLite，创建合成数据，输出截图与测量结果。输出目录含临时凭据、数据库和日志，分享时只取已检查的截图和统计 JSON。

```sh
tools="$STARDRIVE_BROWSER_TOOLS_PYTHON"
uv pip install --python "$tools" psutil
"$tools" -m playwright install webkit
uv run --locked pybabel compile -d app/locales
"$tools" tests/browser/upload_queue.py "$browser_run/queue"
"$tools" tests/browser/deep_folders.py "$browser_run/tree"
"$tools" tests/browser/workspace_acceptance.py "$browser_run/workspace"
"$tools" tests/browser/recursive_search.py "$browser_run/recursive-search"
"$tools" tests/browser/workspace_views.py "$browser_run/views"
"$tools" tests/browser/workspace_operations.py "$browser_run/operations"
"$tools" tests/browser/share_controls.py "$browser_run/shares"
"$tools" tests/browser/admin_links.py "$browser_run/admin-links"
"$tools" tests/browser/upload_links.py "$browser_run/upload-links"
SD_THEME=liqi SD_BROWSER=webkit "$tools" tests/browser/upload_links.py "$browser_run/upload-links-liqi"
"$tools" tests/browser/workspace_appearance.py "$browser_run/default"
SD_THEME=custom "$tools" tests/browser/workspace_appearance.py "$browser_run/custom"
SD_THEME=liqi SD_BROWSER=webkit "$tools" tests/browser/workspace_appearance.py "$browser_run/liqi"
SD_LOOPS=100 "$tools" tests/browser/workspace_benchmark.py "$browser_run/measure"
```

浏览器对比在两份源码中分别执行对应版本的 `workspace_benchmark.py`，使用相同的 `SD_LOOPS` 和不同输出目录。模拟延迟挂在各版本实际使用的枚举入口。WebKit 与触摸模拟不替代真机。

驱动基准在临时目录创建最多十万个空文件，对象响应由脚本按请求分页构造。以下命令从新版根目录取得脚本路径，对比时保留绝对路径并切到待测源码根目录再执行后三行。两份源码都需准备锁定依赖和翻译。

```sh
bench="$PWD/tests/browser/directory_benchmark.py"
export STARDRIVE_APP_SECRET="$(openssl rand -hex 32)"
export STARDIVE_APP_DATA_DIR="$(mktemp -d)"
PYTHONPATH=. uv run --locked python "$bench"
```

输出依次为首屏毫秒数、RSS 增量 MiB、首屏列举请求数、完成全局名称排序的累计毫秒数和累计列举请求数。详见[工作区验收](../../docs/WORKSPACE_NEXT.md)。

在新版上单独执行完整性检查。第一条命令对三个规模逐页检查路径集合、总数和后续排序的请求数。第二条命令需先按下文安装 Moto，以回环服务验证跨 SDK 页、回翻、筛选、隐藏项和用户隔离。服务仅使用临时合成对象。

```sh
PYTHONPATH=. uv run --locked python "$bench" --verify-pages
"$tools" tests/browser/s3_cursor.py
```

## Chromium 专项

浏览器依赖安装到独立工具环境。可用 `STARDRIVE_BROWSER_CHROMIUM` 指定已有 Chromium 可执行文件。

```sh
uv sync --locked --all-groups
browser_run="$(mktemp -d)"
uv venv "$browser_run/tools" --python 3.12
uv pip install --python "$browser_run/tools/bin/python" 'playwright==1.65.2' 'moto[server]==5.2.6'
"$browser_run/tools/bin/python" -m playwright install chromium
export STARDRIVE_BROWSER_TOOLS_PYTHON="$browser_run/tools/bin/python"

STARDIVE_APP_DATA_DIR="$browser_run/app-data" \
uv run --locked pytest -m external tests/test_image_preview_browser.py tests/test_last_admin_browser.py

STARDRIVE_BROWSER_OUTPUT="$browser_run/s3" \
uv run --locked pytest -m external tests/test_s3_console_browser.py
```

- 图片检查本地与模拟 OSS 来源的缩放、按键关闭、缺失文件和恢复。管理员专项覆盖撤权、停用、软删除、部分批量结果和两种视口。
- 文本预览专项需要本地的上游 highlight.js 11.11.1 文件 `highlight.min.js` 和 `github.min.css`。通过 `STARDRIVE_BROWSER_HIGHLIGHT_ASSETS` 指向包含它们的目录，继续使用隔离数据目录。

  ```sh
  export STARDRIVE_BROWSER_HIGHLIGHT_ASSETS=/absolute/path/to/highlight-assets
  STARDIVE_APP_DATA_DIR="$browser_run/app-data" \
  uv run --locked pytest -m external tests/test_text_preview_browser.py
  ```

- 文本正文查找沿用精确节点 `tests/test_text_preview_browser.py::test_text_preview_browser`（保留 external）。在 1440×900 与 390×844、真实高亮成功与加载失败两种模式下，使用空文件、CRLF/Unicode 代码、密集换行和超限长行合成样本。使用三个相隔 60 个逻辑行、带长前缀的匹配，独立重建正文 DOM Range，核对首项、末项、双向循环及保持查询时切换换行后的目标可见性与所有标记矩形位置。检查无匹配、空格查询、字面匹配、循环上下定位、Escape 清空、重开清空、原正文及剪贴板不变，并记录 `search_task_seconds`、打开等待和读取失败恢复耗时。浏览器结果写入 `text-preview-results.json`；本阶段开发侧未执行浏览器，成功率和交互耗时均未测，须以运行器本轮无跳过回执为准。组件夹具加文件列表入口回归不能替代完整登录入口、真实后端和移动设备验收。

- 文本查找回归还保持查询及自动换行，在同一弹窗切换 640/390/1440 像素视口，逐行校验行号和当前匹配标记；延迟提供真实高亮脚本，验证异步高亮后的坐标、关闭监听清理与重开查询重置。浏览器回执前，成功率、交互等待及失败恢复时间均为未测；运行器使用本轮隔离目录记录实际结果。

- 文本长预览继续严格检查逐行位置及正文总高度（总高度误差小于 2px）；失败时输出偏移行、正文/镜像坐标、行高与总高度差。正文与镜像采用相同的行高，避免默认字号下的小数行高舍入累积。自动换行使用 `break-spaces`，使正文换行符前与镜像块末尾的空格采用相同折行规则；样本包含长行末尾空格、连续空格及制表符，保留全文/局部复制检查。此修复尚待运行器的真实 Chromium 回执确认，不能用普通测试结果推定布局通过。

- S3 专项以完整应用、临时 SQLite 和仅监听回环地址的 Moto 服务运行。boto3 实际发送 HTTP。核对允许跨域时的双分片 PUT、单文件 GET 和下载摘要，并在来源未放行时核对同源中转及分片清理。另覆盖档案配置、单文件和多层文件夹上传、同名跳过及确认覆盖、双用户隔离、重启、失败恢复和切回。CLI 结果、JSON、日志和截图写入各自输出目录。S3 专项指定的新目录不能含已有测试库。

保留实际结果和对应日志，区分跳过与通过。合成浏览器结果只适用于所用浏览器与后端，真实移动设备、实际容器交互和真实服务独立留证。历史交付见[深层面包屑 PR #27](https://github.com/qqAys/StarDrive/pull/27)、[日期筛选 PR #28](https://github.com/qqAys/StarDrive/pull/28)、[图片全屏 PR #30](https://github.com/qqAys/StarDrive/pull/30)、[文本行号 PR #35](https://github.com/qqAys/StarDrive/pull/35) 及 [S3 驱动 PR #24](https://github.com/qqAys/StarDrive/pull/24)和[管理台 PR #25](https://github.com/qqAys/StarDrive/pull/25)。

## 真实 OSS 归档验收

1. 使用专用测试 Bucket 或前缀。配置 [OSS 契约环境](../integration/test_aliyun_oss_live.py)所列的测试选项，运行 `uv run --locked pytest tests/integration/test_aliyun_oss_live.py` 验证测试对象的写入、读取和清理。
2. 在独立 StarDrive 实例中使用测试账号上传文本、空目录、零字节文件和含 Unicode 的文件名。记录文件的 SHA-256，同时选择目录和另一个文件下载。
3. 用 `tar -tzf` 核对路径、空目录和唯一性，用 `tar -xOf` 读取归档内样本并比对摘要。重复选择目录及其子项，检查完整目录树并确保路径只出现一次。
4. 记录后端及适用范围，清理本次合成样本。分页与故障清理亦有 [常规回归](../test_archive_backends.py)，真实服务结果单独记录。

真实 SMTP 按 [SMTP 契约测试](../integration/test_smtp_live.py)配置专用服务及收件人，运行 `uv run --locked pytest tests/integration/test_smtp_live.py`。S3 的 Moto 回归可独立运行，真实 S3 兼容服务仍需以测试账号、专用前缀和实际权限单独验收。
