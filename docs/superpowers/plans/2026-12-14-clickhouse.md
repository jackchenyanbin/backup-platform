# ClickHouse 组件实施计划（单机 / 集群）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 平台新增 ClickHouse 组件：单机（1~8 台独立）+ 集群（3 节点 1 分片 3 副本 + 内置 keeper），在线/离线双链路真机闭环。

**Architecture:** 沿用组件插件范式（kafka 集群结构 + kubernetes rpm 路线）：Ali rpm 三件套安装，config.d/users.d 覆盖片段，rpm 自带 systemd unit；离线包 rpms 即本体（框架 rpms 字段扩展 callable）。

**Tech Stack:** Python 3 / paramiko（框架层 common/runner/bundle_generic）/ ClickHouse 25.8.33.6 LTS / clickhouse-keeper Raft。

**设计文档:** `docs/superpowers/specs/2026-12-14-clickhouse-design.md`（探测实证见 §2）

**铁律:** 不主动 git commit；aidbm/ 零改动；真机 .134/.135/.136（凭据 `store.get_params("495993f02c5e")`）；失败自行诊断修复重试；服务重启 `powershell -File .pgtest/tmp_restart_svc.ps1`。

---

## 文件结构

| 文件 | 动作 | 职责 |
|---|---|---|
| `deploykit/components/clickhouse.py` | 新建 | 组件全部逻辑（~470 行） |
| `deploykit/__init__.py` | 修改 | register_all 追加 clickhouse |
| `deploykit/bundle_generic.py` | 修改 | make_bundle 支持 rpms callable（2 行） |
| `.pgtest/check_clickhouse.py` | 新建 | 静态 API/引擎套件 |
| `pgdeploy/__init__.py` / `server/static/index.html` / `README.md` | 修改 | 收尾 3.10.0 |

---

### Task 1: 框架扩展 + 静态套件先行

**Files:**
- Modify: `deploykit/bundle_generic.py`（make_bundle 内 rpms 解析）
- Test: `.pgtest/check_clickhouse.py`

- [x] **Step 1: 框架 rpms callable 支持**

`make_bundle` 中（约 L103-106）：

```python
        ctx.stage("rpms", "辅助机收集 RPM 依赖闭包", 0)
        rs = bspec.get("repo_setup")
        pkgs = bspec["rpms"](params) if callable(bspec["rpms"]) else bspec["rpms"]
        rpms_path, el = collect_rpms(helper, pkgs, work, ctx,
                                     repo_setup=rs(params) if callable(rs) else rs)
```

- [x] **Step 2: 写静态套件（先 FAIL）**

`.pgtest/check_clickhouse.py` 完整内容：

