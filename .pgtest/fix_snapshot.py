# -*- coding: utf-8 -*-
"""修正快照：selinux 命名+enforcing；确保快照 limits.conf 无 postgres 块；随后恢复并核验。"""
import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
CMD = r"""
set -u
B=/root/.pgtest_backup
# 1. selinux 备份命名统一 + 内容 enforcing
[ -f $B/config ] && mv -f $B/config $B/selinux_config
sed -i 's/^SELINUX=disabled/SELINUX=enforcing/' $B/selinux_config
# 2. 快照 limits.conf 移除 postgres 块（兼容标记行带尾随空格）
sed -i '/^#add by postgres[[:space:]]*$/,$d' $B/limits.conf
sed -i '/^postgres[[:space:]]/d' $B/limits.conf
echo "SNAP_SELINUX: $(grep ^SELINUX= $B/selinux_config)"
echo "SNAP_LIMITS_PG: $(grep -c '^postgres' $B/limits.conf || true)"
echo "SNAP_SYSCTL_BLOCKS: $(grep -c '^kernel.sysrq' $B/sysctl.conf)"
echo "SNAP_SUDOERS_PG: $(grep -c '^postgres' $B/sudoers || true)"
echo FIX_DONE
"""

for h in HOSTS:
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(hostname=h, port=22, username="root", password="123456",
                timeout=20, look_for_keys=False, allow_agent=False)
    _, out, err = cli.exec_command(CMD, timeout=60)
    code = out.channel.recv_exit_status()
    print(f"===== {h} (exit={code}) =====")
    print((out.read() + err.read()).decode("utf-8", "ignore"))
    cli.close()