#!/bin/bash
set -e

if [ "$EUID" -ne 0 ]; then
  echo "Ejecuta con sudo: sudo bash $0"
  exit 1
fi

REAL_USER="${SUDO_USER:-$USER}"

echo "→ 1. Actualizando Ubuntu 24.04 LTS e instalando Kernel HWE..."
apt update && apt upgrade -y
apt install -y --install-recommends linux-generic-hwe-24.04 \
  curl ca-certificates gnupg lsb-release git htop nvtop \
  linux-tools-common linux-tools-generic

echo "→ 2. Instalando drivers de cómputo Intel Arc (Vulkan / OpenCL / Media)..."
apt install -y \
  mesa-vulkan-drivers libvulkan1 vulkan-tools \
  intel-opencl-icd intel-media-va-driver-non-free intel-gpu-tools

echo "→ 3. Instalando Docker Engine + Docker Compose v2..."
if ! command -v docker &> /dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
    https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt update
  apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

usermod -aG docker,video,render "$REAL_USER"

echo "→ 4. Optimizando CPU, memoria y límites para inferencia local..."
cat > /etc/sysctl.d/99-ai-mini-pc.conf << 'EOF'
vm.swappiness=10
vm.vfs_cache_pressure=50
vm.overcommit_memory=1
EOF
sysctl --system > /dev/null

cat > /etc/security/limits.d/99-ai-limits.conf << 'EOF'
* soft memlock unlimited
* hard memlock unlimited
* soft nofile 65535
* hard nofile 65535
EOF

# Gobernador de CPU en modo rendimiento al arrancar
cat > /etc/systemd/system/cpu-performance.service << 'EOF'
[Unit]
Description=Set CPU governor to performance
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/usr/bin/cpupower frequency-set -g performance
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now cpu-performance.service || true

echo "→ 5. Verificando detección de Intel Arc vía Vulkan..."
vulkaninfo --summary | grep -E "deviceName|driverVersion" || echo "Reinicia para cargar el kernel HWE."

echo "→ 6. Creando estructura del proyecto en /opt/ai-stack..."
mkdir -p /opt/ai-stack/{models,workspace,openclaw/config,npm/data,npm/letsencrypt,mcp-server,dashboard}
chown -R "$REAL_USER:$REAL_USER" /opt/ai-stack

echo "================================================================="
echo "LISTO. Reinicia el Mini-PC ahora (sudo reboot) para aplicar"
echo "el kernel HWE, permisos de grupos (docker/render) y memlock."
echo "================================================================="
