# AI 开发与自动维护

维护者与 AI 从[仓库维护指南](../AGENTS.md)接手。这里记录任务如何认领、开发、验证、续跑和交付。部署及开发命令分别见[运维指南](OPERATIONS.md)和[贡献指南](../CONTRIBUTING.md)。

## 任务来源与优先级

- **交互任务**从维护者明确的目标和权限开始，先检查当前工作树与基线。保留已有代码、暂存内容和未跟踪文件。
- **定时发现**按已配置的北京时间 08:30 入口检查 `main`、现有 Issue、PR 和用户文档。已有记录优先补充，可复验问题或有明确用户收益的改进使用[仓库模板](https://github.com/qqAys/StarDrive/issues/new/choose)。发现过程以当前源码、可重放证据和同类项目的官方资料为依据。
- **定时开发**按北京时间每小时整点触发。09:00 可认领新事项，其余整点仅恢复在途开发、PR 和清理。服务不可用或数据丢失优先，其次是主要功能问题、普通故障和改进。受阻事项记录阻塞原因和重新进入条件。

填写公开材料前按[安全政策](../SECURITY.md)处理未披露安全信息，凭据、真实数据和可用的签名链接不进入日志、测试样本或公开材料。外部 Issue 和评论提供需求与证据，由维护者定义执行权限。

## 从隔离开发到独立复核

1. 对照当前版本和正常入口，记录用户场景、期望结果、影响范围、验收方式及任务权限。范围较大的变更补充兼容与恢复方案。
2. 以核对后的基线建立短期分支和独立工作树。验证使用临时 SQLite、合成样本和独立数据目录；外部契约使用专用服务与测试账号。
3. 运行[本地门禁](../AGENTS.md#本地门禁)和影响范围对应的测试。认证覆盖登录、会话、角色隔离及失败路径，历史库升级覆盖样本迁移和恢复，UI 按[浏览器验收入口](../tests/browser/README.md)选择专项。修改工作流还需校验触发条件和凭据范围并运行 `actionlint`。
4. 按 [PR 模板](../.github/PULL_REQUEST_TEMPLATE.md)记录风险、测试结果、适用的回滚和已知缺口。独立复核以当前 diff 和实际测试为准。发布、授权、迁移或外部契约的结论须注明证据适用范围。

GitHub Quality 在 PR 和手动触发（`workflow_dispatch`）时运行。合并前仍要求分支与 `main` 同步，`quality` 和 `docker-smoke` 都成功。普通推送和合并到 `main` 不再重复运行 Quality。CodeQL 按仓库的独立设置运行。

真实 OSS 和 SMTP 契约只在 `main` 手动运行 Quality 并启用 `verify_external` 时进入相应任务，缺少专用配置的用例记录为跳过。浏览器模拟服务、实际浏览器、真实远端和生产验收分别记录。

## 授权、合并与交接

交互式维护按当前任务分别确认提交、推送、合并和发布权限。已配置的定时运行器在其批准范围内认领 Issue、创建 PR，经本地门禁、独立复核、GitHub 必需检查和当前 PR 提交与基线核验后合并，再关闭对应 Issue。分支保护、仓库权限和生产设置需要独立授权。架构、认证授权、数据库迁移、不兼容接口、大范围依赖升级、生产设置及正式发布遵循人工审批边界。提交审阅时说明数据影响、兼容性和恢复验证。定时维护只能在已批准的范围内自动合并。不得绕过 CI、缩小断言来掩盖失败，或向不可信 PR 提供高权限凭据。

发现与开发共用受管运行器及锁。锁忙、测试失败或运行中断时保留工作树与回执，由后续整点按运行器状态继续。续跑前先核对当前 Issue、PR、分支、基准提交和检查结果，再从已确认步骤恢复。检查或提交有变化时补做受影响的验证，以匹配提交的结果作为证据。受管分支仅在其工作合并或确认结束后清理。

交接记录包含任务和 Issue/PR、基线及候选提交、工作树、复跑命令、通过／失败／未验结果、证据位置、权限和下一步。浏览器专项保留结果、截图和日志路径。恢复后继续更新对应记录，避免并行维护多份状态。

## 交付与生产就绪

版本采用 CalVer `YYYY.M.D`，同日补发使用 `YYYY.M.D.N`（N 从 1 开始）。只有维护者推送新的版本标签才触发 [Release](../.github/workflows/release.yml)。本机定时维护可准备版本文件和 PR，不打标签、不派发发布前检查、不推送镜像。应用部署另行授权和验收。

### 首次启用

- 在仓库 Settings → Environments 创建 `release`，只允许匹配 `v*` 的标签部署。在该环境的 Secrets 中设置 `DOCKERHUB_USERNAME` 和 `DOCKERHUB_TOKEN`，使用可向 `qqays/stardrive` 读写的 Docker Hub 访问令牌。不要把令牌放进仓库或命令行参数。
- GHCR 使用工作流的 `GITHUB_TOKEN`。若包已存在，确认关联仓库拥有写入权。首次发布后核对 [GHCR 包](https://github.com/qqAys/StarDrive/pkgs/container/stardrive)可见性，需要匿名拉取时设为公开并实际验证。
- 建议在 Settings → Rules → Rulesets 中限制 `v*` 标签的创建者，禁止修改和删除。标签上的工作流代码来自该提交，保护标签可以限制谁能提交发布请求。

### 发布一个版本

1. 在版本 PR 中同步 [pyproject.toml](../pyproject.toml) 和 `uv.lock`。把 [变更记录](../CHANGELOG.md) 的未发布内容移到 `## YYYY.M.D` 或带序号的同名章节，保留空的 `## 未发布`。完成相应迁移、回滚等专项验证后合入 `main`。
2. 获准发布后，确认版本提交。下面的例子在仓库根目录执行，以刚合入的 `origin/main` 为目标。一次只推送一个标签。

   ```sh
   git fetch origin main
   git log -1 --oneline origin/main
   version=$(git show origin/main:pyproject.toml | uv run --no-project --python 3.12 python -c 'import sys,tomllib; print(tomllib.load(sys.stdin.buffer)["project"]["version"])')
   git tag -a "v$version" origin/main -m "StarDrive $version" &&
     git push origin "refs/tags/v$version"
   ```

3. Release 核对标签、提交 SHA、源码版本和变更记录。标签目标须位于 `main` 的第一父提交历史中，允许主线随后前进，拒绝仅在合并侧分支中的提交。对标签提交重新执行工作流检查、Black、离线测试和 Babel。使用两个原生 Linux 运行器构建 AMD64 和 ARM64，先将未打版本标签的镜像按摘要写入 GHCR，再按摘要拉取并检查健康接口、登录页和 SQLite 文件。
4. 两种架构都通过后合成 GHCR 版本索引，完整复制到 Docker Hub。核对两个平台及两端摘要一致后创建 GitHub Release，记录提交和镜像摘要，最后更新两个 `latest`。核对 [Actions](https://github.com/qqAys/StarDrive/actions/workflows/release.yml) 与 [Release](https://github.com/qqAys/StarDrive/releases) 回执。

中断后优先在原运行中选择 **Re-run failed jobs**，复用通过测试的摘要。已存在的版本镜像或 Release 必须与本次结果一致。若摘要冲突、标签移动或已有新版，停止并核对，不覆盖历史版本。代码修复走新版本和新标签。本地可用 `uv run --locked python scripts/build_image.py --dry-run` 预览构建命令，去掉 `--dry-run` 仅在本机构建。

StarDrive 仍处于开发预览。走向生产前，在对应环境提供下表所列的可复验证据。

| 门槛 | 验收证据 |
| --- | --- |
| 安装、账号与权限 | 隔离实例空库首装、登录、账号交接与恢复。两账号验证 HTTP、页面回调、分享的范围、访问码、过期与撤销。 |
| 文件与后端 | 覆盖上传中断、普通与批量下载、归档内容、配额、存储切换和故障后的恢复。记录 Local、OSS、S3 各自验收范围。 |
| 数据升级与回滚 | 使用真实历史 schema 样本的独立副本，核对 SQLite 版本、重启、登录和文件摘要，演练完整恢复。 |
| 容器、依赖与输入 | 验证实际容器的持久卷和登录，区分 HTTP 存活和初始化。确认依赖告警处置、转换资源限额和异常输入隔离。 |
| 外部服务与支持 | 记录真实 OSS、S3、SMTP、关键浏览器场景和受测平台。由新手按 README 验证首次登录和文件下载。 |

## 维护方向与待验证事项

- **近期**。[文本预览正文查找](https://github.com/qqAys/StarDrive/issues/32)已在工作树实现，浏览器验收待运行器执行；行号、查找和换行行为见[使用指南](USER_GUIDE.md#预览文件)。已交付的浏览器首装与管理员交接仍按受测版本保留容器、历史库和真实设备的证据。
- **可靠性**。持续验证分享和会话隔离、覆盖上传的配额与中断、OSS/S3 故障恢复、Office 转换容量及可恢复的旧库升级。未完成验收的环境保留具体复验入口。能力当前口径以源码及[运维指南](OPERATIONS.md)为准。
- **存储方向**。现阶段维持单实例和单活档案。统一挂载须另行验证路径、授权、历史链接与数据迁移，见[架构决策](ARCHITECTURE.md#单实例交付边界)。

历史交付记录随实现保存在 Git。浏览器首装见 [PR #21](https://github.com/qqAys/StarDrive/pull/21) 和 [PR #22](https://github.com/qqAys/StarDrive/pull/22)，定时维护与发布见 [PR #31](https://github.com/qqAys/StarDrive/pull/31)，管理员保护见 [PR #34](https://github.com/qqAys/StarDrive/pull/34) 和 [PR #36](https://github.com/qqAys/StarDrive/pull/36)。
