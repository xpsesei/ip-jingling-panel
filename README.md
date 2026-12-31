apt-get update && apt-get install -y git python3 python3-pip python3-venv curl
cd /opt
if [ ! -d ip-jingling-panel ]; then git clone https://github.com/xpsesei/ip-jingling-panel.git; fi
cd /opt/ip-jingling-panel
git pull || true
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
cat > /etc/systemd/system/ip-jingling.service <<'EOF'
[Unit]
Description=IP Jingling Panel
After=network.target

[Service]
WorkingDirectory=/opt/ip-jingling-panel
ExecStart=/opt/ip-jingling-panel/.venv/bin/python app.py
Restart=always
RestartSec=3
Environment=PORT=5000
User=root

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now ip-jingling
ufw allow 5000 || true
sleep 2
curl -s http://127.0.0.1:5000/api/health
systemctl status ip-jingling --no-pager
