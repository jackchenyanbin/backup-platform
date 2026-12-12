# -*- coding: utf-8 -*-
"""检查 .135 patroni 可执行文件、unit ExecStart 与 15:38 之后日志。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.135", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)


def run(cmd, timeout=60):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    out.channel.recv_exit_status()
    return (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()


print("== patroni 路径 ==")
print(run("which patroni; ls -l /usr/local/bin/patroni 2>&1; pip3 show patroni 2>/dev/null | head -3"))
print("\n== unit ExecStart ==")
print(run("grep -E 'ExecStart|Restart|Syslog' /usr/lib/systemd/system/patroni.service"))
print("\n== 15:38 之后 journal ==")
print(run("journalctl -u patroni --since '15:38' --no-pager 2>&1 | tail -20"))
cli.close()
