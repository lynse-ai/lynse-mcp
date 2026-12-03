# Release Checklist（`lynse-ai/lynse-mcp`）

本清单是 `PR 评审`（`release-reviewer-bot`）与 `发行说明`（`release-bot`）在面向 `main` / `release/*` 分支或带有 `release` 标签的 PR 合入与发版前的**刚性门禁标准**。任一阻塞项未满足时，禁止打 `release-approved` 标签，禁止进入发版流程。

---

## 一、刚性检查维度（6 项必检）

### 1. 代码与文档 / `CHANGELOG.md` 一致性
- [ ] `CHANGELOG.md`、`README.md` 与 `docs/`（如 `ACCOUNT_OAUTH.md`、`DESKTOP_MCP.md`、`MCP_APPS.md`、部署文档）已与本次代码改动同步。
- [ ] 版本号与目标 Tag（`vX.Y.Z`）一致。
- [ ] `test.yml` 全部自动化测试通过，无跳过关键鉴权或协议用例。

### 2. 跨项目接口契约与版本兼容性
本项目与以下并行仓库存在协作关系，凡涉及 MCP Tool Schema、OAuth 授权流、Token 刷新机制或部署脚本接口变更必须核对：
- `lynse-ai/lynclaw`（后端服务与授权记录 API）
- `lynse-ai/lynse-desktop`（Desktop MCP 集成）
- `lynse-ai/lynse-cli`（CLI / 认证共享约定）
- `lynse-ai/RevelSpark`（对外接入文档与安装配置）

检查项：
- [ ] 跨项目接口或协议契约变更已获 Owner 当次明确同意，且保持向后兼容（旧版客户端调用不崩溃）。
- [ ] 工具名称、必填参数或返回结构若有破坏性变更，已明确版本迁移说明。

### 3. 环境变量、密钥与第三方配置变更
- [ ] `.env.example` 与 `deploy/` 下脚本（如 `lynse-ai-test` / `lynse-cn` 安装与激活脚本）已同步更新，无遗漏变量。
- [ ] 目标测试环境与生产环境的 OAuth Client ID/Secret、回调域名、签发密钥均已提前就绪。
- [ ] 未将测试环境域名或调试配置误写入生产激活脚本。

### 4. 数据库 / 授权状态与数据结构迁移兼容性
- [ ] OAuth Token 缓存、授权记录或会话状态结构变更支持平滑兼容已有已登录用户，不导致全量强制掉线（除非明确公告并经 Owner 批准）。
- [ ] 如涉及存储 Schema 变更，具备可回滚或向后兼容策略。

### 5. 安全扫描与发布洁净度
- [ ] 完整 diff 无硬编码 OAuth Secret、API Key、私钥、测试账号凭据或真实用户 Token。
- [ ] 鉴权校验、Scope/租户隔离与防 SSRF/越权边界未被弱化；无调试后门或敏感 Token 明文日志。
- [ ] 依赖变更无已知高危漏洞。

### 6. 回滚步骤与冒烟验证清单
- [ ] PR 描述或评审单已写明**可执行回滚步骤**（回退目标版本/镜像或重新运行上一版本 `deploy/` 脚本，以及必要时的凭证/配置恢复步骤）。
- [ ] Staging / Test 环境（如 `www-lynse-ai-test`）验证通过项已明确：
  - [ ] MCP 服务启动、工具列表发现与 OAuth 授权/刷新链路正常
  - [ ] 核心 Tool 调用返回结构与错误码符合预期
- [ ] 生产发布（如 `www-lynse-cn` / 对应站点）后冒烟检查项已明确（健康检查通过、OAuth 登录与至少 1 次核心 MCP 调用成功、日志无异常 401/5xx 激增）。

---

## 二、多智能体门禁与审批流程

