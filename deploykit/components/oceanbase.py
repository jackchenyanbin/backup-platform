# -*- coding: utf-8 -*-
"""OceanBase 组件：单机（1~8 台独立实例），obd + rpm 本地镜像方案（真机 Rocky 10 已验证）。

- 阿里镜像 el8 rpm 四件套（oceanbase-ce/ce-libs/ob-deploy/obclient/libobclient），
  EL10 实测可装（rpm --nodeps --nosignature）；无 all-in-one 包，如实采用 obd 方案
- obd mirror clone 本地 rpm → 自定义 mini yaml（production_mode false）→
  obd cluster deploy/start；systemd oneshot 包装 obd 开机自启
- Rocky 10 准入适配：limits.d nofile 20000/stack unlimited + sysctl
  aio-max-nr/max_map_count/file-max（独立 conf 文件，卸载按文件清理）
- root@sys 密码在 yaml root_password 显式指定（否则 obd 随机生成）；
  备份联动走 mariadb 客户端 mysqldump（dnf 安装），任务高级参数需
  gtid_purged=true（跳过 MariaDB 客户端不支持的 --set-gtid-purged）、
  events=false（OB 不支持 SHOW EVENTS；真机探测仅 --events 不兼容，
  single-transaction/routines/triggers 均兼容）
仅依赖框架层（common/runner/bundle_generic）与 pgdeploy.context 事件流。
"""
import os
import re
import shlex
import time
from datetime import datetime

from pgdeploy import context

from .. import common, runner, bundle_generic

KEY = "oceanbase"
RUN_USER = "admin"
CLUSTER_NAME = "dkob"
DEFAULT_VERSION = "4.3.5.6"
MIRROR_BASE = "https://mirrors.aliyun.com/oceanbase/community/stable/el/8/x86_64/"
DEPS = "mariadb libaio tar wget cpio"
TOOL_CHECK = ("command -v obd >/dev/null 2>&1 && command -v obclient >/dev/null 2>&1 "
              "&& command -v mysqldump >/dev/null 2>&1")
LIMITS_FILE = "/etc/security/limits.d/99-deploykit-ob.conf"
SYSCTL_FILE = "/etc/sysctl.d/99-deploykit-ob.conf"
# rpm 包名模式（release 号随版本变化，部署/制包时列镜像目录动态解析）
RPM_PATTERNS = {
    "oceanbase-ce": lambda ver: rf"^oceanbase-ce-{re.escape(ver)}-.*\.el8\.x86_64\.rpm$",
    "oceanbase-ce-libs": lambda ver: rf"^oceanbase-ce-libs-{re.escape(ver)}-.*\.el8\.x86_64\.rpm$",
    "ob-deploy": lambda ver: r"^ob-deploy-[\d.]+-\d+\.el8\.x86_64\.rpm$",
    "obclient": lambda ver: r"^obclient-[\d.]+-\d+\.el8\.x86_64\.rpm$",
    "libobclient": lambda ver: r"^libobclient-[\d.]+-\d+\.el8\.x86_64\.rpm$",
}

