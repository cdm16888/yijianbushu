#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一键部署 Hysteria2 + VLESS-REALITY 节点。

用法:
    python deploy_node.py --host 1.2.3.4 --user root --password 'xxx'
    python deploy_node.py --host 1.2.3.4 --user root --password 'xxx' --name 韩国节点 --port 22

依赖:
    pip install paramiko qrcode pillow
"""
import argparse
import base64
import getpass
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

import paramiko

SNI = "www.apple.com"
HY2_PORT = 8443
REALITY_PORT = 443
SUB_PORT = 2096
XRAY_VERSION = "v26.4.25"
V2RAYN_REPO_API = "https://api.github.com/repos/2dust/v2rayN/releases/latest"
CONFIG_TYPE_HY2 = 7
CONFIG_TYPE_VLESS = 5
CORE_SINGBOX = 24


def sh(c, cmd, timeout=900, check=True):
    stdin, stdout, stderr = c.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    rc = stdout.channel.recv_exit_status()
    if check and rc != 0:
        raise RuntimeError(
            "remote command failed (rc=%d): %s\n--- stdout ---\n%s\n--- stderr ---\n%s"
            % (rc, cmd[:200], out[-1500:], err[-1500:])
        )
    return out, err, rc


def put(c, path, content):
    sftp = c.open_sftp()
    with sftp.open(path, "w") as f:
        f.write(content)
    sftp.close()


def get(c, path):
    sftp = c.open_sftp()
    try:
        with sftp.open(path, "r") as f:
            return f.read().decode("utf-8", "replace")
    except IOError:
        return None
    finally:
        sftp.close()


def connect(host, port, user, password):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(
        host,
        port=port,
        username=user,
        password=password,
        timeout=30,
        banner_timeout=30,
        auth_timeout=30,
        look_for_keys=False,
        allow_agent=False,
    )
    return c


def install_deps(c):
    cmd = r"""
set -e
NEED_NGINX=1
[ -x /www/server/nginx/sbin/nginx ] && NEED_NGINX=0
if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq >/dev/null 2>&1 || true
    PKGS="curl openssl ca-certificates python3"
    [ "$NEED_NGINX" = "1" ] && PKGS="$PKGS nginx"
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
        -o "Dpkg::Options::=--force-confold" \
        $PKGS >/dev/null 2>&1 || true
elif command -v dnf >/dev/null 2>&1; then
    PKGS="curl openssl ca-certificates python3"
    [ "$NEED_NGINX" = "1" ] && PKGS="$PKGS nginx"
    dnf install -y $PKGS >/dev/null 2>&1 || true
elif command -v yum >/dev/null 2>&1; then
    PKGS="curl openssl python3"
    [ "$NEED_NGINX" = "1" ] && PKGS="$PKGS nginx"
    yum install -y $PKGS >/dev/null 2>&1 || true
fi
if ! command -v nginx >/dev/null 2>&1 && [ ! -x /www/server/nginx/sbin/nginx ]; then
    echo "nginx not installed"; exit 1
fi
command -v openssl >/dev/null 2>&1 || { echo "openssl not installed"; exit 1; }
timedatectl set-ntp true >/dev/null 2>&1 || true
"""
    out, err, rc = sh(c, cmd, timeout=900, check=False)
    if rc != 0:
        raise RuntimeError("依赖安装失败：\n" + out + "\n" + err)


def setup_bbr(c):
    cmd = (
        "modprobe tcp_bbr 2>/dev/null || true; "
        "echo tcp_bbr > /etc/modules-load.d/bbr.conf; "
        "printf 'net.core.default_qdisc = fq\\nnet.ipv4.tcp_congestion_control = bbr\\n' > /etc/sysctl.d/99-bbr.conf; "
        "sysctl -w net.core.default_qdisc=fq >/dev/null 2>&1 || true; "
        "sysctl -w net.ipv4.tcp_congestion_control=bbr >/dev/null 2>&1 || true"
    )
    sh(c, cmd, check=False)


def setup_hysteria(c, host, arch):
    asset = "hysteria-linux-amd64" if arch in ("x86_64", "amd64") else "hysteria-linux-arm64"
    sh(
        c,
        "mkdir -p /etc/hysteria /var/log/hysteria; "
        "curl -fsSL --retry 3 -m 300 -o /tmp/hysteria "
        "https://github.com/apernet/hysteria/releases/latest/download/%s && "
        "install -m755 /tmp/hysteria /usr/local/bin/hysteria && rm -f /tmp/hysteria"
        % asset,
        timeout=360,
    )
    sh(
        c,
        "openssl req -x509 -nodes -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 "
        "-keyout /etc/hysteria/server.key -out /etc/hysteria/server.crt -days 3650 "
        "-subj '/CN=%s' -addext 'subjectAltName=DNS:%s' >/dev/null 2>&1 && "
        "chmod 600 /etc/hysteria/server.key" % (SNI, SNI),
    )

    hy2_pass = "Hy2" + secrets.token_hex(8)
    cfg = """listen: :%d
tls:
  cert: /etc/hysteria/server.crt
  key: /etc/hysteria/server.key
auth:
  type: password
  password: %s
bandwidth:
  up: 500 mbps
  down: 500 mbps
ignoreClientBandwidth: true
quic:
  initStreamReceiveWindow: 16777216
  maxStreamReceiveWindow: 16777216
  initConnReceiveWindow: 33554432
  maxConnReceiveWindow: 33554432
  maxIdleTimeout: 30s
