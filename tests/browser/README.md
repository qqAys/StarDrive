# 浏览器和集成验收

从仓库根目录运行。使用临时 SQLite、独立工作目录、合成文件和专用测试账号。根据差异选择用例，记录源码提交、浏览器版本、视口和结果。普通 `pytest -m 'not external'` 不执行单独标注的浏览器和真实服务用例。

## 手动复验清单

用[隔离部署流程](../../docs/OPERATIONS.md#本机隔离部署)启动当前版本。有首装时从空库开始。浏览器覆盖桌面和窄屏，涉及触摸时补做触屏操作。

| 场景 | 观察结果 |
| --- | --- |
| 首装与账号 | 创建管理员、登录后上传和下载，重启仍能登录。测试普通账号无法访问控制台。旧版数据库兼容与恢复另用副本。 |
| 文件与搜索 | 准备超过一页的条目，包含 Unicode、零字节文件和重复命名的祖先目录。组合名称、类型、MiB 和日期区间，验证空结果、无效输入恢复、选择与分页、切换目录重置及深层导航。递归搜索验证换词、取消、失联与重试。 |
| 预览与下载 | 操作眼睛按钮、键盘预览和双击下载。用长行、Unicode 和末尾换行验证行号与复制；在支持的浏览器检查全屏退出。多选下载后核对归档内容、空目录和摘要。 |
| 分享与会话 | 用另一个浏览器会话验证分享访问码、范围、到期和撤销。账号切换后检查原页面与链接的访问边界，未披露的安全问题走[私下报告](../../SECURITY.md)。 |
| 文件故障回退 | 用隔离样本中断覆盖上传，核对旧文件摘要和暂存清理；断开归档下载，验证可重试。用测试后端核对部分移动或删除失败后的源和目标。 |

对应的常规回归包括 `tests/test_first_run_setup.py`、`tests/test_file_browser_filters.py`、`tests/test_file_browser_table.py`、`tests/test_search_dialog.py`、`tests/test_media_preview.py`、`tests/test_batch_download.py`、`tests/test_archive_backends.py`、`tests/test_local_upload.py` 和 `tests/test_file_operation_feedback.py`。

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

- 图片检查本地与模拟 OSS 来源的缩放、全屏、缺失文件和恢复。管理员专项覆盖撤权、停用、软删除、部分批量结果和两种视口。
- 文本预览专项需要本地的上游 highlight.js 11.11.1 文件 `highlight.min.js` 和 `github.min.css`。通过 `STARDRIVE_BROWSER_HIGHLIGHT_ASSETS` 指向包含它们的目录，继续使用隔离数据目录。

  ```sh
  export STARDRIVE_BROWSER_HIGHLIGHT_ASSETS=/absolute/path/to/highlight-assets
  STARDIVE_APP_DATA_DIR="$browser_run/app-data" \
  uv run --locked pytest -m external tests/test_text_preview_browser.py
  ```

- S3 专项以完整应用、临时 SQLite 和仅监听回环地址的 Moto 服务运行。boto3 实际发送 HTTP，覆盖档案配置、双用户隔离、重启、失败恢复和切回。CLI 结果、JSON、日志和截图写入各自输出目录。S3 专项指定的新目录不能含已有测试库。

保留实际结果和对应日志，区分跳过与通过。合成浏览器结果只适用于所用浏览器与后端，真实移动设备、实际容器交互和真实服务独立留证。历史交付见[深层面包屑 PR #27](https://github.com/qqAys/StarDrive/pull/27)、[日期筛选 PR #28](https://github.com/qqAys/StarDrive/pull/28)、[图片全屏 PR #30](https://github.com/qqAys/StarDrive/pull/30)、[文本行号 PR #35](https://github.com/qqAys/StarDrive/pull/35) 及 [S3 驱动 PR #24](https://github.com/qqAys/StarDrive/pull/24)和[管理台 PR #25](https://github.com/qqAys/StarDrive/pull/25)。

## 真实 OSS 归档验收

1. 使用专用测试 Bucket 或前缀。配置 [OSS 契约环境](../integration/test_aliyun_oss_live.py)所列的测试选项，运行 `uv run --locked pytest tests/integration/test_aliyun_oss_live.py` 验证测试对象的写入、读取和清理。
2. 在独立 StarDrive 实例中使用测试账号上传文本、空目录、零字节文件和含 Unicode 的文件名。记录文件的 SHA-256，同时选择目录和另一个文件下载。
3. 用 `tar -tzf` 核对路径、空目录和唯一性，用 `tar -xOf` 读取归档内样本并比对摘要。重复选择目录及其子项，检查完整目录树并确保路径只出现一次。
4. 记录后端及适用范围，清理本次合成样本。分页与故障清理亦有 [常规回归](../test_archive_backends.py)，真实服务结果单独记录。

真实 SMTP 按 [SMTP 契约测试](../integration/test_smtp_live.py)配置专用服务及收件人，运行 `uv run --locked pytest tests/integration/test_smtp_live.py`。S3 的 Moto 回归可独立运行，真实 S3 兼容服务仍需以测试账号、专用前缀和实际权限单独验收。
