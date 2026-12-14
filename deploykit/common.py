# -*- coding: utf-8 -*-
"""通用部署公共能力：新组件只依赖本模块与 pgdeploy.context（事件流）。

SSH 复用已验证的 pg_impl.SSHClient；日志清理沿用 PG 已实测的
「保留 30 天 / 总量 5GB」策略，unit 名参数化为 <组件>-log-clean。
"""
import os
import re
import shlex
import urllib.error
import urllib.request

from pgdeploy import context as _ctx
from pgdeploy.pg_impl import SSHClient  # noqa: F401  复用已验证的 SSH 封装

LOG_KEEP_DAYS = 30
LOG_MAX_GB = 5


# ============================================================
# SSH / 远程执行
# ============================================================
def ssh_for(config, host):
    """按逐机凭据表建立 SSH 连接；失败返回 None。"""
    cred = config.get("_HOST_CREDS", {}).get(host, {})
    ssh = SSHClient(host, cred.get("user", config.get("ssh_user", "root")),
                    cred.get("pass", config.get("ssh_pass", "")),
                    port=cred.get("port", config.get("ssh_port", 22)))
    if not ssh.connect():
        return None
    return ssh


def run_cmds(ssh, cmds, timeout=None):
    """顺序执行命令，任一失败立即返回 (False, 错误摘要)。"""
    for cmd in cmds:
        code, out, err = ssh.exec_cmd(cmd, print_output=False, timeout=timeout)
        if code != 0:
            return False, (err or out or cmd)[-300:]
    return True, ""


def write_remote_file(ssh, path, content, eof="DKCONFEOF", owner=None, mode=None):
    """heredoc 写远程文件（定界符加引号防变量展开）。"""
    cmds = [f"mkdir -p {os.path.dirname(path)}",
            f"cat > {path} << '{eof}'\n{content}\n{eof}"]
    if owner:
        cmds.append(f"chown {owner} {path}")
    if mode:
        cmds.append(f"chmod {mode} {path}")
    return run_cmds(ssh, cmds)


def install_systemd_unit(ssh, name, content, enable=True):
    """安装 systemd unit 并 daemon-reload；enable=True 时 enable --now。"""
    cmds = [f"cat > /usr/lib/systemd/system/{name}.service << 'DKUNITEOF'\n{content}\nDKUNITEOF",
            "systemctl daemon-reload"]
    if enable:
        cmds.append(f"systemctl enable --now {name}.service")
    return run_cmds(ssh, cmds)


def ensure_user(ssh, user, password=None):
    """创建系统运行用户（已存在则跳过）；可选设置密码。"""
    cmds = [f"id -u {user} >/dev/null 2>&1 || useradd -r -m -s /bin/bash {user}"]
    if password:
        cmds.append(f"echo {shlex.quote(user + ':' + password)} | chpasswd")
    return run_cmds(ssh, cmds)


def install_deps(ssh, pkgs, timeout=900):
    """在线安装 RPM 依赖（dnf）。"""
    return run_cmds(ssh, [f"dnf install -y {pkgs}"], timeout=timeout)


def download(ssh, url, dest, timeout=1800):
    """目标机在线下载发行包。"""
    return run_cmds(ssh, [f"wget -q --tries=3 --timeout=120 -O {dest} {shlex.quote(url)}",
                          f"test -s {dest}"], timeout=timeout)


def firewall_open(ssh, ports, udp=()):
    """firewalld 运行时开放端口（未运行则跳过）；udp 可选（如 flannel vxlan 8472）。"""
    code, _, _ = ssh.exec_cmd("systemctl is-active firewalld", print_output=False)
    if code != 0:
        return True, ""
    adds = " ".join(f"--add-port={p}/tcp" for p in ports)
    if udp:
        adds += " " + " ".join(f"--add-port={p}/udp" for p in udp)
    return run_cmds(ssh, [f"firewall-cmd --permanent {adds}", "firewall-cmd --reload"])


def wait_port(ssh, port, tries=30, interval=2):
    """等待端口监听（服务启动验证）。"""
    for _ in range(tries):
        _ctx.check_cancel()
        code, _, _ = ssh.exec_cmd(f"ss -lnt | grep -q ':{port} '", print_output=False)
        if code == 0:
            return True
        ssh.exec_cmd(f"sleep {interval}", print_output=False)
    return False


