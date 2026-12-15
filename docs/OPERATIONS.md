# 部署与运维

StarDrive 当前处于开发预览，适用于使用测试数据的单实例试用。系统边界见[架构](ARCHITECTURE.md)。

## 本机隔离部署

源码安装见[快速开始](../README.md#快速开始)。若要运行一次性测试，从项目根目录安装依赖并编译翻译，再启动应用。

```sh
uv sync --locked
uv run --locked pybabel compile -d app/locales
STARDIVE_APP_DATA_DIR="$(mktemp -d)" \
STARDRIVE_APP_SECRET="$(openssl rand -hex 32)" \
STARDRIVE_APP_HOST=127.0.0.1 STARDRIVE_APP_PORT=8080 \
uv run --locked -m app.main
```

要在空库创建管理员，先生成并在启动环境中设置单独的 `STARDRIVE_APP_SETUP_TOKEN`。用于后续重启或备份还原的实例应持续保存同一个应用密钥和数据目录。隔离数据目录由进程环境读取。

## Docker 部署

在仓库根目录将 `.env.example` 复制为 `.env`，填写稳定的应用密钥和本次空实例的安装凭据。自建镜像的 Compose 只绑定宿主机回环地址。

```sh
docker compose -f docker-compose.build.yml up --build
```

默认 Compose 使用 `qqays/stardrive:latest`，将 8080 端口映射到宿主机所有接口。启动前按部署范围调整端口绑定和[镜像标签](https://github.com/qqAys/StarDrive/releases)，需要可复现时固定版本或摘要。

```sh
docker compose up -d
```

两份 Compose 都将宿主机 `./app_data` 映射到 `/opt/stardrive/app_data`，默认只向容器传递应用密钥和安装凭据。其他设置需在 Compose 的 `environment` 中显式添加。使用独立数据卷，确认容器可写。

## 首次管理员登录

空库启动后访问 `/login/`。当配置了至少 32 个字符的 `STARDRIVE_APP_SETUP_TOKEN` 时，打开首装页，提交安装凭据、自选邮箱、密码和确认密码。可用 `openssl rand -hex 32` 生成凭据，与应用密钥分别保存。密码需至少 8 个字符，包含大小写字母、数字和特殊字符，最多 72 UTF-8 字节。未提供有效安装凭据时页面显示配置指引。

创建完成后返回登录页。使用该账号登录并上传、预览、下载测试文件。完成后移除安装凭据并重启。账号和完成标记一起保存，停用或软删除账号也不会重新开启首装。保留已有实例的账号与密码，旧临时密码仍需登录后改密。

### 管理员密码恢复

停止服务并备份，使用同版本代码、同一配置和数据目录，在私有交互终端执行下列命令。

```sh
uv run --locked -m app.recover_initial_admin
```

容器部署应停止原服务，再用同版本镜像、同一数据卷和交互终端运行该模块。先将 `STARDRIVE_APP_INIT_USER` 设置为需要恢复的现有启用管理员邮箱。命令重置指定管理员密码，撤销旧会话和邮件重置链接，并一次性输出临时密码。启动后在浏览器完成改密。包含待改密账号的数据库会拒绝不安全的降级。已有实例缺少可用管理员时，需按备份恢复路径另行处理。

### 管理员交接

在 **控制台 → 用户管理** 先启用替代账号并授予管理员权限，确认其可登录后再停用、撤权或软删除原管理员。系统会拒绝移除最后一名已启用且未删除的管理员。批量停用与软删除逐项提交，可能部分成功。以通知和刷新后的列表核对实际结果，刷新失败时重新查询，指定替代管理员后再重试被拒绝的项。

## 对外访问与分享地址

经反代远程访问时使用 HTTPS，支持 WebSocket 升级并保留原始 Host。仅信任已知代理转发的协议，使应用识别的地址与浏览器一致。按单个文件大小设置请求体和代理超时限制。上传使用同源 `PUT /api/upload`，1 MiB 及以上的文件会先用 `POST /api/upload/check` 检查冲突和配额。允许这些方法和 `X-Upload-*` 请求头，按需关闭上传请求缓冲以保持流式传输。安装凭据通过表单输入，避免把凭据放入 URL 或日志。

在 **控制台 → Overview** 配置收件人可访问的完整 Service URL，再创建对外分享。站内单文件、目录和多选下载使用同源地址，对 Service URL 无依赖。密码重置优先使用显式配置的外部地址。

## 常用配置

源码运行读取进程环境与当前目录的 `.env`。仅由进程环境读取的项在表中单独说明。

| 变量 | 用途与默认值 |
| --- | --- |
| `STARDRIVE_APP_SECRET` | 必填，旧名 `APP_SECRET` 兼容。用于会话、链接签名和档案凭据解密。 |
| `STARDIVE_APP_DATA_DIR` | 实际运行目录，变量名少一个 R。仅从进程环境读取，默认项目根下 `app_data`。可使用绝对路径或项目根相对路径。 |
| `STARDRIVE_APP_HOST`、`STARDRIVE_APP_PORT` | 默认 `0.0.0.0` 和 `8080`。本机试用使用回环地址。 |
| `STARDRIVE_APP_SETUP_TOKEN`、`STARDRIVE_APP_INIT_USER` | 空实例安装凭据和离线恢复的目标邮箱。恢复目标默认 `admin@stardrive.abc`。 |
| `STARDRIVE_APP_ALLOW_REGISTRATION` | 注册策略的初始化默认值，默认开启，随后由控制台管理。未完成首装时关闭注册。 |
| `STARDRIVE_APP_DEFAULT_USER_QUOTA_BYTES` | 新普通用户默认配额，默认为 10 GiB。 |
| `STARDRIVE_APP_DEFAULT_LANGUAGE`、`STARDRIVE_LOG_LEVEL` | 默认 `en-US` 和 `INFO`。 |
| `STARDRIVE_LOCAL_DB_DSN` | 默认指向数据目录内的 SQLite 文件。覆盖后按实际位置备份数据库及关联文件。 |
| `STARDRIVE_SMTP_HOST`、`STARDRIVE_SMTP_PORT`、`STARDRIVE_SMTP_SENDER` | 密码重置邮件配置。端口默认 587，`STARDRIVE_SMTP_USE_TLS` 默认开启。按需要配置 `STARDRIVE_SMTP_USERNAME` 和 `STARDRIVE_SMTP_PASSWORD`。 |
| `STARDRIVE_PASSWORD_RESET_BASE_URL` | 建议设为用户可访问的 HTTPS 绝对地址。未设置时尝试使用 Service URL。 |
| `STARDRIVE_DEBUG` | 默认关闭，调试输出仅用于隔离环境。 |

## 存储档案

多个档案可以共存，每个实例同一时间使用一个活跃档案。切换前结束传输并记录原档案，切换后刷新旧页面，检查原链接与当前文件列表。切换不会复制或合并文件。对象存储使用 `<prefix>/users/<user_id>/` 分隔用户数据。档案凭据加密保存，恢复时需要原应用密钥。

### 阿里云 OSS

管理员按控制台要求配置 Region、endpoint、Bucket、AccessKey 与可选前缀，再校验和切换。驱动使用官方 OSS SDK V2，Region 必填。连通检查读取 Bucket 信息，对象列举、读写、复制、删除和分段上传需相应权限。验证时使用专用账号或受限前缀。服务端代理文件操作，上传和 Office 转换需预留临时磁盘空间。

OSS 批量删除每批最多 1000 项并逐项核对结果。移动在复制完成后才删除源。发现失败时刷新列表，核对源与目标内容后再决定重试。缺少删除确认时会停止后续批次，已成功删除的对象无法由应用恢复。真实 OSS 归档故障与分页有独立验收方法，见[浏览器和集成验收](../tests/browser/README.md#真实-oss-归档验收)。

### S3 管理台与恢复

管理员在 **控制台 → Storage backend** 建立 S3 兼容档案，填写 HTTP/HTTPS endpoint、Region、Bucket、可选前缀和凭据。endpoint 只接受完整 origin，Bucket 名称无需路径或 ARN。使用可信目的地，远程连接优先使用 HTTPS。驱动使用 path-style、显式凭据和固定目的地，连接超时 5 秒、读取超时 30 秒，最多尝试 3 次。

保存档案后执行测试，成功后激活。测试在 `<prefix>/.stardrive-probes/` 使用唯一合成对象验证写入、读回和删除，浏览文件还需要列表和相应前缀权限。启用 Bucket 版本控制时需设置合适的生命周期规则。若清理失败，核对测试前缀内本次探测的残留后重试。编辑凭据留空可保留原值，修改后须重新测试。活跃 S3 档案应先切回另一档案再编辑。

上传使用 8 MiB 分段，短文件和空文件直接 PUT。异常或取消会尝试终止未完成的分段任务，服务端宜设置未完成分段回收规则。提交完成请求后断线时，先核对目标摘要再重试。下载中断应重新发起。目录移动可能留下部分副本，复制成功后才删除源，单对象复制上限为 5 GiB。批量文件操作期间避免并发修改源与目标。

恢复或降级前先切回 Local 或 OSS，核对列表、下载摘要和归档，再停服备份档案数据库、原密钥和配置。旧版无法启用 S3 档案。保留远端对象及可恢复配置。现有 S3 自动化包含内存客户端和回环 Moto 模拟，真实 S3 兼容服务和实际降级仍需独立验收。

## 本地上传与故障恢复

本地覆盖上传使用目标同目录的 `.stardrive-upload-<随机标识>.tmp`，完整接收并关闭后替换目标。失败和取消保留旧文件。并发覆盖以最后一次成功替换为准，暂存期间要有同时容纳旧文件和新内容的磁盘空间。

替换保留现有权限位，新的 inode 可能影响旧打开句柄和硬链接。所有者、ACL 和扩展属性由实际部署验证。崩溃时可能留下暂存文件，停止服务并确认其归属后再清理。原子替换不保证断电持久性。

## 备份与恢复

1. 停止服务，记录应用版本或镜像摘要、实际 SQLite 路径、活跃档案及远端前缀。核对没有进行中的写入。
2. 一致性备份数据卷和独立数据库目录，包含 SQLite 与相关文件、本地文件和 NiceGUI 状态。单独安全保管应用密钥。对象存储按实际 Bucket 做版本或独立备份。
3. 先用副本和原密钥启动旧版，检查登录、活跃档案、文件数量和抽样摘要。再用副本启动新版。启动时自动执行 Alembic 迁移，缺少版本记录的部分历史库可能被拒绝。查看版本可用 `sqlite3 -readonly <数据库路径> 'SELECT version_num FROM alembic_version;'`。
4. 回滚时使用应用旧版和兼容的完整备份。涉及浏览器首装时保留完成标记，并先保护升级后新增账号和文件。旧版可能没有当前的首装保护，勿通过删除账号来重置实例。已有私有多选下载用 `MIXED` 记录，旧版不认识时应在备份副本中隔离再验证。

记录迁移前后版本和文件摘要，实际演练恢复。阶段报告与长期门槛的联系见[交付检查](AI_MAINTENANCE.md#交付与生产就绪)。

## 排障

| 现象 | 检查与处理 |
| --- | --- |
| `/api/healthz` 正常，登录页仍不可用 | HTTP 存活与初始化分开检查。核对服务日志、密钥、数据目录权限和数据库结构。 |
| 首装提交失败 | 检查凭据、代理 Host 和协议，重新加载表单后重试。 |
| 分享链接无法创建 | 检查控制台的 Service URL。 |
| 切换后列表变空 | 检查账号、活跃档案、Bucket 和前缀，必要时切回原档案。 |
| Office 预览失败 | 检查 LibreOffice、CJK 字体、临时磁盘和转换日志。 |
| 密码邮件失败 | 核对 SMTP、发件权限、TLS 和外部访问地址，使用专用测试收件人复测。 |
| 上传后页面不更新或掉线 | 核对 WebSocket、请求体大小和代理超时，用本机回环隔离代理影响。 |
