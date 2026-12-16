# 贡献指南

欢迎通过 [GitHub Issues](https://github.com/qqAys/StarDrive/issues/new/choose) 报告问题、提议功能或寻求帮助。请遵守[行为准则](CODE_OF_CONDUCT.md)。安全问题使用[私下报告渠道](SECURITY.md)。

## 开发环境

安装 Python 3.12 或以上版本和 [uv](https://docs.astral.sh/uv/)。在仓库根目录安装锁定依赖。

```sh
uv sync --locked --all-groups
```

运行应用见 [README 的快速开始](README.md#快速开始)。本地 `.env` 只存放开发凭据，使用临时库和独立数据目录。代码组织见[架构](docs/ARCHITECTURE.md)。

## 贡献存储驱动

从[驱动开发指南](docs/DRIVER_DEVELOPMENT.md)的可运行示例开始。新驱动在独立目录内实现，显式注册，补充契约样本、厂商专项和部署说明。请注明真实服务、模拟客户端及浏览器各自的验证范围。

## 代码检查与测试

项目使用 Black、pytest 和 Babel。提交前运行[本地门禁](AGENTS.md#本地门禁)。需要自动格式化时使用 `uv run --locked black .`。改动 GitHub Actions 后运行 `actionlint`。

针对改动验证正常操作、失败处理和兼容路径。按需从[浏览器和集成验收](tests/browser/README.md)选择手动用例和可选专项，记录是否使用实际浏览器、容器或真实后端。

## 翻译

在 [Weblate](https://hosted.weblate.org/projects/stardrive/) 参与翻译。改动界面文案时使用 `app.core.i18n._`，并更新翻译源文件。

```sh
uv run --locked pybabel extract -F babel.cfg -o app/locales/messages.pot .
uv run --locked pybabel update -i app/locales/messages.pot -d app/locales
uv run --locked pybabel compile -d app/locales
```

提交 `messages.pot` 和受影响的 `.po` 文件。编译生成的 `.mo` 仅供本地校验。

## 提交 PR

1. 从最新版 `main` 创建主题分支。一个 PR 聚焦一个可验收的变化。提交标题沿用 `fix(...):`、`feat(...):`、`docs(...):` 等项目惯例。
2. 使用 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md)，写明改动动机、复跑命令、验证结果和兼容影响。按需关联 Issue，更新相关指南和 [CHANGELOG](CHANGELOG.md)。
3. 根据复核意见补齐证据。AI 参与者参考 [AI 开发与自动维护](docs/AI_MAINTENANCE.md)中的权限和交接要求。
