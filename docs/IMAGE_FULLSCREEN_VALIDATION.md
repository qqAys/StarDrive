# 图片全屏预览验证

范围：image-preview-inspection 第 2 阶段，基线 `1d6e66b`。
仅图片容器进入全屏，复用现有图片来源、会话校验和缩放控件；
不改变路由、权限、存储、数据库或 MediaDialog 构造契约。
NiceGUI 仍锁定为 3.11.1，应用依赖没有升级。回退本阶段代码即可恢复。

## 交互及失败恢复

- 用户点击按钮时直接请求 Fullscreen API，拒绝或不支持时提示并保留缩放。
- 元素 fullscreenchange 同步按钮状态，进入后隐藏图片元数据，退出恢复。
- 全屏内按 Escape 退出但保留弹窗，再按 Escape 关闭；聚焦按钮也适用。
  容器补充 Escape 退出处理，兼容不自动消费该键的浏览器执行环境。
- 关闭、取消和重新打开清理当前容器状态；不注册 document 全局监听器。
- 浏览器测试等待弹窗入场动画完成后测量尺寸，保持退出后布局恢复断言。

## 本轮修复与验证状态

本轮输入为 20261202T093712-unpcsdb6；读取指定 repair-3/review.json、
tests.log 和 risk-run.log。前轮普通门禁为 365 通过、1 失败：浏览器节点
被误纳入普通门禁，缺少 STARDRIVE_BROWSER_TOOLS_PYTHON。前轮专项
22 通过、1 筛除；这些均不是当前树的浏览器通过证据。

接手时工作树已有全屏实现、Escape 退出补充及等待弹窗动画结束的浏览器修复，
本轮保留。浏览器节点保留 external 标记；缺工具时仍明确失败，不改为跳过。
本轮补充 API 不支持时的真实浏览器回归：显示反馈、保持非全屏、缩放及复位可用；
保留拒绝请求、按钮及 Escape 退出、四角滚动、关闭重开和多客户端断言。

尝试使用本树 .venv 执行图片专项，启动失败：No module named pytest。
锁定依赖安装、Black、完整 pytest、Babel 和浏览器专项交由受信运行器执行。
历史草稿中的 Chromium 通过数和耗时在本轮指定证据中无对应成功回执，
不能作为当前结果；本轮真实浏览器尚未执行。

输入没有 item.product.metrics，也未提供独立共享计划或待决 research。
首屏、交互等待、完成率、失败恢复及旧版基线均**未测**，不声称体验收益。
实际 /home/、真实 OSS、实体移动设备、重连、Docker 及业务验收未执行；未部署。
长期统一挂载目标、单进程和 SQLite 分别保持原范围，不在本阶段调整。

## 场景与测量方法

仅使用 `/private/tmp/stardrive-model-h3i2v3y5` 合成样本，视口 1440×900、390×844；
宽图 2400×1200、长图 1200×2400、小图 32×16 和失败图片。
组件套件覆盖本地和合成 OSS 来源共 16 组；运行器成功回执才算通过。
实际 /home/ 待测步骤：选中文件后空格打开，点击全屏、缩放、Escape 退出、关闭及重开；
分别记录输入到图片可见、全屏及退出布局稳定、失败提示及恢复缩放的等待时间，
以及成功次数/尝试次数。正常路径打开和进入全屏共 2 次操作，拒绝后应可直接点击缩放。
目标为所有场景成功、退出后弹窗可用、图片四角可达、重复开关无状态残留。
组件记录 fullscreen_sequence_seconds 为整段操作墙钟时间，不等于单次交互延迟。

## 可重放的浏览器专项

浏览器用例保留 external 标记，普通 CI 运行 `pytest -m 'not external'`。
受信本机运行器在独立复核要求该精确节点后，提供独立固定版本
Playwright/Chromium 和锁定应用解释器，在隔离样本目录及回环网络中执行
`tests/test_image_preview_browser.py::test_image_preview_browser`。
它与普通专项共同核验 JUnit；缺失、跳过或失败都阻断交付。

手动复测需设置 `STARDRIVE_BROWSER_TOOLS_PYTHON`、
`PLAYWRIGHT_BROWSERS_PATH`、`STARDRIVE_BROWSER_APP_PYTHON` 和
`STARDIVE_APP_DATA_DIR`（仓库外独立目录），再用锁定应用环境运行上述节点。
工具依赖单独安装，不加入应用运行时依赖。
