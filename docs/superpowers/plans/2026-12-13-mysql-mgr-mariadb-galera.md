# MySQL MGR + MariaDB Galera 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** mysql 增加 MGR 集群模式（3 节点单主）、mariadb 增加 Galera 集群模式（3 节点多主同步），在线/离线闭环 + AIDBM 备份联动 + 卸载零残留。

**Architecture:** 方案 A 原模块加模式（设计文档 docs/superpowers/specs/2026-12-13-mysql-mgr-mariadb-galera-design.md）。复用 deploy_one 安装链 + mongodb deploy_replica 编排范式 + openGauss openssl10 私有 lib 配方。探测已确认：MGR 零额外兼容配方；Galera 唯一不兼容点 openssl10 由私有 lib 解决。

**Tech Stack:** Python deploykit 组件框架 / MySQL 8.0.28 minimal（group_replication.so）/ MariaDB 10.11.20 bintar（libgalera_smm.so）/ systemd / rsync SST。

**约定：** 不主动 git commit（用户铁律），每任务末 checkpoint 核实 aidbm/ 零改动；真机 .134/.135/.136（凭据任务 495993f02c5e）；服务重启 `.pgtest/tmp_restart_svc.ps1`；复杂 python -c 写临时脚本（PowerShell 引号陷阱）。

---

### Task 1: MySQL MGR 引擎 + 静态断言

**Files:**
- Modify: `deploykit/components/mysql.py`
- Modify: `.pgtest/check_merge.py`（补 mgr 断言节）

- [x] **Step 1: MODES/FORM/build_config/渲染/CONF_RULES/preview**

mysql.py 顶部 import 加 `import uuid`。MODES 追加：
```python
    "mgr": {
        "label": "MGR 集群", "desc": "3 节点 Group Replication 单主，同步认证，自动故障转移",
        "hosts": {"min": 3, "max": 3}, "role": "node",
        "hint": "填写恰好 3 台，第 1 台为 bootstrap 主节点", "add_label": "+ 添加节点",
        "stage_weights": {"hosts": 100},
    },
```
build_config 末尾 return 前：
```python
    if mode == "mgr":
        config["mgr_group_name"] = str(uuid.uuid4())
```
render_my_cnf 签名改 `(config, server_id=1, slave=False, mgr_ip=None)`；首行注释改
`("# 由 deploykit 生成 · MySQL " + ("MGR" if mgr_ip else "主从" if config.get("_MODE") == "master_slave" else "单机"))`；
slave 段后、`[client]` 前插入：
```python
    if mgr_ip:
        ips = config.get("node_ips") or config.get("hosts") or []
        gport = port + 1
        lines += [
            "",
            "# MGR 组复制（单主；secondary 只读由插件自管）",
            "plugin-load-add=group_replication.so",
            "log_replica_updates=ON",
            "binlog_checksum=NONE",
            "relay-log=relay-bin",
            f"report_host={mgr_ip}",
            f"loose-group_replication_group_name={config['mgr_group_name']}",
            "loose-group_replication_start_on_boot=OFF",
            f"loose-group_replication_local_address={mgr_ip}:{gport}",
            f"loose-group_replication_group_seeds={','.join(f'{i}:{gport}' for i in ips)}",
            f"loose-group_replication_ip_allowlist={','.join(ips)}",
            "loose-group_replication_single_primary_mode=ON",
        ]
```
CONF_RULES 改：
```python
CONF_RULES = {
    "mysql_conf": {"eof": "MYSQLEOF", "validator": _conf_validator,
                   "modes": ["single", "master_slave"]},
    "mysql_slave_conf": {"eof": "MYSQLEOF", "readonly": True, "modes": ["master_slave"]},
    "mysql_mgr_conf": {"eof": "MYSQLEOF", "readonly": True, "modes": ["mgr"]},
}
```
preview 开头加 mgr 分支：
```python
    if mode == "mgr":
        ips = config.get("node_ips") or config.get("hosts") or []
        return [{"key": "mysql_mgr_conf", "name": "my.cnf（MGR node1·只读）",
                 "content": render_my_cnf(config, server_id=1, mgr_ip=ips[0] if ips else config.get("master_ip")),
                 "readonly": True,
                 "note": "MGR 配置逐台自动生成（server-id/local_address 逐台派生），如需修改请回到上方参数表单"}]
```

- [x] **Step 2: deploy_one mgr 分支 + deploy_mgr 编排**

