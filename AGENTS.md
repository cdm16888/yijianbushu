> **重要说明：仅用于服务器部署交流学习使用，请勿用于其他用途。**

# Agent 执行协议（HY2 + VLESS-REALITY 一键部署）

本文件面向 AI Agent。用户只需提供仓库地址 + 服务器 IP + 用户名 + 密码，Agent 按以下步骤自动完成部署并验收。

## 输入

用户会提供：

- `IP`：服务器公网 IP
- `USER`：SSH 用户名（通常 `root`）
- `PASSWORD`：SSH 密码
- 可选：`PORT`（默认 22）、`NODE_NAME`（默认 `自建节点`）

## 执行环境检查

1. 当前机器是否为 Windows 且存在桌面会话？
   - 是：可执行完整流程（服务器部署 + 本地 v2rayN 自动化）
   - 否（Linux / 无桌面 / 无 GUI Agent）：加 `--skip-v2rayn`，只部署服务器并返回订阅链接/二维码
2. 本地有 Python 3.8+ 和 pip
3. 本机能访问 GitHub（下载 v2rayN）和用户提供的服务器 IP
4. 提醒用户：云服务器安全组必须预先放行 `8443/UDP`、`443/TCP`、`2096/TCP`；脚本无法修改云控制台安全组

## 标准执行流程

1. 读取/克隆本仓库（如果只拿到仓库 URL，可使用 `git clone` 或读取 raw 文件）
2. 安装依赖：
   ```bash
   pip install -r requirements.txt
   ```
3. 运行一键部署（推荐环境变量传递密码）：
   ```powershell
   $env:SSH_PASSWORD = '<PASSWORD>'
   python deploy_node.py --host <IP> --user <USER>
   ```
   或：
   ```bash
   python deploy_node.py --host <IP> --user <USER> --password '<PASSWORD>'
   ```
   自定义节点名/SSH 端口：
   ```bash
   python deploy_node.py --host <IP> --user <USER> --password '<PASSWORD>' --name <NODE_NAME> --port <PORT>
   ```
4. 等待脚本结束（服务器依赖安装和 v2rayN 下载可能需要几分钟）
5. 按下方验收标准检查输出，并把「部署完成后告诉用户的话」中的使用说明转达给用户

## 验收标准

部署成功应同时满足：

- 服务器端脚本无异常退出；输出包含订阅链接 `http://<IP>:2096/s/all`
- 本地生成二维码文件 `subscription_qr.png`
- 远程服务：
  - `hysteria-server` active（UDP 8443 监听）
  - `xray` active（TCP 443 监听）
  - `nginx` active（TCP 2096 监听）
  - 订阅地址返回 200；v2rayN UA 返回 base64，Clash UA 返回 YAML
- Windows 本地（如未 `--skip-v2rayn`）：
  - v2rayN 已安装（`v2rayN.exe` 存在）
  - `guiConfigs/guiNConfig.json` 中 `CoreTypeItem` 的 `ConfigType=7` 映射 `CoreType=24`（HY2 → sing-box）
  - `guiConfigs/guiNDB.db` 中已写入订阅和 HY2 / VLESS-REALITY 两个节点
  - 已设置登录自启动（计划任务或 HKCU Run 注册表）
  - 桌面已创建 `v2rayN.lnk` 快捷方式（`%USERPROFILE%\Desktop\v2rayN.lnk`）
  - 脚本输出 `HY2 连通性测试 gstatic 204: 204`
  - `HY2 下载测速` > 0（正常 0.3–9 MB/s，慢速时段可能较低但不应为 0）
- 经节点访问 Google 最终 URL 为 `https://www.google.com/`（不是 `www.google.com.hk`）

## 部署完成后告诉用户的话（必须转达）

部署完成后请告诉用户如何使用 v2rayN：

1. 双击桌面 **v2rayN** 快捷方式打开 v2rayN
2. 底部点击 **「启用 Tun」** 打开 TUN 模式（按钮变绿）
3. 底部代理模式下拉选择 **「自动配置系统代理」**
4. 路由可保持 `V4-绕过大陆(Whitelist)`
5. 在节点列表选择 `HY2` 或 `VLESS-REALITY` 节点，双击设为活动节点
6. 连接成功后即可使用；退出前先取消 TUN/系统代理

如果用户找不到快捷方式，可手动运行脚本输出中的 v2rayN 安装路径下的 `v2rayN.exe`。

## 失败处理 / 降级

- **GitHub 无法访问或很慢**：让用户提供本地 `v2rayN-windows-64.zip`，加 `--v2rayn-zip <路径>`
- **目标电脑已有 v2rayN**：加 `--v2rayn-dir "<现有 v2rayN 目录>"`，复用其数据
- **Agent 在 Linux / 无桌面环境**：加 `--skip-v2rayn`，只部署服务器
- **443/8443/2096 端口冲突**：远程检查 `ss -tlnp | grep -E ':443|:2096'`、`ss -ulnp | grep 8443`，先处理占用或换服务器
- **订阅打不开**：检查云安全组是否放行 2096/TCP；检查 nginx（宝塔机器写入 `/www/server/panel/vhost/nginx/`）
- **Reality 认证失败**：确认 Xray 版本为 v26.4.25；如果客户端 flow 为空需手动补 `xtls-rprx-vision`
- **HY2 测速失败**：检查 8443/UDP 是否被云安全组拦截；检查客户端是否允许自签证书（insecure）
- **权限不足无法创建计划任务**：使用管理员终端重跑，或接受注册表 Run 键自启（登录后启动，同样有效）

## 安全规则

- 不要在输出、日志、提交、Git 历史中暴露 SSH 密码、UUID、私钥、HY2 密码、订阅 token
- 不要把 `subscription_qr.png`、生成的配置或凭据提交/推送到仓库
- 运行脚本会先关闭正在运行的 `v2rayN.exe` 并在完成后重启；执行前告知用户
- 只在用户自有或已授权的服务器上执行
- 如果密码只能通过命令行传递，优先使用环境变量 `SSH_PASSWORD` 或交互输入

## 关键文件

- `deploy_node.py`：一键部署主脚本
- `requirements.txt`：Python 依赖
- `docs/ALL-IN-ONE.md`：完整单文件教程（可离线查看）
- `README.md`：项目说明
