# -*- coding: utf-8 -*-
"""快照 / 卸载 / 恢复脚本。

    python .pgtest/cleanup.py snapshot     # 测试前记录系统快照（首次执行一次）
    python .pgtest/cleanup.py teardown     # 每种方式测试完成后移除 PG / etcd / Patroni 安装
    python .pgtest/cleanup.py restore-os   # 全部测试结束后恢复系统级配置
"""
import sys

import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
USER, PASS, PORT = "root", "123456", 22
BACKUP = "/root/.pgtest_backup"

SNAPSHOT_CMD = f"""
set -u
mkdir -p {BACKUP}
cp -a /etc/yum.repos.d {BACKUP}/yum.repos.d 2>/dev/null || true
for f in /etc/sysctl.conf /etc/security/limits.conf /etc/sudoers /etc/selinux/config /etc/systemd/logind.conf; do
  cp -a $f {BACKUP}/$(basename $f) 2>/dev/null || true
done
# selinux 备份统一命名 selinux_config，与 restore-os 的读取名保持一致
if [ -f {BACKUP}/config ]; then mv -f {BACKUP}/config {BACKUP}/selinux_config; fi
cp -a /etc/firewalld/zones/public.xml {BACKUP}/public.xml 2>/dev/null || true
mkdir -p {BACKUP}/dot_ssh && cp -a /root/.ssh/. {BACKUP}/dot_ssh/ 2>/dev/null || true
if command -v pip3 >/dev/null 2>&1; then pip3 freeze > {BACKUP}/pip_freeze.txt 2>/dev/null || true; else echo "__no_pip__" > {BACKUP}/pip_freeze.txt; fi
echo SNAPSHOT_DONE
"""

TEARDOWN_CMD = r"""
set -u
for unit in patroni postgres etcd; do
  systemctl stop $unit.service >/dev/null 2>&1 || true
  systemctl disable $unit.service >/dev/null 2>&1 || true
done
systemctl reset-failed >/dev/null 2>&1 || true
pkill -9 -u postgres >/dev/null 2>&1 || true
pkill -9 -x etcd >/dev/null 2>&1 || true
pkill -9 -x postgres >/dev/null 2>&1 || true
rm -f /usr/lib/systemd/system/postgres.service /usr/lib/systemd/system/patroni.service /usr/lib/systemd/system/etcd.service
rm -f /etc/systemd/system/postgres.service /etc/systemd/system/patroni.service /etc/systemd/system/etcd.service
systemctl daemon-reload >/dev/null 2>&1 || true
rm -rf /pgdb /soft /etc/patroni /var/lib/etcd /usr/local/bin/etcd /usr/local/bin/etcdctl /usr/local/bin/etcdutl
rm -rf /tmp/pg_src_* /tmp/postgresql-*.tar.gz /tmp/etcd-v*.tar.gz /tmp/etcd-v*-linux-amd64 /tmp/pg_basebackup_*.sh /tmp/create_replicator.sql /tmp/pg_build_*.log
rm -f /var/spool/cron/postgres
rm -f /root/.ssh/id_rsa /root/.ssh/id_rsa.pub /root/.ssh/authorized_keys
userdel -r postgres >/dev/null 2>&1 || true
userdel -r etcd >/dev/null 2>&1 || true
groupdel postgres >/dev/null 2>&1 || true
groupdel etcd >/dev/null 2>&1 || true
rm -f /usr/local/bin/patroni /usr/local/bin/patronictl
# 仅卸载测试过程中新装的 pip 包，避免误删系统 RPM 自带模块
if [ -f __BACKUP__/pip_freeze.txt ] && ! grep -q '__no_pip__' __BACKUP__/pip_freeze.txt 2>/dev/null; then
  pip3 freeze 2>/dev/null | sed 's/#.*//' | awk -F= '{print $1}' | tr 'A-Z_' 'a-z-' | sort -u > /tmp/.pgtest_now
  sed 's/#.*//' __BACKUP__/pip_freeze.txt | awk -F= '{print $1}' | tr 'A-Z_' 'a-z-' | sort -u > /tmp/.pgtest_base
  comm -23 /tmp/.pgtest_now /tmp/.pgtest_base | tr '\n' ' ' > /tmp/.pgtest_del
  for pkg in $(cat /tmp/.pgtest_del); do
    # 跳过由 RPM 管理的同名包（python3-xxx），避免破坏系统包完整性
    if rpm -q python3-$pkg >/dev/null 2>&1 || rpm -q $pkg >/dev/null 2>&1; then
      continue
    fi
    pip3 uninstall -y --no-input $pkg >/dev/null 2>&1 || true
    printf '%s ' $pkg
  done > /tmp/.pgtest_removed
  if [ -s /tmp/.pgtest_removed ]; then echo "PIP_REMOVED: $(cat /tmp/.pgtest_removed)"; fi
  rm -f /tmp/.pgtest_now /tmp/.pgtest_base /tmp/.pgtest_del /tmp/.pgtest_removed
fi
echo TEARDOWN_DONE
""".replace("__BACKUP__", BACKUP)