deploy_one 内：firewall_open 改 `[port, port + 1] if role == "mgr" else [port]`；
conf 渲染分支加 `elif role == "mgr": content = render_my_cnf(config, server_id=server_id, mgr_ip=ip)`；
成功 print 前加 mgr 分支文案（role=="mgr" 时 print f"✅ MySQL MGR 节点安装成功: {ip}:{port}（server-id={server_id}，待组编排）" 并 return True，跳过主从复制逻辑——现有 role!="slave" 分支已含 repl 用户创建，mgr 复用该分支但不走 _setup_replication）。
具体：现有 `if role == "slave": ... else: print(...)` 改为 `if role == "slave": ... elif role == "mgr": print(f"✅ MySQL MGR 节点安装成功: {ip}:{port}（server-id={server_id}）") else: print(...)`。

新增编排（deploy_master_slave 后）：
```python
def _wait_mgr_online(ssh, config, expect, tries=30, interval=2):
    for _ in range(tries):
        context.check_cancel()
        _, out, _ = ssh.exec_cmd(_cli(config,
            "SELECT COUNT(*) FROM performance_schema.replication_group_members "
            "WHERE MEMBER_STATE='ONLINE';"), print_output=False)
        if out.strip() == str(expect):
            return True
        ssh.exec_cmd(f"sleep {interval}", print_output=False)
    return False


def deploy_mgr(config):
    """MGR 入口：3 台安装 → 恢复通道凭据 → 首节点 bootstrap → 其余加入 → 验证。"""
    ctx = context.get_current()
    ips = config.get("node_ips") or config.get("hosts") or []
    n = len(ips)
    results = config.setdefault("_HOST_RESULTS", {})
    for i, ip in enumerate(ips, 1):
        context.check_cancel()
        ctx.emit("stage", key="hosts", label=f"({i}/{n}) {ip} MGR 节点安装",
                 percent=round((i - 1) / n * 60))
        ctx.host_status(ip, "running")
        ok = deploy_one(config, role="mgr", host=ip, server_id=i)
        results[ip] = "ok" if ok else "failed"
        ctx.host_status(ip, results[ip])
        if not ok:
            for rest in ips[i:]:
                results[rest] = "failed"
                ctx.host_status(rest, "failed", "前置节点失败，跳过")
            return False
    pwd = config["root_pass"].replace("'", "''")
    for ip in ips:
        context.check_cancel()
        ssh = common.ssh_for(config, ip)
        if ssh is None:
            return _fail(f"{ip} SSH 连接失败")
        try:
            sql = (f"CHANGE REPLICATION SOURCE TO SOURCE_USER='{REPL_USER}', "
                   f"SOURCE_PASSWORD='{pwd}', GET_SOURCE_PUBLIC_KEY=1 "
                   f"FOR CHANNEL 'group_replication_recovery';")
            code, out, err = ssh.exec_cmd(_cli(config, sql), print_output=False, timeout=120)
            if code != 0:
                return _fail(f"{ip} 恢复通道凭据失败: {(err or out)[-300:]}")
        finally:
            ssh.close()
    ctx.emit("stage", key="hosts", label="bootstrap 主节点", percent=65)
    ssh = common.ssh_for(config, ips[0])
    try:
        sql = ("SET GLOBAL group_replication_bootstrap_group=ON; "
               "START GROUP_REPLICATION; "
               "SET GLOBAL group_replication_bootstrap_group=OFF;")
        code, out, err = ssh.exec_cmd(_cli(config, sql), print_output=False, timeout=180)
        if code != 0:
            return _fail(f"bootstrap 失败: {(err or out)[-300:]}")
        if not _wait_mgr_online(ssh, config, 1):
            return _fail("bootstrap 后主节点未 ONLINE")
    finally:
        ssh.close()
    for i, ip in enumerate(ips[1:], 2):
        context.check_cancel()
        ctx.emit("stage", key="hosts", label=f"({i}/{n}) {ip} 加入组", percent=60 + i * 10)
        ssh = common.ssh_for(config, ip)
        try:
            code, out, err = ssh.exec_cmd(_cli(config, "START GROUP_REPLICATION;"),
                                          print_output=False, timeout=180)
            if code != 0:
                return _fail(f"{ip} 加入组失败: {(err or out)[-300:]}")
            if not _wait_mgr_online(ssh, config, i):
                return _fail(f"{ip} 加入后未达 {i} 节点 ONLINE")
        finally:
            ssh.close()
    # 跨节点写读：主节点写、末节点读
    ssh = common.ssh_for(config, ips[0])
    try:
        sql = ("CREATE DATABASE IF NOT EXISTS dktest; USE dktest; "
               "CREATE TABLE IF NOT EXISTS t(v INT); INSERT INTO t VALUES(1);")
        code, out, err = ssh.exec_cmd(_cli(config, sql), print_output=False, timeout=120)
        if code != 0:
            return _fail(f"MGR 主节点写入失败: {(err or out)[-300:]}")
    finally:
        ssh.close()
    ssh = common.ssh_for(config, ips[-1])
    try:
        for _ in range(15):
            _, out, _ = ssh.exec_cmd(_cli(config, "SELECT v FROM dktest.t;"), print_output=False)
            if "1" in out:
                break
            ssh.exec_cmd("sleep 2", print_output=False)
        else:
            return _fail("MGR 跨节点同步读失败")
    finally:
        ssh.close()
    print(f"✅ MySQL MGR 集群部署成功: {n} 节点 ONLINE（单主，跨节点写读通过）")
    return True


MODES["mgr"]["deploy"] = deploy_mgr
```