```python
# -*- coding: utf-8 -*-
"""ClickHouse 组件 API 校验：meta/预览/提交校验/引擎侧构建（不发起真实部署）。"""
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:8765"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

from merge_http import req  # 合并平台：/deploy 前缀 + 登录 cookie

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -> {detail}"))
    if not cond:
        fails.append(name)


def hosts(n):
    return [{"ip": f"192.168.100.{i}", "ssh_user": "root", "ssh_pass": "x"}
            for i in range(134, 134 + n)]


host1 = hosts(1)
P = {"ck_pass": "Ck@123456"}

# 1. meta
code, r = req("/api/meta")
comps = {c["key"]: c for c in r.get("components", [])}
ck = comps.get("clickhouse", {})
check("meta 含 clickhouse", code == 200 and "clickhouse" in comps, str(r)[:200])
check("单机+集群两模式", list(ck.get("modes", {})) == ["single", "cluster"])
check("单机 1~8 台", ck.get("modes", {}).get("single", {}).get("hosts") == {"min": 1, "max": 8})
check("集群固定 3 台", ck.get("modes", {}).get("cluster", {}).get("hosts") == {"min": 3, "max": 3}
      and ck["modes"]["cluster"]["role"] == "node")
check("表单 6 字段", len(ck.get("form", [])) == 6, str(len(ck.get("form", []))))
check("支持离线包制作", ck.get("has_bundle") is True and len(ck.get("bundle_form", [])) == 1)
check("既有组件不受影响", list(comps.get("kafka", {}).get("modes", {})) == ["single", "cluster"]
      and list(comps.get("kubernetes", {}).get("modes", {})) == ["kubeadm", "kubeadm_ha"])

# 2. 单机预览
code, r = req("/api/config-preview", {"component": "clickhouse", "mode": "single",
                                      "params": {"hosts": host1, **P}})
files = {f["key"]: f for f in r.get("files", [])}
conf = files.get("ck_conf", {}).get("content", "")
check("单机预览 200 两文件", code == 200 and set(files) == {"ck_conf", "ck_users"}, str(r)[:200])
check("默认 conf 含监听/端口", "<listen_host>0.0.0.0</listen_host>" in conf
      and "<http_port>8123</http_port>" in conf and "<tcp_port>9000</tcp_port>" in conf, conf[:300])
check("单机无 keeper/集群段", "<keeper_server>" not in conf and "<remote_servers>" not in conf)
check("users 片段含密码与网络", "Ck@123456" in files.get("ck_users", {}).get("content", "")
      and "<ip>::/0</ip>" in files["ck_users"]["content"])
check("users 只读", files["ck_users"].get("readonly") is True)

# 3. 集群预览
code, r = req("/api/config-preview", {"component": "clickhouse", "mode": "cluster",
                                      "params": {"hosts": hosts(3), **P}})
files = {f["key"]: f for f in r.get("files", [])}
conf = files.get("ck_cluster_conf", {}).get("content", "")
check("集群预览 200", code == 200 and set(files) == {"ck_cluster_conf", "ck_users"}, str(r)[:200])
check("集群 conf 只读", files["ck_cluster_conf"].get("readonly") is True)
check("keeper server_id/raft 3 节点", "<server_id>1</server_id>" in conf
      and conf.count("<port>9234</port>") == 3, conf[:400])
check("zookeeper 3 节点 9181", conf.count("<port>9181</port>") == 3)
check("1 分片 3 副本", conf.count("<user>default</user>") == 3
      and "<internal_replication>true</internal_replication>" in conf)
check("macros node1", "<shard>01</shard>" in conf and "<replica>node1</replica>" in conf)
check("distributed_ddl 路径", "/clickhouse/task_queue/ddl" in conf)

# 4. 端口联动 + override 回显
code, r = req("/api/config-preview", {"component": "clickhouse", "mode": "single",
                                      "params": {"hosts": host1, "port": 8125, "tcp_port": 9005, **P}})
check("端口改动反映到预览", "<http_port>8125</http_port>" in r["files"][0]["content"]
      and "<tcp_port>9005</tcp_port>" in r["files"][0]["content"])
edited = "<clickhouse>\n  <http_port>8123</http_port>\n  <tcp_port>9000</tcp_port>\n  <max_connections>8192</max_connections>\n</clickhouse>\n"
code, r = req("/api/config-preview", {"component": "clickhouse", "mode": "single",
                                      "params": {"hosts": host1, **P,
                                                 "conf_overrides": {"ck_conf": edited}}})
check("override 预览回显", r["files"][0]["content"] == edited, str(r)[:200])

# 5. 非法请求 400
bad_cases = [
    ({"component": "clickhouse", "mode": "ha", "params": {"hosts": host1, **P}}, "无 HA 模式"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": hosts(9), **P}}, "单机超 8 台"),
    ({"component": "clickhouse", "mode": "cluster", "params": {"hosts": hosts(2), **P}}, "集群仅 2 台"),
    ({"component": "clickhouse", "mode": "cluster", "params": {"hosts": hosts(4), **P}}, "集群超 3 台"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": [], **P}}, "未填机器"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": host1}}, "缺密码"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": host1, "ck_pass": "123"}}, "密码过短"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": host1, "version": "25.8", **P}}, "版本非四段"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": host1, "port": 70000, **P}}, "端口越界"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": host1, "offline_bundle": "Z:/no.tar.gz", **P}}, "离线包不存在"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": host1, **P, "conf_overrides": {"unknown": "x"}}}, "未知配置段"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": host1, **P, "conf_overrides": {"ck_conf": edited + "CKEOF"}}}, "EOF 注入"),
    ({"component": "clickhouse", "mode": "single", "params": {"hosts": host1, **P, "conf_overrides": {"ck_conf": "<x/>"}}}, "缺 clickhouse 根"),
    ({"component": "clickhouse", "mode": "cluster", "params": {"hosts": hosts(3), **P, "conf_overrides": {"ck_cluster_conf": edited}}}, "集群段只读"),
]
for body, name in bad_cases:
    code, r = req("/api/deploy", body)
    check(f"非法请求拒绝({name})", code == 400, f"{code} {str(r)[:150]}")

# 6. 引擎侧
sys.path.insert(0, ".")
from deploykit.components import clickhouse as ckmod
from deploykit import common, bundle_generic

cfg = ckmod.build_config("single", {"hosts": host1, "port": 8125, **P})
check("build_config 派生键", cfg["master_ip"] == "192.168.100.134"
      and cfg["rd"] == "/soft/clickhouse_offline"
      and cfg["repo_url"] == ckmod.DEFAULT_REPO, str(cfg.get("repo_url")))
forced = ckmod._force_host_keys(edited, dict(cfg, port=8125, tcp_port=9005), "192.168.100.135")
check("主机键强制重写", "<http_port>8125</http_port>" in forced and "<tcp_port>9005</tcp_port>" in forced
      and "<interserver_http_host>192.168.100.135</interserver_http_host>" in forced, forced[:300])
check("编辑其余键保留", "<max_connections>8192</max_connections>" in forced)
ok, msg = common.validate_overrides(ckmod.SPEC, "single", {"ck_conf": edited})
check("合法 override 通过", ok, msg)
ok, msg = ckmod._validate_params("single", {"hosts": host1, **P})
check("合法参数通过", ok, msg)
ok, msg = ckmod._validate_params("cluster", {"hosts": hosts(3), **P})
check("集群 3 台合法", ok, msg)
cl = ckmod.build_config("cluster", {"hosts": hosts(3), **P})
c2 = ckmod.render_custom(cl, 2, "192.168.100.135")
check("集群逐台派生", "<server_id>2</server_id>" in c2 and "<replica>node2</replica>" in c2
      and "<interserver_http_host>192.168.100.135</interserver_http_host>" in c2)
check("密码 XML 转义", "&amp;" in ckmod.render_users({"ck_pass": "a&b<c>"}))

# 7. 卸载规格
td = ckmod.teardown({})
check("默认卸载规格", td["units"] == ["clickhouse-server"] and "/var/lib/clickhouse" in td["dirs"]
      and "/soft/clickhouse_offline" in td["dirs"] and td["users"] == ["clickhouse"]
      and td["ports"] == [8123, 9000, 9009, 9181, 9234], str(td))
check("卸载含 dnf remove", "dnf remove -y clickhouse-server" in td["extra_cmd"])
td = ckmod.teardown({"port": 8125, "tcp_port": 9005})
check("自定义端口卸载", td["ports"] == [8125, 9005, 9009, 9181, 9234])

# 8. 离线包规格
check("BUNDLE rpms callable", callable(ckmod.BUNDLE["rpms"]))
rpms = ckmod.BUNDLE["rpms"]({"version": "25.8.33.6"})
check("rpms NEVRA 锁版本锁 arch", rpms ==
      "clickhouse-server-25.8.33.6-1.$(uname -m) clickhouse-client-25.8.33.6-1.$(uname -m) "
      "clickhouse-common-static-25.8.33.6-1.$(uname -m)", rpms)
rs = ckmod.BUNDLE["repo_setup"]({})[0]
check("repo_setup heredoc 换行", "\nDKCKEOF" in rs and "mirrors.aliyun.com/clickhouse" in rs)
ok, result = bundle_generic.make_bundle(ckmod.BUNDLE, {}, None)
check("缺辅助机拒绝制作", not ok and "辅助机" in result, str(result))
try:
    bundle_generic.extract("Z:/not/exist.tar.gz", "clickhouse")
    check("不存在离线包报错", False, "未抛异常")
except FileNotFoundError:
    check("不存在离线包报错", True)

# 9. 状态结构（SSH 不可达降级）
st = ckmod.query_status({"hosts": ["127.0.0.1"], "_HOST_CREDS": {"127.0.0.1": {"user": "root", "pass": "x", "port": 2}}})
check("状态结构完整", st["component"] == "clickhouse" and st["nodes"][0]["state"] == "stopped"
      and st["sections"] and "kv" in st["sections"][0], str(st)[:200])

# 10. 校验失败未创建任务
code, r = req("/api/tasks")
check("校验失败未创建任务", code == 200 and not r.get("running"), str(r)[:150])

print("\n" + ("全部通过" if not fails else f"失败 {len(fails)} 项: {fails}"))
sys.exit(1 if fails else 0)
```

