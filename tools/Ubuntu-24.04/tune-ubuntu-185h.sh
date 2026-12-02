#!/bin/bash
set -e

if [ "$EUID" -ne 0 ]; then
  echo "Ejecuta con sudo: sudo bash $0"
  exit 1
fi

echo "→ 1. Configurando GRUB para Intel Core Ultra 9 185H + Arc iGPU..."
cp -n /etc/default/grub /etc/default/grub.bak
GRUB_PARAMS="quiet splash i915.enable_hangcheck=0 intel_pstate=active intel_iommu=on iommu=pt transparent_hugepage=madvise nvme_core.default_ps_max_latency_us=0"
sed -i "s|^GRUB_CMDLINE_LINUX_DEFAULT=.*|GRUB_CMDLINE_LINUX_DEFAULT=\"${GRUB_PARAMS}\"|" /etc/default/grub
update-grub

echo "→ 2. Aplicando perfil sysctl (/etc/sysctl.d/99-ai-docker-185h.conf)..."
cat > /etc/sysctl.d/99-ai-docker-185h.conf << 'EOF'
vm.swappiness=10
vm.vfs_cache_pressure=50
vm.overcommit_memory=1
vm.dirty_background_ratio=5
vm.dirty_ratio=15
vm.max_map_count=262144

net.ipv4.ip_forward=1
net.core.default_qdisc=fq
net.ipv4.tcp_congestion_control=bbr
net.core.somaxconn=4096
net.core.netdev_max_backlog=16384
net.core.rmem_max=16777216
net.core.wmem_max=16777216
net.ipv4.tcp_rmem=4096 87380 16777216
net.ipv4.tcp_wmem=4096 65536 16777216

fs.file-max=2097152
fs.inotify.max_user_watches=524288
fs.inotify.max_user_instances=1024
EOF
sysctl --system > /dev/null

echo "→ 3. Verificando Swap de seguridad (8GB)..."
if [ ! -f /swapfile ] && ! swapon --show | grep -q '/swapfile'; then
  fallocate -l 8G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "→ 4. Configurando Intel HWP (Governor + EPP en performance al arranque)..."
cat > /etc/systemd/system/intel-ultra-perf.service << 'EOF'
[Unit]
Description=Set Intel Core Ultra HWP Governor & EPP to performance
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/bin/bash -c 'for g in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor; do echo performance > "$g" 2>/dev/null || true; done; for e in /sys/devices/system/cpu/cpufreq/policy*/energy_performance_preference; do echo performance > "$e" 2>/dev/null || true; done'
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now intel-ultra-perf.service

echo "→ 5. Configurando Docker Engine (/etc/docker/daemon.json)..."
mkdir -p /etc/docker
cat > /etc/docker/daemon.json << 'EOF'
{
  "storage-driver": "overlay2",
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "10m",
    "max-file": "3"
  },
  "default-ulimits": {
    "memlock": { "Name": "memlock", "Hard": -1, "Soft": -1 },
    "nofile": { "Name": "nofile", "Hard": 65535, "Soft": 65535 }
  },
  "live-restore": true
}
EOF
systemctl restart docker || true

echo "================================================================="
echo "LISTO. Ejecuta 'sudo reboot' y luego valida con:"
echo "  cat /proc/cmdline"
echo "  cat /sys/module/i915/parameters/enable_hangcheck   # debe ser N"
echo "  sysctl net.ipv4.tcp_congestion_control             # debe ser bbr"
echo "  lscpu | grep -E 'CPU\(s\)|Core|Thread'             # 22 hilos"
echo "================================================================="
