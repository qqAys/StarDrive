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

通过[版本标签工作流](AI_MAINTENANCE.md#发布一个版本)发布的新镜像同时提供 `linux/amd64` 和 `linux/arm64`。可选 `docker.io/qqays/stardrive` 或 `ghcr.io/qqays/stardrive`，两个仓库使用同一个版本号（不含 Git 标签前缀 `v`），Docker 拉取时自动选择架构。旧版本支持的平台以各自的 Release 为准。

默认 Compose 使用 `qqays/stardrive:latest`，将 8080 端口映射到宿主机所有接口。启动前按部署范围调整端口绑定和[镜像标签](https://github.com/qqAys/StarDrive/releases)，需要可复现时固定版本或摘要。

```sh
docker compose up -d
```

两份 Compose 都将宿主机 `./app_data` 映射到 `/opt/stardrive/app_data`，将应用密钥、安装凭据和可信反代地址传入容器。使用 HTTPS 反代时，先[配置可信反向代理](#可信反向代理)，再进行首装。其他设置需在 Compose 的 `environment` 中显式添加。使用独立数据卷，确认容器可写。

## 首次管理员登录

空库启动后访问 `/login/`。当配置了至少 32 个字符的 `STARDRIVE_APP_SETUP_TOKEN` 时，打开首装页，提交安装凭据、自选邮箱、密码和确认密码。可用 `openssl rand -hex 32` 生成凭据，与应用密钥分别保存。密码需至少 8 个字符，包含大小写字母、数字和特殊字符，最多 72 UTF-8 字节。未提供有效安装凭据时页面显示配置指引。

创建完成后返回登录页。使用该账号登录并上传、预览、下载测试文件。完成后移除安装凭据并重启。账号和完成标记一起保存，停用或软删除账号也不会重新开启首装。保留已有实例的账号与密码，旧临时密码仍需登录后改密。

### 分享记录升级

升级至 `0004_share_controls` 前停服并备份 SQLite、应用密钥和数据目录。启动时只向 `file_downloads` 增加启用、匿名、已打开次数和次数上限四列，旧分享默认启用、显示分享者、不限次数，计数从零开始。原链接、访问码、有效期保持不变。

回滚请停服并配套恢复旧版本和升级前备份，核对分享状态后再开放访问。旧版本无法执行新增限制，直接使用升级后的库可能重新开放已停用的分享。恢复备份也会丢失备份后的变更，包括删除和停用操作，需逐一核对。

### 管理员密码恢复

停止服务并备份，使用同版本代码、同一配置和数据目录，在私有交互终端执行下列命令。

```sh
uv run --locked -m app.recover_initial_admin
```

容器部署应停止原服务，再用同版本镜像、同一数据卷和交互终端运行该模块。先将 `STARDRIVE_APP_INIT_USER` 设置为需要恢复的现有启用管理员邮箱。命令重置指定管理员密码，撤销旧会话和邮件重置链接，并一次性输出临时密码。启动后在浏览器完成改密。包含待改密账号的数据库会拒绝不安全的降级。已有实例缺少可用管理员时，需按备份恢复路径另行处理。

### 管理员交接

在 **控制台 → 用户管理** 先启用替代账号并授予管理员权限，确认其可登录后再停用、撤权或软删除原管理员。系统会拒绝移除最后一名已启用且未删除的管理员。批量停用与软删除逐项提交，可能部分成功。以通知和刷新后的列表核对实际结果，刷新失败时重新查询，指定替代管理员后再重试被拒绝的项。

## 对外访问与分享地址

### 可信反向代理

直接访问时保留默认值。经反代远程访问时，在 `.env` 设置应用实际看到的**直连代理来源 IP**。例如代理容器有固定地址 `172.30.0.5` 时，填写 `FORWARDED_ALLOW_IPS=172.30.0.5`。多个来源用逗号分隔。仅在整个网段都由可信代理独占时使用 CIDR。不要填写 `*`、浏览器地址或站点域名。宿主机反代经 Docker 转发后来源可能是网桥地址，需先确认来源，并确保没有其他客户端能从同一地址绕过反代直连应用。

宿主机反代可把默认 Compose 的端口映射改为 `127.0.0.1:8080:8080`。同网络容器反代可移除宿主机端口映射，直连 `stardrive:8080`。在公网入口限制允许的域名，由终止 HTTPS 的代理覆盖转发头。以下是宿主机 Nginx 单层 HTTPS 反代的示例，放在对应站点内。

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 3600s;
    proxy_request_buffering off;
}
```

修改后用原 Compose 文件重新创建服务（例如 `docker compose up -d --force-recreate stardrive`）。用外部 HTTPS 地址重新打开安装页，确认安装 Cookie 带有 `Secure`，提交后返回登录页。登录后检查 WebSocket 连接及上传。访问日志使用 Uvicorn 按可信来源解析的客户端地址。详见 [Uvicorn 配置](https://uvicorn.dev/settings/#http)。

### 上传和分享

按单个文件大小设置请求体和代理超时限制。中转上传使用同源 `PUT /api/upload`，普通中转队列中 1 MiB 及以上的文件会先用 `POST /api/upload/check` 检查冲突和配额。允许这些方法和 `X-Upload-*` 请求头，按需关闭上传请求缓冲以保持流式传输。安装凭据通过表单输入，避免把凭据放入 URL 或日志。

在 **控制台 → Overview** 配置收件人可访问的完整 Service URL，再创建对外分享。站内单文件、目录和多选下载使用同源地址，对 Service URL 无依赖。密码重置优先使用显式配置的外部地址。

## 常用配置

源码运行读取进程环境与当前目录的 `.env`。仅由进程环境读取的项在表中单独说明。

| 变量 | 用途与默认值 |
| --- | --- |
| `STARDRIVE_APP_SECRET` | 必填，旧名 `APP_SECRET` 兼容。用于会话、链接签名和档案凭据解密。 |
| `STARDIVE_APP_DATA_DIR` | 实际运行目录，变量名少一个 R。仅从进程环境读取，默认项目根下 `app_data`。可使用绝对路径或项目根相对路径。 |
| `FORWARDED_ALLOW_IPS` | 默认 `127.0.0.1`。源码和两份 Compose 均支持，按[可信反向代理](#可信反向代理)配置。 |
| `STARDRIVE_APP_HOST`、`STARDRIVE_APP_PORT` | 默认 `0.0.0.0` 和 `8080`。本机试用使用回环地址。 |
| `STARDRIVE_APP_SETUP_TOKEN`、`STARDRIVE_APP_INIT_USER` | 空实例安装凭据和离线恢复的目标邮箱。恢复目标默认 `admin@stardrive.abc`。 |
| `STARDRIVE_APP_ALLOW_REGISTRATION` | 注册策略的初始化默认值，默认开启，随后由控制台管理。未完成首装时关闭注册。 |
| `STARDRIVE_DIRECT_TRANSFER` | 默认开启，允许按存储能力选择[浏览器直传](#浏览器直传)。设为 `false` 强制中转。 |
| `STARDRIVE_APP_DEFAULT_USER_QUOTA_BYTES` | 新普通用户默认配额，默认为 10 GiB。 |
| `STARDRIVE_APP_DEFAULT_LANGUAGE`、`STARDRIVE_LOG_LEVEL` | 默认 `en-US` 和 `INFO`。 |
| `STARDRIVE_LOCAL_DB_DSN` | 默认指向数据目录内的 SQLite 文件。覆盖后按实际位置备份数据库及关联文件。 |
| `STARDRIVE_SMTP_HOST`、`STARDRIVE_SMTP_PORT`、`STARDRIVE_SMTP_SENDER` | 密码重置邮件配置。端口默认 587，`STARDRIVE_SMTP_USE_TLS` 默认开启。按需要配置 `STARDRIVE_SMTP_USERNAME` 和 `STARDRIVE_SMTP_PASSWORD`。 |
| `STARDRIVE_PASSWORD_RESET_BASE_URL` | 建议设为用户可访问的 HTTPS 绝对地址。未设置时尝试使用 Service URL。 |
| `STARDRIVE_DEBUG` | 默认关闭，调试输出仅用于隔离环境。 |

## 存储档案

多个档案可以共存，每个实例同一时间使用一个活跃档案。切换前结束传输并记录原档案，切换后刷新旧页面，检查原链接与当前文件列表。切换不会复制或合并文件。对象存储使用 `<prefix>/users/<user_id>/` 分隔用户数据。档案凭据加密保存，恢复时需要原应用密钥。

在 **控制台 → 存储后端** 新建档案，选择驱动后按当前字段和安全提示填写。切换驱动会清空原表单中的驱动字段。只读字段由服务器决定。编辑时凭据留空保留原值，保存后重新测试档案。草稿测试只验证本次输入。

驱动随应用版本交付，缺少依赖的驱动不会出现在新建列表中。活跃档案不可用或无法解密时保留其身份，暂停文件操作，避免误写其他位置。直接打开 `/console/` 检查档案，恢复原应用密钥和 SDK 后重启，或显式切换到已核对的档案。若早期应用设置无法导入，停服后用原密钥和备份副本检查。

此次驱动拆分保持 `LocalStorage`、`AliyunOSS`、`S3`、数据表、凭据格式与原有文件位置。回滚前结束传输，确认目标版本支持活跃驱动，保留原密钥和完整备份，切回旧版本后核对档案和双用户抽样文件摘要。无需移动用户文件。新增驱动见[开发指南](DRIVER_DEVELOPMENT.md)。

### 网页上传参数

修改环境变量并重启应用。使用仓库 Compose 文件时，修改 .env 后用 docker compose up -d 重建服务。

| 环境变量 | 默认值 | 范围 | 用途 |
| --- | --- | --- | --- |
| `STARDRIVE_UPLOAD_CONCURRENCY` | 3 | 1–8 | 每页同时处理的文件数，也是每个账号同时写入的上限。设为 1 恢复顺序上传。 |
| `STARDRIVE_UPLOAD_PART_CONCURRENCY` | 3 | 1–6 | 每个直传文件同时上传的分片数。 |
| `STARDRIVE_UPLOAD_PART_MIB` | 8 | 5–512 | 直传起始分片大小（MiB），超大文件自动调大。 |
| `STARDRIVE_UPLOAD_PART_TIMEOUT_SECONDS` | 60 | 5–900 | 直传分片无进度的超时秒数。 |
| `STARDRIVE_UPLOAD_CHECK_MIB` | 1 | 0–1024 | 达到此大小（MiB）的中转文件先检查冲突和配额。0 表示所有文件都预检。 |
| `STARDRIVE_UPLOAD_DIRECT_MIN_KIB` | 0 | 0–1048576 | 小于此大小（KiB）的文件直接走中转，适合大量小文件。0 表示非空文件均可尝试直传。 |

直传的分片请求峰值为文件并发数乘以分片并发数。先用同一批文件对比耗时和失败率，再逐步调整。大量小文件可试用 `STARDRIVE_UPLOAD_DIRECT_MIN_KIB=256` 减少分片签名和合并请求，中转会占用应用的网络与临时空间。有配额的账号仍串行检查并写入，避免重复使用剩余额度。

### 浏览器直传

默认按活跃档案选择传输方式。OSS 和 S3 的非空文件可分片直传，站内单文件下载可直连。Local、空文件、目录标记、预览、分享和归档继续走应用。已有的同源上传和下载接口保留。仅内网可访问的存储、需要隐藏 Bucket 地址或需要所有流量经过反代时，将 `STARDRIVE_DIRECT_TRANSFER=false` 传给应用并重启。仓库的 Compose 文件已传入此开关。

1. 使用浏览器能访问的独立 HTTPS 存储域名，避免与站点共用 Cookie。HTTP 仅允许回环地址用于本机测试，站点也需通过回环地址访问。若有内容安全策略，在 `connect-src` 中允许实际对象域名。
2. Bucket 的 CORS 规则只允许需要的站点来源（含协议和非默认端口），允许 `PUT`、`GET` 和请求头 `Range`、`Content-Type`，暴露响应头 `Content-Disposition`。允许浏览器预检。无需开放匿名访问。下载先读取首字节，能确认附件响应才直连，否则回到同源下载。
3. 服务端凭据需要对象读写、元数据查询、发起分片上传、列出分片、合并和终止上传的权限。为未完成的分片上传设置生命周期清理规则。每批签名有效约 15 分钟，30 分钟没有申请新批次或完成时，应用会尝试终止上传。进程重启会丢失在途状态，残留分片可能产生费用。
4. 保留反代中转能力。允许 `POST /api/upload/direct/{start,parts,complete,abort}`、向原站内下载地址发起的 `POST` 和原有同源上传请求。直传初始化、签名或跨域传输失败时可能从头中转。合并结果不明确时先核对目标内容再重试。

用测试账号上传超过 8 MiB 的文件，在浏览器网络面板核对分片 PUT 和下载 GET 的目的地，并核对下载摘要。再用未放行的测试来源验证同源中转。预签名地址包含对象路径、凭据标识及短时授权，不要记录完整 URL 或转发网络日志。下载签名最长 30 秒，已签发的地址在到期前可能仍可用。切换档案或回滚前结束传输，待短时授权过期。关闭直传不会移动已保存的对象，也无需回退数据库。

### 阿里云 OSS

管理员按控制台要求配置 Region、endpoint、Bucket、AccessKey 与可选前缀，再校验和切换。驱动使用官方 OSS SDK V2，Region 必填。连通检查读取 Bucket 信息，对象列举、读写、复制、删除和分段上传需相应权限。验证时使用专用账号或受限前缀。中转上传和 Office 转换需预留临时磁盘空间。

OSS 批量删除每批最多 1000 项并逐项核对结果。移动在复制完成后才删除源。发现失败时刷新列表，核对源与目标内容后再决定重试。缺少删除确认时会停止后续批次，已成功删除的对象无法由应用恢复。真实 OSS 归档故障与分页有独立验收方法，见[浏览器和集成验收](../tests/browser/README.md#真实-oss-归档验收)。

### S3 管理台与恢复

管理员在 **控制台 → Storage backend** 建立 S3 兼容档案，填写 HTTP/HTTPS endpoint、Region、Bucket、可选前缀和凭据。endpoint 只接受完整 origin，Bucket 名称无需路径或 ARN。使用可信目的地，远程连接优先使用 HTTPS。驱动使用 path-style、显式凭据和固定目的地，连接超时 5 秒、读取超时 30 秒，最多尝试 3 次。

保存档案后执行测试，成功后激活。测试在 `<prefix>/.stardrive-probes/` 使用唯一合成对象验证写入、读回和删除，浏览文件还需要列表和相应前缀权限。启用 Bucket 版本控制时需设置合适的生命周期规则。若清理失败，核对测试前缀内本次探测的残留后重试。编辑凭据留空可保留原值，修改后须重新测试。活跃 S3 档案应先切回另一档案再编辑。

中转上传使用 8 MiB 分段，短文件和空文件直接 PUT。异常或取消会尝试终止未完成的分段任务，服务端宜设置未完成分段回收规则。提交完成请求后断线时，先核对目标摘要再重试。下载中断应重新发起。目录移动可能留下部分副本，复制成功后才删除源，单对象复制上限为 5 GiB。批量文件操作期间避免并发修改源与目标。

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
| 首装提示访问协议不一致 | 检查 HTTPS 入口是否覆盖 `X-Forwarded-Proto`，核对应用看到的代理来源与 `FORWARDED_ALLOW_IPS`，重建容器后重新加载。 |
| 首装提示来源不匹配 | 从原站点重新打开表单，确认代理保留外部 Host 和非默认端口，浏览器发送原始 Origin。 |
| 安装会话失效或过期 | 允许 Cookie，关闭重复的安装页，刷新后在 30 分钟内提交。检查实例时间与应用密钥是否稳定。 |
| 分享链接无法创建 | 检查控制台的 Service URL。 |
| 切换后列表变空 | 检查账号、活跃档案、Bucket 和前缀，必要时切回原档案。 |
| Office 预览失败 | 检查 LibreOffice、CJK 字体、临时磁盘和转换日志。 |
| 密码邮件失败 | 核对 SMTP、发件权限、TLS 和外部访问地址，使用专用测试收件人复测。 |
| 上传后页面不更新或掉线 | 核对 WebSocket、请求体大小和代理超时，用本机回环隔离代理影响。 |