resolver:
  type: https
  https:
    addr: 1.1.1.1:443
    timeout: 8s
    sni: cloudflare-dns.com
""" % (HY2_PORT, hy2_pass)
    put(c, "/etc/hysteria/config.yaml", cfg)

    service = """[Unit]
Description=Hysteria2 Server
After=network.target
[Service]
Type=simple
ExecStart=/usr/local/bin/hysteria server -c /etc/hysteria/config.yaml
Restart=on-failure
RestartSec=3
LimitNOFILE=1048576
[Install]
WantedBy=multi-user.target
"""
    put(c, "/etc/systemd/system/hysteria-server.service", service)
    sh(
        c,
        "systemctl daemon-reload; "
        "systemctl enable --now hysteria-server >/dev/null 2>&1 || true; "
        "systemctl restart hysteria-server; sleep 2; systemctl is-active hysteria-server",
    )
    return hy2_pass


def setup_xray(c, host, arch):
    asset = "Xray-linux-64.zip" if arch in ("x86_64", "amd64") else "Xray-linux-arm64-v8a.zip"
    sh(
        c,
        "mkdir -p /usr/local/etc/xray; "
        "curl -fsSL --retry 3 -m 300 -o /tmp/xray.zip "
        "https://github.com/XTLS/Xray-core/releases/download/%s/%s && "
        "rm -rf /tmp/xraypkg && mkdir -p /tmp/xraypkg && "
        "python3 -c \"import zipfile; zipfile.ZipFile('/tmp/xray.zip').extractall('/tmp/xraypkg')\" && "
        "install -m755 /tmp/xraypkg/xray /usr/local/bin/xray && "
        "rm -rf /tmp/xray.zip /tmp/xraypkg"
        % (XRAY_VERSION, asset),
        timeout=360,
    )

    uuid = sh(c, "/usr/local/bin/xray uuid")[0].strip().splitlines()[-1].strip()
    kout = sh(c, "/usr/local/bin/xray x25519")[0]
    priv = re.search(r"PrivateKey:\s*(\S+)", kout).group(1)
    m = re.search(r"Password \(PublicKey\):\s*(\S+)", kout)
    pub = m.group(1) if m else re.search(r"PublicKey:\s*(\S+)", kout).group(1)
    sid = secrets.token_hex(8)

    safe = re.sub(r"[^0-9a-zA-Z]+", "-", host).strip("-")
    tag = "reality-" + safe

    old = get(c, "/usr/local/etc/xray/config.json")
    had_existing = old is not None
    if had_existing:
        cfg = json.loads(old)
        sh(c, "cp /usr/local/etc/xray/config.json /usr/local/etc/xray/config.json.bak.$(date +%s)")
    else:
        cfg = {
            "log": {"loglevel": "warning"},
            "inbounds": [],
            "outbounds": [
                {
                    "tag": "direct",
                    "protocol": "freedom",
                    "settings": {},
                    "sockopt": {"domainStrategy": "UseIPv4"},
                    "sendThrough": host,
                },
                {"tag": "blocked", "protocol": "blackhole"},
            ],
            "routing": {
                "domainStrategy": "AsIs",
                "rules": [
                    {
                        "type": "field",
                        "outboundTag": "blocked",
                        "ip": [
                            "10.0.0.0/8",
                            "172.16.0.0/12",
                            "192.168.0.0/16",
                            "127.0.0.0/8",
                            "169.254.0.0/16",
                        ],
                    },
                    {"type": "field", "outboundTag": "blocked", "port": "25"},
                ],
            },
            "dns": {
                "servers": ["https://1.1.1.1/dns-query"],
                "queryStrategy": "UseIPv4",
            },
        }

    if "dns" not in cfg:
        cfg["dns"] = {"servers": ["https://1.1.1.1/dns-query"], "queryStrategy": "UseIPv4"}

    inbound = {
        "tag": tag,
        "listen": host,
        "port": REALITY_PORT,
        "protocol": "vless",
        "settings": {
            "clients": [
                {"id": uuid, "flow": "xtls-rprx-vision", "email": "reality"}
            ],
            "decryption": "none",
        },
        "streamSettings": {
            "network": "tcp",
            "security": "reality",
            "realitySettings": {
                "show": False,
                "dest": SNI + ":443",
                "xver": 0,
                "serverNames": [SNI],
                "privateKey": priv,
                "shortIds": [sid],
            },
        },
        "sniffing": {
            "enabled": True,
            "destOverride": ["http", "tls", "quic"],
            "routeOnly": False,
        },
    }
    cfg["inbounds"] = [
        i
        for i in cfg.get("inbounds", [])
        if not (i.get("tag") == tag or (i.get("listen") == host and i.get("port") == REALITY_PORT))
    ]
    cfg["inbounds"].append(inbound)

    if had_existing:
        out_tag = "direct-" + safe
        obs = cfg.setdefault("outbounds", [])
        if not any(o.get("tag") == out_tag for o in obs):
            obs.append(
                {
                    "tag": out_tag,
                    "protocol": "freedom",
                    "settings": {},
                    "sockopt": {"domainStrategy": "UseIPv4"},
                    "sendThrough": host,
                }
            )
        rules = cfg.setdefault("routing", {}).setdefault("rules", [])
        if not any(
            isinstance(r, dict) and r.get("inboundTag") == [tag] for r in rules
        ):
            rules.insert(
                0,
                {"type": "field", "inboundTag": [tag], "outboundTag": out_tag},
            )
    else:
        # 保证第一个出站就是本机 IP
        obs = cfg.setdefault("outbounds", [])
        if obs and obs[0].get("tag") == "direct" and "sendThrough" not in obs[0]:
            obs[0]["sendThrough"] = host

    put(c, "/usr/local/etc/xray/config.json", json.dumps(cfg, indent=2, ensure_ascii=False))

    svc = """[Unit]