FORM = [
    {"key": "version", "label": "OceanBase CE 版本", "type": "text", "default": DEFAULT_VERSION,
     "placeholder": "4.3.5.6", "watch": True, "summary": True,
     "hint": "阿里镜像 el8 rpm（EL10 实测兼容）；release 号自动列目录解析"},
    {"key": "base_path", "label": "安装目录", "type": "text", "default": "/opt/oceanbase",
     "placeholder": "/opt/oceanbase", "watch": True, "summary": True},
    {"key": "port", "label": "SQL 端口（MySQL 协议）", "type": "number", "default": 2881,
     "watch": True, "summary": True, "port": True},
    {"key": "rpc_port", "label": "RPC 端口", "type": "number", "default": 2882,
     "watch": True, "summary": True, "port": True},
    {"key": "memory_limit", "label": "observer 内存上限", "type": "text", "default": "6G",
     "placeholder": "6G", "watch": True, "summary": True,
     "hint": "mini 规格（production_mode=false）；测试机内存不足可降 4G/3G"},
    {"key": "datafile_size", "label": "数据文件大小（日志盘同值）", "type": "text", "default": "20G",
     "placeholder": "20G", "watch": True, "summary": True},
    {"key": "root_pass", "label": "root@sys 密码", "short": "root@sys 密码",
     "type": "password", "required": True, "min_len": 8, "watch": True,
     "placeholder": "至少 8 位",
     "hint": "备份联动用户 root@sys；mysqldump 走 mariadb 客户端，任务高级参数需 gtid_purged=true、events=false（OB 不支持 SHOW EVENTS）"},
    {"key": "offline_bundle", "label": "离线包路径（控制端）", "short": "离线包路径",
     "type": "text", "required": True, "offline_only": True, "wide": True,
     "placeholder": "data/bundles/oceanbase-offline-....tar.gz", "bundle_pick": True},
]

BUNDLE_FORM = [
    {"key": "version", "label": "OceanBase CE 版本", "type": "text", "default": DEFAULT_VERSION},
]

STAGE_WEIGHTS = {"deps": 10, "pkg": 25, "conf": 10, "deploy": 15, "start": 25, "verify": 15}

MODES = {
    "single": {
        "label": "单机部署", "desc": "obd + rpm 本地镜像，mini 规格单节点；systemd 包装开机自启；多台则逐机独立部署",
        "hosts": {"min": 1, "max": 8}, "role": "single",
        "hint": "填写 1~8 台，每台部署独立单机实例", "add_label": "+ 添加机器",
        "stage_weights": STAGE_WEIGHTS,
    },
}


def list_mirror():
    """控制端列阿里镜像目录，返回 rpm 文件名列表（制包用）。"""
    st, html = common.probe_http(MIRROR_BASE, timeout=30)
    if st != 200:
        raise RuntimeError(f"阿里 OceanBase 镜像目录不可达（HTTP {st}）")
    return sorted(set(re.findall(r'href="([^"]+\.rpm)"', html)))


def resolve_rpm(names, key, ver):
    """按模式取最新 rpm 文件名（目录序即版本序，取末位）。"""
    pat = RPM_PATTERNS[key](ver)
    hits = [n for n in names if re.match(pat, n)]
    if not hits:
        raise RuntimeError(f"镜像未找到 {key} {ver} 的 rpm")
    return hits[-1]


def build_config(mode, params):
    config = common.base_config(SPEC, mode, params)
    bp = str(config["base_path"]).rstrip("/") or "/opt/oceanbase"
    config.update({
        "prefix": bp,
        "home_path": f"{bp}/observer",
        "data_dir": f"{bp}/data",
        "redo_dir": f"{bp}/redo",
        "yaml_path": f"{bp}/dkob.yaml",
        "rpm_dir": "/tmp/oceanbase-rpms",
    })
    return config


def _validate_params(mode, params):
    ok, msg = common.validate_params(SPEC, mode, params)
    if not ok:
        return ok, msg
    ver = str(params.get("version") or DEFAULT_VERSION)
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", ver):
        return False, "版本格式应为 x.y.z.w（如 4.3.5.6）"
    for key in ("memory_limit", "datafile_size"):
        v = str(params.get(key) or FORM_DEFAULTS[key])
        if not re.match(r"^\d+[GM]$", v):
            return False, f"{key} 格式应为数字+G/M（如 6G）"
    return True, ""


FORM_DEFAULTS = {f["key"]: f.get("default", "") for f in FORM}


def validate_package(config):
    return True, ""


# ---------------- 配置渲染 ----------------