- [x] **Step 3: 运行确认 FAIL**

Run: `python .pgtest/check_clickhouse.py`
Expected: meta 起大面积 FAIL（组件未注册）。

---

### Task 2: clickhouse 模块实现 + 注册

**Files:**
- Create: `deploykit/components/clickhouse.py`
- Modify: `deploykit/__init__.py`（register_all 末尾追加）

- [x] **Step 1: 模块完整实现**

`deploykit/components/clickhouse.py` 完整内容：

```python
# -*- coding: utf-8 -*-
"""ClickHouse 组件：单机（1~8 台独立实例）/ 集群（3 节点 1 分片 3 副本 + 内置 keeper），rpm 安装。

- Ali 镜像 rpm 三件套（server/client/common-static，静态构建零外部依赖），rpm 自带 systemd unit
- 集群免 ZooKeeper：每节点内置 clickhouse-keeper（Raft），ReplicatedMergeTree 3 副本
- 配置为 config.d/users.d 覆盖片段：单机 dk-custom.xml 可编辑（端口/身份键按主机强制重写），
  集群片段逐台派生（只读），用户片段只读
仅依赖框架层（common/runner/bundle_generic）与 pgdeploy.context 事件流。
"""
import re
import shlex
from datetime import datetime
from xml.sax.saxutils import escape

from pgdeploy import context

from .. import common, runner, bundle_generic

KEY = "clickhouse"
RUN_USER = "clickhouse"
DEFAULT_VERSION = "25.8.33.6"
DEFAULT_REPO = "https://mirrors.aliyun.com/clickhouse/rpm/stable/"
REPO_FILE = "/etc/yum.repos.d/dk-clickhouse.repo"
CONF_DIR = "/etc/clickhouse-server"
DATA_DIR = "/var/lib/clickhouse"
LOG_DIR = "/var/log/clickhouse-server"
INTER_PORT = 9009
KEEPER_PORT = 9181
RAFT_PORT = 9234
CLUSTER_NAME = "dk_cluster"
TOOL_CHECK = "command -v clickhouse-server && command -v clickhouse-client"

FORM = [
    {"key": "version", "label": "ClickHouse 版本", "type": "text", "default": DEFAULT_VERSION,
     "placeholder": DEFAULT_VERSION, "watch": True, "summary": True,
     "hint": "四段版本（如 25.8.33.6，LTS）；Ali 镜像提供全部 stable 版本"},
    {"key": "port", "label": "HTTP 端口", "type": "number", "default": 8123,
     "watch": True, "summary": True, "port": True},
    {"key": "tcp_port", "label": "Native TCP 端口", "type": "number", "default": 9000,
     "watch": True, "summary": True, "port": True},
    {"key": "ck_pass", "label": "default 用户密码", "short": "访问密码",
     "type": "password", "required": True, "min_len": 6, "watch": True,
     "placeholder": "至少 6 位"},
    {"key": "repo_url", "label": "yum 源 baseurl 覆盖（可选，填写则优先使用）",
     "short": "源地址覆盖", "type": "text", "online_only": True, "wide": True,
     "placeholder": DEFAULT_REPO},
    {"key": "offline_bundle", "label": "离线包路径（控制端）", "short": "离线包路径",
     "type": "text", "required": True, "offline_only": True, "wide": True,
     "placeholder": "data/bundles/clickhouse-offline-....tar.gz", "bundle_pick": True},
]

BUNDLE_FORM = [
    {"key": "version", "label": "ClickHouse 版本", "type": "text", "default": DEFAULT_VERSION},
]

STAGE_WEIGHTS = {"deps": 10, "pkg": 40, "conf": 15, "service": 20, "verify": 15}

MODES = {
    "single": {
        "label": "单机部署", "desc": "rpm 安装 clickhouse-server，systemd 托管；多台则逐机独立部署",
        "hosts": {"min": 1, "max": 8}, "role": "single",
        "hint": "填写 1~8 台，每台部署独立单机实例", "add_label": "+ 添加机器",
        "stage_weights": STAGE_WEIGHTS,
    },
    "cluster": {
        "label": "集群部署", "desc": "3 节点 1 分片 3 副本（ReplicatedMergeTree）+ 内置 clickhouse-keeper",
        "hosts": {"min": 3, "max": 3}, "role": "node",
        "hint": "固定 3 台组成集群（免 ZooKeeper，keeper Raft 选主）", "add_label": "+ 添加节点",
        "stage_weights": {"hosts": 85, "verify": 15},
    },
}


def render_repo(config):
    return f"""[dk-clickhouse]
name=ClickHouse (aliyun mirror)
baseurl={config.get("repo_url") or DEFAULT_REPO}
enabled=1
gpgcheck=0
"""


def build_config(mode, params):
    config = common.base_config(SPEC, mode, params)
    config["repo_url"] = str(config.get("repo_url") or DEFAULT_REPO).rstrip("/") + "/"
    config["rd"] = bundle_generic.remote_dir(KEY)
    return config


def _validate_params(mode, params):
    ok, msg = common.validate_params(SPEC, mode, params)
    if not ok:
        return ok, msg
    ver = str(params.get("version") or DEFAULT_VERSION)
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", ver):
        return False, "版本格式应为四段 x.y.z.w（如 25.8.33.6）"
    return True, ""


# ---------------- 配置渲染 ----------------

def render_custom(config, node_id=1, ip=None):
    """渲染完整 config.d/dk-custom.xml（部署与预览同一来源）；集群逐台派生。"""
    ip = ip or config.get("master_ip") or (config.get("hosts") or ["127.0.0.1"])[0]
    cluster = config.get("_MODE") == "cluster"
    lines = ["<!-- 由 deploykit 生成 · ClickHouse "
             + ("集群（1 分片 3 副本 + keeper）" if cluster else "单机") + " -->",
             "<clickhouse>",
             "  <listen_host>0.0.0.0</listen_host>",
             f"  <http_port>{config['port']}</http_port>",
             f"  <tcp_port>{config['tcp_port']}</tcp_port>",
             f"  <interserver_http_port>{INTER_PORT}</interserver_http_port>",
             f"  <interserver_http_host>{ip}</interserver_http_host>"]
    if cluster:
        hosts = config.get("hosts") or []
        lines += [
            "  <keeper_server>",
            f"    <tcp_port>{KEEPER_PORT}</tcp_port>",
            f"    <server_id>{node_id}</server_id>",
            f"    <log_storage_path>{DATA_DIR}/coordination/log</log_storage_path>",
            f"    <snapshot_storage_path>{DATA_DIR}/coordination/snapshots</snapshot_storage_path>",
            "    <four_letter_word_white_list>*</four_letter_word_white_list>",
            "    <coordination_settings>",
            "      <operation_timeout_ms>10000</operation_timeout_ms>",
            "      <session_timeout_ms>30000</session_timeout_ms>",
            "      <raft_logs_level>warning</raft_logs_level>",
            "    </coordination_settings>",
            "    <raft_configuration>",
        ]
        for i, h in enumerate(hosts, 1):
            lines += ["      <server>", f"        <id>{i}</id>",
                      f"        <hostname>{h}</hostname>",
                      f"        <port>{RAFT_PORT}</port>", "      </server>"]
        lines += ["    </raft_configuration>", "  </keeper_server>", "  <zookeeper>"]
        for h in hosts:
            lines += ["    <node>", f"      <host>{h}</host>",
                      f"      <port>{KEEPER_PORT}</port>", "    </node>"]
        lines += ["  </zookeeper>", "  <remote_servers>", f"    <{CLUSTER_NAME}>",
                  "      <shard>",
                  "        <internal_replication>true</internal_replication>"]
        for h in hosts:
            lines += ["        <replica>", f"          <host>{h}</host>",
                      f"          <port>{config['tcp_port']}</port>",
                      "          <user>default</user>",
                      f"          <password>{escape(str(config['ck_pass']))}</password>",
                      "        </replica>"]
        lines += ["      </shard>", f"    </{CLUSTER_NAME}>", "  </remote_servers>",
                  "  <macros>", "    <shard>01</shard>",
                  f"    <replica>node{node_id}</replica>", "  </macros>",
                  "  <distributed_ddl>",
                  "    <path>/clickhouse/task_queue/ddl</path>",
                  "  </distributed_ddl>"]
    lines += ["</clickhouse>"]
    return "\n".join(lines) + "\n"


def render_users(config):
    """users.d/dk-user.xml：default 用户密码/网络（表单驱动，只读）。"""
    return ("<clickhouse>\n  <users>\n    <default>\n"
            f"      <password>{escape(str(config['ck_pass']))}</password>\n"
            "      <networks><ip>::/0</ip></networks>\n"
            "      <profile>default</profile>\n      <quota>default</quota>\n"
            "      <access_management>1</access_management>\n"
            "    </default>\n  </users>\n</clickhouse>\n")


def _force_host_keys(content, config, ip):
    """按主机强制重写端口/身份键（编辑内容亦不破坏表单联动）。"""
    repl = {"http_port": str(config["port"]), "tcp_port": str(config["tcp_port"]),
            "interserver_http_host": ip}
    for tag, val in repl.items():
        pat = re.compile(rf"<{tag}>[^<]*</{tag}>")
        if pat.search(content):
            content = pat.sub(f"<{tag}>{val}</{tag}>", content)
        else:
            content = content.replace("</clickhouse>",
                                      f"  <{tag}>{val}</{tag}>\n</clickhouse>")
    return content


def _conf_validator(content):
    if "<clickhouse>" not in content or "</clickhouse>" not in content:
        return False, "配置须为 <clickhouse>...</clickhouse> XML 片段"
    return True, ""


CONF_RULES = {
    "ck_conf": {"eof": "CKEOF", "validator": _conf_validator, "modes": ["single"]},
    "ck_cluster_conf": {"eof": "CKEOF", "readonly": True, "modes": ["cluster"]},
    "ck_users": {"eof": "CKEOF", "readonly": True},
}


def preview(config, mode):
    files = []
    if mode == "cluster":
        files.append({"key": "ck_cluster_conf",
                      "name": "config.d/dk-custom.xml（node1 视角·只读）",
                      "content": render_custom(config, 1, (config.get("hosts") or ["127.0.0.1"])[0]),
                      "readonly": True,
                      "note": "逐台派生 server_id / macros.replica / interserver_http_host；"
                              "keeper 与副本拓扑按节点列表自动生成"})
    else:
        content = config["CONF_OVERRIDES"].get("ck_conf") or render_custom(config)
        files.append({"key": "ck_conf", "name": "config.d/dk-custom.xml",
                      "content": content,
                      "note": "部署时整文件写入；http_port / tcp_port / interserver_http_host "
                              "由引擎按各主机自动重写，其余配置按编辑内容生效"})
    files.append({"key": "ck_users", "name": "users.d/dk-user.xml（只读）",
                  "content": render_users(config), "readonly": True,
                  "note": "default 用户密码/网络由表单参数生成，如需修改请回到上方参数表单"})
    return files


def _fail(msg):
    print(f"❌ {msg}")
    return False


def _cli(config, sql):
    return (f"clickhouse-client --host 127.0.0.1 --port {config['tcp_port']} "
            f"--password {shlex.quote(str(config['ck_pass']))} --query {shlex.quote(sql)}")


def _wait_query(ssh, config, sql, expect=None, tries=30, interval=2):
    """重试执行 SQL 直至成功（expect 非空时还须输出匹配）。"""
    out = ""
    for _ in range(tries):
        context.check_cancel()
        code, out, _ = ssh.exec_cmd(_cli(config, sql), print_output=False, timeout=60)
        if code == 0 and (expect is None or out.strip() == expect):
            return True, out.strip()
        ssh.exec_cmd(f"sleep {interval}", print_output=False)
    return False, (out or "").strip()


# ---------------- 部署 ----------------

def deploy_one(config, host=None, node_id=1, verify=True):
    """单台安装（单机实例 / 集群节点共用）；verify=False 留给集群统一验证。"""
    ctx = context.get_current()
    ip = host or config["master_ip"]
    ver = config["version"]
    ssh = common.ssh_for(config, ip)
    if ssh is None:
        return _fail(f"{ip} SSH 连接失败")
    try:
        ctx.stage("deps", "防火墙与系统检查", 0)
        ports = [config["port"], config["tcp_port"], INTER_PORT]
        if config.get("_MODE") == "cluster":
            ports += [KEEPER_PORT, RAFT_PORT]
        ok, msg = common.firewall_open(ssh, ports)
        if not ok:
            return _fail(f"防火墙开放端口失败: {msg}")

        ctx.stage("pkg", "安装 ClickHouse rpm", 0)
        if config.get("_OFFLINE"):
            # 三件套已由离线准备阶段从 RPM 闭包安装
            ok, msg = common.run_cmds(ssh, [TOOL_CHECK])
            if not ok:
                return _fail("离线 rpm 未就绪（clickhouse-server/client 校验失败）")
        else:
            ok, msg = common.write_remote_file(ssh, REPO_FILE, render_repo(config))
            if not ok:
                return _fail(f"写入 yum 源失败: {msg}")
            ok, msg = common.run_cmds(
                ssh, [f"dnf install -y clickhouse-server-{ver} clickhouse-client-{ver}"],
                timeout=1800)
            if not ok:
                return _fail(f"rpm 安装失败: {msg}")

        ctx.stage("conf", "写入配置", 0)
        if config.get("_MODE") == "cluster":
            content = render_custom(config, node_id, ip)
        else:
            content = config["CONF_OVERRIDES"].get("ck_conf") or render_custom(config, node_id, ip)
            content = _force_host_keys(content, config, ip)
        ok, msg = common.write_remote_file(ssh, f"{CONF_DIR}/config.d/dk-custom.xml",
                                          content, eof="CKEOF")
        if not ok:
            return _fail(f"写入 dk-custom.xml 失败: {msg}")
        ok, msg = common.write_remote_file(ssh, f"{CONF_DIR}/users.d/dk-user.xml",
                                          render_users(config), eof="CKEOF")
        if not ok:
            return _fail(f"写入 dk-user.xml 失败: {msg}")

        ctx.stage("service", "启动服务", 0)
        ok, msg = common.run_cmds(ssh, ["systemctl enable clickhouse-server",
                                        "systemctl restart clickhouse-server"], timeout=300)
        if not ok:
            return _fail(f"服务启动失败: {msg}")
        if not common.wait_port(ssh, config["tcp_port"], tries=60):
            return _fail(f"端口 {config['tcp_port']} 未监听")
        if not common.wait_port(ssh, config["port"], tries=60):
            return _fail(f"端口 {config['port']} 未监听")
        if not verify:
            print(f"ClickHouse 节点已启动: {ip}（等待集群统一验证）")
            return True

        ctx.stage("verify", "验证服务", 0)
        code, out, _ = ssh.exec_cmd(_cli(config, "SELECT version()"),
                                    print_output=False, timeout=60)
        if code != 0 or not out.strip():
            return _fail(f"SELECT version() 验证失败: {out.strip()[:120]}")
        print(f"✅ ClickHouse 部署成功: {ip}（版本 {out.strip()}）")
        return True
    finally:
        ssh.close()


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


def deploy_cluster(config):
    """集群入口：逐节点安装启动（keeper 随节点上线形成 quorum），统一验证副本同步。"""
    ctx = context.get_current()
    hosts = config.get("hosts") or []
    n = len(hosts)
    results = config.setdefault("_HOST_RESULTS", {})
    ctx.emit("stage", key="hosts", label=f"(1/{n}) {hosts[0]} 节点部署", percent=0)
    ctx.host_status(hosts[0], "running")
    ok = deploy_one(dict(config, master_ip=hosts[0]), node_id=1, verify=False)
    results[hosts[0]] = "ok" if ok else "failed"
    ctx.host_status(hosts[0], results[hosts[0]])
    if not ok:
        for s in hosts[1:]:
            results[s] = "failed"
            ctx.host_status(s, "failed", "首节点部署失败，跳过")
        return False
    ok_all = True
    for i, ip in enumerate(hosts[1:], 2):
        context.check_cancel()
        ctx.emit("stage", key="hosts", label=f"({i}/{n}) {ip} 节点部署",
                 percent=round((i - 1) / n * 100))
        ctx.host_status(ip, "running")
        ok = deploy_one(config, host=ip, node_id=i, verify=False)
        results[ip] = "ok" if ok else "failed"
        ctx.host_status(ip, results[ip])
        ok_all = ok_all and ok
    if not ok_all:
        return False

    ctx.stage("verify", "验证 keeper quorum 与副本同步", 85)
    ssh = common.ssh_for(config, hosts[0])
    if ssh is None:
        return _fail(f"{hosts[0]} SSH 连接失败")
    try:
        ok, out = _wait_query(ssh, config,
                              "SELECT count() FROM system.zookeeper WHERE path = '/'", tries=45)
        if not ok:
            return _fail(f"keeper quorum 未就绪: {out[:200]}")
        for sql in (
            f"CREATE DATABASE IF NOT EXISTS dk_check ON CLUSTER {CLUSTER_NAME}",
            f"CREATE TABLE IF NOT EXISTS dk_check.t ON CLUSTER {CLUSTER_NAME} "
            "(id UInt32, ts DateTime DEFAULT now()) ENGINE = ReplicatedMergeTree("
            "'/clickhouse/tables/{shard}/dk_check/t', '{replica}') ORDER BY id",
            "INSERT INTO dk_check.t (id) SELECT number FROM numbers(3)",
        ):
            code, out, err = ssh.exec_cmd(_cli(config, sql), print_output=False, timeout=300)
            if code != 0:
                return _fail(f"集群验证 SQL 失败: {(err or out)[-300:]}")
    finally:
        ssh.close()
    for ip in hosts:
        context.check_cancel()
        ssh = common.ssh_for(config, ip)
        if ssh is None:
            return _fail(f"{ip} SSH 连接失败")
        try:
            ok, out = _wait_query(ssh, config, "SELECT count() FROM dk_check.t",
                                  expect="3", tries=45)
            if not ok:
                return _fail(f"{ip} 副本同步未完成: {out[:200]}")
        finally:
            ssh.close()
    ssh = common.ssh_for(config, hosts[0])
    try:
        ssh.exec_cmd(_cli(config, f"DROP DATABASE IF EXISTS dk_check ON CLUSTER {CLUSTER_NAME} SYNC"),
                     print_output=False, timeout=300)
    finally:
        ssh.close()
    print(f"✅ ClickHouse 集群部署成功: {n} 节点（keeper quorum + 3 副本同步验证通过）")
    return True


MODES["single"]["deploy"] = deploy_single
MODES["cluster"]["deploy"] = deploy_cluster


# ---------------- 状态 / 卸载 / 离线包 ----------------

def query_status(config):
    """通用状态格式：nodes + sections(kv) + pre(文本块)。"""
    out = {"component": KEY, "mode": config.get("_MODE", "single"),
           "nodes": [], "sections": [], "pre": []}
    cluster = config.get("_MODE") == "cluster"
    for ip in config.get("hosts", []):
        ssh = common.ssh_for(config, ip)
        if ssh is None:
            out["nodes"].append({"ip": ip, "state": "stopped",
                                 "detail": "SSH 连接失败", "uptime": ""})
            continue
        code, ver, extra = -1, "", ""
        try:
            _, active, _ = ssh.exec_cmd("systemctl is-active clickhouse-server", print_output=False)
            _, up, _ = ssh.exec_cmd(
                "systemctl show clickhouse-server -p ActiveEnterTimestamp --value", print_output=False)
            code, ver, _ = ssh.exec_cmd(_cli(config, "SELECT version()"),
                                        print_output=False, timeout=60)
            if cluster and code == 0:
                _, role, _ = ssh.exec_cmd(
                    f"timeout 3 bash -c 'exec 3<>/dev/tcp/127.0.0.1/{KEEPER_PORT}; "
                    "printf srvr >&3; head -8 <&3'", print_output=False)
                m = re.search(r"Mode:\s*(\w+)", role)
                if m:
                    extra = f" · keeper {m.group(1)}"
                _, topo, _ = ssh.exec_cmd(_cli(
                    config, "SELECT shard_num, replica_num, host_name, is_local "
                            f"FROM system.clusters WHERE cluster = '{CLUSTER_NAME}'"),
                    print_output=False, timeout=60)
                if topo.strip():
                    out["pre"].append({"title": f"{ip} · {CLUSTER_NAME} 拓扑", "text": topo.strip()})
        finally:
            ssh.close()
        detail = (ver.strip() + extra) if code == 0 and ver.strip() else f"clickhouse-server: {active.strip()}"
        out["nodes"].append({"ip": ip, "state": "running" if active.strip() == "active" else "stopped",
                             "detail": detail, "uptime": up.strip()})
    kv = [["HTTP 端口", config.get("port") or 8123],
          ["Native TCP 端口", config.get("tcp_port") or 9000],
          ["Interserver 端口", INTER_PORT],
          ["数据目录", DATA_DIR], ["配置目录", CONF_DIR], ["日志目录", LOG_DIR],
          ["日志清理", "clickhouse-log-clean.timer（保留 30 天 / 上限 5GB）"]]
    if cluster:
        kv.insert(2, ["Keeper", f"{KEEPER_PORT} client / {RAFT_PORT} raft（3 节点 Raft）"])
        kv.insert(3, ["集群拓扑", f"{CLUSTER_NAME}：1 分片 × 3 副本（ReplicatedMergeTree）"])
    out["sections"].append({"title": "部署信息", "kv": kv})
    return out


def teardown(config):
    """声明式卸载：rpm 卸载 + 数据/配置/日志全清（含 keeper coordination）。"""
    return {"units": ["clickhouse-server"],
            "dirs": [DATA_DIR, LOG_DIR, CONF_DIR, "/etc/clickhouse-client",
                     bundle_generic.remote_dir(KEY), "/tmp/dk-clickhouse-*"],
            "users": [RUN_USER],
            "ports": [config.get("port") or 8123, config.get("tcp_port") or 9000,
                      INTER_PORT, KEEPER_PORT, RAFT_PORT],
            "extra_cmd": ("dnf remove -y clickhouse-server clickhouse-client clickhouse-common-static "
                          ">/dev/null 2>&1 || true; "
                          f"rm -f {REPO_FILE}")}


def _rpms(p):
    """NEVRA 全限定：锁版本 + 锁 arch（多架构同仓，k8s 实测 resolve 冲突教训）。"""
    ver = p.get("version") or DEFAULT_VERSION
    return " ".join(f"{n}-{ver}-1.$(uname -m)" for n in
                    ("clickhouse-server", "clickhouse-client", "clickhouse-common-static"))


BUNDLE = {
    "component": KEY,
    "downloads": [],
    "rpms": _rpms,
    "repo_setup": lambda p: [
        "cat > /etc/yum.repos.d/dk-clickhouse.repo << 'DKCKEOF'\n"
        + render_repo({"repo_url": p.get("repo_url") or DEFAULT_REPO}) + "\nDKCKEOF"],
    "repo_cleanup": lambda p: [f"rm -f {REPO_FILE}"],
    "manifest": lambda p: {"clickhouse_version": p.get("version") or DEFAULT_VERSION},
    "name": lambda p, el: (f"clickhouse-offline-{p.get('version') or DEFAULT_VERSION}-el{el}-"
                           f"{datetime.now().strftime('%Y%m%d')}.tar.gz"),
}

SPEC = {
    "key": KEY, "name": "ClickHouse", "badge": "CK",
    "desc": "列式分析数据库 · 单机 / 3 节点集群（keeper）",
    "modes": MODES,
    "form": FORM,
    "bundle_form": BUNDLE_FORM,
    "build_config": build_config,
    "validate_params": _validate_params,
    "validate_overrides": lambda mode, ov: common.validate_overrides(SPEC, mode, ov),
    "validate_package": lambda config: (True, ""),
    "conf_rules": CONF_RULES,
    "preview": preview,
    "status": query_status,
    "run_deploy": lambda mode, config, ctx: runner.run_deploy(SPEC, mode, config, ctx),
    "run_teardown": lambda config, ctx: runner.run_teardown(SPEC, config, ctx),
    "run_bundle": lambda params, ctx: bundle_generic.run_bundle(BUNDLE, params, ctx),
    "teardown": teardown,
    "log_dirs": lambda c: [LOG_DIR],
    "offline_prepare": lambda config, ctx: bundle_generic.prepare_hosts(
        config, ctx, KEY, TOOL_CHECK),
}


def register():
    from .. import registry
    registry.register(SPEC)
```

