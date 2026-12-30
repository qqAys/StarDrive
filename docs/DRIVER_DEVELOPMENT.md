# 开发原生存储驱动

一个驱动负责一种存储协议，管理员可以为它保存多个档案。每个实例只有一个活跃档案，每个用户的文件操作都限制在该档案的用户根内。扩展点随应用一起审查、构建和部署。启动时只注册源码中列出的 Provider，不扫描目录、不下载代码。

## 从可运行的最小示例开始

[完整示例](../tests/storage/synthetic.py)只有一个文件，依次定义配置模型、Provider 和内存后端。它实现了全部抽象方法，复用现有上传、下载和表单，只适用于合成小文件。以下命令在仓库根目录执行，只在临时注册表中使用示例。

```sh
uv sync --locked --all-groups
STARDRIVE_APP_SECRET="$(openssl rand -hex 32)" STARDIVE_APP_DATA_DIR="$(mktemp -d)" \
PYTHONPATH=tests/storage uv run --locked python - <<'PY'
import asyncio
from contextlib import closing
from app.storage.registry import StorageRegistry
from synthetic import SampleProvider

drivers = StorageRegistry()
drivers.register(SampleProvider())
provider = drivers.require("Sample")
config = provider.decode({"space": "demo"}, {"token": "test-token"})
provider.check_ready(config)
ok, message = provider.connection_test(config)
assert ok, message
provider.check_activation(config, ok)

async def content():
    yield b"hello"

with closing(provider.build(config, "alice")) as store:
    asyncio.run(store.upload_file(content(), "示例.txt"))
    assert b"".join(store.download_file_with_stream("示例.txt", 1, 3)) == b"ell"
with closing(provider.build(config, "bob")) as store:
    assert not store.exists("示例.txt")
PY
```

[注册到中转的完整测试](../tests/storage/test_registration.py)展示了同一个驱动如何通过 NiceGUI 生成表单、加密保存、测试、激活、重新加载以及按净增量检查配额。不要把示例注册到应用中。

## 新驱动的改动范围

1. 在 `app/storage/drivers/<driver_name>/` 下实现 `backend.py` 和 `provider.py`。较复杂的配置、分片实现可独立为 `config.py`、`multipart.py`。将 SDK、请求类型、异常映射和凭据格式留在该目录。不要导入另一个驱动。共享代码放在 [common](../app/storage/common/)，不得依赖厂商 SDK。
2. 在 [builtin.py](../app/storage/builtin.py) 导入 Provider，追加 `registry.register(YourProvider())`。不要改动默认档案和现有顺序。注册不访问网络。UI 枚举可用驱动，新建时默认选第一个可用项。注册表按大小写精确匹配 ID，拒绝重复注册。
3. 增加驱动的测试样本、翻译和部署说明。原则上无需调整文件服务、HTTP 接口、控制台或数据库。
4. 新依赖优先官方原生 SDK。核对许可证、支持的 Python 版本、传递依赖、镜像体积、内存和安全更新。使用 `uv add` 并提交 `pyproject.toml` 与 `uv.lock` 的必要差异。避免对无关包解锁升级，模拟器和浏览器工具留在隔离测试环境。

## Provider 与档案

[StorageProvider](../app/storage/provider.py) 是同步工厂。实例供所有用户共享，不缓存当前用户、凭据或可变 SDK 会话。注册表的 `get` 可读取不可用驱动的元数据，`require` 在未知或不可用时拒绝操作，`schema` 和 `available` 可用于展示。检查依赖应快速、无网络副作用，可在驱动内延迟加载 SDK。