Description=Xray Service
After=network.target
[Service]
Type=simple
ExecStart=/usr/local/bin/xray run -config /usr/local/etc/xray/config.json
Restart=on-failure
LimitNOFILE=1000000
[Install]
WantedBy=multi-user.target
"""
    if sh(c, "test -f /etc/systemd/system/xray.service && echo yes || echo no", check=False)[0].strip() != "yes":
        put(c, "/etc/systemd/system/xray.service", svc)

    sh(c, "/usr/local/bin/xray run -test -config /usr/local/etc/xray/config.json 2>&1 | tail -2")
    sh(
        c,
        "systemctl daemon-reload; "
        "systemctl enable --now xray >/dev/null 2>&1 || true; "
        "systemctl restart xray; sleep 2; systemctl is-active xray",
    )
    return uuid, pub, sid


def setup_subscription(c, host, hy2_pass, uuid, pub, sid, node_name):
    # 生成订阅内容
    enc_hy2_name = urllib.parse.quote(node_name)
    reality_name = node_name + "-Reality"
    enc_reality_name = urllib.parse.quote(reality_name)

    hy2_uri = "hysteria2://%s@%s:%d/?sni=%s&insecure=1#%s" % (
        hy2_pass,
        host,
        HY2_PORT,
        SNI,
        enc_hy2_name,
    )
    reality_uri = (
        "vless://%s@%s:%d?encryption=none&flow=xtls-rprx-vision&security=reality"
        "&sni=%s&fp=chrome&pbk=%s&sid=%s&spx=%%2F&type=tcp#%s"
        % (uuid, host, REALITY_PORT, SNI, pub, sid, enc_reality_name)
    )

    clash = """mixed-port: 7897
allow-lan: false
mode: rule
log-level: warning
ipv6: false
unified-delay: true
tcp-concurrent: true
global-client-fingerprint: chrome

profile:
  store-selected: true
  store-fake-ip: true

dns:
  enable: true
  ipv6: false
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter:
    - '*.lan'
    - '*.local'
    - '+.msftconnecttest.com'
    - '+.msftncsi.com'
    - 'time.*.com'
    - 'ntp.*.com'
  default-nameserver:
    - 223.5.5.5
    - 119.29.29.29
  nameserver:
    - https://dns.alidns.com/dns-query
    - https://doh.pub/dns-query
  proxy-server-nameserver:
    - https://dns.alidns.com/dns-query

proxies:
  - name: '%s'
    type: hysteria2
    server: %s
    port: %d
    password: %s
    sni: %s
    skip-cert-verify: true
    up: "500 Mbps"
    down: "500 Mbps"

  - name: '%s'
    type: vless
    server: %s
    port: %d
    uuid: %s
    network: tcp
    udp: true
    tls: true
    flow: xtls-rprx-vision
    servername: %s
    client-fingerprint: chrome
    reality-opts:
      public-key: %s
      short-id: %s

proxy-groups:
  - name: 'PROXY'
    type: select
    proxies: ['%s', '%s', DIRECT]

rules:
  - GEOIP,CN,DIRECT
  - MATCH,PROXY
""" % (
        node_name,
        host,
        HY2_PORT,
        hy2_pass,
        SNI,
        reality_name,
        host,
        REALITY_PORT,
        uuid,
        SNI,
        pub,
        sid,
        node_name,
        reality_name,
    )

    b64 = base64.b64encode((hy2_uri + "\n" + reality_uri + "\n").encode()).decode() + "\n"

    sh(c, "mkdir -p /var/www/sub/s /var/www/sub/sub /var/www/sub/clash")
    put(c, "/var/www/sub/s/all.yaml", clash)
    put(c, "/var/www/sub/s/all.b64", b64)
    token = secrets.token_hex(10)
    put(c, "/var/www/sub/s/%s.yaml" % token, clash)
    put(c, "/var/www/sub/s/%s.b64" % token, b64)
    sh(c, "chmod 755 /var/www/sub /var/www/sub/s; chmod 644 /var/www/sub/s/*")

    # 判断运行中的 nginx 是系统 nginx 还是宝塔 nginx
    master = sh(c, "ps -eo args | grep '[n]ginx: master process' | head -1", check=False)[0]
    bt_nginx = "/www/server/nginx" in master
    if not bt_nginx:
        bt_nginx = sh(c, "test -x /www/server/nginx/sbin/nginx && echo bt || echo no", check=False)[0].strip() == "bt"
    if bt_nginx:
        conf_path = "/www/server/panel/vhost/nginx/sub2096.conf"
        test_cmd = "/www/server/nginx/sbin/nginx -t -c /www/server/nginx/conf/nginx.conf"
        reload_cmd = "systemctl reload nginx 2>/dev/null || /www/server/nginx/sbin/nginx -s reload"
        sh(c, "mkdir -p /www/server/panel/vhost/nginx")
    else:
        conf_path = "/etc/nginx/conf.d/sub2096.conf"
        test_cmd = "nginx -t"
        reload_cmd = "systemctl enable --now nginx >/dev/null 2>&1 || true; systemctl reload nginx 2>/dev/null || systemctl restart nginx 2>/dev/null || nginx -s reload"
        sh(c, "mkdir -p /etc/nginx/conf.d")

    conf = """map $http_user_agent $subext_node {
    default "b64";
    "~*(?i)(clash|mihomo|verge|stash|flclash|nekoray)" "yaml";
}

