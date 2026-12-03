# www.lynse.cn 国内 MCP 部署记录

最新更新：2026-11-17 17:02 更新授权页静态资源（WorkBuddy 官方圆角方形图标）；同日发布 v0.2.2，修复 WorkBuddy 自测的 `invalid_scope`（PRM 现在同时声明 `lynse:read` 和 `lynse:write`）。此前 2026-11-13 MCP 入口迁至 `mcp.lynse.cn`；2026-10-31 在同一实例 `i-uf6j5zu4kakq7pwsnxpt` 完成安全修复、CLI 1.8.5 和 MCP Apps 上线，见 [更新与回退记录](deployment-www-lynse-cn-2026-10-31.md)。

2026-10-10 通过已配置的阿里云 CLI OAuth profile 和 ECS 云助手完成部署。没有在聊天、脚本参数或上传包中传递阿里云密钥、业务 Token 或 MCP 加密密钥。

## 版本可追溯性与 Token 兼容说明（本次发版候选 0.2.3）

- 远端 Git tag 目前只到 `v0.2.1`；生产在 2026-11-17 两次增量补丁后自称 v0.2.2（最终镜像 `lynse-mcp-cn:20261117-162155`），**未打 `v0.2.2` tag、无独立 tag**。上面标为 v0.2.2 的发布段落指的就是这些镜像，不是源码 tag。
- 本仓库 HEAD 候选为 **0.2.3**：包含上述生产补丁集、后续域名迁移代码/部署改动和 WorkBuddy 连接器元信息修复，因此不复用 v0.2.2 编号。SSO/OIDC 休眠代码已拆到 `release/0.2.3-sso` 分支，不在本候选内。
- resource 严格相等校验保持不变。2026-11-13 域名迁移前签发、此后未刷新的存量 token 升级后会收到 401 并要求重新授权；按 90 天授权绝对期，这批凭证预计在 **2026-12-13 前**自然归零。无需为本次升级强制全局掉线，也不放宽校验。

## 2026-11-17 授权页静态更新（WorkBuddy 官方图标）

17:02 只更新 `current/web/` 的官网授权页静态资源，未重建镜像、未重启 MCP 容器、未改动 Nginx 配置。源码在 RevelSpark `src/pages/McpOAuthPage.tsx`：左侧 Lynse 图标改为满幅 `object-cover`，右侧按 `client_name` 匹配 WorkBuddy 时改用官方开放平台圆角方形应用图标（324×324 PNG，取自 `https://openplatform-cdn.codebuddy.cn/open/static/images/1786973212056_10qf4g.png`），其他客户端仍显示盾牌。图标通过 `import` 打进 Vite 产物，随授权页自带资源发布，不依赖营销站 `/assets/`。

`dist-mcp-auth/` 产物：`mcp-auth.html`、`assets/mcp-auth-B07PeGBK.js`（165,758 B）、`assets/mcp-auth-CP4l_3F3.css`（78,246 B）、`assets/workbuddy-icon-Imtex1mJ.png`（33,076 B）。tar.gz 104,466 B（sha256 `bf8deaff45330f29814c9ce543d48c3452871573c7dbe8c98839794d186d6785`），5 片 `SendFile` 上传，逐文件 `sha256sum -c` 校验通过。旧 `mcp-auth-DJ1RTuR5.js` / `mcp-auth-CmllyXI2.css` 保留，`mcp-auth.html` 备份为 `/opt/lynse-mcp-cn/backups/mcp-auth.html.bak-20261117-170256`。

回退：`cp -a /opt/lynse-mcp-cn/backups/mcp-auth.html.bak-20261117-170256 /opt/lynse-mcp-cn/current/web/mcp-auth.html && nginx -t && systemctl reload nginx`。

公网验证：`www.lynse.cn` 与 `mcp.lynse.cn` 的 `/platform/oauth` 均 200 且引用新 hash；JS/CSS/PNG 均 200 且内容类型正确；浏览器模拟 WorkBuddy context 后两个图标 `naturalWidth` 为 152 / 324，无失败请求。授权页保持 `no-store`，新 hash 文件名绕开 `/platform/oauth-static/` 的 immutable 缓存。仅国内生产环境更新，`www.lynse.ai` 测试环境授权页仍是旧版。

## 2026-11-17 发布（v0.2.2，PRM 声明读写 scope）

当日分两次增量发布，最终 release `/opt/lynse-mcp-cn/releases/20261117-162155`，镜像 `lynse-mcp-cn:20261117-162155`；`current` 已切换，容器健康检查通过，Nginx `nginx -t` 通过，`last-deployment.json` resource 仍为 `https://mcp.lynse.cn/mcp`。容器内 84 项测试 OK（skipped=3）。

