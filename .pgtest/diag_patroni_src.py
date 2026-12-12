# -*- coding: utf-8 -*-
"""查 Patroni 源码：bootstrap 阶段 pg_hba 与超级用户密码设置逻辑。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.134", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)
SS = "/usr/local/lib/python3.12/site-packages/patroni"


def run(cmd, timeout=60):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    out.channel.recv_exit_status()
    return (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()


print("== initdb() 中 auth / pg_hba 处理 ==")
print(run(f"grep -n -A6 'def initdb' {SS}/postgresql/__init__.py | head -40"))
print("\n== _get_pg_hba / bootstrap 相关 ==")
print(run(f"grep -rn 'bootstrap.*pg_hba\\|pg_hba.*bootstrap' {SS}/postgresql/config.py {SS}/postgresql/__init__.py | head -10"))
print("\n== postgresql/config.py 中 write_pg_hba 片段 ==")
print(run(f"grep -n -B2 -A12 'def write_pg_hba' {SS}/postgresql/config.py | head -40"))
print("\n== 是否有 pwfile / auth-host 参数 ==")
print(run(f"grep -rn 'pwfile\\|auth-host\\|auth-host=' {SS}/postgresql/*.py | head -10") or "(无)")
cli.close()
