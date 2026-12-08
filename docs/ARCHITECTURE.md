# 架构

StarDrive 使用 Python、NiceGUI/FastAPI、SQLModel、SQLite/Alembic 和 Babel。部署入口见[运维指南](OPERATIONS.md)，面向用户的能力见[使用指南](USER_GUIDE.md)。

```mermaid
flowchart LR
    B[浏览器] --> UI[NiceGUI 页面和事件]
    B --> API[FastAPI 接口]
    UI --> AUTH[账户与会话]
    API --> AUTH
    UI --> FILE[文件服务与 StorageManager]
    API --> FILE
    AUTH --> DB[(SQLite)]
    FILE --> DB
    FILE --> LOCAL[本地磁盘]
    FILE --> OSS[阿里云 OSS]
    FILE --> S3[S3 兼容存储]
    API --> OFFICE[LibreOffice]
```

- **装配与启动**。[`app/main.py`](../app/main.py) 和 [`app/bootstrap/`](../app/bootstrap/) 装配应用、路由及生命周期。启动时迁移数据库，载入主题、存储档案和用户管理状态。HTTP 存活探针为 `/api/healthz`。
- **身份与授权**。[`app/security/`](../app/security/) 管理账户会话和签名能力。公开 HTTP、页面回调及下载使用各自的服务端校验。签名令牌、登录会话和 API JWT 的用途不同。应用 HTTP 路由供自身客户端使用，通用第三方文件 API 尚未发布。
- **文件数据**。[`app/ui/`](../app/ui/) 与 [`app/api/`](../app/api/) 通过 [`app/services/`](../app/services/) 和 [`app/storage/`](../app/storage/) 执行文件操作。本地默认根为 `app_data/storage/users/<id>`，对象存储按 `<prefix>/users/<id>/` 隔离。数据库存储记录和档案，文件字节由后端保存。
- **持久化与配置**。SQLite 保存账号、主题、档案和下载记录。NiceGUI 持久化会话相关状态与 Service URL。稳定应用密钥用于会话、签名和档案凭据加密。备份需同时考虑数据库、数据卷和密钥。

## 单实例交付边界

沿用 2026-11-06 的架构决定。NiceGUI 回调和会话、SQLite 写入以及活跃档案含单实例状态。单进程部署可在现有架构下验证隔离、迁移和恢复。

当前每个实例只有一个全局活跃存储档案，切换会改变可见文件空间。旧页面仍可能持有切换前的对象，现有链接没有独立的后端绑定。切换前结束传输，切换后刷新页面并核对旧链接。统一挂载是独立产品方向，涉及挂载身份、路径与配额隔离、旧链接、迁移和回滚。

扩展驱动时验证路径隔离、错误分类、流式读写、空目录、范围读取和取消。改变单实例、数据库或并发模型前，应提供产品需求、兼容方案、真实升级样本和恢复验证，由维护者确认。多副本、传输集群和通用插件平台各自评估。