第一次 `20261117-161301`：覆盖 `lynse_remote.py`、`lynse_mcp.py`（版本 0.2.2）和 `tests/test_account_oauth.py`，把 RFC 9728 资源元数据的 `scopes_supported` 改为 `["lynse:read","lynse:write"]`（授权服务元数据本来就声明两个）。公网 PRM 已返回两个 scope，但 WorkBuddy 自测仍报同样错误。

第二次 `20261117-162155`：检查授权库中 WorkBuddy 新注册的客户端，发现 DCR 请求不带 `scope`，服务端 `default_scopes=[READ]` 把客户端登记成只读；随后 `/authorize` 又按连接器元信息申请 `lynse:read lynse:write`，因此 SDK 返回 `invalid_scope`。改为 `default_scopes=[READ, WRITE]`，`required_scopes` 仍为 `lynse:read`，用户授权页确认的 scope 不变。补丁 tar.gz 21,353 字节（sha256 `3b7a423124a1dde4daf2fad4942199553c6abf76be9c4ac9e8210e56e978b2e6`），单次 `SendFile` 上传。

部署前用 SQLite backup API 备份授权库到 `/data/backup-20261117-161301-pre-prm.sqlite3`。公网验证：PRM 返回两个 scope；按 WorkBuddy 的方式做不带 `scope` 的 DCR，客户端登记为 `lynse:read lynse:write`；以两个 scope 请求 `/authorize` 返回 302 到官网授权页，不再出现 `invalid_scope`；`/mcp` 未认证 401，`/platform/oauth` 200。测试客户端随后已从授权库删除。

回退：`export LYNSE_MCP_IMAGE=lynse-mcp-cn:20261117-161301 && docker compose -p lynse-mcp-cn -f /opt/lynse-mcp-cn/releases/20261117-161301/deploy/compose-lynse-cn.yml up -d --no-build`（回到 PRM 修复、仍可只读）；如需彻底回到本次修复前，用 `lynse-mcp-cn:20261113-155342`。Nginx include 备份为 `/opt/lynse-mcp-cn/backups/20261117-082301-gw.conf`。

## 2026-11-13 发布（v0.2.1 工作树 + 新入口）

发布目录 `/opt/lynse-mcp-cn/releases/20261113-155342`，镜像 `lynse-mcp-cn:20261113-155342`；`current` 指针已切换，容器 `healthy`，Nginx `nginx -t` 通过，`last-deployment.json` resource `https://mcp.lynse.cn/mcp`。白名单归档 248,667 字节（sha256 `ebc386f3b57b8b5250473043ff461cc1f91f4a5db303c5c30265e2be9b0edc9d`），经阿里云 CLI 云助手 `SendFile` 11 片上传（每片 24,000 字节）、合并后 sha256 校验一致，再由 `RunCommand` 执行 `install-lynse-cn.sh`：镜像构建（依赖层全缓存）、容器内 82 项测试 OK（skipped=3）、滚动重建、健康检查、激活 Nginx。首次尝试失败：staging 漏带 `lynse_test_client.py`（`test_account_oauth.py` 依赖，Dockerfile-cn 的 COPY 白名单不含它，但历史 release 会额外带上），单独 `SendFile` 补传并校验 sha256 后重跑成功。另修复 `install-lynse-cn.sh` 环境校验硬编码的旧 `www.lynse.cn/mcp`（否则与新 env 冲突直接拒装）。本地 89 项测试通过。公网验证：新入口 401 且元数据/issuer 指向 `mcp.lynse.cn`、授权页 200；`www.lynse.cn/mcp` 继续 401 代理。

回退：`export LYNSE_MCP_IMAGE=lynse-mcp-cn:20261111-185623 && docker compose -p lynse-mcp-cn -f /opt/lynse-mcp-cn/releases/<旧 release>/deploy/compose-lynse-cn.yml up -d --no-build`。

## 2026-11-13 MCP 入口迁至 mcp.lynse.cn

`LYNSE_MCP_PUBLIC_URL` 切换为 `https://mcp.lynse.cn/mcp`（env 备份 `/etc/lynse-mcp-cn/environment.bak-20261113-mcp-host`），容器以既有镜像 `lynse-mcp-cn:20261111-185623` 滚动重建。DNS、证书与 `server_name mcp.lynse.cn` server 块此前已就绪，本次仅切换 env。旧地址 `www.lynse.cn/mcp` 继续代理同一容器：已签发授权不受影响；但 token 端点与授权请求校验 `resource == LYNSE_MCP_PUBLIC_URL`，旧地址上的**新授权/刷新**会返回 `invalid_target`，客户端须改用新地址重新授权。