- [x] **Step 2: 注册**

`deploykit/__init__.py` register_all 末尾追加：

```python
    from .components import clickhouse
    clickhouse.register()
```

- [x] **Step 3: 重启服务 + 套件全绿**

Run: `powershell -File .pgtest/tmp_restart_svc.ps1` 后 `python .pgtest/check_clickhouse.py`
Expected: 全部通过（约 50 项）。FAIL 则修到全绿。

- [x] **Step 4: 既有套件抽查**

Run: `python .pgtest/check_kafka.py; python .pgtest/check_kubernetes.py; python .pgtest/check_merge.py`
Expected: 全 PASS（框架 rpms callable 扩展不破坏字符串路径）。

---

### Task 3: 在线单机真机闭环（ck4）

**Files:** 临时脚本 `.pgtest/tmp_ck_*.py`（真机凭据 `store.get_params("495993f02c5e")`，mw_real.py 范式）

- [x] **Step 1: 提交单机部署（.134 一台）**

POST /api/deploy：`{"component":"clickhouse","mode":"single","params":{"hosts":[.134],"ck_pass":"Ck@123456"}}`（online）。轮询 task 至 SUCCESS（预期 ~90s，下载 199MB ~35s）。失败则取 events 诊断修复重试。

- [x] **Step 2: 状态核验**

