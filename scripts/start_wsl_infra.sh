#!/usr/bin/env bash
set -euo pipefail

service postgresql start

runuser -u postgres -- psql -tc "SELECT 1 FROM pg_roles WHERE rolname='streetlight'" | grep -q 1 \
  || runuser -u postgres -- psql -c "CREATE USER streetlight WITH PASSWORD 'streetlight' SUPERUSER;"

runuser -u postgres -- psql -tc "SELECT 1 FROM pg_database WHERE datname='streetlight'" | grep -q 1 \
  || runuser -u postgres -- psql -c "CREATE DATABASE streetlight OWNER streetlight;"

mkdir -p /var/lib/streetlight-s3 /var/log/streetlight /etc/streetlight

cat <<'EOF' > /etc/streetlight/s3.json
{
  "identities": [
    {
      "name": "streetlight-admin",
      "credentials": [
        {
          "accessKey": "minioadmin",
          "secretKey": "minioadmin"
        }
      ],
      "actions": ["Admin", "Read", "List", "Tagging", "Write"]
    }
  ]
}
EOF

cat <<'EOF' > /etc/systemd/system/streetlight-s3.service
[Unit]
Description=Streetlight.nyc Local S3-Compatible Object Store (SeaweedFS)
After=network.target

[Service]
Type=simple
ExecStart=/usr/local/bin/weed server -dir=/var/lib/streetlight-s3 -ip=127.0.0.1 -s3 -s3.port=9000 -s3.config=/etc/streetlight/s3.json -s3.domainName=localhost
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
if ! curl -s -o /dev/null http://127.0.0.1:9000/; then
  pkill -x weed || true
  systemctl enable --now streetlight-s3.service
fi

for _ in $(seq 1 30); do
  if curl -s -o /dev/null http://127.0.0.1:9000/; then
    break
  fi
  sleep 0.3
done

echo "INFRA_READY"