- [x] **Step 3: query_status mgr 分支 + teardown ports + SPEC desc**

query_status 循环内 `_, ms, _` 后加 mgr 查询：
```python
            _, mgr, _ = ssh.exec_cmd(_cli(config,
                "SELECT MEMBER_HOST,MEMBER_STATE,MEMBER_ROLE "
                "FROM performance_schema.replication_group_members;"), print_output=False) if config.get("_MODE") == "mgr" else (0, "", "")
```
node detail：mgr 模式用 `f"{ver.strip()} · MGR"`；pre 追加：
```python
        if config.get("_MODE") == "mgr" and mgr.strip():
            out["pre"].append({"title": f"{ip} · group members", "text": mgr.strip()})
```
teardown ports 改：
```python
            "users": [RUN_USER],
            "ports": ([config.get("port") or 3306, (config.get("port") or 3306) + 1]
                      if config.get("_MODE") == "mgr" else [config.get("port") or 3306])}
```
SPEC desc 改 `"关系数据库 · 单机 / 主从 GTID 复制 / MGR 集群"`。

- [x] **Step 4: check_merge.py 补 mgr 断言 + 静态验证**

check_merge.py 加节（参照现有组件断言风格）：
```python
# ---- mysql mgr ----
from deploykit.components import mysql as my
ok, msg = my._validate_params("mgr", {"hosts": [{"ip": f"10.0.0.{i}", "ssh_user": "root", "ssh_pass": "x"} for i in (1, 2, 3)], "root_pass": "123456"})
check("mysql mgr 3台校验", ok, msg)
ok2, _ = my._validate_params("mgr", {"hosts": [{"ip": "10.0.0.1", "ssh_user": "root", "ssh_pass": "x"}], "root_pass": "123456"})
check("mysql mgr 非3台拒绝", not ok2)
cfg = my.build_config("mgr", {"hosts": [{"ip": f"10.0.0.{i}", "ssh_user": "root", "ssh_pass": "x"} for i in (1, 2, 3)], "root_pass": "123456"})
cnf = my.render_my_cnf(cfg, server_id=1, mgr_ip="10.0.0.1")
check("mysql mgr 渲染含 plugin-load", "plugin-load-add=group_replication.so" in cnf)
check("mysql mgr 渲染含 seeds", "group_replication_group_seeds=10.0.0.1:3307,10.0.0.2:3307,10.0.0.3:3307" in cnf)
check("mysql mgr group_name UUID", len(cfg.get("mgr_group_name", "")) == 36)
pv = my.preview(cfg, "mgr")
check("mysql mgr preview 只读", pv[0]["key"] == "mysql_mgr_conf" and pv[0]["readonly"])
```
（check 函数名按 check_merge.py 现有断言助手实际名称调整）
Run: `python .pgtest/check_merge.py` → 既有项 + 新增 mgr 项全 PASS
Run: `python -c "import deploykit.components.mysql"` → 无 ImportError

- [x] **Step 5: checkpoint** — `git status --short aidbm/` 零改动；重启服务加载新引擎。

---

### Task 2: MySQL MGR 真机在线 + 备份联动 + 卸载

**Files:** 复用 `.pgtest/mw_real.py`；新建 `.pgtest/tmp_mgr_link.py`（AIDBM 联动，参照 tmp_qd_link.py）

