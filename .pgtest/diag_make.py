# -*- coding: utf-8 -*-
"""诊断 HA 编译失败：在 .134 上复现 make world 并抓取完整错误。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.134", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)


def run(cmd, timeout=900):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    code = out.channel.recv_exit_status()
    text = out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")
    return code, text.strip()


print("== 残留源码目录 ==")
print(run("ls -d /tmp/pg_src_* 2>/dev/null; df -h / /tmp | tail -3")[1])

print("== 复现 make world ==")
code, text = run("cd /tmp/pg_src_1797057952/postgresql-16.16 && make world -j 8 2>&1 | tail -n 60")
print("exit:", code)
print(text)

cli.close()