server {
    listen %d;
    listen [::]:%d;
    server_name _;

    root /var/www/sub;
    autoindex off;

    location /s/ {
        try_files $uri.$subext_node =404;
        add_header Content-Disposition inline;
        default_type "text/plain; charset=utf-8";
    }
    location = / {
        default_type "text/plain; charset=utf-8";
        return 200 "ok\\n";
    }
}
""" % (SUB_PORT, SUB_PORT)
    put(c, conf_path, conf)
    sh(c, test_cmd + " 2>&1 | tail -2")
    sh(c, reload_cmd + "; sleep 1; systemctl is-active nginx || true", check=False)

    # 防火墙
    sh(
        c,
        "if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q 'Status: active'; then "
        "ufw allow %d/tcp >/dev/null 2>&1 || true; ufw allow %d/udp >/dev/null 2>&1 || true; "
        "ufw allow %d/tcp >/dev/null 2>&1 || true; fi" % (SUB_PORT, HY2_PORT, REALITY_PORT),
        check=False,
    )
    sh(
        c,
        "if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then "
        "firewall-cmd --permanent --add-port=%d/tcp >/dev/null 2>&1 || true; "
        "firewall-cmd --permanent --add-port=%d/udp >/dev/null 2>&1 || true; "
        "firewall-cmd --permanent --add-port=%d/tcp >/dev/null 2>&1 || true; "
        "firewall-cmd --reload >/dev/null 2>&1 || true; fi" % (SUB_PORT, HY2_PORT, REALITY_PORT),
        check=False,
    )

    sub_url = "http://%s:%d/s/all" % (host, SUB_PORT)
    token_url = "http://%s:%d/s/%s" % (host, SUB_PORT, token)
    return sub_url, token_url, hy2_uri, reality_uri, clash, b64


# ============================================================
# 本地 Windows：自动安装 v2rayN、自启动、切 HY2 内核、导入订阅、测速
# ============================================================


def _local_run(cmd, timeout=120):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout or "", r.stderr or ""
    except Exception as e:
        return 1, "", str(e)


def _http_get_bytes(url, timeout=600, headers=None):
    h = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _download_file(url, path, timeout=900):
    with open(path, "wb") as f:
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            shutil.copyfileobj(r, f, 1024 * 128)


def install_v2rayn(v2rayn_dir, zip_path=None):
    """下载/解压 v2rayN，返回 v2rayN.exe 路径。"""
    os.makedirs(v2rayn_dir, exist_ok=True)
    exe = os.path.join(v2rayn_dir, "v2rayN.exe")
    if os.path.isfile(exe) and not zip_path:
        print("检测到已有 v2rayN:", exe)
        return exe
    if not zip_path:
        print("查询 GitHub 最新 v2rayN 版本 ...")
        data = json.loads(_http_get_bytes(V2RAYN_REPO_API, timeout=40).decode("utf-8", "replace"))
        assets = data.get("assets", [])
        asset = None
        for a in assets:
            if a.get("name") == "v2rayN-windows-64.zip":
                asset = a
                break
        if asset is None:
            for a in assets:
                n = a.get("name", "")
                if "windows-64" in n and n.endswith(".zip") and "desktop" not in n:
                    asset = a
                    break
        if asset is None:
            raise RuntimeError("GitHub 上未找到 v2rayN Windows 64 位 zip 资产")
        url = asset["browser_download_url"]
        print("下载 v2rayN %s -> %s" % (data.get("tag_name"), url))
        zip_path = os.path.join(
            tempfile.gettempdir(), "v2rayN-%s.zip" % data.get("tag_name", "latest")
        )
        _download_file(url, zip_path, timeout=1200)
        print("下载完成 %.1f MB" % (os.path.getsize(zip_path) / 1048576.0))

    extract_dir = os.path.join(tempfile.gettempdir(), "v2rayn_extract_%d" % os.getpid())
    if os.path.isdir(extract_dir):
        shutil.rmtree(extract_dir, ignore_errors=True)
    os.makedirs(extract_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(extract_dir)
    src_root = None
    for root, _dirs, files in os.walk(extract_dir):
        if "v2rayN.exe" in files:
            src_root = root
            break
    if not src_root:
        raise RuntimeError("解压后没找到 v2rayN.exe")
    for item in os.listdir(src_root):
        s = os.path.join(src_root, item)
        d = os.path.join(v2rayn_dir, item)
        if os.path.isdir(s):
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            shutil.copy2(s, d)
    shutil.rmtree(extract_dir, ignore_errors=True)
    if not os.path.isfile(exe):
        raise RuntimeError("v2rayN.exe 安装失败")
    print("v2rayN 已安装:", exe)
    return exe


def stop_v2rayn():
    if sys.platform.startswith("win"):
        _local_run(["taskkill", "/IM", "v2rayN.exe", "/F"], timeout=30)
        time.sleep(1)


def ensure_v2rayn_config(exe):
    """保证 guiConfigs/guiNConfig.json 和 guiNDB.db 存在（首次运行时自动生成）。"""
    app_dir = os.path.dirname(exe)
    cfg = os.path.join(app_dir, "guiConfigs", "guiNConfig.json")
    db = os.path.join(app_dir, "guiConfigs", "guiNDB.db")
    if os.path.isfile(cfg) and os.path.isfile(db):
        return app_dir
    print("首次启动 v2rayN 初始化配置（约 10 秒）...")
    try:
        p = subprocess.Popen([exe], cwd=app_dir)
    except Exception as e:
        raise RuntimeError("启动 v2rayN 失败: %s" % e)
    for _ in range(30):
        time.sleep(1)
        if os.path.isfile(cfg) and os.path.isfile(db):
            break
    time.sleep(1)
    stop_v2rayn()
    if not (os.path.isfile(cfg) and os.path.isfile(db)):
        raise RuntimeError("v2rayN 未生成配置文件，请手动启动一次 v2rayN 后重试")
    return app_dir


def set_hy2_core_to_singbox(app_dir):
    cfg_path = os.path.join(app_dir, "guiConfigs", "guiNConfig.json")
    with open(cfg_path, "r", encoding="utf-8-sig") as f:
        cfg = json.load(f)
    items = cfg.get("CoreTypeItem")
    if not isinstance(items, list):
        items = []
        cfg["CoreTypeItem"] = items
    found = False
    for item in items:
        if isinstance(item, dict) and item.get("ConfigType") == CONFIG_TYPE_HY2:
            item["CoreType"] = CORE_SINGBOX
            found = True
    if not found:
        items.append({"ConfigType": CONFIG_TYPE_HY2, "CoreType": CORE_SINGBOX})
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print("已将 v2rayN 参数设置中的 HY2 内核设为 sing-box (ConfigType=7 -> CoreType=24)")


def _decode_subscription(text):
    text = (text or "").strip()
    if "://" not in text:
        pad = "=" * (-len(text) % 4)
        try:
            text = base64.b64decode(text + pad).decode("utf-8", "replace")
        except Exception:
            pass
    return [ln.strip() for ln in text.splitlines() if ln.strip().startswith(("hysteria2://", "vless://"))]


def fetch_subscription_uris(sub_url):
    try:
        raw = _http_get_bytes(sub_url, timeout=20, headers={"User-Agent": "v2rayN/7.25.0"})
        uris = _decode_subscription(raw.decode("utf-8", "replace"))
        if uris:
            print("已从订阅地址获取 %d 个节点" % len(uris))
            return uris
    except Exception as e:
        print("获取订阅失败（使用脚本已生成节点信息）:", e)
    return []


def _parse_uri(uri):
    u = urllib.parse.urlparse(uri)
    q = urllib.parse.parse_qs(u.query)
    name = urllib.parse.unquote(u.fragment or "")
    if u.scheme == "hysteria2":
        return {
            "scheme": "hysteria2",
            "name": name or "HY2",
            "host": u.hostname,
            "port": u.port or 443,
            "password": urllib.parse.unquote(u.username or ""),
            "sni": q.get("sni", [SNI])[0],
            "insecure": q.get("insecure", ["1"])[0],
        }
    if u.scheme == "vless":
        return {
            "scheme": "vless",
            "name": name or "VLESS-REALITY",
            "host": u.hostname,
            "port": u.port or 443,
            "uuid": urllib.parse.unquote(u.username or ""),
            "flow": q.get("flow", ["xtls-rprx-vision"])[0],
            "security": q.get("security", ["reality"])[0],
            "sni": q.get("sni", [SNI])[0],
            "pbk": q.get("pbk", [""])[0],
            "sid": q.get("sid", [""])[0],
            "fp": q.get("fp", ["chrome"])[0],
            "network": q.get("type", ["tcp"])[0],
        }
    return None


def _new_id():
    return str(secrets.randbelow(8 * 10**18) + 10**18)


def write_v2rayn_subscription(app_dir, sub_url, sub_remarks, uris):
    """直接写入 v2rayN 数据库：新增/更新订阅与节点（等价于导入并更新订阅）。"""
    db_path = os.path.join(app_dir, "guiConfigs", "guiNDB.db")
    con = sqlite3.connect(db_path)
    cur = con.cursor()
    all_sub_cols = [d[1] for d in cur.execute("PRAGMA table_info(SubItem)")]
    all_profile_cols = [d[1] for d in cur.execute("PRAGMA table_info(ProfileItem)")]

    def _insert_dynamic(table, actual_cols, data):
        use = [c for c in data.keys() if c in actual_cols]
        cur.execute(
            "INSERT INTO %s (%s) VALUES (%s)"
            % (table, ",".join(use), ",".join("?" * len(use))),
            [data[c] for c in use],
        )

    row = cur.execute("SELECT Id, Sort FROM SubItem WHERE Url = ?", (sub_url,)).fetchone()
    now = int(time.time())
    if row:
        sub_id = row[0]
        cur.execute(
            "UPDATE SubItem SET Remarks = ?, Enabled = 1, UpdateTime = ? WHERE Id = ?",
            (sub_remarks, now, sub_id),
        )
        old_ids = [r[0] for r in cur.execute("SELECT IndexId FROM ProfileItem WHERE Subid = ?", (sub_id,))]
        if old_ids:
            try:
                cur.execute(
                    "DELETE FROM ProfileExItem WHERE IndexId IN (%s)" % ",".join("?" * len(old_ids)),
                    old_ids,
                )
            except sqlite3.OperationalError:
                pass
        cur.execute("DELETE FROM ProfileItem WHERE Subid = ?", (sub_id,))
    else:
        sub_id = _new_id()
        sort = (cur.execute("SELECT COALESCE(MAX(Sort), 0) FROM SubItem").fetchone()[0] or 0) + 1
        sub_data = {
            "Id": sub_id, "Remarks": sub_remarks, "Url": sub_url, "MoreUrl": None,
            "Enabled": 1, "UserAgent": "", "Sort": sort, "Filter": None,
            "AutoUpdateInterval": 0, "UpdateTime": now, "ConvertTarget": None,
            "PrevProfile": None, "NextProfile": None, "PreSocksPort": None, "Memo": None,
        }
        _insert_dynamic("SubItem", all_sub_cols, sub_data)

    profile_cols = [
        "IndexId", "ConfigType", "CoreType", "ConfigVersion", "Subid", "IsSub",
        "PreSocksPort", "DisplayLog", "Remarks", "Address", "Port", "Password",
        "Username", "Network", "HeaderType", "RequestHost", "Path", "StreamSecurity",
        "AllowInsecure", "Sni", "Alpn", "Fingerprint", "PublicKey", "ShortId",
        "SpiderX", "Mldsa65Verify", "Extra", "MuxEnabled", "Cert", "CertSha",
        "EchConfigList", "Finalmask", "ProtoExtra", "TransportExtra", "Ports",
        "AlterId", "Flow", "Id", "Security",
    ]
    profile_cols = [c for c in profile_cols if c in all_profile_cols]
    inserted = 0
    for uri in uris:
        info = _parse_uri(uri)
        if not info:
            continue
        base = {c: None for c in profile_cols}
        base.update(
            {
                "IndexId": _new_id(),
                "ConfigVersion": 4,
                "Subid": sub_id,
                "IsSub": 1,
                "DisplayLog": 1,
                "Remarks": info["name"],
                "Address": info["host"],
                "Port": info["port"],
                "Username": "",
                "HeaderType": None,
                "RequestHost": None,
                "Path": None,
                "Alpn": "",
                "Mldsa65Verify": "",
                "Extra": None,
                "MuxEnabled": None,
                "Cert": None,
                "CertSha": "",
                "EchConfigList": "",
                "Finalmask": "",
                "TransportExtra": '{"RawHeaderType":"none","Host":"","Path":""}',
                "Ports": None,
                "AlterId": 0,
                "Flow": None,
                "Id": None,
                "Security": None,
            }
        )
        if info["scheme"] == "hysteria2":
            base.update(
                {
                    "ConfigType": CONFIG_TYPE_HY2,
                    "Password": info["password"],
                    "Network": "",
                    "StreamSecurity": "tls",
                    "AllowInsecure": "true" if str(info["insecure"]).lower() in ("1", "true") else "false",
                    "Sni": info["sni"],
                    "Fingerprint": "",
                    "PublicKey": "",
                    "ShortId": "",
                    "SpiderX": "",
                    "ProtoExtra": '{"SalamanderPass":"","Ports":""}',
                }
            )
            # HY2 使用内置 sing-box 核心（CoreType=24 由 CoreTypeItem 映射，这里保持 None）
        else:
            base.update(
                {
                    "ConfigType": CONFIG_TYPE_VLESS,
                    "Password": info["uuid"],
                    "Network": "raw",
                    "StreamSecurity": info["security"],
                    "AllowInsecure": "false",
                    "Sni": info["sni"],
                    "Fingerprint": info["fp"],
                    "PublicKey": info["pbk"],
                    "ShortId": info["sid"],
                    "SpiderX": "/",
                    "ProtoExtra": json.dumps(
                        {"Flow": info["flow"], "VlessEncryption": "none"},
                        separators=(",", ":"),
                    ),
                }
            )
        # 避免 IndexId 冲突
        while cur.execute("SELECT 1 FROM ProfileItem WHERE IndexId = ?", (base["IndexId"],)).fetchone():
            base["IndexId"] = _new_id()
        cur.execute(
            "INSERT INTO ProfileItem (%s) VALUES (%s)"
            % (",".join(profile_cols), ",".join("?" * len(profile_cols))),
            [base[c] for c in profile_cols],
        )
        inserted += 1
    con.commit()
    con.close()
    print("已导入订阅并更新节点: %s，节点数 %d" % (sub_remarks, inserted))
    return inserted


def create_v2rayn_desktop_shortcut(exe):
    """在 Windows 当前用户桌面创建 v2rayN.lnk 快捷方式。"""
    if not sys.platform.startswith("win"):
        return None
    exe_abs = os.path.abspath(exe)
    ps1 = r'''$ErrorActionPreference = 'Stop'
$exe = 'EXE_PATH'
$work = Split-Path -Parent $exe
$desktop = [Environment]::GetFolderPath('Desktop')
$lnk = Join-Path $desktop 'v2rayN.lnk'
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($lnk)
$s.TargetPath = $exe
$s.WorkingDirectory = $work
$s.IconLocation = $exe
$s.Description = 'v2rayN'
$s.Save()
Write-Output $lnk
'''
    ps1 = ps1.replace("EXE_PATH", exe_abs.replace("'", "''"))
    tmp = os.path.join(tempfile.gettempdir(), "v2rayn_shortcut_%d.ps1" % os.getpid())
    with open(tmp, "w", encoding="utf-8-sig") as f:
        f.write(ps1)
    try:
        rc, out, err = _local_run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tmp],
            timeout=60,
        )
        lines = [x.strip() for x in out.splitlines() if x.strip()]
        if rc == 0 and lines:
            print("已创建桌面快捷方式:", lines[-1])
            return lines[-1]
        print("创建桌面快捷方式失败:", (err or out).strip()[:150])
    except Exception as e:
        print("创建桌面快捷方式失败:", e)
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass
    return None


def print_usage_guide(node_name):
    print("""