- [x] **Step 1: 在线部署** — `python .pgtest/mw_real.py deploy mysql mgr 3 root_pass <密码>` → SUCCESS（3 节点安装+bootstrap+join，预期 2~4 分钟）
- [x] **Step 2: 状态断言** — `python .pgtest/mw_real.py status mysql mgr 3 root_pass <密码>` → nodes 3 running + group members 3 ONLINE（1 PRIMARY 2 SECONDARY）
- [x] **Step 3: AIDBM 备份联动** — tmp_mgr_link.py：create 任务（db_type=mysql，host=首节点 IP，port=3306，user=root，pass）→ run → poll SUCCESS → 记录 bytes>0
- [x] **Step 4: 卸载 + 残留** — `python .pgtest/mw_real.py teardown <task_id>` → SUCCESS；SSH 逐台断言：无 mysql 用户/无 /opt/mysql/无 mysql.service/3306+3307 端口释放
- [x] **Step 5: checkpoint** — 证据记录（task_id/耗时/备份 bytes）；aidbm/ 零改动

> Task 2 证据：在线部署 387e567bf15c SUCCESS 90s；3 节点 ONLINE（.134 PRIMARY）；备份 record 37 SUCCESS 2103B（SSH 通道 mysqldump）；卸载 d03dc3529a81 后残留 CLEAN。
> 实操修复：①recovery 通道禁用 GET_SOURCE_PUBLIC_KEY（ERROR 3139）；②账号集中首节点初始化避免 GTID 分歧（ERROR 3092）；③_wait_mgr_online 空密码自动回退密码客户端；④验证表必须有主键（ERROR 3098）；⑤CLIENT_LINKS 必须符号链接（客户端 RUNPATH=$ORIGIN/../lib/private，硬链导致 libcrypto.so.1.1 加载失败）；⑥联动任务需 extra_options.ssh_cred（同 mariadb 先例）。

---

### Task 3: MySQL MGR 离线闭环

- [x] **Step 1: 制包** — `python .pgtest/mw_real.py bundle mysql` → SUCCESS（复用现有 BUNDLE，零新增下载项）
- [x] **Step 2: 离线部署** — deploy mysql mgr 3 + extra `{"offline_bundle": "<bundle路径>"}` → SUCCESS
- [x] **Step 3: 状态 + 备份联动** — 同 Task 2 Step 2/3
- [x] **Step 4: 卸载 + 残留全净**（含离线目录 /soft/mysql_offline）
- [x] **Step 5: checkpoint**

> Task 3 证据：制包 1f231ef1ebe8 SUCCESS 20s（mysql-offline-8.0.28-el10-20261213.tar.gz）；离线部署 00106897a5b0 SUCCESS 70s（事件日志确认离线通道）；3 节点 ONLINE；备份 record 38 SUCCESS 2103B；卸载 42e49c152b67 后残留 CLEAN（含 /soft/mysql_offline）。

---

### Task 4: MariaDB Galera 引擎 + 静态断言

**Files:**
- Modify: `deploykit/components/mariadb.py`
- Modify: `.pgtest/check_mariadb.py`

- [x] **Step 1: 常量/MODES/FORM/DEPS/build_config**

常量区加：
```python
SSL10_RPM_NAME = "openssl-libs-1.0.2k-26.el7_9.x86_64.rpm"
SSL10_URL = f"https://mirrors.aliyun.com/centos-vault/7.9.2009/updates/x86_64/Packages/{SSL10_RPM_NAME}"
```
DEPS 改 `"libaio ncurses-libs libxcrypt-compat tar wget rsync"`。
FORM 追加（offline_bundle 前）：
```python
    {"key": "ssl10_package", "label": "本地 openssl-libs EL7 rpm（可选，Galera 兼容库来源）",
     "short": "openssl10 兼容 rpm", "type": "file", "online_only": True, "wide": True,
     "show_if": ["galera"], "placeholder": "D:/packages/openssl-libs-1.0.2k-26.el7_9.x86_64.rpm"},
```
BUNDLE_FORM 追加 `{"key": "ssl10_package", "label": "本地 openssl-libs EL7 rpm（可选）", "type": "file"}`。
MODES 追加：
```python
    "galera": {
        "label": "Galera 集群", "desc": "3 节点 wsrep 多主同步复制，SST rsync",
        "hosts": {"min": 3, "max": 3}, "role": "node",
        "hint": "填写恰好 3 台，第 1 台为 bootstrap 节点", "add_label": "+ 添加节点",
        "stage_weights": {"hosts": 100},
    },
```

- [x] **Step 2: 渲染/CONF_RULES/preview/unit wrapper**