| 成员 | 约定 |
| --- | --- |
| `id`、`model` | ID 与后端的 `name` 一致，须以英文字母开头，只含字母、数字、下划线和短横线，最长 32 位。它将写入数据库，发布后保持稳定。model 接受与字段同名的关键字参数。 |
| `schema()` | 每次按当前用户语言用 `app.core.i18n._` 生成 `DriverSchema`，含名称、说明或风险提示、按顺序排列的字段。字段名和取值不能随语言改变。 |
| `validate(draft)`、`decode(public, secrets)` | 默认检查档案名、驱动 ID，按字段白名单解析和标准化。覆盖 decode 时调用基类并补充组合校验，确保重启加载与保存执行相同约束。 |
| `check_ready(config)` | 检查完整配置，供连接测试、启动加载和激活使用。默认检查可见的必填凭据。允许先保存缺凭据的未激活档案。 |
| `check_edit(active)`、`check_activation(config, tested)` | 有额外约束时覆盖，激活时保留基类检查。编辑会使已保存的测试结果失效。草稿测试不认证正式档案。 |
| `connection_test(config)` | 服务在工作线程内调用，返回成功标记和安全提示。使用受限权限，写入探测须用唯一临时对象、读回并清理，清理未确认必须报失败。页面取消时等待工作线程完成清理。 |
| `build(config, user_id)` | 仅构造这个用户的后端。凭据显式传入，固定目的地、校验重定向，配置超时和重试上限。不得在构造时列举对象或下载数据。 |

### 字段与凭据

`ConfigField(name, label, kind, ...)` 支持 `string`、`password`、`integer`、`boolean`、`enum`、`url`。枚举通过 `choices` 声明稳定取值。整型、布尔型需提供匹配的默认值。字符串默认去除首尾空白。设置 `required=False` 允许留空，`hint` 提供提示，`validator` 对不合法值抛出不含原值的 ValueError。URL 基础检查支持 HTTP/HTTPS，仍需按协议限制端口、路径、查询串和目的地。

```python
ConfigField("advanced", _("Advanced"), "boolean", default=False)
ConfigField("timeout", _("Timeout"), "integer", default=30,
            visible_if=("advanced", True), validator=positive)
ConfigField("token", _("Access token"), "password", sensitive=True)
```

`visible_if` 只引用排在前面的公共字段，服务端对隐藏和 `readonly=True` 的字段使用声明的默认值。只读值应来自可信的服务端配置。前端控件仅协助输入，直接构造草稿也必须经过相同校验。

密码字段自动标记为敏感，其他密钥使用 `sensitive=True` 的文本字段，默认值留空，模型中设置 `field(repr=False)`。仅设置 `masked=True` 只遮挡输入，适用于历史公开标识。档案服务按声明区分 `public_config` 和 `encrypted_secrets`，用应用密钥逐项加密，编辑留空保留原密文。严禁把密钥、令牌或签名 URL 放入公共字段、测试结果、异常、日志和截图。不要直接保存整份配置模型。

## 文件操作、隔离与资源

[StorageBackend](../app/storage/base.py) 的路径相对当前用户根，`.` 表示根目录。使用已认证的用户 ID，校验它是单一路径段。拒绝越界、符号链接逃逸和越界的远端响应。对象存储可复用 [ObjectStorage](../app/storage/common/object_storage.py)，实现对象查询、分页、目录判断、复制和批量删除等原语，用带尾斜杠的根前缀区分相似用户。保留已有对象 Key 的大小写、Unicode、空目录标记和路径含义。

