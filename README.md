# <img src="app/static/android-chrome-512x512.png" width="28" height="28" alt=""> StarDrive

StarDrive 是面向个人和小团队的自托管文件管理应用。通过浏览器[上传文件和文件夹](docs/USER_GUIDE.md#上传文件和文件夹)，整理、搜索、预览和分享文件，也可用[上传链接](docs/USER_GUIDE.md#用上传链接接收文件)接收文件。单实例使用 SQLite，可在本地磁盘、阿里云 OSS 和 S3 兼容存储档案之间切换。

OSS 和 S3 支持[浏览器直传](docs/OPERATIONS.md#浏览器直传)。服务端负责权限、签名和合并，文件内容可直接在浏览器和对象存储之间传输，减少 VPS 的带宽与临时磁盘占用。无法直连时保留服务端中转。

StarDrive is a self-hosted web file manager for individuals and small teams.

> [!WARNING]
> StarDrive 处于开发预览阶段。请使用独立实例和测试数据试用，避免在生产环境中存储重要或敏感数据。

## 快速开始

1. 安装 [uv](https://docs.astral.sh/uv/)，克隆仓库后进入项目根目录。

   ```sh
   git clone https://github.com/qqAys/StarDrive.git
   cd StarDrive
   cp .env.example .env
   openssl rand -hex 32
   openssl rand -hex 32
   ```

2. 将两次生成的值分别填入 `.env` 的 `STARDRIVE_APP_SECRET` 和 `STARDRIVE_APP_SETUP_TOKEN`。应用密钥需稳定保存，安装凭据只用于空实例首装。
3. 安装依赖、编译翻译并从本机回环地址启动。

   ```sh
   uv sync --locked
   uv run --locked pybabel compile -d app/locales
   STARDRIVE_APP_HOST=127.0.0.1 uv run --locked -m app.main
   ```

4. 打开 [登录页](http://127.0.0.1:8080/login/)，用安装凭据创建管理员。登录后上传一个测试文件，再下载并核对内容。完成首装后从配置移除安装凭据并重启。

也可使用 Docker Compose 启动。通过 HTTPS 反代首装前先[配置可信反向代理](docs/OPERATIONS.md#可信反向代理)。镜像选择、数据卷和端口见 [部署与运维](docs/OPERATIONS.md#docker-部署)。

## 文档

| 我想做什么 | 从这里开始 |
| --- | --- |
| 上传、筛选、预览或分享文件 | [使用指南](docs/USER_GUIDE.md) |
| 部署、升级、配置存储或恢复数据 | [部署与运维](docs/OPERATIONS.md) |
| 新增存储驱动、编写契约测试 | [驱动开发指南](docs/DRIVER_DEVELOPMENT.md) |
| 搭建开发环境、参与翻译或提交 PR | [贡献指南](CONTRIBUTING.md) |
| 查看架构边界或接手 AI 开发 | [架构](docs/ARCHITECTURE.md)、[AI 开发入口](AGENTS.md)、[AI 开发与自动维护](docs/AI_MAINTENANCE.md) |
| 查看版本和镜像 | [Release](https://github.com/qqAys/StarDrive/releases)、[变更记录](CHANGELOG.md) |

普通问题与建议可提交到 [GitHub Issues](https://github.com/qqAys/StarDrive/issues/new/choose)。安全问题请按 [安全政策](SECURITY.md) 私下报告。

项目基于 [NiceGUI](https://github.com/zauberzeug/nicegui)，采用 [MIT 许可证](LICENSE)。