RESTORE_OS_CMD = f"""
set -u
[ -d {BACKUP} ] || {{ echo NO_SNAPSHOT; exit 0; }}
rm -f /etc/yum.repos.d/*.repo
cp -a {BACKUP}/yum.repos.d/. /etc/yum.repos.d/ 2>/dev/null || true
for f in sysctl.conf limits.conf sudoers selinux_config logind.conf; do
  case $f in
    selinux_config) cp -a {BACKUP}/$f /etc/selinux/config 2>/dev/null || true ;;
    limits.conf) cp -a {BACKUP}/$f /etc/security/limits.conf 2>/dev/null || true ;;
    *) cp -a {BACKUP}/$f /etc/$f 2>/dev/null || true ;;
  esac
done
rm -f /etc/limits.conf
sysctl -p >/dev/null 2>&1 || true
systemctl daemon-reload >/dev/null 2>&1 || true
setenforce 1 >/dev/null 2>&1 || true
if [ -f {BACKUP}/public.xml ]; then cp -a {BACKUP}/public.xml /etc/firewalld/zones/public.xml; fi
systemctl enable --now firewalld >/dev/null 2>&1 || true
systemctl restart firewalld >/dev/null 2>&1 || true
rm -f /root/.ssh/id_rsa /root/.ssh/id_rsa.pub /root/.ssh/authorized_keys
# 保留快照目录，支持多轮测试反复恢复（快照内容与部署无关，始终有效）
echo RESTORE_DONE
"""

STATE_CMD = r"""
echo "--- 残留检查 $HOSTNAME ---"
for unit in patroni postgres etcd; do
  a=$(systemctl is-active $unit.service 2>/dev/null); e=$(systemctl is-enabled $unit.service 2>/dev/null)
  printf "unit %-9s active=%-10s enabled=%s\n" $unit "${a:-none}" "${e:-none}"
done
ls -d /pgdb /etc/patroni /var/lib/etcd /usr/local/bin/etcd 2>/dev/null
id postgres 2>/dev/null || echo "postgres user: 无"
id etcd 2>/dev/null || echo "etcd user: 无"
ls /usr/lib/systemd/system/postgres.service /usr/lib/systemd/system/patroni.service /usr/lib/systemd/system/etcd.service 2>/dev/null || echo "systemd unit: 无残留"
ls /root/.ssh 2>/dev/null | tr '\n' ' '; echo
ss -lntp 2>/dev/null | grep -E ':(5785|2379|2380|8008) ' || echo "端口 5785/2379/2380/8008: 未监听"
"""


class Node:
    def __init__(self, host):
        self.host = host
        self.cli = paramiko.SSHClient()
        self.cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.cli.connect(hostname=host, port=PORT, username=USER, password=PASS,
                         timeout=20, look_for_keys=False, allow_agent=False)

    def run(self, cmd, timeout=300):
        _, out, err = self.cli.exec_command(cmd, timeout=timeout)
        code = out.channel.recv_exit_status()
        return code, (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()

    def close(self):
        self.cli.close()


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    cmd = {"snapshot": SNAPSHOT_CMD, "teardown": TEARDOWN_CMD,
           "restore-os": RESTORE_OS_CMD, "state": STATE_CMD}.get(action)
    if not cmd:
        print(f"用法: python {sys.argv[0]} [snapshot|teardown|restore-os|state]")
        return 2
    for host in HOSTS:
        print(f"===== {action} @ {host} =====")
        node = Node(host)
        try:
            if action == "state":
                cmd = STATE_CMD.replace("$HOSTNAME", host)
            code, out = node.run(cmd)
            print(out)
            if code != 0:
                print(f"[WARN] 退出码 {code}")
        finally:
            node.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