def render_yaml(config, ip):
    """obd 部署 yaml（mini 规格；root_password 显式指定避免 obd 随机生成）。"""
    return f"""# 由 deploykit 生成 · OceanBase 单机（obd cluster deploy -c）
user:
  username: {RUN_USER}
  password: {config['root_pass']}
  port: 22
oceanbase-ce:
  servers:
    - {ip}
  global:
    home_path: {config['home_path']}
    data_dir: {config['data_dir']}
    redo_dir: {config['redo_dir']}
    mysql_port: {config['port']}
    rpc_port: {config['rpc_port']}
    zone: zone1
    memory_limit: {config['memory_limit']}
    system_memory: 1G
    datafile_size: {config['datafile_size']}
    log_disk_size: {config['datafile_size']}
    cpu_count: 16
    production_mode: false
    syslog_level: WARN
    enable_syslog_recycle: true
    max_syslog_file_count: 4
    root_password: {config['root_pass']}
  {ip}:
    zone: zone1
"""


def _yaml_validator(content):
    if not content.strip():
        return False, "yaml 不能为空"
    for key in ("oceanbase-ce:", "home_path:", "mysql_port:", "root_password:"):
        if key not in content:
            return False, f"yaml 缺少 {key}"
    return True, ""


CONF_RULES = {
    "oceanbase_yaml": {"eof": "OBYAMLEOF", "validator": _yaml_validator},
}


def preview(config, mode):
    ip = config.get("master_ip") or (config.get("hosts") or ["目标机IP"])[0]
    content = config["CONF_OVERRIDES"].get("oceanbase_yaml") or render_yaml(config, ip)
    return [{"key": "oceanbase_yaml", "name": "dkob.yaml（obd 部署配置）", "content": content,
             "note": "部署时写入安装目录并 obd cluster deploy -c；编辑后按编辑内容生效"}]


def _unit(config):
    # obd 为 PyInstaller 冻结二进制，启动读 HOME 定位 ~/.obd；systemd 服务环境
    # 默认无 HOME 会报 TypeError(NoneType)，须显式 Environment=HOME=/root（真机确证）
    return f"""[Unit]
Description=OceanBase cluster via obd (deploykit)
After=network.target

[Service]
Type=oneshot
RemainAfterExit=yes
Environment=HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=/usr/bin/obd cluster start {CLUSTER_NAME}
ExecStop=/usr/bin/obd cluster stop {CLUSTER_NAME}
TimeoutStartSec=1800
TimeoutStopSec=600

[Install]
WantedBy=multi-user.target
"""


def _fail(msg):
    print(f"❌ {msg}")
    return False


def _obclient(config, sql, host="127.0.0.1"):
    return (f"obclient -h{host} -P{config['port']} -uroot@sys "
            f"-p{shlex.quote(config['root_pass'])} -A -e {shlex.quote(sql)}")


def _system_tuning(ssh):
    """obd 准入：nofile≥20000 / stack unlimited / aio-max-nr / max_map_count / file-max。"""
    ok, msg = common.run_cmds(ssh, [
        f"printf '* soft nofile 20000\\n* hard nofile 20000\\n"
        f"* soft stack unlimited\\n* hard stack unlimited\\n' > {LIMITS_FILE}",
        f"printf 'fs.aio-max-nr = 1048576\\nvm.max_map_count = 655360\\n"
        f"fs.file-max = 6573688\\n' > {SYSCTL_FILE}",
        f"sysctl -p {SYSCTL_FILE}",
    ])
    return ok, msg or "系统准入参数配置失败（limits/sysctl）"