def probe_http(url, timeout=5):
    """控制端 HTTP 探测（禁系统代理，内网直连）；返回 (状态码, body文本)。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        r = opener.open(url, timeout=timeout)
    except urllib.error.HTTPError as e:
        r = e
    except Exception:
        return 0, ""
    with r:
        return r.status, r.read().decode("utf-8", "ignore")


# ============================================================
# 日志清理：保留 30 天、总量上限 5GB（与 PG 同一套已实测策略）
# ============================================================
def setup_log_cleanup(ssh, comp, log_dirs, script_dir, exts=("log", "csv", "out")):
    """安装 <comp>-log-clean 脚本与 systemd timer（每日 03:10）。"""
    script = f"{script_dir}/{comp}_log_clean.sh"
    unit = f"{comp}-log-clean"
    max_mb = LOG_MAX_GB * 1024
    name_filter = " -o ".join(f"-name '*.{e}'" for e in exts)
    globs = " ".join(f'"$LOG_DIR"/*.{e}' for e in exts)
    dirs = " ".join(shlex.quote(d) for d in log_dirs)
    # 先删超期文件；仍超容量则从最旧删起，始终保留最新一个（当前正在写入的日志）
    clean_script = f"""#!/bin/bash
# {comp} 日志清理：保留 {LOG_KEEP_DAYS} 天，总量上限 {LOG_MAX_GB}GB（由 {unit}.timer 每日调度）
KEEP_DAYS={LOG_KEEP_DAYS}
MAX_MB={max_mb}
for LOG_DIR in {dirs}; do
    [ -d "$LOG_DIR" ] || continue
    find "$LOG_DIR" -maxdepth 1 -type f \\( {name_filter} \\) -mtime +$KEEP_DAYS -delete
    total=$(du -sm "$LOG_DIR" 2>/dev/null | awk '{{print $1}}')
    if [ "${{total:-0}}" -gt "$MAX_MB" ]; then
        ls -1tr {globs} 2>/dev/null | head -n -1 | while read -r f; do
            total=$(du -sm "$LOG_DIR" 2>/dev/null | awk '{{print $1}}')
            [ "${{total:-0}}" -le "$MAX_MB" ] && break
            rm -f "$f"
        done
    fi
done
"""
    service = f"""[Unit]
Description={comp} log cleanup (keep {LOG_KEEP_DAYS} days, max {LOG_MAX_GB}GB)

[Service]
Type=oneshot
ExecStart=/bin/bash {script}
"""
    timer = f"""[Unit]
Description=Daily {comp} log cleanup

[Timer]
OnCalendar=*-*-* 03:10:00
Persistent=true