使用方法（v2rayN）：
  1. 双击桌面「v2rayN」快捷方式打开 v2rayN
  2. 底部点击「启用 Tun」打开 TUN 模式（按钮变绿即为开启）
  3. 底部代理模式下拉选择「自动配置系统代理」
  4. 路由建议保持「V4-绕过大陆(Whitelist)」
  5. 节点列表选择「%s」或「%s-Reality」，双击设为活动节点
  6. 连接成功后即可使用；如需关闭，先关闭 TUN/系统代理再退出 v2rayN
""" % (node_name, node_name))


def set_v2rayn_autostart(exe):
    if not sys.platform.startswith("win"):
        print("非 Windows，跳过自启动设置")
        return
    exe_abs = os.path.abspath(exe)
    is_admin = False
    try:
        import ctypes
        is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        pass
    if is_admin:
        cmd = 'schtasks /Create /TN "v2rayN" /TR "\\"%s\\"" /SC ONLOGON /RL HIGHEST /F' % exe_abs
        try:
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60)
            rc, out, err = r.returncode, r.stdout or "", r.stderr or ""
        except Exception as e:
            rc, out, err = 1, "", str(e)
        if rc == 0:
            print("已设置开机自启动（计划任务 v2rayN，登录时以最高权限启动）")
            return
        print("计划任务创建失败，改用注册表 Run:", err.strip()[:100])
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        )
        winreg.SetValueEx(key, "v2rayN", 0, winreg.REG_SZ, '"%s"' % exe_abs)
        winreg.CloseKey(key)
        print("已设置开机自启动（注册表 Run，登录后启动）")
    except Exception as e:
        print("设置开机自启动失败:", e)


def _free_local_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_hy2_with_singbox(app_dir, host, port, password, sni=SNI):
    """使用 v2rayN 自带的 sing-box 内核启动临时 socks5 测试 HY2 节点连通性和速度。"""
    sb = os.path.join(app_dir, "bin", "sing_box", "sing-box.exe")
    if not os.path.isfile(sb):
        for root, _dirs, files in os.walk(app_dir):
            if "sing-box.exe" in files:
                sb = os.path.join(root, "sing-box.exe")
                break
    if not os.path.isfile(sb):
        print("未找到 sing-box.exe，跳过本地测速")
        return False
    socks_port = _free_local_port()
    cfg = {
        "log": {"level": "warn"},
        "inbounds": [
            {"type": "socks", "listen": "127.0.0.1", "listen_port": socks_port}
        ],
        "outbounds": [
            {
                "type": "hysteria2",
                "tag": "hy2",
                "server": host,
                "server_port": port,
                "password": password,
                "up_mbps": 500,
                "down_mbps": 500,
                "tls": {"enabled": True, "server_name": sni, "insecure": True},
            }
        ],
    }
    tmp = os.path.join(tempfile.gettempdir(), "v2rayn_test_%d.json" % os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    p = None
    try:
        p = subprocess.Popen(
            [sb, "run", "-c", tmp],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        time.sleep(3)
        curl = shutil.which("curl") or (r"C:\Windows\System32\curl.exe" if sys.platform.startswith("win") else "curl")
        rc, out, err = _local_run(
            [curl, "-s", "-m", "20", "-o", "NUL", "-w", "%{http_code}",
             "--socks5-hostname", "127.0.0.1:%d" % socks_port,
             "http://www.gstatic.com/generate_204"],
            timeout=30,
        )
        print("HY2 连通性测试 gstatic 204:", out.strip() or "失败")
        rc2, out2, err2 = _local_run(
            [curl, "-s", "-m", "25", "-o", "NUL", "-w", "%{speed_download}",
             "--socks5-hostname", "127.0.0.1:%d" % socks_port,
             "https://proof.ovh.net/files/10Mb.dat"],
            timeout=35,
        )
        try:
            speed_mb = float(out2.strip()) / 1048576
        except Exception:
            speed_mb = 0.0
        print("HY2 下载测速: %.2f MB/s" % speed_mb)
        return out.strip() == "204" and speed_mb > 0.05
    except Exception as e:
        print("使用 sing-box 测试失败:", e)
        return False
    finally:
        try:
            if p:
                p.kill()
        except Exception:
            pass
        try:
            os.remove(tmp)
        except Exception:
            pass


def start_v2rayn(exe):
    if not sys.platform.startswith("win"):
        return
    try:
        subprocess.Popen([exe], cwd=os.path.dirname(exe))
        print("v2rayN 已启动")
    except Exception as e:
        print("启动 v2rayN 失败:", e)


def make_qr(url, out_path):
    try:
        import qrcode
    except ImportError:
        print("未安装 qrcode，跳过二维码生成。请执行: pip install qrcode pillow")
        return None
    try:
        qr = qrcode.QRCode(
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=14,
            border=5,
        )
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        img.save(out_path)
        return os.path.abspath(out_path)
    except Exception as e:
        print("生成二维码失败:", e)
        return None


def main():
    ap = argparse.ArgumentParser(description="一键部署 Hysteria2 + VLESS-REALITY")
    ap.add_argument("--host", required=True, help="服务器公网 IP")
    ap.add_argument("--user", default="root", help="SSH 用户名")
    ap.add_argument(
        "--password",
        default=None,
        help="SSH 密码；也可使用环境变量 SSH_PASSWORD 或交互输入",
    )
    ap.add_argument("--port", type=int, default=22, help="SSH 端口，默认 22")
    ap.add_argument("--name", default="自建节点", help="订阅里的节点名，默认 自建节点")
    ap.add_argument("--qr-out", default="subscription_qr.png", help="二维码保存路径")
    ap.add_argument(
        "--v2rayn-dir",
        default=os.path.join(os.path.expanduser("~"), "v2rayN"),
        help="Windows 本地 v2rayN 安装目录（默认 %%USERPROFILE%%\\v2rayN）",
    )
    ap.add_argument("--v2rayn-zip", default=None, help="可选：手动指定本地 v2rayN-windows-64.zip 路径")
    ap.add_argument("--skip-v2rayn", action="store_true", help="跳过本地 v2rayN 自动化")
    ap.add_argument("--sub-name", default=None, help="v2rayN 中的订阅分组名字，默认 <节点名>-订阅")
    args = ap.parse_args()

    ssh_password = args.password or os.environ.get("SSH_PASSWORD")
    if not ssh_password:
        if sys.stdin.isatty():
            ssh_password = getpass.getpass("SSH 密码: ")
        else:
            print("缺少密码：请使用 --password、环境变量 SSH_PASSWORD 或交互输入", file=sys.stderr)
            sys.exit(2)

    print("连接 %s@%s:%d ..." % (args.user, args.host, args.port))
    c = connect(args.host, args.port, args.user, ssh_password)
    try:
        arch = sh(c, "uname -m")[0].strip()
        print("架构:", arch)

        print("安装依赖 (nginx/openssl/curl) ...")
        install_deps(c)
        print("启用 BBR ...")
        setup_bbr(c)
        print("部署 Hysteria2 ...")
        hy2_pass = setup_hysteria(c, args.host, arch)
        print("部署 Xray + VLESS-REALITY ...")
        uuid, pub, sid = setup_xray(c, args.host, arch)
        print("配置订阅服务 ...")
        sub_url, token_url, hy2_uri, reality_uri, clash, b64 = setup_subscription(
            c, args.host, hy2_pass, uuid, pub, sid, args.name
        )
        # 验证
        out, err, rc = sh(
            c,
            "curl -s -m 5 -A v2rayN http://127.0.0.1:%d/s/all | base64 -d | head -2"
            % SUB_PORT,
            check=False,
        )
        print("远程自检输出:\n" + out.strip())
    finally:
        c.close()

    qr_path = make_qr(sub_url, args.qr_out)

    v2rayn_exe = None
    v2rayn_test_ok = None
    shortcut_path = None
    if not args.skip_v2rayn and sys.platform.startswith("win"):
        try:
            print("\n本地 Windows 自动化：安装/配置 v2rayN ...")
            v2rayn_exe = install_v2rayn(args.v2rayn_dir, args.v2rayn_zip)
            shortcut_path = create_v2rayn_desktop_shortcut(v2rayn_exe)
            stop_v2rayn()
            app_dir = ensure_v2rayn_config(v2rayn_exe)
            stop_v2rayn()
            set_hy2_core_to_singbox(app_dir)
            fetched = fetch_subscription_uris(sub_url)
            uris = fetched if fetched else [hy2_uri, reality_uri]
            write_v2rayn_subscription(
                app_dir, sub_url, args.sub_name or (args.name + "-订阅"), uris
            )
            set_v2rayn_autostart(v2rayn_exe)
            v2rayn_test_ok = test_hy2_with_singbox(app_dir, args.host, HY2_PORT, hy2_pass)
            start_v2rayn(v2rayn_exe)
        except Exception as e:
            print("v2rayN 自动化失败:", type(e).__name__, e)
            if v2rayn_exe and os.path.isfile(v2rayn_exe):
                try:
                    start_v2rayn(v2rayn_exe)
                except Exception:
                    pass
    elif not args.skip_v2rayn:
        print("当前不是 Windows，跳过本地 v2rayN 自动化")

    print("\n" + "=" * 60)
    print("部署完成！")
    print("=" * 60)
    print("节点名       :", args.name, "(HY2)")
    print("HY2 地址     : %s:%d (UDP)" % (args.host, HY2_PORT))
    print("HY2 密码     :", hy2_pass)
    print("Reality 节点 :", args.name + "-Reality")
    print("Reality 地址 : %s:%d (TCP)" % (args.host, REALITY_PORT))
    print("Reality UUID :", uuid)
    print("Reality pbk  :", pub)
    print("Reality sid  :", sid)
    print("SNI          :", SNI, "(HY2 需勾选 允许不安全)")
    print("订阅链接     :", sub_url)
    print("带token订阅  :", token_url)
    print("二维码       :", qr_path)
    print("HY2 URI      :", hy2_uri)
    print("Reality URI  :", reality_uri)
    if v2rayn_exe:
        print("v2rayN       :", v2rayn_exe, "（HY2 内核已设 sing-box，已导入订阅并设自启动）")
        if shortcut_path:
            print("桌面快捷方式 :", shortcut_path)
        print("v2rayN 测速  :", "正常" if v2rayn_test_ok else "未通过（请查看上方输出）")
    print("=" * 60)
    print_usage_guide(args.name)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("部署失败:", type(e).__name__, e, file=sys.stderr)
        sys.exit(1)
