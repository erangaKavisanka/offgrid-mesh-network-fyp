#!/bin/bash
# EcoLink host, first boot only (EC2 user data, rendered by HostStack; @...@ are filled in there).
# Installs Docker, mounts the data volume, installs `ecolink-update`, and runs it once.
set -euo pipefail
exec > >(tee -a /var/log/ecolink-bootstrap.log) 2>&1

mkdir -p /opt/ecolink && echo "@REGION@" > /opt/ecolink/region
dnf install -y docker unzip
systemctl enable --now docker
mkdir -p /usr/local/lib/docker/cli-plugins
curl -fsSL -o /usr/local/lib/docker/cli-plugins/docker-compose \
  "https://github.com/docker/compose/releases/download/@COMPOSE_VERSION@/docker-compose-linux-aarch64"
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose

# The data volume shows up as an NVMe device whose serial is the volume ID without the dash.
serial="$(echo "@VOLUME_ID@" | tr -d -)"
device=""
for _ in $(seq 60); do
  device="$(lsblk -dno NAME,SERIAL | awk -v s="$serial" '$2 == s {print "/dev/" $1}')"
  [ -n "$device" ] && break
  sleep 5
done
if [ -z "$device" ]; then
  echo "data volume @VOLUME_ID@ never appeared" >&2
  exit 1
fi
blkid "$device" || mkfs.xfs "$device"          # format only a brand-new volume
uuid="$(blkid -s UUID -o value "$device")"
mkdir -p /data
grep -q "$uuid" /etc/fstab || echo "UUID=$uuid /data xfs defaults,nofail 0 2" >> /etc/fstab
mount -a

cat > /usr/local/bin/ecolink-update <<'SCRIPT'
#!/bin/bash
# Download the current code (location kept in SSM by HostStack) and (re)start the stack.
set -euo pipefail
export AWS_DEFAULT_REGION="@REGION@"
url="$(aws ssm get-parameter --name "@CODE_PARAMETER@" --query Parameter.Value --output text)"
tmp="$(mktemp -d)"
aws s3 cp "$url" "$tmp/code.zip"
rm -rf /opt/ecolink/app
mkdir -p /opt/ecolink/app
unzip -q "$tmp/code.zip" -d /opt/ecolink/app
rm -rf "$tmp"
bash /opt/ecolink/app/infra/host/deploy.sh
SCRIPT
chmod +x /usr/local/bin/ecolink-update

/usr/local/bin/ecolink-update