render_my_cnf 签名改 `(config, galera_ip=None, node_idx=1)`；首行注释 galera 时 "MariaDB Galera"；
`server-id=1` 改 `f"server-id={node_idx}"`；`[client]` 前插入：
```python
    if galera_ip:
        ips = config.get("node_ips") or config.get("hosts") or []
        lines += [
            "",
            "# Galera wsrep（多主同步；SST rsync）",
            "wsrep_on=ON",
            f"wsrep_provider={bp}/lib/libgalera_smm.so",
            "wsrep_cluster_name=dk_galera",
            f"wsrep_cluster_address=gcomm://{','.join(ips)}",
            f"wsrep_node_name=node{node_idx}",
            f"wsrep_node_address={galera_ip}",
            "wsrep_sst_method=rsync",
            "default_storage_engine=InnoDB",
            "innodb_autoinc_lock_mode=2",
        ]
```
CONF_RULES：
```python
CONF_RULES = {
    "mariadb_conf": {"eof": "MARIAEOF", "validator": _conf_validator, "modes": ["single"]},
    "mariadb_galera_conf": {"eof": "MARIAEOF", "readonly": True, "modes": ["galera"]},
}
```
preview 加 galera 分支（同 mysql mgr 模式，key=mariadb_galera_conf，node1 视角 render_my_cnf(config, galera_ip=ips[0], node_idx=1)）。
_unit 签名改 `(config, galera=False)`；galera 时 ExecStart 改 `{bp}/bin/dk-galera-start.sh`，[Service] 加 `Environment=LD_LIBRARY_PATH={bp}/lib/private`。
wrapper 内容（deploy_one galera 分支写入）：
```python
GALERA_WRAPPER = "#!/bin/sh\nexec {bp}/bin/mysqld --defaults-file={conf} ${{_WSREP_NEW_CLUSTER}}\n"
```
（format bp/conf；shell 变量未设展开为空且 word-split 移除）

- [x] **Step 3: _compat_libs galera 分支（openssl10 私有 lib）**

_compat_libs 签名改 `(ssh, config, galera=False)`；现有软链逻辑后加：
```python
    if galera:
        bp = config["prefix"]
        ssl10_rpm = f"/tmp/{SSL10_RPM_NAME}"
        if config.get("_OFFLINE"):
            ssl10_rpm = config["_OFFLINE_FILES"]["openssl10"]
        elif config.get("ssl10_package") and os.path.exists(config["ssl10_package"]):
            if not ssh.upload_file(config["ssl10_package"], ssl10_rpm):
                return False, "openssl-libs 兼容 rpm 上传失败"
        else:
            ok, msg = common.download(ssh, SSL10_URL, ssl10_rpm)
            if not ok:
                return False, "openssl-libs EL7 兼容 rpm 下载失败（centos-vault 不可达）"
        ok, msg = common.run_cmds(ssh, [
            f"mkdir -p {bp}/lib/private /tmp/mariadb-ssl10",
            f"cd /tmp/mariadb-ssl10 && rpm2cpio {ssl10_rpm} | cpio -idm --quiet",
            f"cp -L /tmp/mariadb-ssl10/usr/lib64/libssl.so.10 {bp}/lib/private/libssl.so.10",
            f"cp -L /tmp/mariadb-ssl10/usr/lib64/libcrypto.so.10 {bp}/lib/private/libcrypto.so.10",
            f"rm -rf /tmp/mariadb-ssl10",
            f"LD_LIBRARY_PATH={bp}/lib/private ldd {bp}/lib/libgalera_smm.so 2>/dev/null | grep -q 'not found' && exit 1 || exit 0",
        ])
        if not ok:
            return ok, msg or "galera openssl10 兼容库处理失败"
```
_install_pkg 末尾 `return _compat_libs(ssh, config)` 改为 `return _compat_libs(ssh, config, galera=(config.get("_MODE") == "galera"))`（兼容库处理统一在 _install_pkg 内，deploy_one 不重复调）。

- [x] **Step 4: deploy_one galera 分支 + deploy_galera 编排**

deploy_one 签名改 `(config, host=None, galera=False, node_idx=1)`：
- firewall：galera → [port, 4567, 4568, 4444]
- conf：galera → render_my_cnf(config, galera_ip=ip, node_idx=node_idx)
- _install_pkg 内部已按 _MODE 处理 galera 兼容库（Step 3），deploy_one 不重复调
- unit：galera → 先 write_remote_file wrapper（mode="0755"）再 install_systemd_unit(ssh, "mariadb", _unit(config, galera=True), enable=False)
- galera 分支在 unit 安装后：做 CLIENT_LINKS 硬链 → print f"✅ MariaDB Galera 节点安装成功: {ip}（待组编排）" → return True（跳过 wait_port/账号/verify）