- 工作区可选用同步迭代器 `iter_directory(remote_path)`。仅产出当前目录下可见的直接子项，路径在用户根内且唯一。顺序由驱动决定，调用者可中途关闭迭代器。延迟到下一页再请求后续数据。令牌缺失、循环、响应越界或请求中断应报错，不能当成正常结束。新增驱动请验证首屏提前停止、恢复、关闭、重复路径和分页失败。未实现时会沿用 `list_files`，仍需整目录内存。
- 同步实现 `exists`、`get_file_metadata`、`list_files` 和增删改操作，返回 [FileMetadata 或 DirMetadata](../app/schemas/file_schema.py)，路径不能含宿主绝对路径或用户根前缀。区分空文件和空目录。目录删除是递归操作，移动先完成复制再删除，逐项确认删除结果并报告部分失败。
- `upload_file` 异步消费字节迭代器。正常结束才发布文件，异常或取消应保留旧内容、关闭暂存资源并尝试终止未完成的分片。限制缓冲，阻塞 SDK 调用放入工作线程。取消等待不代表工作线程已经退出。
- `download_file_with_stream` 返回同步字节迭代器，offset 从零开始，length 表示字节数，省略时读到末尾，零长度返回空，负值报错。迭代器在 `finally` 关闭响应体，调用方提前退出也要关闭流。历史 `download_file` 可返回字节或本地 Path，通用业务应使用流。无法提供路径时 `get_full_path` 抛 StorageError。仅有安全的本地预览路径时提供 `local_path(path)`。
- `get_directory_size` 和 `search` 异步执行，前者按文件字节数递归统计，后者按名称递归匹配，用 offset、limit 分页。用户的点开头文件和目录参与列举、搜索和容量统计，驱动内部暂存文件除外。不要在驱动中另算配额或覆盖规则。
- 工作区递归搜索通过同步迭代器 `iter_search_entries(remote_path, cancelled)` 按用户根相对路径返回起点以下的文件和目录，不含起点。默认逐层调用 `iter_directory` 或 `list_files`。支持扁平前缀列举的驱动可覆盖此方法，校验响应范围并补全、去重子目录。未读完时要响应取消和关闭，读取失败须抛出存储异常。调用方负责筛选和分页。
- 区分不存在、权限、类型冲突、认证、配置和连接错误。统一转为 [StorageError 子类](../app/storage/base.py)，保留异常原因，禁止将权限或网络错误当成文件不存在。对外信息须脱敏。
- 连接探测结束即释放客户端。实现幂等 `close()`，短期管理器用 `try/finally` 或 `contextlib.closing`。页面、流和分片可能比当前请求存活更久，驱动持有的长生命周期资源应在最后一个使用者释放后回收。参考 S3 的客户端清理，避免在档案切换时提前关闭仍在使用的句柄。

## 可选直传

默认 [StorageCapabilities](../app/storage/transfer.py) 无回调，应用自动使用中转。可以独立提供下列回调。端点不适合浏览器访问时不要提供对应回调。

- `direct_upload(path)` 返回 `MultipartUpload`。服务端持有上传 ID，`sign_part(number, size, ttl)` 只签一个指定大小的分片。用 `list_parts()` 按顺序分页产生 `UploadedPart(number, size, etag)`，检查分页游标前进。由服务端校验并调用 `complete(parts)` 或 `abort()`。
- `direct_download(path, disposition, ttl)` 返回仅限该对象的短时 GET，保留附件名、过期时间与禁止缓存要求。不要把授权放入档案或下载记录。

站点开关、会话、目标档案、用户锁、冲突与配额检查由应用控制。合并结果不明时不能自动重传。部署要求和回退验证见[运维指南](OPERATIONS.md#浏览器直传)。

## 验收与提交

在 [契约测试](../tests/storage/test_contracts.py) 的 `driver` 夹具中补充配置、预期能力和隔离的 SDK 模拟客户端。注册后会自动参数化，使用真实后端类执行双用户、路径、流、Range、空目录、覆盖中断、搜索、分页和清理用例。补充厂商错误码、超时、取消、分页停滞、签名和异常清理测试。运行以下两组命令，再执行[仓库门禁](../AGENTS.md#本地门禁)。

```sh
uv run --locked pytest tests/storage tests/test_storage_provider_compatibility.py
uv run --locked pytest tests/test_hybrid_transfer.py tests/test_upload_queue.py
```

按[浏览器和集成验收](../tests/browser/README.md)复验管理员权限、窄屏表单、保存重启、切换和下载摘要。真实服务使用独立测试账号及前缀，记录模拟和实测的区别。按[贡献指南](../CONTRIBUTING.md)提交一个主题的 PR，写明依赖、资源开销、权限、兼容性、恢复步骤和未验证项。先评审安全边界、接口或迁移变更。未披露的安全问题按[安全政策](../SECURITY.md)私下报告。
