#!/usr/bin/env bash
# ai-news 服务器端一键部署脚本（Ubuntu/Debian）
# 用法：sudo bash deploy_server.sh
# 前置：deploy_ai-news.tar.gz 与本脚本在同一目录
set -euo pipefail

APP_DIR="/opt/ai-news"
ARCHIVE="deploy_ai-news.tar.gz"

[ "$(id -u)" -eq 0 ] || { echo "请用 sudo 运行"; exit 1; }
[ -f "$ARCHIVE" ] || { echo "找不到 $ARCHIVE"; exit 1; }

echo "== 1/5 安装依赖 =="
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip nginx >/dev/null

echo "== 2/5 解压到 $APP_DIR =="
mkdir -p "$APP_DIR"
tar -xzf "$ARCHIVE" -C "$APP_DIR"
cd "$APP_DIR"

# 统一供 systemd 使用的 venv
python3 -m venv .venv
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r requirements.txt

mkdir -p data

echo "== 3/5 创建 systemd 服务 =="
cat > /etc/systemd/system/ai-news.service <<EOF
[Unit]
Description=ai-news aggregator
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$APP_DIR
Environment=PORT=8300
ExecStart=$APP_DIR/.venv/bin/python run_app.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now ai-news

echo "== 4/5 配置 Nginx 反代（HTTP :80） =="
cat > /etc/nginx/sites-available/ai-news <<'EOF'
server {
    listen 80 default_server;
    server_name _;

    location / {
        proxy_pass http://127.0.0.1:8300;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
EOF
ln -sf /etc/nginx/sites-available/ai-news /etc/nginx/sites-enabled/ai-news
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx

echo "== 5/5 健康检查 =="
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8300/api/health >/dev/null 2>&1; then
    echo "健康检查通过："
    curl -s http://127.0.0.1:8300/api/health
    echo
    echo "部署完成！浏览器访问 http://<服务器公网IP>/ 即可。"
    echo "（首次抓取约需 1 分钟，页面初始为空属正常）"
    exit 0
  fi
  sleep 2
done
echo "健康检查未通过，查看日志：journalctl -u ai-news -n 50 --no-pager"
exit 1