公网验证：`/mcp` 401 且 `WWW-Authenticate` 指向 `https://mcp.lynse.cn/.well-known/oauth-protected-resource/mcp`；发现文档 issuer `https://mcp.lynse.cn/`；`/platform/oauth` 200。

## 地址与实例

| 项目 | 当前值 |
| --- | --- |
| MCP 正式入口 | `https://mcp.lynse.cn/mcp`（2026-11-13 起；旧 `www.lynse.cn/mcp` 继续代理） |
| OAuth issuer | `https://mcp.lynse.cn/`（2026-11-13 起） |
| 正式账号接口 | `https://api.lynse.cn` |
| 官网授权页 | `https://www.lynse.cn/platform/oauth` 或 `https://mcp.lynse.cn/platform/oauth`，从客户端进入 |
| ECS 公网 IP | `47.101.165.66` |
| ECS 实例 | `lynse-web` / `i-uf6j5zu4kakq7pwsnxpt` |
| 地域 | `cn-shanghai` |
| 系统 | Alibaba Cloud Linux 3，x86_64，2 CPU / 2 GB |
| Compose 项目 | `lynse-mcp-cn` |
| 容器 | `lynse-mcp-cn-mcp-1` |
| 本机监听 | `127.0.0.1:18001` → 容器 `8000` |
| 当前镜像 | `lynse-mcp-cn:20261117-162155` |

生产和 `www.lynse.ai` 测试环境分别保存授权、数据库和加密密钥。正式账号必须重新授权，测试账号授权不会迁移到正式环境。微信登录和可选网页测试客户端未启用。

## 服务器文件

| 用途 | 路径 |
| --- | --- |
| 当前 release | `/opt/lynse-mcp-cn/releases/20261117-162155` |
| 当前指针 | `/opt/lynse-mcp-cn/current` |
| 授权页与资源 | `/opt/lynse-mcp-cn/current/web` |
| Compose | `/opt/lynse-mcp-cn/current/deploy/compose-lynse-cn.yml` |
| 环境与一次生成的加密密钥 | `/etc/lynse-mcp-cn/environment`，root `0600`；父目录 `0700` |
| 加密 SQLite 数据卷 | `lynse-mcp-cn_oauth-data`，容器 `/data/oauth.sqlite3` |
| 原官网目录 | `/data/RevelSpark/dist` |
| Nginx 站点 | `/etc/nginx/conf.d/gw.conf` |
| 激活前备份 | `/opt/lynse-mcp-cn/backups/20261010-072530-gw.conf` |
| 部署记录 | `/opt/lynse-mcp-cn/last-deployment.json`，无凭据 |

当前 HTTPS block 原本使用 `server_name api.lynse.cn`，实际作为默认站点服务 `www.lynse.cn`。激活脚本按 `listen 443` 和现有网站 `root /data/RevelSpark/dist` 唯一识别它，只插入 MCP include；没有更改已有域名、TLS、首页和业务路由。

```nginx
include /opt/lynse-mcp-cn/current/deploy/nginx-lynse-cn.conf;
```

授权页独立于原官网目录，后续官网静态文件更新不会覆盖它。MCP/OAuth 路由关闭访问日志和代理缓存；授权 HTML 使用 `no-store`、`no-referrer`、CSP 和 frame 限制。

## 构建与交付

ECS 访问 Docker Hub、PyPI 官方站和 GitHub较慢。已有 Docker 镜像源能够拉取官方 `python:3.12-slim`；本次使用的基础镜像 digest 为 `sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1`。

`deploy/Dockerfile-cn` 使用阿里云 PyPI 镜像和本地准备的 `vendor/lynse_cli-1.7.0-py3-none-any.whl`。wheel 从本机已有的官方 `v1.7.0` tag 构建，提交 `78bdb37620b953a73e94fbe956845b109f5101ab`，wheel SHA256 为 `5d0fa8a3f386d5b03ee2f42627b52e4fcb7b0c1d97fd84ddd31f46b24d4d6549`。该 wheel 是服务器构建输入，不加入 npm 或 WorkBuddy 包。

运行镜像仅含五个 MCP Python 模块和必要依赖，不包含 Git、网页测试客户端、测试文件、官网源代码或 Node。容器使用普通用户、只读根目录、独立数据卷，去除 capabilities，并限制为 512 MiB / 1 CPU。

本次白名单部署归档为 153,647 字节，SHA256：

```text
bb33827c50da31367109c45881cf1d088aa53d716dfad21ed745efa9faf5430f
```

通过 ECS `SendFile` 分七片上传，使用 `DescribeSendFileResults` 验证每片，再在 ECS 合并、校验归档及逐文件 manifest。构建、26 项容器内测试和本机健康检查均通过后，激活脚本备份 Nginx、切换 release 指针并执行 `nginx -t` 和 reload。失败时恢复 Nginx 与之前的指针；安装脚本恢复之前的服务镜像，首次部署失败则停止新服务。保留数据库与密钥。