def _install_pkg(ssh, config):
    """rpm 四件套获取与安装 + obd mirror clone：离线包 > 在线列目录下载。"""
    rd = config["rpm_dir"]
    if config.get("_OFFLINE"):
        # prepare_hosts 已上传发行包到目标机，_OFFLINE_FILES 为完整远端路径
        paths = dict(config["_OFFLINE_FILES"])
        print(f"使用离线包内 rpm: {', '.join(os.path.basename(v) for v in paths.values())}")
    else:
        code, out, err = ssh.exec_cmd(
            f"curl -s --max-time 60 {shlex.quote(MIRROR_BASE)}", print_output=False, timeout=120)
        if code != 0:
            return False, "阿里 OceanBase 镜像目录不可达（目标机网络）"
        all_names = sorted(set(re.findall(r'href="([^"]+\.rpm)"', out)))
        ver = config["version"]
        try:
            names = {k: resolve_rpm(all_names, k, ver) for k in RPM_PATTERNS}
        except RuntimeError as e:
            return False, str(e)
        ok, msg = common.run_cmds(ssh, [f"mkdir -p {rd}"] + [
            f"wget -q --tries=3 --timeout=120 -O {rd}/{n} {shlex.quote(MIRROR_BASE + n)}"
            for n in names.values()], timeout=1800)
        if not ok:
            return False, f"rpm 下载失败: {msg}"
        paths = {k: f"{rd}/{n}" for k, n in names.items()}
    ok, msg = common.run_cmds(ssh, [
        f"rpm -ivh --nodeps --nosignature --replacepkgs "
        f"{paths['libobclient']} {paths['obclient']} {paths['ob-deploy']}",
        f"obd mirror clone {paths['oceanbase-ce']} {paths['oceanbase-ce-libs']}",
    ], timeout=900)
    if not ok:
        return False, f"obd/obclient 安装或 mirror clone 失败: {msg}"
    return True, ""


def deploy_one(config, host=None):
    """单台部署（obd 单机集群）。"""
    ctx = context.get_current()
    ip = host or config["master_ip"]
    bp = config["prefix"]
    ssh = common.ssh_for(config, ip)
    if ssh is None:
        return _fail(f"{ip} SSH 连接失败")
    try:
        ctx.stage("deps", "安装依赖与系统准入", 0)
        ok, msg = common.firewall_open(ssh, [config["port"], config["rpc_port"]])
        if not ok:
            return _fail(f"防火墙开放端口失败: {msg}")
        ok, msg = common.ensure_user(ssh, RUN_USER, password=config["root_pass"])
        if not ok:
            return _fail(f"创建运行用户失败: {msg}")
        if config.get("_OFFLINE"):
            ok, msg = common.run_cmds(ssh, ["command -v mysqldump >/dev/null 2>&1"])
            if not ok:
                return _fail("离线依赖不完整（mysqldump 校验失败）")
        else:
            ok, msg = common.install_deps(ssh, DEPS)
            if not ok:
                return _fail(f"依赖安装失败: {msg}")
        ok, msg = _system_tuning(ssh)
        if not ok:
            return _fail(msg)

        ctx.stage("pkg", "安装 obd/obclient 与本地镜像", 0)
        ok, msg = _install_pkg(ssh, config)
        if not ok:
            return _fail(msg)

        ctx.stage("conf", "写入 obd 部署配置", 0)
        content = config["CONF_OVERRIDES"].get("oceanbase_yaml") or render_yaml(config, ip)
        ok, msg = common.write_remote_file(ssh, config["yaml_path"], content, eof="OBYAMLEOF")
        if not ok:
            return _fail(f"写入 yaml 失败: {msg}")
        ok, msg = common.run_cmds(ssh, [
            f"mkdir -p {bp}",
            f"chown -R {RUN_USER}:{RUN_USER} {bp}",
        ])
        if not ok:
            return _fail(f"目录授权失败: {msg}")

        ctx.stage("deploy", "obd cluster deploy", 0)
        code, out, err = ssh.exec_cmd(
            f"obd cluster deploy {CLUSTER_NAME} -c {config['yaml_path']} 2>&1 | tail -15",
            print_output=True, timeout=1200)
        if code != 0 or "deployed" not in out:
            return _fail(f"obd deploy 失败: {(out or err)[-400:]}")

        ctx.stage("start", "obd cluster start（bootstrap）", 0)
        code, out, err = ssh.exec_cmd(
            f"obd cluster start {CLUSTER_NAME} 2>&1 | tail -15",
            print_output=True, timeout=1800)
        if code != 0 or "running" not in out:
            return _fail(f"obd start 失败: {(out or err)[-400:]}")
        ok, msg = common.install_systemd_unit(ssh, KEY, _unit(config))
        if not ok:
            return _fail(f"systemd 包装失败: {msg}")

        ctx.stage("verify", "验证服务与账号", 0)
        if not common.wait_port(ssh, config["port"], tries=60):
            return _fail(f"端口 {config['port']} 未监听")
        ok, msg = _verify_write_read(ssh, config)
        if not ok:
            return _fail(msg)
        print(f"✅ OceanBase 部署成功: {ip}:{config['port']}（root@sys 鉴权写读通过）")
        return True
    finally:
        ssh.close()