编排：
```python
def _wait_wsrep_size(ssh, config, expect, tries=40, interval=3):
    for _ in range(tries):
        context.check_cancel()
        _, out, _ = ssh.exec_cmd(_cli(config, "SHOW STATUS LIKE 'wsrep_cluster_size';"),
                                 print_output=False)
        if out.strip().endswith(str(expect)):
            return True
        ssh.exec_cmd(f"sleep {interval}", print_output=False)
    return False


def _galera_account_init(ssh, config):
    bp = config["prefix"]
    code, out, err = ssh.exec_cmd(
        f"{bp}/bin/mariadb-admin -u root -S {config['socket']} "
        f"password {shlex.quote(config['root_pass'])}", print_output=False, timeout=120)
    if code != 0:
        return False, f"设置 root 密码失败: {(err or out)[-300:]}"
    pwd = config["root_pass"].replace("'", "''")
    sql = (f"CREATE USER IF NOT EXISTS 'root'@'%' IDENTIFIED BY '{pwd}'; "
           f"GRANT ALL PRIVILEGES ON *.* TO 'root'@'%' WITH GRANT OPTION; FLUSH PRIVILEGES;")
    code, out, err = ssh.exec_cmd(_cli(config, sql), print_output=False, timeout=120)
    if code != 0:
        return False, f"远程 root 初始化失败: {(err or out)[-300:]}"
    return True, ""


def deploy_galera(config):
    """Galera 入口：3 台安装（不启动）→ 首节点 bootstrap → 其余加入 → 验证。"""
    ctx = context.get_current()
    ips = config.get("node_ips") or config.get("hosts") or []
    n = len(ips)
    results = config.setdefault("_HOST_RESULTS", {})
    for i, ip in enumerate(ips, 1):
        context.check_cancel()
        ctx.emit("stage", key="hosts", label=f"({i}/{n}) {ip} Galera 节点安装",
                 percent=round((i - 1) / n * 60))
        ctx.host_status(ip, "running")
        ok = deploy_one(config, host=ip, galera=True, node_idx=i)
        results[ip] = "ok" if ok else "failed"
        ctx.host_status(ip, results[ip])
        if not ok:
            for rest in ips[i:]:
                results[rest] = "failed"
                ctx.host_status(rest, "failed", "前置节点失败，跳过")
            return False
    ctx.emit("stage", key="hosts", label="bootstrap 首节点", percent=65)
    ssh = common.ssh_for(config, ips[0])
    try:
        ok, msg = common.run_cmds(ssh, [
            "systemctl set-environment _WSREP_NEW_CLUSTER=--wsrep-new-cluster",
            "systemctl enable --now mariadb",
            "systemctl set-environment _WSREP_NEW_CLUSTER=",
        ])
        if not ok:
            return _fail(f"bootstrap 启动失败: {msg}")
        if not common.wait_port(ssh, config["port"], tries=60):
            return _fail("bootstrap 后端口未监听")
        ok, msg = _galera_account_init(ssh, config)
        if not ok:
            return _fail(msg)
        if not _wait_wsrep_size(ssh, config, 1):
            return _fail("bootstrap 后 wsrep_cluster_size != 1")
    finally:
        ssh.close()
    for i, ip in enumerate(ips[1:], 2):
        context.check_cancel()
        ctx.emit("stage", key="hosts", label=f"({i}/{n}) {ip} 加入集群", percent=60 + i * 10)
        ssh = common.ssh_for(config, ip)
        try:
            ok, msg = common.run_cmds(ssh, ["systemctl enable --now mariadb"])
            if not ok:
                return _fail(f"{ip} 启动失败: {msg}")
            if not _wait_wsrep_size(ssh, config, i):
                return _fail(f"{ip} 加入后 wsrep_cluster_size != {i}")
        finally:
            ssh.close()
    # 逐台 wsrep 状态 + 跨节点写读
    for ip in ips:
        ssh = common.ssh_for(config, ip)
        try:
            _, out, _ = ssh.exec_cmd(_cli(config,
                "SHOW STATUS WHERE Variable_name IN "
                "('wsrep_cluster_status','wsrep_ready');"), print_output=False)
            if "Primary" not in out or "ON" not in out:
                return _fail(f"{ip} wsrep 状态异常: {out[-200:]}")
        finally:
            ssh.close()
    ssh = common.ssh_for(config, ips[0])
    try:
        sql = ("CREATE DATABASE IF NOT EXISTS dktest; USE dktest; "
               "CREATE TABLE IF NOT EXISTS t(v INT); INSERT INTO t VALUES(1);")
        code, out, err = ssh.exec_cmd(_cli(config, sql), print_output=False, timeout=120)
        if code != 0:
            return _fail(f"Galera 首节点写入失败: {(err or out)[-300:]}")
    finally:
        ssh.close()
    ssh = common.ssh_for(config, ips[-1])
    try:
        for _ in range(15):
            _, out, _ = ssh.exec_cmd(_cli(config, "SELECT v FROM dktest.t;"), print_output=False)
            if "1" in out:
                break
            ssh.exec_cmd("sleep 2", print_output=False)
        else:
            return _fail("Galera 跨节点同步读失败")
    finally:
        ssh.close()
    print(f"✅ MariaDB Galera 集群部署成功: {n} 节点 Primary/ready（跨节点写读通过）")
    return True


MODES["galera"]["deploy"] = deploy_galera
```

