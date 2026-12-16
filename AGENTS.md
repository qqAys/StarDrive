# StarDrive 仓库维护指南

StarDrive 是单实例自托管文件管理应用，当前处于开发预览。接手前核对分支、远端、暂存区和工作区，保留已有改动。开发和复现使用独立工作树、临时数据库和合成数据。

## 先读这些入口

- [README](README.md)和[使用指南](docs/USER_GUIDE.md)说明当前功能及其限制。
- [架构](docs/ARCHITECTURE.md)说明代码职责、授权边界和单实例决策。
- [维护方向与待验证事项](docs/AI_MAINTENANCE.md#维护方向与待验证事项)汇总路线图和持续审查项。[交付与生产就绪](docs/AI_MAINTENANCE.md#交付与生产就绪)记录现行验收门槛。
- [AI 开发与自动维护](docs/AI_MAINTENANCE.md)说明任务授权、复核、续跑、合并和发布。普通开发者参阅[贡献指南](CONTRIBUTING.md)。

## 开发边界

- 存储驱动遵循[驱动开发指南](docs/DRIVER_DEVELOPMENT.md)。原生 SDK 限于各自驱动目录，显式注册，按契约与能力接入业务和表单。
- 对 FastAPI 端点和 NiceGUI 回调分别验证服务端授权。保持用户根隔离、流式读写和错误映射。
- 涉及历史数据库时使用可恢复备份和对应版本的 schema 样本。兼容本地、阿里云 OSS 与 S3 档案，保持全局单活边界。
- UI 文案使用 `app.core.i18n._` 并同步 Babel 字典。用户行为变更同步对应指南和 [CHANGELOG](CHANGELOG.md)。
- 对外提交、推送、合并或发布按当前任务授权执行。改变架构、认证授权、数据库迁移、不兼容 API、大范围依赖、生产设置和正式发布时，按维护手册核对审批边界。未披露的安全问题走[私下报告流程](SECURITY.md)。

## 本地门禁

```sh
uv sync --locked --all-groups
uv run --locked black --check .
uv run --locked pytest -m 'not external'
uv run --locked pybabel compile -d app/locales
```

修改 GitHub Actions 时运行 `actionlint`。涉及持久化、HTTP 或 UI 时验证正常入口和失败路径。附上匹配当前提交的证据，标明真实服务、Docker 和浏览器的实际执行状态。