POST /api/status：node running、detail 含 25.8.33.6；真机 `clickhouse-client --password ... --query "SELECT 1"`；HTTP `curl 127.0.0.1:8123/ping` = Ok.；clickhouse-log-clean.timer active。

- [x] **Step 3: 卸载 + 残留**

POST /api/teardown → SUCCESS；残留检查输出 ALL CLEAN（rpm 已卸、目录无、用户无、5 端口未监听）。

- [x] **Step 4: 记录 task_id/耗时/修复明细到本计划证据节**

---

### Task 4: 在线集群真机闭环（ck5）

- [x] **Step 1: 提交集群部署（.134/.135/.136）**

mode=cluster，3 台。轮询至 SUCCESS（预期 ~200s）。验证日志须含"keeper quorum + 3 副本同步验证通过"。

- [x] **Step 2: 状态核验**

3 节点 running；keeper 角色恰 1 leader + 2 follower（srvr Mode）；system.clusters 拓扑 3 行。

- [x] **Step 3: 卸载 + 残留（3 台 ALL CLEAN，含 coordination 目录）**

- [x] **Step 4: 证据记录**

---

### Task 5: 离线制包 + 离线单机/集群闭环（ck6）

- [x] **Step 1: 制包**

POST /api/bundle：`{"component":"clickhouse","params":{"version":"25.8.33.6","helper":{.134 凭据}}}`。预期 SUCCESS ~120s、包 ~200MB、RPM 数 3（零外部依赖）。若 NEVRA download 解析失败 → 诊断（repoquery 实证 release/arch）修复重试。辅助机零残留核验（rpm -q clickhouse-server 未安装、/tmp/dkbundle 无）。

