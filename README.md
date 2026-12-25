> **重要说明：仅用于服务器部署交流学习使用，请勿用于其他用途。**

# HY2 + VLESS-REALITY 一键部署

一键部署 **Hysteria2（UDP 8443）** 和 **VLESS + REALITY（TCP 443）** 节点，并在本地 Windows 自动安装配置 **v2rayN**（含订阅导入、HY2 内核切换 sing-box、登录自启动、测速）。

## 特点

- 只需要服务器的 **IP + SSH 用户名 + SSH 密码**（默认 SSH 22 端口）
- 自动安装依赖、开启 BBR、部署 Hysteria2 和 Xray（固定 v26.4.25）
- 自动生成 nginx 订阅服务（TCP 2096）：
  - Clash / mihomo UA → Clash YAML
  - v2rayN / 小火箭 UA → base64 节点列表
- 自动生成订阅链接和二维码 `subscription_qr.png`
- 自动检测宝塔面板 nginx 与系统 nginx，写入正确的配置路径
- 已有 Xray 配置自动备份合并；多 IP 服务器自动绑定正确出口 IP
- 本地 Windows 自动从 GitHub 下载安装 v2rayN，写入订阅，设置 HY2 内核为 sing-box，设置登录自启动，创建桌面快捷方式，使用自带 sing-box 测速

## 环境要求

### 服务器

- Linux（Ubuntu / Debian / CentOS / AlmaLinux 等），x86_64 或 arm64
- `root` SSH 可登录（默认端口 22，其他端口用 `--port`）
- 云厂商安全组/防火墙需放行：
  - `8443/UDP`（Hysteria2）
  - `443/TCP`（VLESS + REALITY）
  - `2096/TCP`（订阅服务）
  - SSH 端口
- 服务器端口 `443/TCP`、`8443/UDP`、`2096/TCP` 未被其他服务占用（宝塔 nginx 场景脚本已自动适配）

### 本地电脑

- 要自动安装 v2rayN：Windows 10/11，有桌面会话，管理员权限更佳
- Python 3.8+
- 依赖安装：

```bash
pip install -r requirements.txt
```

> Agent 如果是 Linux 或无桌面环境，可加 `--skip-v2rayn` 只部署服务器。

## 快速开始

```bash
python deploy_node.py --host <IP> --user root --password '<PASSWORD>'
```

推荐用环境变量传递密码，避免出现在命令行历史/进程列表：

```powershell
$env:SSH_PASSWORD = '你的密码'
python deploy_node.py --host <IP> --user root
```

```bash
SSH_PASSWORD='你的密码' python deploy_node.py --host <IP> --user root
```

也可不带 `--password`，在交互终端里安全输入。

自定义节点名、SSH 端口：

```bash
python deploy_node.py --host <IP> --user root --password '<PASSWORD>' --name 韩国节点 --port 22
```

### 参数说明

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--host` | 必填 | 服务器公网 IP |
| `--user` | `root` | SSH 用户名 |
| `--password` | 环境变量 `SSH_PASSWORD` / 交互输入 | SSH 密码 |
| `--port` | `22` | SSH 端口 |
| `--name` | `自建节点` | 订阅里的节点名；Reality 节点自动加 `-Reality` |
| `--qr-out` | `subscription_qr.png` | 本地二维码输出路径 |
| `--v2rayn-dir` | `%USERPROFILE%\v2rayN` | Windows 上 v2rayN 安装目录（已有安装可指定） |
| `--v2rayn-zip` | 无 | 手动指定本地 `v2rayN-windows-64.zip` |
| `--skip-v2rayn` | 关闭 | 跳过本地 v2rayN 自动化，只部署服务器 |
| `--sub-name` | `<节点名>-订阅` | v2rayN 中订阅分组名 |

## AI Agent 使用

请阅读 [`AGENTS.md`](AGENTS.md)，里面包含完整的执行步骤、验收标准和降级处理。  
简单说：

1. 读取/克隆本仓库
2. `pip install -r requirements.txt`
3. 用用户提供的 IP + 用户名 + 密码运行 `deploy_node.py`
4. 按输出和验收标准确认部署成功

## 输出内容

脚本完成后输出：

- HY2 和 VLESS-REALITY 的节点参数、URI
- 订阅链接：`http://<IP>:2096/s/all`
- 带 token 的订阅链接
- 两个节点的订阅二维码图片路径
- v2rayN 安装路径与测速结果

