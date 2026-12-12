# -*- coding: utf-8 -*-
"""查看 .134 上 14:45-14:47 时段的内核/内存异常记录（OOM、段错误等）。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.134", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)


def run(cmd, timeout=120):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    code = out.channel.recv_exit_status()
    return code, (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()


print("== dmesg OOM/segfault ==")
print(run("dmesg -T | grep -Ei 'oom|killed process|segfault|out of memory' | tail -20")[1] or "(无)")
print("\n== journalctl 14:45-14:47 ==")
print(run("journalctl --since '14:44' --until '14:48' --no-pager -p warning 2>/dev/null | tail -30")[1] or "(无)")
print("\n== 内存/换页 ==")
print(run("free -m; grep -E 'SwapTotal|SwapFree' /proc/meminfo; vmstat 1 3")[1])
cli.close()