- [x] **Step 2: 离线单机（.134）**

offline + offline_bundle 路径 → SUCCESS；events 含"离线"且无在线 pull/dnf 联网安装 clickhouse；卸载 ALL CLEAN。

- [x] **Step 3: 离线集群（3 台）**

offline → SUCCESS（副本同步验证同在线）；卸载 3 台 ALL CLEAN。

- [x] **Step 4: 证据记录**

---

### Task 6: 全量回归 + 收尾（ck7）

- [x] **Step 1: 全量静态回归**

Run: `.pgtest` 下全部 check_*.py（22+1 套件）逐个运行，FAILED_SUITES 须为 NONE。

- [x] **Step 2: aidbm 零改动核验**

`git status --short aidbm/` 仅既有已批准 ES track_total_hits 破例，无新增。

- [x] **Step 3: 版本 3.10.0**

`pgdeploy/__init__.py` `__version__ = "3.10.0"`；`server/static/index.html` 3 处 `?v=3.9.0`→`?v=3.10.0`；重启后 /api/meta version=3.10.0、18 组件。

- [x] **Step 4: README 组件矩阵**

加 ClickHouse 行（对齐 5 列格式：组件/模式/安装方式/在线离线/验证状态）；功能验证行补 ClickHouse。

- [x] **Step 5: 证据汇总 + 改动清单**

