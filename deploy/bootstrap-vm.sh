#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with: sudo bash deploy/bootstrap-vm.sh"
  exit 1
fi

DEPLOY_USER="${SUDO_USER:-}"
if [[ -z "$DEPLOY_USER" || "$DEPLOY_USER" == "root" ]]; then
  echo "Run this script with sudo from the normal SSH login user."
  exit 1
fi

DEPLOY_HOME="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)"
APP_DIR="$DEPLOY_HOME/animals-backend"

if [[ ! -d "$APP_DIR" ]]; then
  mkdir -p "$APP_DIR"
  chown "$DEPLOY_USER:$DEPLOY_USER" "$APP_DIR"
fi

if [[ ! -x "$APP_DIR/.venv/bin/python" ]]; then
  sudo -u "$DEPLOY_USER" python3 -m venv "$APP_DIR/.venv"
fi

cat > /etc/sudoers.d/animals-backend-deploy <<EOF
$DEPLOY_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart animals-backend, /usr/bin/systemctl is-active --quiet animals-backend
EOF
chmod 440 /etc/sudoers.d/animals-backend-deploy
visudo -cf /etc/sudoers.d/animals-backend-deploy

cat > /etc/systemd/system/animals-backend.service <<EOF
[Unit]
Description=Animals FastAPI backend
After=network.target

[Service]
User=$DEPLOY_USER
Group=$DEPLOY_USER
WorkingDirectory=$APP_DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$APP_DIR/.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/nginx/sites-available/animals-backend <<'EOF'
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;

        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }
}
EOF

ln -sfn /etc/nginx/sites-available/animals-backend /etc/nginx/sites-enabled/animals-backend
rm -f /etc/nginx/sites-enabled/default

nginx -t
systemctl daemon-reload
systemctl enable animals-backend
systemctl enable nginx
systemctl reload nginx

echo "Bootstrap complete. The first GitHub Actions deployment will start the backend."
