# -*- coding: utf-8 -*-
"""诊断 .136 etcd 下载失败：DNS / 连通性 / 已有半包。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.136", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)


def run(cmd, timeout=180):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    code = out.channel.recv_exit_status()
    return code, (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()


print("== DNS ==")
print(run("getent hosts mirrors.huaweicloud.com github.com storage.googleapis.com || true")[1])
print("\n== curl 华为镜像(HEAD) ==")
print(run("curl -sSI --connect-timeout 10 --max-time 30 https://mirrors.huaweicloud.com/etcd/v3.5.12/etcd-v3.5.12-linux-amd64.tar.gz 2>&1 | head -5")[1] or "(无输出)")
print("\n== 实测下载 10 秒 ==")
print(run("cd /tmp && timeout 12 curl -sS -o /tmp/etcd_probe.tgz -w 'http=%{http_code} size=%{size_download} speed=%{speed_download}\\n' "
          "--connect-timeout 10 --max-time 10 https://mirrors.huaweicloud.com/etcd/v3.5.12/etcd-v3.5.12-linux-amd64.tar.gz 2>&1; "
          "ls -l /tmp/etcd_probe.tgz 2>/dev/null")[1])
cli.close()