本计划末尾追加证据表（部署/卸载 task_id、耗时、包大小、修复明细）；向用户汇报完整改动清单（不 git commit）。

---

## 证据汇总（执行中填写）

| 验证项 | task_id | 结果 | 耗时 | 备注 |
|---|---|---|---|---|
| 在线单机 | b7b00ee1a27e | SUCCESS | 30s | .134；HTTP ping=Ok. / SELECT 1 / rpm 25.8.33.6 / timer active |
| 单机卸载 | 398aa4f68ea7 | SUCCESS | 10s | ALL CLEAN（rpm/目录/用户/端口/repo 全净） |
| 在线集群 | cf9b2ee62c2e | SUCCESS | 290s | 3 节点；keeper 1 leader+2 follower；1 分片×3 副本同步验证通过（INSERT 改 SELECT 修复后一次过） |
| 集群卸载 | fd6023081f79 | SUCCESS | 60s | 3 台 ALL CLEAN（rpm/目录/用户/端口全净） |
| 离线制包 | af11dda4fbf5 | SUCCESS | 30s | 188.6MB；RPM 数=3（零外部依赖）；辅助机零残留（首次 c307faac5e4b 遗漏 repo→加 repo_cleanup 钩子修复） |
| 离线单机 | c3e839b7a44a | SUCCESS | 20s | .134；离线准备 stage/包内 rpms/无在线 dnf/目标机无 repo；版本 25.8.33.6 |
| 单机卸载(离线) | ce85e02308d5 | SUCCESS | 10s | ALL CLEAN |
| 离线集群 | c97f2213be17 | SUCCESS | 280s | 3 节点；keeper 1 leader+2 follower；离线证据齐全（无在线 dnf） |
| 集群卸载(离线) | 4635a4c10f34 | SUCCESS | 60s | 3 台 ALL CLEAN |
| 全量回归 | — | 23 套件全 GREEN | — | tmp_ck_regress.py：FAILED_SUITES: NONE；aidbm/ 仅既有 ES 破例；/api/meta version=3.10.0、18 组件含 clickhouse；README 简介/矩阵/功能验证已补 |