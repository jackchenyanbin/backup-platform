# -*- coding: utf-8 -*-
"""部署结果校验：单机 / 主从 / HA 三种方式的验收检查。

用法：
    python .pgtest/verify.py single|master_slave|ha
"""
import sys

import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
USER, PASS, PORT = "root", "123456", 22
PG_HOME = "/pgdb/pgsql"
PG_PORT = 5785


class Node:
    def __init__(self, host):
        self.host = host
        self.cli = paramiko.SSHClient()
        self.cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.cli.connect(hostname=host, port=PORT, username=USER, password=PASS,
                         timeout=20, look_for_keys=False, allow_agent=False)

    def run(self, cmd, timeout=120):
        _, out, err = self.cli.exec_command(cmd, timeout=timeout)
        code = out.channel.recv_exit_status()
        text = (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()
        return code, text

    def psql(self, sql, db="postgres"):
        safe = sql.replace('\"', '\\"')
        # 统一走 TCP 连接（HA 模式下 Patroni 实例的 unix socket 不在默认路径）
        return self.run(f"su - postgres -c \"PGPASSWORD=123456 {PG_HOME}/bin/psql -h 127.0.0.1 -p {PG_PORT} -d {db} -tAc \\\"{safe}\\\"\"")

    def close(self):
        self.cli.close()


RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -> {detail}" if detail else ""))


def check_service(node, unit):
    code, out = node.run(f"systemctl is-active {unit}")
    check(f"{node.host} {unit} 运行中", out.strip() == "active", out.strip())


def check_version(node):
    code, out = node.psql("select version();")
    check(f"{node.host} PG 版本为 16.x", out.startswith("PostgreSQL 16"), out[:60])


def verify_single():
    node = Node(HOSTS[0])
    try:
        check_service(node, "postgres")
        check_version(node)
        code, out = node.run(f"ss -lntp | grep -c ':{PG_PORT} '")
        check(f"{node.host} 监听端口 {PG_PORT}", out.strip().isdigit() and int(out.strip()) > 0, out.strip())
        for sql, name in [("select 1 from pg_roles where rolname='test';", "业务用户 test"),
                          ("select 1 from pg_database where datname='test';", "业务库 test"),
                          ("select 1 from pg_roles where rolname='zyjc_read';", "只读用户 zyjc_read")]:
            code, out = node.psql(sql)
            check(f"{name} 存在", out.strip() == "1", out.strip())
        code, out = node.psql("show archive_mode;")
        check("归档模式已开启", out.strip() == "on", out.strip())
        node.psql("select pg_switch_wal();")
        code, out = node.run("ls /pgdb/pg_archive | wc -l")
        check("WAL 归档文件已生成", out.strip().isdigit() and int(out.strip()) > 0, out.strip())
        code, out = node.run("ls -l /pgdb/scripts/pg_backup.sh")
        check("备份脚本已生成", code == 0, out[-40:])
        code, out = node.run("grep -c PostgresBegin /var/spool/cron/postgres")
        check("crontab 备份任务已写入", out.strip() == "1", out.strip())
        code, out = node.run("su - postgres -c '/pgdb/pgsql/bin/psql -p 5785 -d postgres -c \"create table if not exists t_verify(id int); insert into t_verify values (1);\"'")
        check("业务读写可用", code == 0, out[:60])
    finally:
        node.close()


def verify_master_slave():
    master = Node(HOSTS[0])
    slaves = [Node(h) for h in HOSTS[1:]]
    try:
        check_service(master, "postgres")
        check_version(master)
        code, out = master.psql("select count(*) from pg_stat_replication;")
        check("主库复制连接数 >= 2", out.strip().isdigit() and int(out.strip()) >= 2, out.strip())
        code, out = master.psql("select client_addr || ':' || state || ':' || sync_state from pg_stat_replication order by client_addr;")
        print("     复制明细:\n" + "\n".join("       " + line for line in out.splitlines()))
        code, out = master.psql("show wal_level;")
        check("主库 wal_level=replica", out.strip() == "replica", out.strip())

        for node in slaves:
            check_service(node, "postgres")
            code, out = node.psql("select pg_is_in_recovery();")
            check(f"{node.host} 处于恢复状态(standby)", out.strip() == "t", out.strip())

        master.psql("drop table if exists t_repl;")
        master.psql("create table t_repl(id int, ts text); insert into t_repl values (1, 'from-master');")
        for node in slaves:
            code, out = node.psql("select ts from t_repl where id=1;")
            check(f"{node.host} 已同步主库数据", out.strip() == "from-master", out.strip())
    finally:
        master.close()
        for node in slaves:
            node.close()


def verify_ha():
    endpoints = ",".join(f"http://{h}:2379" for h in HOSTS)
    nodes = [Node(h) for h in HOSTS]
    try:
        for node in nodes:
            check_service(node, "etcd")
            check_service(node, "patroni")
        code, out = nodes[0].run(f"ETCDCTL_API=3 /usr/local/bin/etcdctl endpoint health --endpoints={endpoints} -w table")
        check("etcd 三节点全部 healthy", out.count("true") >= 3, out.replace("\n", " | ")[:120])
        code, out = nodes[0].run("patronictl -c /etc/patroni/patroni.yml list")
        print("     patronictl list:\n" + "\n".join("       " + line for line in out.splitlines()))
        leaders = [n for n in nodes if n.psql("select pg_is_in_recovery();")[1].strip() == "f"]
        check("Patroni 集群存在 1 个主库", len(leaders) == 1, f"主库数量={len(leaders)}")
        if leaders:
            leader = leaders[0]
            check_version(leader)
            code, out = leader.psql("select count(*) from pg_stat_replication;")
            check("主库存在 2 个复制连接", out.strip().isdigit() and int(out.strip()) >= 2, out.strip())
            code, out = leader.psql("select sync_state from pg_stat_replication;")
            check("同步复制生效(sync/quorum)", "sync" in out or "quorum" in out, out.replace("\n", ","))
            code, out = leader.psql("show synchronous_standby_names;")
            check("synchronous_standby_names 已配置", bool(out.strip()), out.strip())
            leader.psql("drop table if exists t_ha;")
            leader.psql("create table t_ha(id int, ts text); insert into t_ha values (1, 'ha-ok');")
            for node in nodes:
                if node is leader:
                    continue
                code, out = node.psql("select ts from t_ha where id=1;")
                check(f"{node.host} 已同步主库数据", out.strip() == "ha-ok", out.strip())
    finally:
        for node in nodes:
            node.close()


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    funcs = {"single": verify_single, "master_slave": verify_master_slave, "ha": verify_ha}
    if mode not in funcs:
        print(f"用法: python {sys.argv[0]} [{'|'.join(funcs)}]")
        return 2
    funcs[mode]()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n===== VERIFY[{mode}] {len(RESULTS) - len(failed)}/{len(RESULTS)} 通过 =====")
    for name, _, detail in failed:
        print(f"  未通过: {name} {detail}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