[Install]
WantedBy=timers.target
"""
    cmds = [
        f"mkdir -p {script_dir}",
        f"cat > {script} << 'DKCLEANEOF'\n{clean_script}DKCLEANEOF",
        f"chmod +x {script}",
        f"cat > /usr/lib/systemd/system/{unit}.service << 'DKCLEANEOF'\n{service}DKCLEANEOF",
        f"cat > /usr/lib/systemd/system/{unit}.timer << 'DKCLEANEOF'\n{timer}DKCLEANEOF",
        "systemctl daemon-reload",
        f"systemctl enable --now {unit}.timer",
        f"systemctl start {unit}.service",
    ]
    return run_cmds(ssh, cmds)


# ============================================================
# 参数构建与校验（表单 schema 驱动）
# ============================================================
def base_config(spec, mode, params):
    """按组件 schema 合并默认值构建 config（小写键，与表单 key 一致）。

    标准键：hosts/master_ip/slave_ips/node_ips/node_names（按模式 role）、
    ssh_user/ssh_pass/ssh_port、_MODE/_COMPONENT/_HOST_CREDS/_OFFLINE/
    _OFFLINE_BUNDLE/CONF_OVERRIDES。组件可在自己的 build_config 中追加派生键。
    """
    if mode not in spec["modes"]:
        raise ValueError(f"未知部署模式: {mode}")
    mspec = spec["modes"][mode]
    hosts = params.get("hosts") or []
    if not hosts:
        raise ValueError("未填写目标机器")
    for h in hosts:
        if not h.get("ip"):
            raise ValueError("存在未填写 IP 的机器")
        if not h.get("ssh_user") or not h.get("ssh_pass"):
            raise ValueError(f"{h['ip']} 未填写 SSH 用户名或密码")
    hc = mspec["hosts"]
    if not hc["min"] <= len(hosts) <= hc["max"]:
        rng = f"{hc['min']} 台" if hc["min"] == hc["max"] else f"{hc['min']}~{hc['max']} 台"
        raise ValueError(f"{mspec['label']}需要 {rng}机器")

    config = {}
    for f in spec.get("form", []):
        v = params.get(f["key"])
        if v is None or v == "":
            v = f.get("default", "")
        if f.get("type") == "number":
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise ValueError(f"{f['label']}应为整数")
        config[f["key"]] = v

    config["_MODE"] = mode
    config["_COMPONENT"] = spec["key"]
    config["hosts"] = [h["ip"] for h in hosts]
    role = mspec.get("role", "single")
    if role == "master_slave":
        config["master_ip"] = hosts[0]["ip"]
        config["slave_ips"] = [h["ip"] for h in hosts[1:]]
    elif role == "node":
        config["node_ips"] = [h["ip"] for h in hosts]
        config["node_names"] = [h.get("node_name") or f"node{i}"
                                for i, h in enumerate(hosts, 1)]
    else:
        config["master_ip"] = hosts[0]["ip"]
    config["ssh_user"] = hosts[0].get("ssh_user", "root")
    config["ssh_pass"] = hosts[0].get("ssh_pass", "")
    config["ssh_port"] = int(hosts[0].get("ssh_port") or 22)
    config["_HOST_CREDS"] = {h["ip"]: {"user": h.get("ssh_user", "root"),
                                       "pass": h.get("ssh_pass", ""),
                                       "port": int(h.get("ssh_port") or 22)}
                             for h in hosts}
    config["_OFFLINE"] = bool(params.get("offline_bundle"))
    config["_OFFLINE_BUNDLE"] = params.get("offline_bundle") or ""
    config["CONF_OVERRIDES"] = params.get("conf_overrides") or {}
    return config


def visible_fields(spec, mode, offline, params=None):
    """当前模式下可见的表单字段（show_if/show_if_param/online_only/offline_only 过滤）。

    show_if_param: {参数key: [允许值]}，按其它表单字段的当前值条件显隐；
    参数缺省时回退该字段表单默认值（与前端 visibleFields 同一语义）。
    """
    out = []
    for f in spec.get("form", []):
        if f.get("show_if") and mode not in f["show_if"]:
            continue
        sip = f.get("show_if_param")
        if sip:
            p = dict(params or {})
            for k in sip:
                if p.get(k) in (None, ""):
                    p[k] = next((x.get("default", "") for x in spec.get("form", [])
                                 if x["key"] == k), "")
            if not all(str(p.get(k)) in vals for k, vals in sip.items()):
                continue
        if offline and f.get("online_only"):
            continue
        if not offline and f.get("offline_only"):
            continue
        out.append(f)
    return out


def validate_params(spec, mode, params):
    """schema 必填/长度/端口范围校验，返回 (ok, msg)。"""
    offline = bool(params.get("offline_bundle"))
    for f in visible_fields(spec, mode, offline, params):
        v = params.get(f["key"])
        if v is None or v == "":
            v = f.get("default", "")
        if f.get("required") and (v is None or str(v).strip() == ""):
            return False, f"{f.get('short') or f['label']}未填写"
        if f.get("min_len") and len(str(v)) < f["min_len"]:
            return False, f"{f.get('short') or f['label']}长度不能少于 {f['min_len']} 位"
        if f.get("type") == "number" and f.get("port") and v not in (None, "") and not 1 <= int(v) <= 65535:
            return False, f"{f['label']}应在 1~65535 之间"
    return True, ""


def validate_overrides(spec, mode, overrides):
    """按组件 conf_rules 校验编辑段：未声明/只读段拒绝，定界符拦截，行格式校验。"""
    if not overrides:
        return True, ""
    rules = spec.get("conf_rules") or {}
    for key, content in overrides.items():
        rule = rules.get(key)
        if rule is None:
            return False, f"未知配置段: {key}"
        if rule.get("readonly"):
            return False, f"配置段 {key} 由引擎按表单参数自动生成，不支持编辑"
        if rule.get("modes") and mode not in rule["modes"]:
            return False, f"配置段 {key} 不适用于当前模式"
        eof = rule.get("eof")
        if eof and eof in content:
            return False, f"配置段 {key} 含非法标记 {eof}"
        validator = rule.get("validator")
        if validator:
            ok, msg = validator(content)
            if not ok:
                return False, msg
    return True, ""


def lines_validator(pattern, desc):
    """行格式校验器工厂：跳过空行与 # 注释，其余行须匹配正则。"""
    def check(content):
        for i, ln in enumerate(content.splitlines(), 1):
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            if not re.match(pattern, s):
                return False, f"第 {i} 行格式非法（{desc}）: {s[:60]}"
        return True, ""
    return check


