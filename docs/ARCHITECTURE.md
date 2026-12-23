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
    FILE --> PROVIDER[注册表与当前档案的 Provider]
    PROVIDER --> LOCAL[本地磁盘]
    PROVIDER --> OSS[阿里云 OSS]
    PROVIDER --> S3[S3 兼容存储]
    B -. 短时授权的分片 PUT 和单文件 GET .-> OSS
    B -. 短时授权的分片 PUT 和单文件 GET .-> S3
    API --> OFFICE[LibreOffice]
```

- **装配与启动**。[`app/main.py`](../app/main.py) 和 [`app/bootstrap/`](../app/bootstrap/) 装配应用、路由及生命周期。启动时迁移数据库，载入主题、存储档案和用户管理状态。HTTP 存活探针为 `/api/healthz`。
- **身份与授权**。[`app/security/`](../app/security/) 管理账户会话和签名能力。公开 HTTP、页面回调及下载使用各自的服务端校验。签名令牌、登录会话和 API JWT 的用途不同。应用 HTTP 路由供自身客户端使用，通用第三方文件 API 尚未发布。
- **文件数据**。[`app/ui/`](../app/ui/) 与 [`app/api/`](../app/api/) 通过 [`app/services/`](../app/services/) 和 [`app/storage/`](../app/storage/) 执行文件操作。本地默认根为 `app_data/storage/users/<id>`，对象存储按 `<prefix>/users/<id>/` 隔离。数据库存储记录和档案，文件字节由后端保存。
- **持久化与配置**。SQLite 保存账号、主题、档案和下载记录。NiceGUI 持久化会话相关状态与 Service URL。稳定应用密钥用于会话、签名和档案凭据加密。备份需同时考虑数据库、数据卷和密钥。

## 原生存储驱动

[builtin.py](../app/storage/builtin.py) 显式注册内置驱动。[StorageRegistry](../app/storage/registry.py) 按持久化 ID 查询驱动、配置描述和可用性。[StorageProvider](../app/storage/provider.py) 负责解析配置、连接测试、激活约束和按用户构造后端。控制台根据同一声明生成表单，档案服务负责串行变更、加密与数据库读写。早期应用设置的导入集中在 [legacy_storage_profiles.py](../app/services/legacy_storage_profiles.py)。

[StorageBackend](../app/storage/base.py) 提供文件操作，驱动独立管理各自 SDK。OSS 和 S3 复用[对象路径、目录、查询与移动逻辑](../app/storage/common/object_storage.py)。预览通过可调用的本地路径接口选择直接读取或流式预览。新增驱动参照[驱动开发指南](DRIVER_DEVELOPMENT.md)。

## 混合传输

[`StorageCapabilities`](../app/storage/transfer.py) 分别声明可选的分片上传和下载签名能力。`StorageBackend` 默认只中转，新驱动可独立提供任一能力。`StorageManager` 根据当前后端和实例开关提供可用能力。浏览器无需识别厂商，部署要求见[浏览器直传](OPERATIONS.md#浏览器直传)。

- **上传**。NiceGUI 页面持有目标目录和档案，HTTP 控制请求逐次检查登录用户和目标。服务端 SDK 在用户根下创建分片任务，浏览器默认每个文件每批最多并发上传 3 片。分片默认从 8 MiB 起，按大小调整以限制在 10,000 片内，直传规划上限 5 TiB，实际以存储服务限制为准。页面按令牌分别跟踪直传任务，独立续签、合并、终止与过期。提交时由 SDK 分页列出分片，校验连续编号、每片大小及 ETag，再与中转共用写入限制、冲突和净增配额检查。有配额的账号按用户串行检查和写入，无限额账号允许无路径冲突的写入并行。只有服务端能合并。中断时尝试终止，合并结果不明时禁止自动重传。
- **上传链接**。独立的 `upload_links` 表保存随机链接标识、所有者、档案、相对目录和访问限制。访客页验证登录或匿名许可、可选访问码和目标目录后，通过条件更新原子计次。页面持有的上传目标绑定浏览器会话及需要登录时的账号。NiceGUI 打开队列和 HTTP 上传分别校验授权，按所有者串行检查配额与路径冲突，流结束前复核链接、账号和目标。访客仅使用中转，禁止覆盖、隐藏项和分片签名。链接标识不能用作下载令牌。
- **下载**。站内单文件先用原下载令牌和账号会话协商，服务端按记录剩余有效期签发短时 GET。浏览器探测范围读取及附件响应，成功后由浏览器原生下载。原 GET 保留中转和 Range，分享、预览、目录与多选归档沿用原流程。预签名不写入数据库。
- **资源边界**。直传链路不在 VPS 缓存文件正文。配额统计、对象查询和分片控制仍需访问后端。传输状态只在当前进程有效，不支持跨重启续传。外部写入与应用内的用户锁不互斥。

## 文件工作区

NiceGUI 保持单个文件表格、工具栏和上传队列。Vue 在本页处理光标和菜单，事件提交路径或范围。业务动作由 Python 从当前页重新查找条目，核对会话和活跃档案。批量确认冻结目标，上传独立绑定发起时的目录。预览与分享沿用已有权限和令牌。

文件页由 `table.py` 管理页面状态和动作，`file_view.py` 组装视图，`file_controls.js` 复用同一个 QTable 处理列表、网格、抽屉和键盘事件。缩略图经当前页授权后在服务端限量生成。搜索、媒体预览、上传队列和控制台各分区独立维护。主题加载共用变量、外壳、工作区、预览和传输样式。

侧栏的 `folder_tree.py` 从当前目录的首次读取结果和祖先路径生成可见节点，服务端只接受树中可见的路径。展开未读分支时使用独立的 `StorageManager.iter_directory` 遍历直接子项，保留目录名，按批显示。展开大目录会枚举这一层，缓存随页面刷新重建。切换目录、账号或档案后丢弃过期响应。

文件列表的目录枚举在 I/O 线程按页面串行执行。最多 100 项使用内存快照，更大目录由 `directory_cursor.py` 持有驱动迭代器和私有 SQLite 临时索引。默认按存储顺序向前读取，回翻复用已读条目。全局排序、筛选和定位会完成枚举。页面释放时关闭游标和临时库。详见[游标、性能和验收](WORKSPACE_NEXT.md)。

## 单实例交付边界

沿用 2026-11-06 的架构决定。NiceGUI 回调和会话、SQLite 写入以及活跃档案含单实例状态。单进程部署可在现有架构下验证隔离、迁移和恢复。

当前每个实例只有一个全局活跃存储档案，切换会改变可见文件空间。旧页面仍可能持有切换前的对象，现有链接没有独立的后端绑定。切换前结束传输，切换后刷新页面并核对旧链接。统一挂载是独立产品方向，涉及挂载身份、路径与配额隔离、旧链接、迁移和回滚。

扩展驱动时验证路径隔离、错误分类、流式读写、空目录、范围读取和取消。改变单实例、数据库或并发模型前，应提供产品需求、兼容方案、真实升级样本和恢复验证，由维护者确认。多副本、传输集群和通用插件平台各自评估。