def _verify_write_read(ssh, config):
    """root@sys 建库建表写读 + version() 断言 OceanBase_CE。"""
    sql = ("CREATE DATABASE IF NOT EXISTS dktest; USE dktest; "
           "CREATE TABLE IF NOT EXISTS t(v INT); INSERT INTO t VALUES(1); SELECT v FROM t;")
    code, out, err = ssh.exec_cmd(_obclient(config, sql), print_output=False, timeout=300)
    if code != 0 or "1" not in out:
        return False, f"鉴权写读验证失败: {(err or out)[-300:]}"
    code, out, err = ssh.exec_cmd(_obclient(config, "SELECT version();"), print_output=False)
    if code != 0 or "OceanBase_CE" not in out:
        return False, f"版本查询失败: {(err or out)[-300:]}"
    return True, ""


def deploy_single(config):
    """单机入口：多台时逐机独立部署（同参数、互不关联），失败不影响其余机器。"""
    hosts = config.get("hosts") or []
    if len(hosts) <= 1:
        return deploy_one(config)
    ctx = context.get_current()
    n = len(hosts)
    ok_all = True
    results = config.setdefault("_HOST_RESULTS", {})
    for i, ip in enumerate(hosts, 1):
        context.check_cancel()
        ctx.emit("stage", key="hosts",
                 label=f"({i}/{n}) {ip} 单机部署", percent=round((i - 1) / n * 100))
        ctx.host_status(ip, "running")
        ok = deploy_one(dict(config, master_ip=ip))
        results[ip] = "ok" if ok else "failed"
        ctx.host_status(ip, results[ip])
        ok_all = ok_all and ok
    return ok_all


MODES["single"]["deploy"] = deploy_single


def query_status(config):
    """通用状态格式：nodes + sections(kv) + pre(文本块列表)。"""
    out = {"component": KEY, "mode": config.get("_MODE", "single"),
           "nodes": [], "sections": [], "pre": []}
    bp = config.get("prefix", "/opt/oceanbase")
    port = config.get("port", 2881)
    for ip in config.get("hosts", []):
        ssh = common.ssh_for(config, ip)
        if ssh is None:
            out["nodes"].append({"ip": ip, "state": "stopped",
                                 "detail": "SSH 连接失败", "uptime": ""})
            continue
        try:
            _, active, _ = ssh.exec_cmd(f"systemctl is-active {KEY}", print_output=False)
            _, ver, _ = ssh.exec_cmd(_obclient(config, "SELECT version();"), print_output=False)
            _, up, _ = ssh.exec_cmd(
                f"systemctl show {KEY} -p ActiveEnterTimestamp --value", print_output=False)
        finally:
            ssh.close()
        vshort = ""
        m = re.search(r"OceanBase_CE-v[\d.]+", ver)
        if m:
            vshort = m.group(0)
        out["nodes"].append({"ip": ip, "state": "running" if active.strip() == "active" else "stopped",
                             "detail": vshort or ver.strip()[:80], "uptime": up.strip()})
    out["sections"].append({"title": "部署信息", "kv": [
        ["SQL 端口", port], ["RPC 端口", config.get("rpc_port", 2882)],
        ["安装目录", bp], ["observer home", f"{bp}/observer"],
        ["数据目录", f"{bp}/data"], ["运行用户", RUN_USER],
        ["集群名（obd）", CLUSTER_NAME],
        ["日志清理", "oceanbase-log-clean.timer（保留 30 天 / 上限 5GB）"]]})
    return out