- [x] **Step 5: query_status galera 分支 + teardown ports + BUNDLE + SPEC**

query_status galera：node detail 加 wsrep_cluster_size；pre 追加 wsrep 状态块。
teardown ports galera → [port, 4567, 4568, 4444]。
BUNDLE downloads 追加：
```python
        {"key": "openssl10", "label": "获取 openssl-libs EL7 兼容 rpm（Galera）",
         "local_param": "ssl10_package",
         "filename": lambda p: SSL10_RPM_NAME, "urls": lambda p: [SSL10_URL]},
```
SPEC desc 改 `"关系数据库 · 单机 / Galera 集群 · MySQL 兼容"`。

- [x] **Step 6: check_mariadb.py 补 galera 断言 + 静态验证**

断言：galera 3 台校验/非 3 台拒绝；渲染含 wsrep_provider/wsrep_cluster_address/gcomm 3 节点/innodb_autoinc_lock_mode=2；preview galera 只读 mariadb_galera_conf；BUNDLE downloads 含 openssl10；_unit(galera=True) 含 wrapper + LD_LIBRARY_PATH。
Run: `python .pgtest/check_mariadb.py` 全 PASS；`python -c "import deploykit.components.mariadb"` OK。

- [x] **Step 7: checkpoint** — aidbm/ 零改动；重启服务。

> Task 4 证据：check_mariadb 66 项全 PASS（含新增 galera 18 项）；check_merge 34 项 ALL PASS；验证表改用 PRIMARY KEY（Galera 无 PK 表 DML 不受支持，同 MGR ERROR 3098 经验）。

---

### Task 5: MariaDB Galera 真机在线 + 备份联动 + 卸载

- [x] **Step 1: 在线部署** — `python .pgtest/mw_real.py deploy mariadb galera 3 root_pass <密码>` → SUCCESS（bintar 下载 ~358MB + 3 节点 + bootstrap，预期 4~8 分钟）
- [x] **Step 2: 状态断言** — status → 3 running + wsrep_cluster_size=3/Primary/ready
- [x] **Step 3: AIDBM 备份联动** — tmp_mgr_link.py 改 db_type=mariadb（或复用 mysql 引擎参数，AIDBM mariadb 引擎继承 MySQL）→ run SUCCESS bytes>0
- [x] **Step 4: 卸载 + 残留** — teardown SUCCESS；逐台断言：无 mariadb 用户/无 /opt/mariadb（含 lib/private、wrapper）/无 mariadb.service/3306+4567+4568+4444 释放/COMPAT_LINKS 软链清理/CLIENT_LINKS 清理
- [x] **Step 5: checkpoint**

> Task 5 证据：在线部署 500f53d9af68 SUCCESS 180s（一次成功，探测配方生效）；3 节点 wsrep 3/Primary/ON；备份 record 40 SUCCESS 2147B（复用 tmp_mariadb_link.py）；卸载 84d89cf56ced 后残留 CLEAN（14 项×3 节点）。

---

### Task 6: MariaDB Galera 离线闭环

- [x] **Step 1: 制包** — `python .pgtest/mw_real.py bundle mariadb` → SUCCESS（双下载项 bintar + openssl10）
- [x] **Step 2: 离线部署** — deploy mariadb galera 3 + offline_bundle → SUCCESS（_OFFLINE_FILES openssl10 走私有 lib）
- [x] **Step 3: 状态 + 备份联动**
- [x] **Step 4: 卸载 + 残留全净**（含 /soft/mariadb_offline）
- [x] **Step 5: checkpoint**

> Task 6 证据：制包 2915db618a77 SUCCESS 40s（mariadb-offline-10.11.20-el10-20261213.tar.gz，含 openssl10 rpm）；离线部署 012c9ffb19cb SUCCESS 100s（事件日志确认 openssl10 rpm 离线上传）；3 节点 wsrep 3/Primary/ON；备份 record 41 SUCCESS 2147B；卸载 e82a90bcd299 后残留 CLEAN（含 /soft/mariadb_offline）。

---

### Task 7: 收尾

