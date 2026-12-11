# WorkBuddy 上传包

WorkBuddy 上传的是连接器目录包。采用远程 MCP + OAuth 时，服务端 Python 代码、依赖、虚拟环境和 Docker 配置运行在服务器，不进入上传包。保留本地 stdio 和 Lynse Desktop MCP 开关，并不要求把它们一并上传。

根据 [WorkBuddy 官方连接器文档](https://open.workbuddy.cn/docs/connector)，当前包只含三个必需文件，ZIP 根目录直接放置这些文件：

```text
connector-meta.json   # 名称、描述、中英文示例、版本、source 和 server-side OAuth 配置
mcp.json              # 唯一的远程 Streamable HTTP MCP 地址
icon.png              # 复用 Lynse Desktop 品牌图标
```

MCP 工具已经提供参数、说明和返回结构，因此省去可选 Skill 文件。包内不含账号凭据；WorkBuddy 按标准 MCP OAuth 发现、动态注册与 PKCE 流程发起授权，回调由系统生成并使用元信息中的 `source=lynse`。`connector-meta.json` 声明 `auth_mode: "server-side"`，`server_auth.auth_type` 为 `"mcp_oauth"`，`server_auth.data.mcp_oauth.server_url` 与 `mcp.json` 的 MCP 地址一致，`scopes` 为 `lynse:read lynse:write`。

## 构建与上传

在仓库根目录运行（仅使用 Python 标准库）：

```bash
python3 scripts/package_workbuddy.py
```

产物为 `dist/lynse-workbuddy.zip`。上传此 ZIP，原始 `.venv`、仓库目录和 npm `.tgz` 无需上传。脚本打印压缩和解压后大小，二者均强制小于 **20,000,000 字节**；只允许三个指定文件进入包，避免缓存和配置误入。

**默认包连接测试地址 `https://mcp.lynse.ai/mcp`。** 国内正式入口为 `https://mcp.lynse.cn/mcp`，国内包单独生成：

```bash
python3 scripts/package_workbuddy.py \
  --url https://mcp.lynse.cn/mcp \
  --output dist/lynse-workbuddy-cn.zip
```

地址覆盖同时改写 `mcp.json` 和 `connector-meta.json` 中的 `server_auth.data.mcp_oauth.server_url`，只修改生成包，不改源配置。脚本拒绝明文 HTTP、URL 内凭据、查询参数和 fragment，也拒绝缺失或与 MCP 地址不一致的 `server_auth`，避免云端按错误的资源地址做 OAuth 发现。中英文示例需要 WorkBuddy 4.24.0+，元信息已经声明。

ZIP 结构与大小已在本地验证，真实 WorkBuddy 安装授权与平台审核尚未完成。上传之后仍需核对实际登录、只读查询和退出登录行为。

2026-11-17 元信息版本递增到 **0.2.2**（WorkBuddy 要求每次上传严格高于已发布版本；发版候选 0.2.3 中元信息递增为 **0.2.3**，ZIP 内容不变），两个包均为 **59,535 字节**，解压后 **62,356 字节**，包含上述三个文件。WorkBuddy 上传时会检测到 MCP 需要 OAuth；缺少 `auth_mode` 或 `server_auth` 会拒绝发布，因此元信息已按官方规范补齐。

同日平台连通性自测曾返回 `invalid_scope`（`Client was not registered with scope lynse:write`）：WorkBuddy 的 DCR 请求不带 `scope`，服务端原先按 `default_scopes=[READ]` 把客户端登记成只读，随后授权请求又带 `lynse:write`。`mcp.lynse.cn` 已升级到 v0.2.2，资源元数据声明两个 scope，且未指定 scope 的动态注册默认登记为 `lynse:read lynse:write`；只读授权的校验不变。`mcp.lynse.ai` 测试环境仍需同样升级后才能用默认测试包申请写权限。国内服务已通过公网 OAuth/PKCE/拒绝授权检查；国内正式账号完整 OAuth/查询和 WorkBuddy 真实安装尚未实测，见 [国内部署记录](deployment-www-lynse-cn.md)。

## 本地数据

上传包面向云端服务。本机会议和灵感笔记通过 Lynse Desktop 的 **设置 → AI 助手 → MCP 连接** 开关接入；直接复制 WorkBuddy 配置即可，无需把桌面程序或 Python 环境放入连接器包。

## 审核账号

在国内 MCP 服务的私密环境配置中同时设置 `LYNSE_WORKBUDDY_REVIEW_PHONE`、`LYNSE_WORKBUDDY_REVIEW_CODE` 和 `LYNSE_WORKBUDDY_REVIEW_EXPIRES_AT`。手机号需符合授权页的大陆手机号格式，审核码为四位或六位数字，截止时间用含时区的 ISO 8601 时间。

审核员在 WorkBuddy 点击连接后，在原授权页填入手机号和审核码，勾选协议后直接登录并允许授权。每次授权得到独立的演示数据，可以搜索「产品评审」、查看总结和转写、列出待办、创建文件夹和移动演示会议。该身份仅适用于回调到 WorkBuddy 官方 HTTPS 域名的 MCP OAuth 授权。

凭据通过审核表单交付。更换审核码或移除这三项配置并重启 MCP 服务后，旧授权停止工作。审核账号及其访问令牌和刷新令牌都受同一截止时间约束。