def teardown(config):
    """声明式卸载规格（obd destroy 交互确认用 yes 管道；rpm 工具按包名卸载）。"""
    bp = config.get("prefix") or config.get("base_path") or "/opt/oceanbase"
    extra = (
        f"yes | obd cluster destroy {CLUSTER_NAME} --force >/dev/null 2>&1 || true; "
        "rpm -e --nodeps ob-deploy obclient libobclient >/dev/null 2>&1 || true; "
        "rm -rf /root/.obd /home/admin/.obd; "
        f"rm -f {LIMITS_FILE} {SYSCTL_FILE}; "
        "sysctl -w fs.aio-max-nr=65536 vm.max_map_count=262144 fs.file-max=1024000 "
        ">/dev/null 2>&1 || true"
    )
    return {"units": [KEY],
            "dirs": [bp, bundle_generic.remote_dir(KEY), "/tmp/oceanbase-*"],
            "files": [],
            "users": [RUN_USER], "ports": [config.get("port") or 2881,
                                           config.get("rpc_port") or 2882],
            "extra_cmd": extra}


_MIRROR_CACHE = {"ts": 0.0, "names": []}


def _bundle_names(params):
    """制包解析 5 个 rpm 名（filename/urls 各调用一次，5 分钟缓存避免重复列目录）。"""
    ver = params.get("version") or DEFAULT_VERSION
    now = time.time()
    if now - _MIRROR_CACHE["ts"] > 300 or not _MIRROR_CACHE["names"]:
        _MIRROR_CACHE["names"] = list_mirror()
        _MIRROR_CACHE["ts"] = now
    return {k: resolve_rpm(_MIRROR_CACHE["names"], k, ver) for k in RPM_PATTERNS}


BUNDLE = {
    "component": KEY,
    "downloads": [{
        "key": k, "label": f"获取 {k} rpm", "local_param": f"package_{k}",
        "filename": lambda p, k=k: _bundle_names(p)[k],
        "urls": lambda p, k=k: [MIRROR_BASE + _bundle_names(p)[k]],
    } for k in RPM_PATTERNS],
    "rpms": DEPS,
    "manifest": lambda p: {"oceanbase_version": p.get("version") or DEFAULT_VERSION},
    "name": lambda p, el: (f"oceanbase-offline-{p.get('version') or DEFAULT_VERSION}-el{el}-"
                           f"{datetime.now().strftime('%Y%m%d')}.tar.gz"),
}

SPEC = {
    "key": KEY, "name": "OceanBase", "badge": "OB",
    "desc": "分布式数据库 · 单机 · MySQL 租户兼容（蚂蚁开源）",
    "modes": MODES,
    "form": FORM,
    "bundle_form": BUNDLE_FORM,
    "build_config": build_config,
    "validate_params": _validate_params,
    "validate_overrides": lambda mode, ov: common.validate_overrides(SPEC, mode, ov),
    "validate_package": validate_package,
    "conf_rules": CONF_RULES,
    "preview": preview,
    "status": query_status,
    "run_deploy": lambda mode, config, ctx: runner.run_deploy(SPEC, mode, config, ctx),
    "run_teardown": lambda config, ctx: runner.run_teardown(SPEC, config, ctx),
    "run_bundle": lambda params, ctx: bundle_generic.run_bundle(BUNDLE, params, ctx),
    "teardown": teardown,
    "log_dirs": lambda c: [c.get("home_path", "/opt/oceanbase/observer") + "/log"],
    "offline_prepare": lambda config, ctx: bundle_generic.prepare_hosts(
        config, ctx, KEY, "command -v mysqldump >/dev/null 2>&1"),
}


def register():
    from .. import registry
    registry.register(SPEC)