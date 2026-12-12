# -*- coding: utf-8 -*-
"""无快照时手工恢复系统级配置到测试前基线（一次性修复脚本）。

恢复项：
- sysctl.conf：去掉测试重复追加的调优块，仅保留首个块（VM 原始状态）
- limits.conf：移除 "#add by postgres" 追加块
- sudoers：移除 postgres NOPASSWD 行
- SELinux：disabled -> enforcing + setenforce 1
- firewalld：恢复默认 public zone 并 enable --now
- /mnt：清理重复叠加的光盘挂载，保留一个（本地 yum 源依赖）
- yum 源：保留本地光盘源 centos.repo（原始 repo 已被首轮覆盖且无记录，
  本地源是这些离线 VM 唯一可用源，功能等价）
"""
import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]

CMD = r"""
set -u
# 1. sysctl.conf：保留到第二个调优块之前（即原始头 + 首个调优块）
awk '/^kernel\.sysrq/{n++; if(n==2) exit} {print}' /etc/sysctl.conf > /tmp/.sysctl_new
# 去掉末尾多余空行
sed -i -e :a -e '/^\n*$/{$d;N;ba' -e '}' /tmp/.sysctl_new
cp -a /tmp/.sysctl_new /etc/sysctl.conf && rm -f /tmp/.sysctl_new
sysctl -p >/dev/null 2>&1 || true
echo "SYSCTL_BLOCKS_LEFT: $(grep -c '^kernel.sysrq' /etc/sysctl.conf)"

# 2. limits.conf：移除追加块
sed -i '/^#add by postgres$/,$d' /etc/security/limits.conf
echo "LIMITS_PG_LEFT: $(grep -c '^postgres' /etc/security/limits.conf || true)"

# 3. sudoers：移除 postgres 行
sed -i '/^postgres[[:space:]]\+ALL=(ALL)/d' /etc/sudoers
visudo -c >/dev/null 2>&1 && echo SUDOERS_OK || echo SUDOERS_BAD

# 4. SELinux 恢复 enforcing
sed -i 's/^SELINUX=disabled/SELINUX=enforcing/' /etc/selinux/config
setenforce 1 >/dev/null 2>&1 || true
echo "SELINUX: $(grep ^SELINUX= /etc/selinux/config) / $(getenforce)"

# 5. firewalld 恢复默认 zone 并启用
if [ -f /etc/firewalld/zones/public.xml.old ]; then
  cp -a /etc/firewalld/zones/public.xml.old /etc/firewalld/zones/public.xml
  rm -f /etc/firewalld/zones/public.xml.old
fi
systemctl enable --now firewalld >/dev/null 2>&1 || true
systemctl restart firewalld >/dev/null 2>&1 || true
echo "FIREWALLD: $(systemctl is-active firewalld) / $(systemctl is-enabled firewalld)"
firewall-cmd --list-ports 2>/dev/null | sed 's/^/PORTS: /'

# 6. 清理 /mnt 重复挂载，保留一个
while [ "$(mount | grep -c ' /mnt type ')" -gt 1 ]; do umount /mnt || break; done
echo "MNT_COUNT: $(mount | grep -c ' /mnt type ')"
echo BASELINE_RESTORE_DONE
"""

for h in HOSTS:
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(hostname=h, port=22, username="root", password="123456",
                timeout=20, look_for_keys=False, allow_agent=False)
    _, out, err = cli.exec_command(CMD, timeout=120)
    code = out.channel.recv_exit_status()
    print(f"===== {h} (exit={code}) =====")
    print((out.read() + err.read()).decode("utf-8", "ignore"))
    cli.close()