- [x] **Step 1: 版本 3.8.0** — server/static/app.js + server/static/index.html + server/app.py 版本徽章/常量（按现有 3.7.0 出现位置全改）
- [x] **Step 2: README 组件矩阵** — mysql 行加 MGR、mariadb 行加 Galera；不兼容记录（galera openssl10 私有 lib 配方）
- [x] **Step 3: 全量回归** — `python .pgtest/run_regression.py` 19 套件全绿
- [x] **Step 4: 计划证据块** — 本文件末尾追加真机证据表（task_id/耗时/备份 bytes/残留断言）
- [x] **Step 5: checkpoint** — git status 核实 aidbm/ 零改动；改动清单汇报（不提交，待用户指示）

> Task 7 实况：版本源头为 pgdeploy/__init__.py `__version__`（app.py 从此导入）+ index.html 3 处缓存参数，均已改 3.8.0；app.js 的 meta.version 仅为占位默认值（实际由 /api/meta 下发）未动。
> 回归首轮 2 项旧断言 FAIL（check_mysql/check_nacos 的 mysql modes 列表），更新为含 mgr 后 19 套件全绿（另 check_kafka 同类断言已在 Task 2 提前更新）。

---

## 真机证据汇总（Rocky 10 · .134/.135/.136）

| 验证项 | task_id / record | 结果 | 耗时 | 备注 |
|--------|------------------|------|------|------|
| MGR 在线部署 | 387e567bf15c | SUCCESS | 90s | 3 节点 ONLINE（.134 PRIMARY / .135 .136 SECONDARY），各节点视图一致 |
| MGR 备份联动 | record 37 | SUCCESS | - | 2103B，SSH 通道 mysqldump（extra_options.ssh_cred） |
| MGR 卸载残留 | d03dc3529a81 | CLEAN | 30s | 10 项×3 节点：unit/目录/用户/3306+3307/CLIENT_LINKS/timer 全净 |
| MGR 制包 | 1f231ef1ebe8 | SUCCESS | 20s | mysql-offline-8.0.28-el10-20261213.tar.gz（零新增下载项） |
| MGR 离线部署 | 00106897a5b0 | SUCCESS | 70s | 事件日志确认离线通道；备份 record 38 SUCCESS 2103B；卸载后 CLEAN（含 /soft/mysql_offline） |
| Galera 在线部署 | 500f53d9af68 | SUCCESS | 180s | 一次成功；3 节点 wsrep_cluster_size=3 / Primary / ON；跨节点写读通过 |
| Galera 备份联动 | record 40 | SUCCESS | - | 2147B，SSH 通道 mysqldump |
| Galera 卸载残留 | 84d89cf56ced | CLEAN | 10s | 14 项×3 节点：含 4567/4568/4444、COMPAT_LINKS、CLIENT_LINKS 全净 |
| Galera 制包 | 2915db618a77 | SUCCESS | 40s | mariadb-offline-10.11.20-el10-20261213.tar.gz（bintar + openssl10 rpm 双下载项） |
| Galera 离线部署 | 012c9ffb19cb | SUCCESS | 100s | openssl10 rpm 离线上传；备份 record 41 SUCCESS 2147B；卸载后 CLEAN（含 /soft/mariadb_offline） |
| 静态回归 | run_regression | 19 套件全绿 | - | check_mysql 53 / check_mariadb 64（含 galera 18 项）/ check_merge 34 等 |

关键实操结论（均已固化进引擎注释）：
1. MGR recovery 通道不接受 GET_SOURCE_PUBLIC_KEY（ERROR 3139）；repl 用 mysql_native_password 无需该参数。
2. MGR 各节点独立账号初始化会产生本地 GTID 事务导致加入被拒（ERROR 3092）：账号集中首节点 bootstrap 前初始化，其余节点空密码态加入后经分布式恢复同步。
3. 加入节点 ONLINE 后账号已同步，空密码客户端 Access denied：等待逻辑需自动回退密码客户端。
4. MGR/Galera 均要求表有主键（MGR ERROR 3098）：验证表用 PRIMARY KEY。
5. MySQL 客户端 RUNPATH=$ORIGIN/../lib/private：/usr/local/bin 兼容链接必须符号链接（硬链使 $ORIGIN 指向错误目录，libcrypto.so.1.1 加载失败）；MariaDB 客户端无此依赖，硬链仍可用。
6. AIDBM 联动任务需 extra_options.ssh_cred 才走远端工具探测（否则平台本机 check_client 报缺少工具）。
7. Galera 库 openssl10 依赖在 EL10 的唯一不兼容点，私有 lib 配方（centos-vault EL7 rpm 提取 + unit LD_LIBRARY_PATH）在线/离线双链路均验证通过。