def validate_package_file(config, key, label):
    """在线模式安装包存在性校验。"""
    pkg = config.get(key, "")
    if not pkg or not os.path.exists(pkg):
        return False, f"{label}不存在: {pkg or '(未填写)'}"
    return True, ""


# ============================================================
# 通用卸载（声明式：units/dirs/users/ports/files/extra_cmd）
# ============================================================
def _teardown_cmd(comp, td):
    units = list(td.get("units", []))
    clean = f"{comp}-log-clean"
    lines = ["set -u"]
    if td.get("pre_cmd"):
        lines.append(td["pre_cmd"])
    for u in units:
        lines.append(f"systemctl stop {u}.service >/dev/null 2>&1 || true")
        lines.append(f"systemctl disable {u}.service >/dev/null 2>&1 || true")
    lines.append(f"systemctl stop {clean}.timer >/dev/null 2>&1 || true")
    lines.append(f"systemctl disable {clean}.timer >/dev/null 2>&1 || true")
    lines.append("systemctl reset-failed >/dev/null 2>&1 || true")
    for u in td.get("users", []):
        lines.append(f"pkill -9 -u {u} >/dev/null 2>&1 || true")
    unit_files = [f"{u}.service" for u in units] + [f"{clean}.service", f"{clean}.timer"]
    for d in ("/usr/lib/systemd/system", "/etc/systemd/system"):
        lines.append("rm -f " + " ".join(f"{d}/{f}" for f in unit_files))
    lines.append("systemctl daemon-reload >/dev/null 2>&1 || true")
    if td.get("dirs"):
        lines.append("rm -rf " + " ".join(td["dirs"]))
    if td.get("files"):
        lines.append("rm -f " + " ".join(td["files"]))
    for u in td.get("users", []):
        lines.append(f"userdel -r {u} >/dev/null 2>&1 || true")
        lines.append(f"groupdel {u} >/dev/null 2>&1 || true")
    if td.get("extra_cmd"):
        lines.append(td["extra_cmd"])
    lines.append("echo TEARDOWN_DONE")
    return "\n".join(lines)


def _state_cmd(comp, td):
    units = list(td.get("units", []))
    lines = []
    for u in units:
        lines.append(f'a=$(systemctl is-active {u}.service 2>/dev/null); '
                     f'printf "unit %-12s active=%s\\n" {u} "${{a:-none}}"')
    lines.append(f'a=$(systemctl is-active {comp}-log-clean.timer 2>/dev/null); '
                 f'printf "unit %-12s active=%s\\n" {comp}-log-clean.timer "${{a:-none}}"')
    for u in td.get("users", []):
        lines.append(f'id {u} >/dev/null 2>&1 && echo "{u} user: 存在" || echo "{u} user: 无"')
    if td.get("dirs"):
        lines.append("ls -d " + " ".join(td["dirs"]) + ' 2>/dev/null || echo "目录: 无残留"')
    if td.get("ports"):
        pat = "|".join(str(p) for p in td["ports"])
        lines.append(f"ss -lntp 2>/dev/null | grep -E ':({pat}) ' || echo \"端口 {pat}: 未监听\"")
    return "\n".join(lines)


def teardown_hosts(config, ctx, td):
    """通用卸载：逐机清理 + 残留检查（结构与 pgdeploy.teardown 一致）。"""
    comp = config.get("_COMPONENT", "app")
    hosts = config.get("_TEARDOWN_HOSTS") or config.get("hosts") or []
    ok_all = True
    ctx.stage("clean", "停止服务并清理", 0)
    cmd = _teardown_cmd(comp, td)
    for h in hosts:
        ctx.host_status(h, "running", "清理中")
        ssh = ssh_for(config, h)
        if ssh is None:
            ctx.host_status(h, "failed", "SSH 连接失败")
            ok_all = False
            continue
        code, out, err = ssh.exec_cmd(cmd, print_output=False, timeout=300)
        ssh.close()
        done = "TEARDOWN_DONE" in out
        ctx.host_status(h, "ok" if done else "failed", out[-200:] if not done else "清理完成")
        ok_all = ok_all and done
    ctx.stage("check", "残留检查", 0)
    state = _state_cmd(comp, td)
    for h in hosts:
        ssh = ssh_for(config, h)
        if ssh:
            _, out, _ = ssh.exec_cmd(state, print_output=False)
            ssh.close()
            print(f"--- 残留检查 {h} ---\n{out}")
    ctx.stage("done", "卸载完成", 100)
    return ok_all