1. **独立评审门禁（`PR 评审` / `release-reviewer-bot`）**
   - 每次在冷启动会话中对照本清单逐项核查，输出固定格式评审单（风险等级、`Blocker`、`Nit`、影响面与回滚要点）。
   - 有 `Blocker`：退回原开发 Worktree 自动修复，静默重试最多 2 轮；第 3 轮仍未通过则中止并通知 `PM-BOT` 升级给 Owner。
   - 无 `Blocker`：打上 `release-approved` 标签。
2. **受控发版与回滚（`发行说明` / `release-bot`）**
   - 仅处理同时具备 `release-approved` 标签且 CI 全绿的 Release PR。
   - 自动部署 Staging / Test 环境后，向 Owner 推送精简发版卡片。
   - 仅当 Owner 本人在 `release-bot` 当前会话亲口回复 **`确认发版 vX.Y.Z`**（或回滚口令 **`确认回滚 vX.Y.Z`**）后，方可执行 Merge、打 Tag、生产发布或回滚。

---

## 三、本次候选 0.2.3 发版说明（回滚步骤与冒烟清单）

候选源码：分支 `main`，待评审提交（见 CHANGELOG 0.2.3 段）；生产当前镜像仍为 `lynse-mcp-cn:20261117-162155`（自称 v0.2.2，无 tag）。SSO/OIDC 休眠代码已拆至 `release/0.2.3-sso`，不在本候选内。

### 回滚步骤

- 国内生产：恢复上一版镜像与 compose（可回退到增量补丁前）：
  `export LYNSE_MCP_IMAGE=lynse-mcp-cn:20261117-161301 && docker compose -p lynse-mcp-cn -f /opt/lynse-mcp-cn/releases/20261117-161301/deploy/compose-lynse-cn.yml up -d --no-build`；彻底回退到本次修复前用 `lynse-mcp-cn:20261113-155342`。若 2026-11-13 前发布的 env 仍带 `www.lynse.cn/mcp`，需同步恢复部署记录中的 env 备份，避免新镜像与旧 resource 不匹配。
- 海外测试：`scripts/deploy_ai_test.sh` 使用上一版发布目录重建；如需回退账号后端，`/etc/lynse-mcp-ai-test/environment` 的原值备份在 `environment.bak-gapp-20261119`（保留加密密钥与数据卷）。
- 回滚后确认 `/mcp` 401、`/.well-known/oauth-protected-resource/mcp` 与 `LYNSE_MCP_PUBLIC_URL` 指向同一资源地址；旧版镜像回滚会重新收窄 PRM/DCR scope。

### 冒烟清单（Staging / Test 先行）

- [ ] MCP 服务健康检查通过，`tools/list` 返回会议/待办等核心工具。
- [ ] OAuth 完整链路：新客户端授权（含 WorkBuddy 服务端 OAuth 元信息）、授权码兑换、至少一次只读 `tools/call`，跨 15 分钟刷新后会话仍可用。
- [ ] PRM 返回 `scopes_supported: ["lynse:read","lynse:write"]`；不带 scope 的 DCR 登记为双 scope；只读授权不被提权。
- [ ] 域名迁移：旧 `www.*` 入口的新授权/刷新返回 `invalid_target`，新 `mcp.*` 入口正常；国内 `api.lynse.cn`、海外 `api-en.lynse.ai` 账号接口可用。
- [ ] 存量旧 token 的 401 行为符合 CHANGELOG 公告；未出现预期外的全局掉线或 401/5xx 激增。
- [ ] 生产发布后重复健康检查、授权与至少一次核心 MCP 调用，并检查日志无异常。

### Owner 已知风险（无需改代码）

- 严格 resource 校验导致 11-13 域名迁移前签发、此后未刷新的存量 token 升级后 401；预计 2026-12-13 前随 90 天授权期自然归零，已在 CHANGELOG 与部署文档公告，本次不放宽校验、不强制全局掉线。
- 默认后端切到 `api-en.lynse.ai`：本地 stdio 用户需重新登录；RevelSpark 需先上线同意页才能开启 SSO（SSO 默认关闭，且不在本候选内）。