CLI 同时需要全局 `--region cn-shanghai` 和 API `--RegionId cn-shanghai`。仓库 helper 已封装这两个参数以及命令/文件的不同结果查询接口：

```sh
python3 scripts/aliyun_cli.py --instance i-uf6j5zu4kakq7pwsnxpt run /tmp/check-mcp.sh --timeout 120
python3 scripts/aliyun_cli.py --instance i-uf6j5zu4kakq7pwsnxpt poll <InvokeId>
python3 scripts/aliyun_cli.py --instance i-uf6j5zu4kakq7pwsnxpt send /tmp/chunk-000 --directory /opt/lynse-mcp-cn/uploads/<release>
```

`run` 接受脚本文件，`send` 接受单个分片；超出云助手编码大小限制时拒绝。不用通过公网开放 SSH、MCP 容器端口或额外管理页面。

参考：[阿里云 RunCommand](https://www.alibabacloud.com/help/en/ecs/developer-reference/api-ecs-2014-05-26-runcommand)、[文件传输结果查询](https://www.alibabacloud.com/help/en/ecs/developer-reference/api-ecs-2014-05-26-describesendfileresults)。

## 验证

- 本地 32 项测试、服务器 Python 3.12 生产镜像内 26 项协议测试通过。
- 容器健康为 `healthy`，Nginx 为 `active`，`nginx -t` 通过。
- 公网两个 OAuth 元数据端点返回 200，issuer/resource 均指向国内域名。
- 未登录和无效 Token 访问 MCP 均返回 401，认证挑战指向正确元数据。
- 动态注册、S256 PKCE、只读 context、Cookie/CSRF 和拒绝回调通过；拒绝回调带原始 state 和国内 issuer。
- 授权 HTML、JS、CSS、图标和官网字体加载正常；生产 `/platform/oauth/test` 返回 404。
- 既有首页仍为 200；首页文件 SHA256 仍是 `0ac00cd2bbae9248bdf5aa18afd863a2571b08f2f118f90f0a72e88c6ed9c13b`。
- 新设计的授权确认状态已部署到国内官网。

用户确认国内 MCP 使用正式账号源 `api.lynse.cn`，Codex 继续连接已经验证通过的 `www.lynse.ai/mcp`。本次额外添加的 `lynse_cn` 登录等待回调超时后已移除，保留原来已授权的 `lynse_test`。国内正式账号完整 OAuth/真实查询、WorkBuddy 安装和 Muse 真实客户端仍待各自联调。

## 运维和回退

以下在 ECS 通过云助手执行。不要输出 `environment` 的内容或运行会展开密钥的 `docker compose config`；检查结构时使用 `config --quiet`。

```sh
export LYNSE_MCP_IMAGE=lynse-mcp-cn:20261010-072029
docker compose -p lynse-mcp-cn -f /opt/lynse-mcp-cn/current/deploy/compose-lynse-cn.yml ps
curl --fail http://127.0.0.1:18001/health
nginx -t
```

要撤掉本次入口，先删除 `gw.conf` 中上述单独的 MCP include，执行 `nginx -t` 后 reload，再停止 MCP 容器。只删除此 include 可以保留后续其他网站配置变化。如果确认期间没有其他 Nginx 变更，也可以恢复本次备份：

```sh
cp /opt/lynse-mcp-cn/backups/20261010-072530-gw.conf /etc/nginx/conf.d/gw.conf
nginx -t && systemctl reload nginx
export LYNSE_MCP_IMAGE=lynse-mcp-cn:20261010-072029
docker compose -p lynse-mcp-cn -f /opt/lynse-mcp-cn/current/deploy/compose-lynse-cn.yml stop
```

不要删除 `oauth-data` 卷、不要使用 `down -v`，也不要重新生成加密密钥。后续升级使用新 release/image 标签并保留旧 release；回退镜像时同步恢复对应静态文件指针。

## WorkBuddy 国内包

```sh
python3 scripts/package_workbuddy.py --url https://mcp.lynse.cn/mcp --output dist/lynse-workbuddy-cn.zip
```

当前 ZIP 为 **59,535 字节**，解压 **62,356 字节**，仅有 `connector-meta.json`、`mcp.json`、`icon.png`，两者均小于 20 MB。元信息版本为 **0.2.2**，声明 `auth_mode: "server-side"`，`server_auth` 指向同一个 `mcp.lynse.cn` MCP 地址；测试包保持连接 `mcp.lynse.ai`。正式账号在客户端运行时授权，包内不包含 Token。
