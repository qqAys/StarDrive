# 深层面包屑阶段验证

本地候选，基线为本轮输入的 `30cedbdd573b6038ac6ce4d859be272e265600c6`。
仅修改 `/home/` 文件表格面包屑，不变更存储、权限或持久化；补齐加载失败后的 Home 恢复入口。

## 实现取舍

锁文件为 NiceGUI 3.11.1。复用项目已有的原生 button，使用原生 menu/menu_item，
无需自定义 HTML、JavaScript 或升级依赖。保留首层、上级及当前目录的压缩方式，
完整累计路径标识隐藏项，避免重复名称混淆。菜单状态与失效标记均限于表格实例。
每次刷新即废弃旧回调，选择时关闭菜单后沿用 goto_func，加载失败时清除旧列表及页脚，显示错误和 Home 按钮，保留手动恢复方式。
浅层显示、Home、上级按钮和当前目录复制行为保留，避免改变既有操作习惯。

## 本轮检查与修复（2026-11-29）

- 当前分支为 `ai/feat/auto-browser-hidden-ancestor-menu-s1`，输入基线为
  `30cedbdd573b6038ac6ce4d859be272e265600c6`。本机 main 停留在历史提交
  `541222b`，不能代表当前远端 main；未访问远端，保留全部已有暂存候选。
- 已读取输入指定的 review.json、本轮 tests.log 和 repair-1 的失败日志、
  candidate.diff、输入及开发回执。历史复核要求的 Home 恢复与原生菜单事件回归
  已存在于当前候选，本轮未修改其实现或削弱其断言。
- 本轮运行器的既有结果为 **1 failed、350 passed、3 deselected**。
  唯一失败为版本测试硬编码 `2026.11.27`，而当前项目元数据为 `2026.11.29`。
  本轮改为模拟安装包元数据，严格验证返回值及包名称；新增未安装包时读取
  pyproject.toml 的回退回归。另保留配置版本不受环境变量覆盖的独立断言。
  未修改版本元数据或依赖。
- 定向验证命令：

  ```sh
  STARDIVE_APP_DATA_DIR=/private/tmp/stardrive-model-2xikkjq1 STARDRIVE_APP_DATA_DIR=/private/tmp/stardrive-model-2xikkjq1 UV_CACHE_DIR=/private/tmp/stardrive-uv-cache uv run --offline --locked --no-sync pytest tests/test_file_browser_table.py tests/test_version.py -q
  ```

  两个数据目录变量分别对应现有路径模块和配置字段。本地环境缺少 pytest 和
  NiceGUI，无法收集测试；锁定依赖安装、Python 自动格式化及完整门禁交运行器执行。
- 使用项目 Python 的三个相关文件 AST 检查通过，工作区及暂存区差异检查通过。
- 原生菜单回归属于服务端组件事件测试，不能替代真实浏览器、键盘、触屏或窄屏验收。
  未执行 Docker、真实 OSS、SMTP 或实际部署验证。

## 场景与体验测量（未测）

输入未提供 item.product.metrics；以下为阶段验收步骤，不能以单元测试时间代替体验测量。
使用隔离合成数据，数据目录固定为 `/private/tmp/stardrive-model-2xikkjq1`。
从正常 `/home/` 入口进入 `甲/重复/重复/丁/戊/己` 六层目录，另备浅层目录。
在桌面和窄屏分别通过鼠标、触屏以及 Tab/Enter/方向键/Escape 操作原生菜单：

1. 打开省略菜单，核对全部三个隐藏祖先，逐一选择并核对表格及面包屑路径。
   从当前深层目录跳转预计为打开菜单和选择目标两次激活，实际操作数未测。
2. 取消菜单，确认路径和选择不变；浅层无省略菜单，当前目录仍可复制路径。
3. 刷新后发送旧菜单操作，确认无法导航；在两个独立客户端分别操作，确认互不影响。
4. 用合成样本模拟目标目录消失或列表异常，确认菜单关闭，并通过 Home 恢复。
5. 记录各场景完成数/尝试数、点击到列表稳定等待时间和故障到 Home 恢复时间。
   完成率、首屏时间、交互等待及恢复时间均未测，原因是本轮缺少可运行的锁定依赖与浏览器环境。

回退本阶段代码和文档即可，无数据迁移或持久化恢复步骤。未提交、推送或部署。