## 产物与管理

服务器端：

- `/etc/hysteria/config.yaml`，`/etc/hysteria/server.crt` / `.key`
- `/usr/local/etc/xray/config.json`（修改前备份为 `.bak.<时间戳>`）
- `/var/www/sub/s/all.yaml`、`all.b64`、`<token>.yaml`、`<token>.b64`
- `/etc/nginx/conf.d/sub2096.conf` 或宝塔 `/www/server/panel/vhost/nginx/sub2096.conf`
- 服务：`hysteria-server.service`、`xray.service`、`nginx.service`

常用命令：

```bash
systemctl status hysteria-server xray nginx
systemctl restart hysteria-server
systemctl restart xray
nginx -t && systemctl reload nginx
journalctl -u hysteria-server -n 50 --no-pager
```

## 使用说明（v2rayN）

部署完成后脚本会在桌面创建 **v2rayN** 快捷方式，并打印使用步骤：

1. 双击桌面「v2rayN」快捷方式打开 v2rayN
2. 底部点击 **「启用 Tun」** 打开 TUN 模式（按钮变绿）
3. 底部代理模式下拉选择 **「自动配置系统代理」**
4. 路由建议保持 `V4-绕过大陆(Whitelist)`
5. 节点列表选择 `HY2` 或 `VLESS-REALITY` 节点，双击设为活动节点
6. 连接成功后即可使用；关闭时先取消 TUN/系统代理再退出

## 验证方法

```bash
# 服务器本机订阅
curl -s -A v2rayN http://127.0.0.1:2096/s/all | base64 -d
curl -s -A clash-verge http://127.0.0.1:2096/s/all | head

# 客户端经节点访问 Google 测试地址
curl -s -m 20 -o /dev/null -w "%{http_code}\n" \
  --socks5-hostname 127.0.0.1:<socks端口> http://www.gstatic.com/generate_204

# Google 地区判定（应为 www.google.com，而不是 www.google.com.hk）
curl -s -m 20 -o /dev/null -w "%{url_effective}\n" -L \
  --socks5-hostname 127.0.0.1:<socks端口> https://www.google.com/ \
  -A "Mozilla/5.0 Chrome/131.0.0.0"
```

## 常见问题

- **端口冲突**：先检查 `443/TCP`、`8443/UDP`、`2096/TCP` 是否被占用
- **云安全组未放行**：脚本只能处理服务器内 `ufw/firewalld`，云平台安全组需要手动放行
- **GitHub 下载慢/失败**：手动下载 `v2rayN-windows-64.zip`，加 `--v2rayn-zip 路径`
- **已有 v2rayN 在别处**：加 `--v2rayn-dir 现有目录`，避免安装第二份
- **不是 Windows/无桌面**：加 `--skip-v2rayn` 只部署服务器
- **Linux 下运行脚本**：只执行服务器部署部分，本地 v2rayN 自动跳过
- **v2rayN 首次启动**：脚本会自动启动一次等待生成 `guiConfigs/guiNConfig.json` 和 `guiNDB.db`，随后关闭并配置

## 安全与免责声明

- 本脚本会通过 SSH 修改服务器配置，并需要 root 权限；请只在自有或已授权的服务器上使用
- 请遵守所在地区法律法规以及 VPS 服务商的使用条款，禁止用于任何非法用途
- 脚本不会提交或上传任何凭据；请勿将密码、私钥、UUID、订阅 token、二维码提交到 Git 仓库或公开分享
- 使用环境变量 `SSH_PASSWORD` 或交互输入密码，避免明文出现在命令行历史中
- 本地 Windows 自动化要求从 GitHub 下载 v2rayN；请确认下载来源可信

## License

MIT
