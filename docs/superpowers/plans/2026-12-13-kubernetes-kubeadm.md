# Kubernetes kubeadm 集群部署实施计划（第一期）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新增 kubernetes 组件：kubeadm 单 master（2~8 台）与 3 master HA（kube-vip，3~8 台）两模式，在线/离线双链路 + etcd 快照定时器 + 卸载零残留，真机 .134/.135/.136 全闭环。

**Architecture:** 一组件一模块 `deploykit/components/kubernetes.py`，registry 注册、schema 动态表单；框架层四处向后兼容小扩展（firewall UDP / teardown pre_cmd / bundle repo_setup / bundle extras）。设计文档：`docs/superpowers/specs/2026-12-13-kubernetes-kubeadm-design.md`（探测结论见其 §2）。

**Tech Stack:** kubeadm v1.30.14（Ali kubernetes-new yum 源）/ containerd.io 1.7.27（Ali docker-ce el10 源）/ flannel v0.26.7 + kube-vip v0.8.9（ghcr.io 直连）/ 核心镜像 registry.aliyuncs.com/google_containers。

**铁律：** aidbm/ 零改动；不主动 git commit（各 Task 的提交步骤一律跳过，改动清单最终汇报待用户指示）；真机失败自行诊断修复重试，不询问用户。

**服务管理：** 改代码后重启 `powershell -File .pgtest/tmp_restart_svc.ps1`，再后台 `python server/app.py`（is_background=true）。静态套件需服务在跑（merge_http.req 走 :8765）。

**真机命令约定：** `python .pgtest/mw_real.py deploy kubernetes <mode> <台数> x x ['{\"vip\":\"192.168.100.140\"}']`（K8s 无密码字段，pk/pv 传占位 x x，base_config 忽略未知键；**PowerShell 实测：单引号内 JSON 双引号会被剥离，必须写 \" 转义**）；status 同参；teardown/poll 接 task_id；bundle 接 component（辅助机 .135）。事件日志 `data/logs/<task_id>.jsonl`。

---

### Task 1: 框架层四处小扩展（向后兼容）

**Files:**
- Modify: `deploykit/common.py`（firewall_open / _teardown_cmd）
- Modify: `deploykit/bundle_generic.py`（collect_rpms / make_bundle / run_bundle）
- Test: `.pgtest/check_kubernetes.py`（新建，本 Task 只含框架断言 + 汇总尾）

- [x] **Step 1: 写失败测试**

新建 `.pgtest/check_kubernetes.py`：

```python
# -*- coding: utf-8 -*-
"""Kubernetes 组件校验：框架扩展 + meta/预览/提交校验/引擎侧构建（不发起真实部署）。"""
import inspect
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")
sys.path.insert(0, ".pgtest")
from merge_http import req

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -> {detail}"))
    if not cond:
        fails.append(name)


def hosts(n):
    return [{"ip": f"192.168.100.{i}", "ssh_user": "root", "ssh_pass": "x"}
            for i in range(134, 134 + n)]


# 1. 框架扩展：firewall UDP / teardown pre_cmd / bundle repo_setup+extras
from deploykit import common, bundle_generic

sig = inspect.signature(common.firewall_open)
check("firewall_open 支持 udp 参数", "udp" in sig.parameters, str(sig))
cmd = common._teardown_cmd("kubernetes", {"units": ["kubelet"], "pre_cmd": "echo PRE_MARKER"})
check("teardown pre_cmd 先于 stop", "echo PRE_MARKER" in cmd
      and cmd.index("echo PRE_MARKER") < cmd.index("systemctl stop kubelet"), cmd[:300])
cmd2 = common._teardown_cmd("redis", {"units": ["redis"]})
check("无 pre_cmd 行为不变", "PRE_MARKER" not in cmd2 and "systemctl stop redis" in cmd2)
check("collect_rpms 支持 repo_setup", "repo_setup" in inspect.signature(bundle_generic.collect_rpms).parameters)
src = inspect.getsource(bundle_generic.make_bundle)
check("make_bundle 支持 extras", "extras" in src and "repo_setup" in src)

print(f"\n{'ALL PASS' if not fails else 'FAILS: ' + str(fails)}")
sys.exit(1 if fails else 0)
```

- [x] **Step 2: 运行确认失败**

Run: `python .pgtest/check_kubernetes.py`
Expected: FAIL「firewall_open 支持 udp 参数」等（服务未重启不影响本段纯模块断言）。

- [x] **Step 3: 实现 common.py 两处**

`firewall_open` 整体替换为：

```python
def firewall_open(ssh, ports, udp=()):
    """firewalld 运行时开放端口（未运行则跳过）；udp 可选（如 flannel vxlan 8472）。"""
    code, _, _ = ssh.exec_cmd("systemctl is-active firewalld", print_output=False)
    if code != 0:
        return True, ""
    adds = " ".join(f"--add-port={p}/tcp" for p in ports)
    if udp:
        adds += " " + " ".join(f"--add-port={p}/udp" for p in udp)
    return run_cmds(ssh, [f"firewall-cmd --permanent {adds}", "firewall-cmd --reload"])
```

`_teardown_cmd` 中 `lines = ["set -u"]` 之后插入：

```python
    if td.get("pre_cmd"):
        lines.append(td["pre_cmd"])
```

- [x] **Step 4: 实现 bundle_generic.py 三处**

`collect_rpms` 签名改 `def collect_rpms(helper, pkgs, work_dir, ctx, repo_setup=None):`，在 dnf-plugins-core 安装行之后、download 分支之前插入：

```python
        for c in repo_setup or []:
            code, out, err = ssh.exec_cmd(c, print_output=False, timeout=300)
            if code != 0:
                raise RuntimeError(f"辅助机 repo 准备失败: {c[:80]} → {(err or out)[-300:]}")
```

`make_bundle` 中 rpms 收集行替换为：

```python
        ctx.stage("rpms", "辅助机收集 RPM 依赖闭包", 0)
        rs = bspec.get("repo_setup")
        rpms_path, el = collect_rpms(helper, bspec["rpms"], work, ctx,
                                     repo_setup=rs(params) if callable(rs) else rs)
        components.append(rpms_path)
        if bspec.get("extras"):
            ctx.stage("extras", "辅助机收集附加产物", 0)
            for key, path in bspec["extras"](helper, params, work, ctx):
                components.append(path)
                files[key] = os.path.basename(path)
```

`run_bundle` 权重段替换为：

```python
    weights = {d["key"]: 15 for d in bspec["downloads"]}
    weights["rpms"] = 50
    if bspec.get("extras"):
        weights["rpms"] = 30
        weights["extras"] = 40
    weights["pack"] = 10
```

- [x] **Step 5: 运行确认通过**

Run: `python .pgtest/check_kubernetes.py`
Expected: 6 项全 PASS。

- [x] **Step 6: 既有组件回归抽查**

Run: `python .pgtest/check_redis.py; python .pgtest/check_mariadb.py`（服务在跑时）
Expected: 全绿（框架扩展缺省行为不变）。

- [x] **Step 7: Commit（铁律：跳过，待用户指示）**

> 证据（2026-12-13）：框架 5 项断言全 PASS；check_redis/check_mariadb 重启后全绿（缺省行为零影响）。

---

### Task 2: kubernetes 模块骨架（元数据/渲染/校验/预览/注册）

**Files:**
- Create: `deploykit/components/kubernetes.py`
- Modify: `deploykit/__init__.py`（register_all 末尾追加）
- Test: `.pgtest/check_kubernetes.py`（汇总尾之前插入组件断言）

- [x] **Step 1: 写失败测试（插入汇总尾之前）**

```python
# 2. meta：kubernetes 组件注册完整
code, r = req("/api/meta")
comps = {c["key"]: c for c in r.get("components", [])}
ku = comps.get("kubernetes", {})
check("meta 含 kubernetes", code == 200 and "kubernetes" in comps, str(r)[:200])
check("kubeadm 模式 2~8 台", ku.get("modes", {}).get("kubeadm", {}).get("hosts") == {"min": 2, "max": 8})
check("kubeadm_ha 模式 3~8 台", ku.get("modes", {}).get("kubeadm_ha", {}).get("hosts") == {"min": 3, "max": 8})
check("kubernetes 表单 7 字段", len(ku.get("form", [])) == 7, str(len(ku.get("form", []))))
check("kubernetes 支持离线包制作", ku.get("has_bundle") is True and len(ku.get("bundle_form", [])) == 2)
vipf = next((f for f in ku.get("form", []) if f["key"] == "vip"), {})
check("vip 仅 ha 模式可见且必填", vipf.get("show_if") == ["kubeadm_ha"] and vipf.get("required") is True)
check("既有组件元数据不受影响", "mgr" in comps.get("mysql", {}).get("modes", {})
      and "galera" in comps.get("mariadb", {}).get("modes", {}))

# 3. 引擎侧：build_config / 渲染 / 校验
from deploykit.components import kubernetes as ks

cfg = ks.build_config("kubeadm", {"hosts": hosts(3)})
check("build_config 单 master 派生", cfg["master_ips"] == ["192.168.100.134"]
      and cfg["worker_ips"] == ["192.168.100.135", "192.168.100.136"]
      and cfg["k8s_ver"] == "v1.30.14" and cfg["node_ips"] == [h["ip"] for h in hosts(3)],
      str({k: cfg.get(k) for k in ("master_ips", "worker_ips", "k8s_ver")}))
hcfg = ks.build_config("kubeadm_ha", {"hosts": hosts(3), "vip": "192.168.100.140"})
check("build_config HA 派生", hcfg["master_ips"] == [h["ip"] for h in hosts(3)]
      and hcfg["worker_ips"] == [] and hcfg["vip"] == "192.168.100.140")
conf = ks.render_kubeadm_config(cfg, "192.168.100.134", 1)
check("kubeadm 渲染核心段", "advertiseAddress: 192.168.100.134" in conf
      and "kubernetesVersion: v1.30.14" in conf
      and f"imageRepository: {ks.IMAGE_REPO}" in conf
      and "podSubnet: 10.244.0.0/16" in conf and "criSocket: unix:///run/containerd/containerd.sock" in conf, conf[:300])
check("单 master 无 controlPlaneEndpoint", "controlPlaneEndpoint" not in conf)
hconf = ks.render_kubeadm_config(hcfg, "192.168.100.135", 2)
check("HA 渲染含 VIP endpoint/certSANs", "controlPlaneEndpoint: 192.168.100.140:6443" in hconf
      and "- 192.168.100.140" in hconf and "advertiseAddress: 192.168.100.135" in hconf
      and "name: node2" in hconf, hconf[:400])
check("repo 渲染 minor 版本", "v1.30/rpm/" in ks.render_repo(cfg)
      and "docker-ce" in ks.render_repo(cfg) and "gpgcheck=0" in ks.render_repo(cfg))

# 4. 预览：两文件 + override 回显
code, r = req("/api/config-preview", {"component": "kubernetes", "mode": "kubeadm",
                                      "params": {"hosts": hosts(3)}})
files = {f["key"]: f for f in r.get("files", [])}
check("预览 200 双文件", code == 200 and set(files) == {"kubeadm_conf", "containerd_conf"}, str(r)[:200])
check("kubeadm_conf 只读 node1 视角", files["kubeadm_conf"].get("readonly") is True
      and "advertiseAddress: 192.168.100.134" in files["kubeadm_conf"]["content"])
check("containerd 预览含关键段", "SystemdCgroup = true" in files["containerd_conf"]["content"]
      and "sandbox_image" in files["containerd_conf"]["content"])
edited = "version = 2\nSystemdCgroup = true\nsandbox_image = \"x/pause:3.9\"\n"
code, r = req("/api/config-preview", {"component": "kubernetes", "mode": "kubeadm",
                                      "params": {"hosts": hosts(3),
                                                 "conf_overrides": {"containerd_conf": edited}}})
check("containerd override 回显", r["files"][1]["content"] == edited, str(r)[:200])

# 5. 提交校验：非法请求 400
bad_cases = [
    ({"component": "kubernetes", "mode": "kubeadm", "params": {"hosts": hosts(1)}}, "单 master 少于 2 台"),
    ({"component": "kubernetes", "mode": "kubeadm_ha", "params": {"hosts": hosts(2), "vip": "192.168.100.140"}}, "HA 少于 3 台"),
    ({"component": "kubernetes", "mode": "kubeadm_ha", "params": {"hosts": hosts(3)}}, "HA 缺 VIP"),
    ({"component": "kubernetes", "mode": "kubeadm_ha", "params": {"hosts": hosts(3), "vip": "192.168.100.134"}}, "VIP 与主机重复"),
    ({"component": "kubernetes", "mode": "kubeadm_ha", "params": {"hosts": hosts(3), "vip": "999.1.1.1"}}, "VIP 非法 IPv4"),
    ({"component": "kubernetes", "mode": "kubeadm", "params": {"hosts": hosts(2), "version": "1.30"}}, "版本格式非法"),
    ({"component": "kubernetes", "mode": "kubeadm", "params": {"hosts": hosts(2), "api_port": 70000}}, "端口越界"),
    ({"component": "kubernetes", "mode": "kubeadm", "params": {"hosts": hosts(2), "images_tar": "Z:/no.tar"}}, "本地镜像包不存在"),
    ({"component": "kubernetes", "mode": "kubeadm", "params": {"hosts": hosts(2), "offline_bundle": "Z:/no.tar.gz"}}, "离线包不存在"),
    ({"component": "kubernetes", "mode": "kubeadm", "params": {"hosts": hosts(2), "conf_overrides": {"kubeadm_conf": "x"}}}, "只读段拒绝"),
    ({"component": "kubernetes", "mode": "kubeadm", "params": {"hosts": hosts(2), "conf_overrides": {"containerd_conf": "version = 2"}}}, "containerd 缺关键段"),
    ({"component": "kubernetes", "mode": "kubeadm", "params": {"hosts": hosts(2), "conf_overrides": {"containerd_conf": edited + "DKCONFEOF"}}}, "EOF 注入"),
]
for body, name in bad_cases:
    code, r = req("/api/deploy", body)
    check(f"非法请求拒绝({name})", code == 400, f"{code} {str(r)[:150]}")
ok, msg = ks.validate_params("kubeadm_ha", {"hosts": hosts(3), "vip": "192.168.100.140"})
check("合法 HA 参数通过", ok, msg)

# 6. 卸载规格 / BUNDLE 声明 / 状态降级
td = ks.teardown({})
check("默认卸载规格", td["units"] == ["kubelet", "containerd", "dk-etcd-snapshot"]
      and "/etc/kubernetes" in td["dirs"] and td["ports"] == [6443, 10250, 2379, 2380]
      and "kubeadm reset" in td.get("pre_cmd", "") and "dnf remove" in td.get("extra_cmd", ""), str(td)[:300])
check("自定义端口卸载", ks.teardown({"api_port": 7443})["ports"][0] == 7443)
check("BUNDLE 声明完整", ks.BUNDLE["component"] == "kubernetes" and ks.BUNDLE["downloads"] == []
      and "kubeadm" in ks.BUNDLE["rpms"] and "containerd.io" in ks.BUNDLE["rpms"]
      and callable(ks.BUNDLE.get("repo_setup")))
ok, result = bundle_generic.make_bundle(ks.BUNDLE, {}, None)
check("缺辅助机拒绝制作", not ok and "辅助机" in result, str(result))
st = ks.query_status({"hosts": ["127.0.0.1"], "master_ips": ["127.0.0.1"],
                      "_HOST_CREDS": {"127.0.0.1": {"user": "root", "pass": "x", "port": 2}}})
check("状态结构完整(SSH 降级)", st["component"] == "kubernetes" and st["nodes"][0]["state"] == "stopped"
      and st["sections"] and "kv" in st["sections"][0], str(st)[:200])
```

- [x] **Step 2: 运行确认失败**

Run: 重启服务后 `python .pgtest/check_kubernetes.py`
Expected: 第 2 节起 FAIL（meta 无 kubernetes / ImportError）。

- [x] **Step 3: 创建 kubernetes.py（完整骨架，deploy 编排 Task 3/5 补）**

```python
# -*- coding: utf-8 -*-
"""Kubernetes 组件：kubeadm 单 master（1+N）/ 3 master HA（kube-vip），containerd + flannel。

仅依赖框架层（common/runner/bundle_generic）与 pgdeploy.context 事件流。
Rocky 10 探测结论（详见设计文档 §2）：
- EL10 无 ebtables/legacy iptables：装 iptables-nft；kubeadm preflight 仍拦则豁免并如实记录
- docker.io 不可达：flannel 镜像走 ghcr.io/flannel-io/flannel（manifest image 字段同步改写）
- 核心镜像走 registry.aliyuncs.com/google_containers；kubeadm/containerd rpm 走 Ali 镜像源
- swap 需关闭（fstab 备份，卸载恢复）；kubeadm reset 必须先于目录删除（teardown pre_cmd）
"""
import os
import re
from datetime import datetime

from pgdeploy import context

from .. import common, runner, bundle_generic

K8S_VERSION = "1.30.14"
CONTAINERD_VERSION = "1.7.27"
FLANNEL_VERSION = "v0.26.7"
KUBEVIP_VERSION = "v0.8.9"
IMAGE_REPO = "registry.aliyuncs.com/google_containers"
DEPS = "conntrack-tools socat iproute-tc ethtool iptables-nft"
K8S_PKGS = "kubeadm kubelet kubectl"
CRI_SOCK = "unix:///run/containerd/containerd.sock"
FLANNEL_MANIFEST_URL = (f"https://raw.githubusercontent.com/flannel-io/flannel/"
                        f"{FLANNEL_VERSION}/Documentation/kube-flannel.yml")
REPO_FILE = "/etc/yum.repos.d/dk-kubernetes.repo"
TOOL_CHECK = ("kubeadm version && kubelet --version && "
              "kubectl version --client && containerd --version")

FORM = [
    {"key": "version", "label": "Kubernetes 版本", "type": "text", "default": K8S_VERSION,
     "placeholder": K8S_VERSION, "watch": True, "summary": True},
    {"key": "api_port", "label": "API Server 端口", "type": "number", "default": 6443,
     "watch": True, "summary": True, "port": True},
    {"key": "pod_subnet", "label": "Pod 网段（flannel）", "type": "text",
     "default": "10.244.0.0/16", "watch": True, "summary": True},
    {"key": "vip", "label": "API VIP（同网段空闲 IP，kube-vip）", "short": "API VIP",
     "type": "text", "required": True, "show_if": ["kubeadm_ha"],
     "placeholder": "192.168.100.140", "watch": True, "summary": True},
    {"key": "images_tar", "label": "本地容器镜像 tar（可选，留空则在线拉取）",
     "short": "镜像 tar", "type": "file", "online_only": True, "wide": True,
     "placeholder": "D:/packages/k8s-images.tar"},
    {"key": "url", "label": "flannel manifest 下载地址覆盖（可选）",
     "short": "manifest 地址覆盖", "type": "text", "online_only": True, "wide": True,
     "placeholder": FLANNEL_MANIFEST_URL},
    {"key": "offline_bundle", "label": "离线包路径（控制端）", "short": "离线包路径",
     "type": "text", "required": True, "offline_only": True, "wide": True,
     "placeholder": "data/bundles/kubernetes-offline-....tar.gz", "bundle_pick": True},
]

BUNDLE_FORM = [
    {"key": "version", "label": "Kubernetes 版本", "type": "text", "default": K8S_VERSION},
    {"key": "images_tar", "label": "本地容器镜像 tar（可选，填写则不拉取）", "type": "file"},
]

MODES = {
    "kubeadm": {
        "label": "Kubeadm 单 Master", "desc": "1 master + N worker，containerd + flannel",
        "hosts": {"min": 2, "max": 8}, "role": "node",
        "hint": "第 1 台为 master，其余为 worker（2~8 台）", "add_label": "+ 添加节点",
        "stage_weights": {"hosts": 100},
    },
    "kubeadm_ha": {
        "label": "Kubeadm 高可用（3 Master）",
        "desc": "3 master（kube-vip API VIP）+ N worker；恰 3 台时 master 兼任 worker",
        "hosts": {"min": 3, "max": 8}, "role": "node",
        "hint": "前 3 台为 master，其余为 worker（3~8 台）", "add_label": "+ 添加节点",
        "stage_weights": {"hosts": 100},
    },
}


def render_repo(config):
    """Ali yum 源（kubernetes minor 版本随表单 + docker-ce el10 原生 containerd.io）。"""
    minor = "v" + ".".join(str(config.get("version") or K8S_VERSION).split(".")[:2])
    return f"""[dk-kubernetes]
name=Kubernetes (aliyun mirror)
baseurl=https://mirrors.aliyun.com/kubernetes-new/core/stable/{minor}/rpm/
enabled=1
gpgcheck=0

[dk-docker-ce]
name=Docker CE (aliyun mirror)
baseurl=https://mirrors.aliyun.com/docker-ce/linux/centos/$releasever/$basearch/stable/
enabled=1
gpgcheck=0
"""


def build_config(mode, params):
    config = common.base_config(SPEC, mode, params)
    hosts = config["node_ips"]
    n_master = 3 if mode == "kubeadm_ha" else 1
    config["master_ips"] = hosts[:n_master]
    config["worker_ips"] = hosts[n_master:]
    config["k8s_ver"] = "v" + str(config["version"])
    config["flannel_url"] = config.get("url") or FLANNEL_MANIFEST_URL
    config["rd"] = bundle_generic.remote_dir("kubernetes")
    return config


def validate_params(mode, params):
    ok, msg = common.validate_params(SPEC, mode, params)
    if not ok:
        return ok, msg
    ver = str(params.get("version") or K8S_VERSION)
    if not re.match(r"^\d+\.\d+\.\d+$", ver):
        return False, "Kubernetes 版本应为 x.y.z 格式"
    if mode == "kubeadm_ha":
        vip = str(params.get("vip") or "").strip()
        if not re.match(r"^\d{1,3}(\.\d{1,3}){3}$", vip) or any(int(x) > 255 for x in vip.split(".")):
            return False, "API VIP 应为合法 IPv4 地址"
        if vip in [h.get("ip") for h in params.get("hosts") or []]:
            return False, "API VIP 不能与目标机器 IP 相同"
    return True, ""


def validate_package(config):
    if config.get("images_tar"):
        return common.validate_package_file(config, "images_tar", "容器镜像 tar")
    return True, ""


def render_kubeadm_config(config, node_ip, node_idx=1):
    """kubeadm.yaml（部署与预览同一来源）；逐台 advertiseAddress/name 派生。"""
    ha = config.get("_MODE") == "kubeadm_ha"
    lines = [
        "apiVersion: kubeadm.k8s.io/v1beta3",
        "kind: InitConfiguration",
        "localAPIEndpoint:",
        f"  advertiseAddress: {node_ip}",
        f"  bindPort: {config['api_port']}",
        "nodeRegistration:",
        f"  name: node{node_idx}",
        f"  criSocket: {CRI_SOCK}",
        "---",
        "apiVersion: kubeadm.k8s.io/v1beta3",
        "kind: ClusterConfiguration",
        f"kubernetesVersion: {config['k8s_ver']}",
        f"imageRepository: {IMAGE_REPO}",
        "networking:",
        f"  podSubnet: {config['pod_subnet']}",
        "  serviceSubnet: 10.96.0.0/12",
    ]
    if ha:
        lines += [
            f"controlPlaneEndpoint: {config['vip']}:{config['api_port']}",
            "apiServer:",
            "  certSANs:",
            f"  - {config['vip']}",
            "  - 127.0.0.1",
        ]
    return "\n".join(lines) + "\n"


def _containerd_validator(content):
    if "SystemdCgroup = true" not in content:
        return False, "containerd 配置须含 SystemdCgroup = true"
    if "sandbox_image" not in content:
        return False, "containerd 配置须含 sandbox_image"
    return True, ""


CONF_RULES = {
    "kubeadm_conf": {"eof": "DKCONFEOF", "readonly": True},
    "containerd_conf": {"eof": "DKCONFEOF", "validator": _containerd_validator},
}

CONTAINERD_PREVIEW = (
    "# containerd config.toml 由目标机 `containerd config default` 生成后修改两处：\n"
    "SystemdCgroup = true\n"
    f'sandbox_image = "{IMAGE_REPO}/pause:3.9"\n')


def preview(config, mode):
    files = [{"key": "kubeadm_conf", "name": "kubeadm.yaml（node1 视角·只读）",
              "content": render_kubeadm_config(config, config["node_ips"][0], 1),
              "readonly": True,
              "note": "逐台派生 advertiseAddress/name；HA 模式含 controlPlaneEndpoint 与 certSANs"}]
    content = config["CONF_OVERRIDES"].get("containerd_conf") or CONTAINERD_PREVIEW
    files.append({"key": "containerd_conf", "name": "containerd config.toml（关键段）",
                  "content": content,
                  "note": "留空按默认生成；编辑则整文件生效（须含 SystemdCgroup = true 与 sandbox_image）"})
    return files


def _containerd_setup(ssh, config):
    """containerd 配置：override 整文件生效，否则 default + 两处 sed。"""
    override = config["CONF_OVERRIDES"].get("containerd_conf")
    if override:
        return common.write_remote_file(ssh, "/etc/containerd/config.toml", override)
    return common.run_cmds(ssh, [
        "mkdir -p /etc/containerd",
        "containerd config default > /etc/containerd/config.toml",
        "sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml",
        f"sed -i 's#sandbox_image = .*#sandbox_image = \"{IMAGE_REPO}/pause:3.9\"#' /etc/containerd/config.toml",
        "grep -q 'SystemdCgroup = true' /etc/containerd/config.toml",
    ])


def query_status(config):
    """首 master kubectl 视角；SSH/kubectl 不可用时降级 kubelet/containerd 服务态。"""
    out = {"component": "kubernetes", "mode": config.get("_MODE", "kubeadm"),
           "nodes": [], "sections": [], "pre": []}
    masters = config.get("master_ips") or (config.get("hosts") or [])[:1]
    for ip in masters:
        ssh = common.ssh_for(config, ip)
        if ssh is None:
            out["nodes"].append({"ip": ip, "state": "stopped",
                                 "detail": "SSH 连接失败", "uptime": ""})
            continue
        try:
            code, nodes, _ = ssh.exec_cmd("kubectl get nodes --no-headers 2>/dev/null",
                                          print_output=False)
            _, pods, _ = ssh.exec_cmd("kubectl get pods -n kube-system --no-headers 2>/dev/null",
                                      print_output=False)
            _, up, _ = ssh.exec_cmd("systemctl show kubelet -p ActiveEnterTimestamp --value",
                                    print_output=False)
            _, act, _ = ssh.exec_cmd("systemctl is-active kubelet containerd | tr '\\n' ' '",
                                     print_output=False)
        finally:
            ssh.close()
        lines = [l for l in (nodes or "").splitlines() if l.strip()]
        ready = sum(1 for l in lines if len(l.split()) > 1 and l.split()[1] == "Ready")
        plist = [l for l in (pods or "").splitlines() if l.strip()]
        running = sum(1 for l in plist if "Running" in l or "Completed" in l)
        state = "running" if code == 0 and lines and ready == len(lines) else "stopped"
        detail = (f"{ready}/{len(lines)} Ready · {running}/{len(plist)} Pods"
                  if code == 0 and lines else f"kubelet/containerd: {act.strip()}")
        out["nodes"].append({"ip": ip, "state": state, "detail": detail, "uptime": up.strip()})
        if nodes and nodes.strip():
            out["pre"].append({"title": f"{ip} · kubectl get nodes", "text": nodes.strip()})
    kv = [["API 端口", config.get("api_port") or 6443],
          ["Pod 网段", config.get("pod_subnet") or "10.244.0.0/16"],
          ["容器运行时", f"containerd.io {CONTAINERD_VERSION}"],
          ["CNI", f"flannel {FLANNEL_VERSION}"],
          ["etcd 快照", "dk-etcd-snapshot.timer（每日 03:20，保留 7 天）"],
          ["日志清理", "kubernetes-log-clean.timer（保留 30 天 / 上限 5GB）"]]
    if config.get("_MODE") == "kubeadm_ha":
        kv.insert(0, ["API VIP", f"{config.get('vip', '')}:{config.get('api_port') or 6443}（kube-vip）"])
    out["sections"].append({"title": "部署信息", "kv": kv})
    return out


def teardown(config):
    """声明式卸载：kubeadm reset 先行（pre_cmd），rpm/目录/网卡/iptables/fstab 全清。"""
    port = config.get("api_port") or 6443
    rd = bundle_generic.remote_dir("kubernetes")
    vip = config.get("vip")
    # kube-vip 被杀时可能来不及摘除 VIP，卸载时兜底清理（实测残留）
    vip_cmd = (f"ip addr del {vip}/32 dev $(ip route | awk '/default/ {{print $5; exit}}') "
               ">/dev/null 2>&1 || true; ") if vip else ""
    return {
        "pre_cmd": f"kubeadm reset -f --cri-socket {CRI_SOCK} >/dev/null 2>&1 || true",
        "units": ["kubelet", "containerd", "dk-etcd-snapshot"],
        "dirs": ["/etc/kubernetes", "/var/lib/etcd", "/var/lib/kubelet", "/var/lib/containerd",
                 "/var/lib/dockershim", "/etc/cni", "/var/lib/cni", "/run/flannel",
                 "/var/lib/etcd-backup", "/root/.kube", rd, "/tmp/dk-k8s-*"],
        "ports": [port, 10250, 2379, 2380],
        "extra_cmd": (
            "systemctl stop dk-etcd-snapshot.timer >/dev/null 2>&1 || true; "
            "systemctl disable dk-etcd-snapshot.timer >/dev/null 2>&1 || true; "
            "rm -f /usr/lib/systemd/system/dk-etcd-snapshot.timer /etc/systemd/system/dk-etcd-snapshot.timer; "
            "dnf remove -y kubeadm kubelet kubectl cri-tools kubernetes-cni containerd.io >/dev/null 2>&1 || true; "
            f"rm -f {REPO_FILE} /etc/modules-load.d/dk-k8s.conf /etc/sysctl.d/dk-k8s.conf "
            "/usr/local/bin/etcdctl /usr/local/bin/dk-etcd-snapshot.sh /etc/fstab.bak; "
            "ip link del cni0 >/dev/null 2>&1 || true; ip link del flannel.1 >/dev/null 2>&1 || true; "
            + vip_cmd +
            "iptables -F >/dev/null 2>&1 || true; iptables -t nat -F >/dev/null 2>&1 || true; "
            "[ -f /etc/fstab.dk-bak ] && { cp -f /etc/fstab.dk-bak /etc/fstab; rm -f /etc/fstab.dk-bak; "
            "swapon -a >/dev/null 2>&1 || true; }; true"),
    }


BUNDLE = {
    "component": "kubernetes",
    "downloads": [],
    # k8s Ali 源无 arch 子层（四架构同仓），dnf download --resolve 会因异架构候选冲突失败，
    # 包名限定 .$(uname -m)（实测）；containerd.io 锁版本与部署侧一致（裸名会拉 2.x latest）
    "rpms": (f"kubeadm.$(uname -m) kubelet.$(uname -m) kubectl.$(uname -m) "
             f"containerd.io-{CONTAINERD_VERSION} {DEPS} wget tar"),
    "repo_setup": lambda p: [
        "cat > /etc/yum.repos.d/dk-kubernetes.repo << 'DKREPOEOF'\n"
        + render_repo({"version": p.get("version") or K8S_VERSION}) + "\nDKREPOEOF"],
    "extras": _collect_images,
    "manifest": lambda p: {"k8s_version": p.get("version") or K8S_VERSION,
                           "flannel_version": FLANNEL_VERSION,
                           "kubevip_version": KUBEVIP_VERSION},
    "name": lambda p, el: (f"kubernetes-offline-{p.get('version') or K8S_VERSION}-el{el}-"
                           f"{datetime.now().strftime('%Y%m%d')}.tar.gz"),
}

SPEC = {
    "key": "kubernetes", "name": "Kubernetes", "badge": "K8",
    "desc": "容器编排 · Kubeadm 单 Master / 3 Master HA",
    "modes": MODES,
    "form": FORM,
    "bundle_form": BUNDLE_FORM,
    "build_config": build_config,
    "validate_params": validate_params,
    "validate_overrides": lambda mode, ov: common.validate_overrides(SPEC, mode, ov),
    "validate_package": validate_package,
    "conf_rules": CONF_RULES,
    "preview": preview,
    "status": query_status,
    "run_deploy": lambda mode, config, ctx: runner.run_deploy(SPEC, mode, config, ctx),
    "run_teardown": lambda config, ctx: runner.run_teardown(SPEC, config, ctx),
    "run_bundle": lambda params, ctx: bundle_generic.run_bundle(BUNDLE, params, ctx),
    "teardown": teardown,
    "log_dirs": lambda c: ["/var/log/pods", "/var/log/containers"],
    "script_dir": lambda c: "/usr/local/bin",
    "offline_prepare": lambda config, ctx: bundle_generic.prepare_hosts(
        config, ctx, "kubernetes", TOOL_CHECK),
}


def register():
    from .. import registry
    registry.register(SPEC)
```

注意：Task 2 阶段 MODES 尚无 "deploy" 键、BUNDLE["extras"]=None——meta/预览/校验/卸载断言不触发部署；`has_bundle` 为 True（run_bundle 存在）。Task 3/4 补 deploy，Task 5 补 extras。

- [x] **Step 4: 注册组件**

`deploykit/__init__.py` register_all 末尾（qdrant.register() 之后）追加：

```python
    from .components import kubernetes
    kubernetes.register()
```

- [x] **Step 5: 重启服务并运行确认通过**

Run: `powershell -File .pgtest/tmp_restart_svc.ps1`；后台 `python server/app.py`；`python .pgtest/check_kubernetes.py`
Expected: 全部 PASS（约 40 项）。

- [x] **Step 6: Commit（铁律：跳过）**

> 证据（2026-12-13）：kubernetes.py 骨架 314 行创建 + register_all 挂接；重启服务后 check_kubernetes.py 40 项全 PASS（含 12 项非法提交 400、预览 override 回显、SSH 降级状态结构）。

---

### Task 3: 单 master 编排 + etcd 快照 + 在线真机闭环

**Files:**
- Modify: `deploykit/components/kubernetes.py`（query_status 之前插入编排函数；文件末尾 MODES 赋值）
- Create: `.pgtest/tmp_k8s_residue.py`
- Test: `.pgtest/check_kubernetes.py`（汇总尾之前插入）

- [x] **Step 1: 写失败测试（插入汇总尾之前）**

```python
# 7. 编排内部：join 解析 / deploy 注册
check("kubeadm deploy 已注册", callable(ks.MODES["kubeadm"].get("deploy")))
sample = ("Your Kubernetes control-plane has initialized successfully!\n"
          "kubeadm join 192.168.100.134:6443 --token abcdef.0123456789abcdef \\\n"
          "        --discovery-token-ca-cert-hash sha256:1234abcd\n"
          "kubeadm join 192.168.100.140:6443 --token abcdef.0123456789abcdef \\\n"
          "        --discovery-token-ca-cert-hash sha256:1234abcd \\\n"
          "        --control-plane --certificate-key deadbeef1234\n")
join, key = ks._parse_join(sample)
check("join 命令解析", join.startswith("kubeadm join 192.168.100.134:6443")
      and "--token abcdef.0123456789abcdef" in join and "sha256:1234abcd" in join
      and "--control-plane" not in join, join)
check("certificate-key 解析", key == "deadbeef1234", key)
check("空输出解析不抛异常", ks._parse_join("") == ("", ""))
```

- [x] **Step 2: 运行确认失败**

Run: `python .pgtest/check_kubernetes.py`
Expected: FAIL「kubeadm deploy 已注册」/ AttributeError `_parse_join`。

- [x] **Step 3: 实现编排（插入 query_status 定义之前）**

```python
def _system_prep(ssh, config):
    """逐台系统准备：swap/内核模块/sysctl/SELinux/包/containerd（幂等，标记防重）。"""
    ok, msg = common.run_cmds(ssh, [
        "swapoff -a",
        "[ -f /etc/fstab.dk-bak ] || cp /etc/fstab /etc/fstab.dk-bak",
        "sed -i -E 's/^([^#].*[[:space:]]swap[[:space:]].*)$/#dk-k8s# \\1/' /etc/fstab",
    ])
    if not ok:
        return False, msg
    ok, msg = common.write_remote_file(ssh, "/etc/modules-load.d/dk-k8s.conf",
                                     "overlay\nbr_netfilter\n")
    if not ok:
        return False, msg
    ok, msg = common.write_remote_file(
        ssh, "/etc/sysctl.d/dk-k8s.conf",
        "net.bridge.bridge-nf-call-iptables = 1\n"
        "net.bridge.bridge-nf-call-ip6tables = 1\n"
        "net.ipv4.ip_forward = 1\n")
    if not ok:
        return False, msg
    ok, msg = common.run_cmds(ssh, [
        "modprobe overlay", "modprobe br_netfilter", "sysctl --system >/dev/null",
        "getenforce | grep -q Enforcing && { setenforce 0; "
        "sed -i 's/^SELINUX=enforcing/SELINUX=permissive/' /etc/selinux/config; } || true",
    ])
    if not ok:
        return False, msg
    if not config.get("_OFFLINE"):
        ok, msg = common.write_remote_file(ssh, REPO_FILE, render_repo(config))
        if not ok:
            return False, msg
        ok, msg = common.install_deps(ssh, DEPS)
        if not ok:
            return False, msg
        ver = config["version"]
        ok, msg = common.run_cmds(
            ssh, [f"dnf install -y kubeadm-{ver} kubelet-{ver} kubectl-{ver} "
                  f"containerd.io-{CONTAINERD_VERSION}"], timeout=900)
        if not ok:
            return False, msg
    ok, msg = _containerd_setup(ssh, config)
    if not ok:
        return False, msg
    return common.run_cmds(ssh, ["systemctl enable --now containerd", "systemctl enable kubelet"])


def _ensure_images(ssh, config):
    """核心镜像 + flannel（+HA kube-vip）；离线/本地 tar 走 ctr import。"""
    if config.get("_OFFLINE"):
        return common.run_cmds(
            ssh, [f"ctr -n k8s.io images import {config['_OFFLINE_FILES']['images']}"], timeout=900)
    if config.get("images_tar"):
        remote = f"{config['rd']}/k8s-images.tar"
        ok, msg = common.run_cmds(ssh, [f"mkdir -p {config['rd']}"])
        if not ok:
            return False, msg
        if not ssh.upload_file(config["images_tar"], remote):
            return False, "镜像 tar 上传失败"
        return common.run_cmds(ssh, [f"ctr -n k8s.io images import {remote}"], timeout=900)
    cmds = [
        f"kubeadm config images pull --image-repository {IMAGE_REPO} "
        f"--kubernetes-version {config['k8s_ver']}",
        f"ctr -n k8s.io images pull ghcr.io/flannel-io/flannel:{FLANNEL_VERSION}",
    ]
    if config.get("_MODE") == "kubeadm_ha":
        cmds.append(f"ctr -n k8s.io images pull ghcr.io/kube-vip/kube-vip:{KUBEVIP_VERSION}")
    return common.run_cmds(ssh, cmds, timeout=1800)


def _apply_flannel(ssh, config):
    """控制端取 flannel manifest（失败回退目标机 curl），改写镜像源与 Network 后 apply。

    docker.io/flannel/ 前缀整体改 ghcr.io/flannel-io/（含 flannel-cni-plugin 初始化容器，
    探测已实证 ghcr 直连可用而 docker.io 不可达）。
    """
    st, body = common.probe_http(config["flannel_url"], timeout=30)
    if st != 200 or not body.strip():
        code, body, _ = ssh.exec_cmd(f"curl -fsSL --max-time 60 {config['flannel_url']}",
                                     print_output=False)
        if code != 0 or not (body or "").strip():
            return False, f"flannel manifest 下载失败: {config['flannel_url']}"
    body = body.replace("docker.io/flannel/", "ghcr.io/flannel-io/")
    body = body.replace('"Network": "10.244.0.0/16"', f'"Network": "{config["pod_subnet"]}"')
    ok, msg = common.write_remote_file(ssh, "/tmp/dk-k8s-flannel.yml", body, eof="DKFLANNEL")
    if not ok:
        return False, msg
    return common.run_cmds(ssh, ["kubectl apply -f /tmp/dk-k8s-flannel.yml"])


def _parse_join(text):
    """从 kubeadm init 输出解析 worker join 命令与 certificate-key（折行展平）。"""
    flat = re.sub(r"\\\s*\n\s*", " ", text or "")
    m = re.search(r"kubeadm join\s+\S+\s+--token\s+\S+\s+--discovery-token-ca-cert-hash\s+\S+", flat)
    c = re.search(r"--certificate-key\s+([0-9a-f]+)", flat)
    return (m.group(0) if m else ""), (c.group(1) if c else "")


def _kubeadm_init(ssh, config, node_ip, idx):
    """首 master init；返回 (ok, msg, join命令, certificate-key)。EL10 无 ebtables 时豁免重试。"""
    ok, msg = common.run_cmds(ssh, ["mkdir -p /etc/kubernetes"])
    if not ok:
        return False, msg, "", ""
    ok, msg = common.write_remote_file(ssh, "/etc/kubernetes/kubeadm.yaml",
                                     render_kubeadm_config(config, node_ip, idx))
    if not ok:
        return False, msg, "", ""
    cmd = "kubeadm init --config /etc/kubernetes/kubeadm.yaml --upload-certs"
    code, out, err = ssh.exec_cmd(cmd + " 2>&1", print_output=False, timeout=900)
    text = out or err or ""
    if code != 0 and "ebtables" in text:
        context.get_current().log("EL10 无 ebtables，preflight 豁免重试（如实记录）", level="warn")
        code, out, err = ssh.exec_cmd(
            cmd + " --ignore-preflight-errors=FileExisting--ebtables 2>&1",
            print_output=False, timeout=900)
        text = out or err or ""
    if code != 0:
        return False, text[-500:], "", ""
    join, cert_key = _parse_join(text)
    if not join:
        return False, "kubeadm init 成功但未解析到 join 命令", "", ""
    ok, msg = common.run_cmds(ssh, ["mkdir -p /root/.kube",
                                    "cp -f /etc/kubernetes/admin.conf /root/.kube/config"])
    if not ok:
        return False, msg, "", ""
    return True, "", join, cert_key


def _kubevip_manifest(ssh, config):
    """HA master 的 kube-vip static pod manifest（init/join 前写入，ARP 模式）。"""
    code, iface, _ = ssh.exec_cmd("ip route | awk '/default/ {print $5; exit}'", print_output=False)
    iface = (iface or "").strip()
    if not iface:
        return False, "未探测到默认路由网卡"
    return common.run_cmds(ssh, [
        "mkdir -p /etc/kubernetes/manifests",
        f"ctr -n k8s.io run --rm --net-host ghcr.io/kube-vip/kube-vip:{KUBEVIP_VERSION} vip "
        f"/kube-vip manifest pod --interface {iface} --address {config['vip']} "
        f"--controlplane --arp --leaderElection > /etc/kubernetes/manifests/kube-vip.yaml",
        # init 阶段 RBAC 绑定尚未创建，admin.conf(kubernetes-admin) 被拒 → hostPath 源改 super-admin.conf；
        # 容器内 mountPath 必须保持 admin.conf（kube-vip 固定读该路径，flag/env 均无效，实测）
        "sed -i 's|path: /etc/kubernetes/admin.conf|path: /etc/kubernetes/super-admin.conf|' "
        "/etc/kubernetes/manifests/kube-vip.yaml",
        "test -s /etc/kubernetes/manifests/kube-vip.yaml",
    ], timeout=300)


def _wait_nodes_ready(ssh, expected, tries=60, interval=5):
    for _ in range(tries):
        context.check_cancel()
        code, out, _ = ssh.exec_cmd("kubectl get nodes --no-headers 2>/dev/null", print_output=False)
        lines = [l for l in (out or "").splitlines() if l.strip()]
        if len(lines) >= expected and all(len(l.split()) > 1 and l.split()[1] == "Ready" for l in lines):
            return True
        ssh.exec_cmd(f"sleep {interval}", print_output=False)
    return False


def _verify_cluster(ssh, config):
    """kube-system 全 Pod 健康 + 两个 pause 测试 Pod 钉不同节点 Running（CNI 跨节点分配实证）。"""
    code, out, _ = ssh.exec_cmd("kubectl get pods -n kube-system --no-headers", print_output=False)
    bad = [l for l in (out or "").splitlines()
           if l.strip() and "Running" not in l and "Completed" not in l]
    if code != 0 or bad:
        return False, "kube-system Pod 未全部就绪: " + "; ".join(bad)[:300]
    nodes = config["node_ips"]
    names = [f"node{i}" for i in range(1, len(nodes) + 1)]
    targets = names[1:3] if len(names) >= 3 else names[:1]
    pod_tpl = """apiVersion: v1
kind: Pod
metadata:
  name: dk-verify-{i}
spec:
  nodeName: {node}
  containers:
  - name: pause
    image: {repo}/pause:3.9
  restartPolicy: Never
"""
    manifests = "\n---\n".join(pod_tpl.format(i=i, node=t, repo=IMAGE_REPO)
                               for i, t in enumerate(targets, 1))
    ok, msg = common.write_remote_file(ssh, "/tmp/dk-k8s-verify.yaml", manifests, eof="DKVERIFY")
    if not ok:
        return False, msg
    ok, msg = common.run_cmds(ssh, ["kubectl apply -f /tmp/dk-k8s-verify.yaml"])
    if not ok:
        return False, msg
    names = " ".join(f"dk-verify-{i}" for i in range(1, len(targets) + 1))
    for _ in range(36):
        context.check_cancel()
        code, out, _ = ssh.exec_cmd(f"kubectl get pods {names} --no-headers 2>/dev/null",
                                    print_output=False)
        lines = [l for l in (out or "").splitlines() if l.strip()]
        if len(lines) == len(targets) and all("Running" in l for l in lines):
            ssh.exec_cmd(f"kubectl delete pods {names} --wait=false", print_output=False)
            return True, ""
        ssh.exec_cmd("sleep 5", print_output=False)
    return False, "测试 Pod 180s 未 Running（CNI 异常）"


def _etcd_snapshot(ssh, config):
    """首 master：etcd 镜像提取 etcdctl + 每日快照定时器（保留 7 天），立即跑一次验证。"""
    code, out, _ = ssh.exec_cmd(
        f"kubeadm config images list --image-repository {IMAGE_REPO} "
        f"--kubernetes-version {config['k8s_ver']} | grep /etcd:", print_output=False)
    etcd_image = (out or "").strip().splitlines()[0] if code == 0 and (out or "").strip() else ""
    if not etcd_image:
        return False, "未解析到 etcd 镜像版本"
    ok, msg = common.run_cmds(ssh, [
        "mkdir -p /tmp/dk-k8s-etcd-mnt",
        f"ctr -n k8s.io images mount {etcd_image} /tmp/dk-k8s-etcd-mnt",
        "cp -f /tmp/dk-k8s-etcd-mnt/usr/local/bin/etcdctl /usr/local/bin/etcdctl",
        "ctr -n k8s.io images unmount /tmp/dk-k8s-etcd-mnt",
        "rmdir /tmp/dk-k8s-etcd-mnt",
        "chmod +x /usr/local/bin/etcdctl",
        "mkdir -p /var/lib/etcd-backup",
    ], timeout=300)
    if not ok:
        return False, msg
    script = """#!/bin/bash
# etcd 快照：每日 03:20（dk-etcd-snapshot.timer），保留 7 天
set -e
TS=$(date +%Y%m%d-%H%M%S)
ETCDCTL_API=3 /usr/local/bin/etcdctl \\
  --endpoints=https://127.0.0.1:2379 \\
  --cacert=/etc/kubernetes/pki/etcd/ca.crt \\
  --cert=/etc/kubernetes/pki/etcd/server.crt \\
  --key=/etc/kubernetes/pki/etcd/server.key \\
  snapshot save /var/lib/etcd-backup/snapshot-$TS.db
find /var/lib/etcd-backup -name 'snapshot-*.db' -mtime +7 -delete
"""
    ok, msg = common.write_remote_file(ssh, "/usr/local/bin/dk-etcd-snapshot.sh", script,
                                     eof="DKSNAP", mode="0755")
    if not ok:
        return False, msg
    service = """[Unit]
Description=etcd snapshot (deploykit)

[Service]
Type=oneshot
ExecStart=/bin/bash /usr/local/bin/dk-etcd-snapshot.sh
"""
    timer = """[Unit]
Description=Daily etcd snapshot

[Timer]
OnCalendar=*-*-* 03:20:00
Persistent=true

[Install]
WantedBy=timers.target
"""
    ok, msg = common.write_remote_file(ssh, "/usr/lib/systemd/system/dk-etcd-snapshot.service",
                                     service, eof="DKSNAP")
    if not ok:
        return False, msg
    ok, msg = common.write_remote_file(ssh, "/usr/lib/systemd/system/dk-etcd-snapshot.timer",
                                     timer, eof="DKSNAP")
    if not ok:
        return False, msg
    return common.run_cmds(ssh, [
        "systemctl daemon-reload",
        "systemctl enable --now dk-etcd-snapshot.timer",
        "systemctl start dk-etcd-snapshot.service",
        "test -s $(ls -1t /var/lib/etcd-backup/snapshot-*.db | head -1)",
    ], timeout=300)


def _skip_rest(config, hosts, from_idx, results, reason):
    ctx = context.get_current()
    for ip in hosts[from_idx:]:
        results[ip] = "failed"
        ctx.host_status(ip, "failed", f"前置节点失败跳过: {reason[:80]}")
    return False


def _prep_all(config, hosts, results, kubevip=False):
    """逐台系统准备 + 镜像（+HA master 的 kube-vip static pod）；失败则其余标记跳过。"""
    ctx = context.get_current()
    n = len(hosts)
    for i, ip in enumerate(hosts, 1):
        context.check_cancel()
        ctx.emit("stage", key="hosts", label=f"({i}/{n}) {ip} 系统准备与镜像",
                 percent=round((i - 1) / n * 60))
        ctx.host_status(ip, "running")
        ssh = common.ssh_for(config, ip)
        if ssh is None:
            results[ip] = "failed"
            ctx.host_status(ip, "failed", "SSH 连接失败")
            return _skip_rest(config, hosts, i, results, "SSH 连接失败")
        try:
            common.firewall_open(ssh, [config["api_port"], 10250, 10251, 10252, 2379, 2380],
                                 udp=[8472])
            ok, msg = _system_prep(ssh, config)
            if ok:
                ok, msg = _ensure_images(ssh, config)
            if ok and kubevip and ip in config["master_ips"]:
                ok, msg = _kubevip_manifest(ssh, config)
        finally:
            ssh.close()
        if not ok:
            results[ip] = "failed"
            ctx.host_status(ip, "failed", msg)
            return _skip_rest(config, hosts, i, results, msg)
        results[ip] = "ok"
        ctx.host_status(ip, "ok", "准备完成")
    return True


def _finish_cluster(config, master, n, ha=False):
    """公共验证尾：全 Ready + Pod 验证（+HA 角色/VIP）+ etcd 快照定时器。"""
    ctx = context.get_current()
    ctx.emit("stage", key="hosts", label="集群验证", percent=85)
    ssh = common.ssh_for(config, master)
    try:
        ok = _wait_nodes_ready(ssh, n)
        msg = "" if ok else "节点 300s 未全部 Ready"
        if ok:
            ok, msg = _verify_cluster(ssh, config)
        if ok and ha:
            code, out, _ = ssh.exec_cmd(
                "kubectl get nodes --no-headers | grep -c control-plane", print_output=False)
            ok = code == 0 and (out or "").strip() == "3"
            msg = "" if ok else "control-plane 节点数不为 3"
            if ok:
                code, _, _ = ssh.exec_cmd(f"ping -c1 -W2 {config['vip']} >/dev/null 2>&1",
                                          print_output=False)
                ok = code == 0
                msg = "" if ok else f"VIP {config['vip']} 不可达"
        if ok:
            ok, msg = _etcd_snapshot(ssh, config)
    finally:
        ssh.close()
    if ok:
        print(f"✅ Kubernetes 集群就绪: {n} 节点 Ready，测试 Pod 通过，etcd 快照已启用")
    else:
        print(f"❌ {msg}")
    return ok


def deploy_kubeadm(config):
    """单 master：全节点准备 → 首台 init + flannel → worker join → 验证 + etcd 快照。"""
    ctx = context.get_current()
    hosts = config["node_ips"]
    n = len(hosts)
    results = config.setdefault("_HOST_RESULTS", {})
    if not _prep_all(config, hosts, results):
        return False
    master = config["master_ips"][0]
    ctx.emit("stage", key="hosts", label=f"{master} kubeadm init", percent=60)
    ssh = common.ssh_for(config, master)
    try:
        ok, msg, join, _ = _kubeadm_init(ssh, config, master, 1)
        if ok:
            ok, msg = _apply_flannel(ssh, config)
    finally:
        ssh.close()
    if not ok:
        results[master] = "failed"
        ctx.host_status(master, "failed", msg)
        return _skip_rest(config, hosts, 1, results, msg)
    ctx.host_status(master, "ok", "控制面就绪")
    for j, ip in enumerate(hosts[1:], 2):
        context.check_cancel()
        ctx.emit("stage", key="hosts", label=f"({j}/{n}) {ip} join", percent=60 + round(j / n * 20))
        ctx.host_status(ip, "running")
        ssh = common.ssh_for(config, ip)
        code, out, err = ssh.exec_cmd(join + f" --node-name node{j} 2>&1",
                                      print_output=False, timeout=600)
        ssh.close()
        results[ip] = "ok" if code == 0 else "failed"
        ctx.host_status(ip, results[ip], "" if code == 0 else (out or err)[-200:])
        if code != 0:
            return False
    return _finish_cluster(config, master, n)
```

文件末尾（register 定义之前）追加：

```python
MODES["kubeadm"]["deploy"] = deploy_kubeadm
```

- [x] **Step 4: 静态验证**

Run: 重启服务后 `python .pgtest/check_kubernetes.py`
Expected: 全 PASS。

- [x] **Step 5: 创建残留检查脚本 `.pgtest/tmp_k8s_residue.py`**

```python
# -*- coding: utf-8 -*-
"""K8s 卸载残留检查：3 节点 × 14 项（rpm/unit/目录/repo/sysctl/modules/网卡/端口/etcdctl/fstab/离线目录/timer）。"""
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")
sys.path.insert(0, ".pgtest")
from server import store
from deploykit import common

CREDS = store.get_params("495993f02c5e")["hosts"][0]
SCRIPT = r'''
bad=0
for p in kubeadm kubelet kubectl containerd.io; do rpm -q $p >/dev/null 2>&1 && { echo "RESIDUE rpm $p"; bad=1; }; done
for u in kubelet containerd dk-etcd-snapshot; do systemctl list-unit-files 2>/dev/null | grep -q "^$u\." && { echo "RESIDUE unit $u"; bad=1; }; done
for d in /etc/kubernetes /var/lib/etcd /var/lib/kubelet /var/lib/containerd /etc/cni /var/lib/cni /run/flannel /var/lib/etcd-backup /root/.kube /soft/kubernetes_offline; do [ -e $d ] && { echo "RESIDUE dir $d"; bad=1; }; done
for f in /etc/yum.repos.d/dk-kubernetes.repo /etc/modules-load.d/dk-k8s.conf /etc/sysctl.d/dk-k8s.conf /usr/local/bin/etcdctl /usr/local/bin/dk-etcd-snapshot.sh /etc/fstab.dk-bak; do [ -e $f ] && { echo "RESIDUE file $f"; bad=1; }; done
ip link show cni0 >/dev/null 2>&1 && { echo "RESIDUE link cni0"; bad=1; }
ip link show flannel.1 >/dev/null 2>&1 && { echo "RESIDUE link flannel.1"; bad=1; }
ss -lnt | grep -E ':(6443|10250|2379|2380) ' && { echo "RESIDUE ports"; bad=1; }
systemctl list-unit-files 2>/dev/null | grep -q kubernetes-log-clean && { echo "RESIDUE log-clean timer"; bad=1; }
[ $bad -eq 0 ] && echo CLEAN || echo RESIDUE
'''
all_clean = True
for ip in ("192.168.100.134", "192.168.100.135", "192.168.100.136"):
    ssh = common.SSHClient(ip, CREDS["ssh_user"], CREDS["ssh_pass"],
                           port=int(CREDS.get("ssh_port") or 22))
    assert ssh.connect()
    code, out, err = ssh.exec_cmd(SCRIPT, print_output=False, timeout=120)
    ssh.close()
    text = (out or err).strip()
    print(f"--- {ip} ---\n{text}")
    all_clean = all_clean and text.endswith("CLEAN")
print("ALL CLEAN" if all_clean else "RESIDUE FOUND")
sys.exit(0 if all_clean else 1)
```

- [x] **Step 6: 真机在线部署（.134 master + .135/.136 worker）**

Run: `python .pgtest/mw_real.py deploy kubernetes kubeadm 3 x x`
Expected: RESULT: SUCCESS（预计 5~10 分钟，镜像拉取占大头）；失败则读 `data/logs/<task_id>.jsonl` 自行诊断修复重试。

- [x] **Step 7: 状态与快照实证**

Run: `python .pgtest/mw_real.py status kubernetes kubeadm 3 x x`
Expected: nodes detail「3/3 Ready」；另 SSH .134 确认 `ls -l /var/lib/etcd-backup/` 有非空 snapshot-*.db、`systemctl list-timers dk-etcd-snapshot.timer` 在列。

- [x] **Step 8: 卸载 + 残留检查**

Run: `python .pgtest/mw_real.py teardown <task_id>`；`python .pgtest/tmp_k8s_residue.py`
Expected: teardown SUCCESS；3 节点全 CLEAN（swap 已恢复：`swapon --show` 有条目）。

- [x] **Step 9: 计划勾选 + 证据注记；Commit（铁律：跳过）**

> 证据（2026-12-13）：在线部署 SUCCESS（task 2cb3f81f5f99，922s）；status 3/3 Ready · 9/9 Pods（node1/node2/node3）；
> etcd 快照 snapshot-20261213-225845.db 1.4MB + timer 次日 03:20；flannel 3/3 Running（kube-flannel ns）；测试 Pod 已清理；
> teardown SUCCESS + 3 节点 ALL CLEAN + swap 全恢复。
> 实测修复 4 处（代码/计划/设计文档已同步）：①ghcr blob CDN 仅 ~27KB/s → _pull_image 优先 ghcr.m.daocloud.io 代理拉取 tag 回原名（含 flannel-cni-plugin）；
> ②join 未带 --node-name 致两台 hostname 同为 localhost.localdomain 节点名冲突 → join 显式 --node-name node{j}；
> ③_verify_cluster 测试 Pod nodeName 误用 IP → 改节点名；④etcd 镜像 distroless 无 cp → ctr images mount + 宿主机 cp 提取 etcdctl。
> 另：基线 /var/lib/cni 为系统初装（2026-04-18）既有空目录，非部署残留，卸载后 ALL CLEAN。

---

### Task 4: HA 编排（kube-vip）+ 在线真机闭环

**Files:**
- Modify: `deploykit/components/kubernetes.py`（deploy_kubeadm 之后追加；末尾 MODES 赋值）
- Test: `.pgtest/check_kubernetes.py`（汇总尾之前插入）

- [x] **Step 1: 写失败测试（插入汇总尾之前）**

```python
# 8. HA 编排
check("kubeadm_ha deploy 已注册", callable(ks.MODES["kubeadm_ha"].get("deploy")))
hconf2 = ks.render_kubeadm_config(hcfg, "192.168.100.136", 3)
check("HA node3 渲染", "advertiseAddress: 192.168.100.136" in hconf2 and "name: node3" in hconf2)
import inspect
check("kube-vip hostPath 改 super-admin",
      "path: /etc/kubernetes/super-admin.conf" in inspect.getsource(ks._kubevip_manifest))
check("HA 卸载含 VIP 清理", "ip addr del 192.168.100.140/32" in ks.teardown(hcfg)["extra_cmd"])
check("单 master 卸载不含 VIP 清理", "ip addr del" not in ks.teardown(cfg)["extra_cmd"])
```

- [x] **Step 2: 运行确认失败**

Run: `python .pgtest/check_kubernetes.py`
Expected: FAIL「kubeadm_ha deploy 已注册」。

- [x] **Step 3: 实现 deploy_kubeadm_ha（deploy_kubeadm 之后）**

```python
def deploy_kubeadm_ha(config):
    """3 master HA：VIP 空闲检查 → 全节点准备 + kube-vip static pod → 首台 init →
    其余 master（--control-plane）/worker join → 恰 3 台去污点 → 验证 + etcd 快照。"""
    ctx = context.get_current()
    hosts = config["node_ips"]
    masters = config["master_ips"]
    n = len(hosts)
    results = config.setdefault("_HOST_RESULTS", {})
    ssh = common.ssh_for(config, masters[0])
    if ssh is None:
        print("❌ 首 master SSH 连接失败")
        return False
    code, _, _ = ssh.exec_cmd(f"ping -c1 -W2 {config['vip']} >/dev/null 2>&1", print_output=False)
    ssh.close()
    if code == 0:
        print(f"❌ VIP {config['vip']} 已被占用，请更换空闲 IP")
        return False
    if not _prep_all(config, hosts, results, kubevip=True):
        return False
    ctx.emit("stage", key="hosts", label=f"{masters[0]} kubeadm init（HA）", percent=60)
    ssh = common.ssh_for(config, masters[0])
    super_conf = ""
    try:
        ok, msg, join, cert_key = _kubeadm_init(ssh, config, masters[0], 1)
        if ok and not cert_key:
            ok, msg = False, "HA init 未返回 certificate-key"
        if ok:
            ok, msg = _apply_flannel(ssh, config)
        if ok:
            # join 的 master 不生成 super-admin.conf（实测），kube-vip 需从首 master 分发
            _, super_conf, _ = ssh.exec_cmd("cat /etc/kubernetes/super-admin.conf",
                                            print_output=False)
    finally:
        ssh.close()
    if not ok:
        results[masters[0]] = "failed"
        ctx.host_status(masters[0], "failed", msg)
        return _skip_rest(config, hosts, 1, results, msg)
    ctx.host_status(masters[0], "ok", "控制面就绪")
    for j, ip in enumerate(hosts[1:], 2):
        context.check_cancel()
        is_master = ip in masters
        label = "control-plane join" if is_master else "worker join"
        ctx.emit("stage", key="hosts", label=f"({j}/{n}) {ip} {label}",
                 percent=60 + round(j / n * 20))
        ctx.host_status(ip, "running")
        cmd = join + f" --node-name node{j}" + (f" --control-plane --certificate-key {cert_key}" if is_master else "")
        ssh = common.ssh_for(config, ip)
        code, out, err = ssh.exec_cmd(cmd + " 2>&1", print_output=False, timeout=600)
        if code == 0 and is_master and super_conf:
            # 补 super-admin.conf（hostPath 缺失时 kubelet 会自建目录，先 rmdir）+ 重启 kubelet 清 backoff
            ssh.exec_cmd("rmdir /etc/kubernetes/super-admin.conf 2>/dev/null; true",
                         print_output=False)
            wok, wmsg = common.write_remote_file(ssh, "/etc/kubernetes/super-admin.conf",
                                                 super_conf, eof="DKSUPER", mode="0600")
            if wok:
                ssh.exec_cmd("systemctl restart kubelet", print_output=False, timeout=120)
            else:
                code, out = 1, wmsg
        if code == 0 and is_master:
            # join 的 master 默认无 /root/.kube/config，补 copy 保证各 master kubectl 可用
            ssh.exec_cmd("mkdir -p /root/.kube && cp -f /etc/kubernetes/admin.conf /root/.kube/config",
                         print_output=False)
        ssh.close()
        results[ip] = "ok" if code == 0 else "failed"
        ctx.host_status(ip, results[ip], "" if code == 0 else (out or err)[-200:])
        if code != 0:
            return False
    if n == 3:
        ssh = common.ssh_for(config, masters[0])
        ssh.exec_cmd("kubectl taint nodes --all node-role.kubernetes.io/control-plane- "
                     ">/dev/null 2>&1 || true", print_output=False)
        ssh.close()
        print("ℹ️ 恰 3 台：已去 control-plane 污点，master 兼任 worker")
    return _finish_cluster(config, masters[0], n, ha=True)
```

文件末尾追加：

```python
MODES["kubeadm_ha"]["deploy"] = deploy_kubeadm_ha
```

- [x] **Step 4: 静态验证**

Run: 重启服务后 `python .pgtest/check_kubernetes.py`
Expected: 全 PASS。

- [x] **Step 5: 真机 HA 在线部署（3 master 兼 worker，VIP .140）**

Run: `python .pgtest/mw_real.py deploy kubernetes kubeadm_ha 3 x x '{\"vip\":\"192.168.100.140\"}'`
Expected: RESULT: SUCCESS；事件日志含「已去 control-plane 污点」；失败自行诊断修复重试。

- [x] **Step 6: 状态实证**

Run: `python .pgtest/mw_real.py status kubernetes kubeadm_ha 3 x x '{\"vip\":\"192.168.100.140\"}'`（mw_real.py status 已补 extra 透传）
Expected: 3/3 Ready；SSH .134 `kubectl get nodes` 3 行均 control-plane；`ping 192.168.100.140` 通；etcd 快照产物存在。

- [x] **Step 7: 卸载 + 残留检查**

Run: `python .pgtest/mw_real.py teardown <task_id>`；`python .pgtest/tmp_k8s_residue.py`
Expected: 3 节点全 CLEAN；控制端 `ping 192.168.100.140` 不再通（VIP 已释放）。

- [x] **Step 8: 计划勾选 + 证据注记；Commit（铁律：跳过）**

> 证据（2026-12-14）：HA 在线部署 SUCCESS（task e37b55f41379，681s）；status 三 master 均 running，3/3 Ready · 20/20 Pods，
> node1/node2/node3 均 control-plane；控制端 ping VIP .140 通；快照 snapshot-20261214-012414.db 1.9MB + timer 03:20；
> flannel 3/3 Running；测试 Pod 已清理；teardown SUCCESS（20s）+ 3 节点 ALL CLEAN + VIP 释放（ping 100% loss）+ swap 三台全恢复。
> 实测修复 5 处（代码/计划已同步）：①kube-vip 用 admin.conf 在 init 阶段被 RBAC 拒（kubernetes-admin 无 leases 权限）→
> hostPath 源改 super-admin.conf（system:masters）；②容器内 mountPath 必须保持 /etc/kubernetes/admin.conf（kube-vip 固定读该路径，
> KUBECONFIG env/--kubeconfig/--k8sConfigPath 均无效，ctr 隔离实验实证）；③kubeadm join --control-plane 不生成 super-admin.conf →
> init 后从首 master cat 分发到各 join master（先 rmdir kubelet 自建目录）+ 重启 kubelet 清 CrashLoopBackOff；
> ④teardown 后 VIP 地址残留（kube-vip 被杀来不及摘除）→ extra_cmd 补 ip addr del 兜底；⑤join master 无 /root/.kube/config 致
> status 误报 stopped → join 成功后补 copy admin.conf（现集群热补验证，Task 6 离线 HA 将完整重验代码路径）。
> 另：mw_real.py status 分支补 extra JSON 透传；静态套件扩至 49 项全 PASS。

---

### Task 5: 离线包制作（extras 镜像收集）+ 离线单 master 真机闭环

**Files:**
- Modify: `deploykit/components/kubernetes.py`（import shutil；_collect_images；BUNDLE["extras"] 赋值）
- Test: `.pgtest/check_kubernetes.py`（汇总尾之前插入）

- [x] **Step 1: 写失败测试（插入汇总尾之前）**

```python
# 9. 离线包 extras
check("BUNDLE extras 已实现", callable(ks.BUNDLE.get("extras")))
check("repo_setup 含 minor 源", "v1.30/rpm/" in ks.BUNDLE["repo_setup"]({})[0]
      and "dk-kubernetes.repo" in ks.BUNDLE["repo_setup"]({})[0])
check("manifest 含三版本", ks.BUNDLE["manifest"]({})["flannel_version"] == ks.FLANNEL_VERSION
      and ks.BUNDLE["manifest"]({})["kubevip_version"] == ks.KUBEVIP_VERSION)
check("离线包名含版本", "1.30.14" in ks.BUNDLE["name"]({}, "10"))
```

- [x] **Step 2: 运行确认失败**

Run: `python .pgtest/check_kubernetes.py`
Expected: FAIL「BUNDLE extras 已实现」（当前 None）。

- [x] **Step 3: 实现 _collect_images（BUNDLE 定义之前）并挂接**

头部 import 区追加 `import shutil`。函数：

```python
def _collect_images(helper, params, work, ctx):
    """辅助机收集容器镜像 tar：本地 rpms 装 kubeadm/containerd → 拉取 → export → 零残留清理。

    本地 images_tar 填写则直接复制不拉取。collect_rpms 已删 /tmp/dkbundle，
    故重新上传 work/rpms.tar.gz 到独立目录安装。
    """
    local = params.get("images_tar")
    if local and os.path.exists(local):
        dst = os.path.join(work, "k8s-images.tar")
        shutil.copy2(local, dst)
        ctx.log(f"使用本地镜像 tar: {local}")
        return [("images", dst)]
    ssh = common.SSHClient(helper["ip"], helper.get("ssh_user", "root"),
                           helper.get("ssh_pass", ""),
                           port=int(helper.get("ssh_port") or 22))
    if not ssh.connect():
        raise RuntimeError(f"辅助机 {helper['ip']} SSH 连接失败")
    remote = "/tmp/dkimg"
    try:
        ver = params.get("version") or K8S_VERSION
        if not ssh.upload_file(os.path.join(work, "rpms.tar.gz"), f"{remote}/rpms.tar.gz"):
            raise RuntimeError("辅助机上传 rpms 失败")
        cmds = [
            f"tar -xzf {remote}/rpms.tar.gz -C {remote}",
        ]
        for c in cmds:
            code, out, err = ssh.exec_cmd(c, print_output=False, timeout=1800)
            if code != 0:
                raise RuntimeError(f"辅助机镜像收集失败: {c[:80]} → {(err or out)[-300:]}")
        # --alldeps 闭包含比系统已装版本旧的基础包，直接全装会冲突（实测）；
        # 复用离线部署侧 NVR 过滤，无 python3-rpm 时兜底按包名剔除已安装 RPM
        script = bundle_generic.FILTER_SCRIPT.replace("/soft/pg_offline/rpms", f"{remote}/rpms")
        ok, msg = common.write_remote_file(ssh, f"{remote}/filter_rpms.py", script)
        if not ok:
            raise RuntimeError(f"辅助机写过滤脚本失败: {msg}")
        code, _, _ = ssh.exec_cmd(f"python3 {remote}/filter_rpms.py", print_output=False, timeout=300)
        if code != 0:
            ssh.exec_cmd(
                f"cd {remote}/rpms && for f in *.rpm; do "
                f"n=$(rpm -qp --qf '%{{NAME}}' \"$f\" 2>/dev/null); "
                f"rpm -q \"$n\" >/dev/null 2>&1 && rm -f \"$f\"; done",
                print_output=False, timeout=600)
        cmds = [
            f"dnf install -y {remote}/rpms/*.rpm >/dev/null 2>&1 || true",
            "command -v kubeadm && command -v containerd",
            # rpm 默认 config 禁用 CRI 插件，kubeadm pull 走 CRI API 会报 unknown service（实测）；
            # 与部署侧同口径生成 default config（CRI 启用）
            "mkdir -p /etc/containerd",
            "containerd config default > /etc/containerd/config.toml",
            "systemctl restart containerd",
            f"kubeadm config images pull --image-repository {IMAGE_REPO} --kubernetes-version v{ver}",
        ]
        for c in cmds:
            code, out, err = ssh.exec_cmd(c, print_output=False, timeout=1800)
            if code != 0:
                raise RuntimeError(f"辅助机镜像收集失败: {c[:80]} → {(err or out)[-300:]}")
        # ghcr 镜像复用部署侧实证链路：DaoCloud 代理优先 + tag 回原名（blob CDN 直连极慢）；
        # flannel-cni-plugin 为 flannel manifest init 容器必需，离线包必须一并收集
        for ref in (f"ghcr.io/flannel-io/flannel:{FLANNEL_VERSION}",
                    f"ghcr.io/flannel-io/flannel-cni-plugin:{FLANNEL_CNI_VERSION}",
                    f"ghcr.io/kube-vip/kube-vip:{KUBEVIP_VERSION}"):
            ok, msg = _pull_image(ssh, ref)
            if not ok:
                raise RuntimeError(f"辅助机镜像拉取失败: {ref} → {msg[-300:]}")
        for c in [f"ctr -n k8s.io images export {remote}/k8s-images.tar $(ctr -n k8s.io images ls -q)",
                  f"test -s {remote}/k8s-images.tar"]:
            code, out, err = ssh.exec_cmd(c, print_output=False, timeout=1800)
            if code != 0:
                raise RuntimeError(f"辅助机镜像导出失败: {c[:80]} → {(err or out)[-300:]}")
        dst = os.path.join(work, "k8s-images.tar")
        ssh.sftp.get(f"{remote}/k8s-images.tar", dst)
        ctx.log(f"镜像 tar 收集完成 ({os.path.getsize(dst) >> 20}MB)")
        return [("images", dst)]
    finally:
        for c in ["systemctl stop containerd >/dev/null 2>&1 || true",
                  "dnf remove -y kubeadm kubelet kubectl cri-tools kubernetes-cni containerd.io "
                  ">/dev/null 2>&1 || true",
                  "rm -f /etc/containerd/config.toml",
                  f"rm -f {REPO_FILE}", f"rm -rf {remote}"]:
            ssh.exec_cmd(c, print_output=False, timeout=600)
        ssh.close()
```

BUNDLE 中 `"extras": None,` 行替换为 `"extras": _collect_images,`（删掉原注释）。

- [x] **Step 4: 静态验证**

Run: 重启服务后 `python .pgtest/check_kubernetes.py`
Expected: 全 PASS。

- [x] **Step 5: 真机制包（辅助机 .135）**

Run: `python .pgtest/mw_real.py bundle kubernetes`
Expected: RESULT: SUCCESS（预计 3~6 分钟，镜像约 600MB）；产物 `data/bundles/kubernetes-offline-1.30.14-el10-<date>.tar.gz`；辅助机残留抽查：`rpm -q kubeadm containerd.io` 均 not installed、/tmp/dkimg 不存在。

- [x] **Step 6: 离线部署（单 master）**

Run: `python .pgtest/mw_real.py deploy kubernetes kubeadm 3 x x '{\"offline_bundle\":\"data/bundles/kubernetes-offline-1.30.14-el10-20261214.tar.gz\"}'`
Expected: RESULT: SUCCESS；事件日志确认离线通道（离线准备 + ctr import，无在线 pull）。

- [x] **Step 7: 状态/卸载/残留**

Run: status 同 Task 3 Step 7；`python .pgtest/mw_real.py teardown <task_id>`；`python .pgtest/tmp_k8s_residue.py`
Expected: 3/3 Ready + 快照产物；卸载 SUCCESS；3 节点全 CLEAN（含 /soft/kubernetes_offline）。

- [x] **Step 8: 计划勾选 + 证据注记；Commit（铁律：跳过）**

> 证据（2026-12-14）：制包 task **f1af38ce4410 SUCCESS（230s）**，产物 kubernetes-offline-1.30.14-el10-20261214.tar.gz **380.1MB**（rpms.tar.gz 148 包 + k8s-images.tar + manifest 三版本）；辅助机 .135 零残留（rpm 全 not installed、/tmp/dkimg・repo・config.toml 不存在、containerd inactive）。离线单 master 部署 task **dabdcfea9a37 SUCCESS（210s）**：事件日志离线准备→三机就绪，无在线 pull；status 3/3 Ready · 9/9 Pods；快照 snapshot-20261214-014532.db 1.4MB + timer 03:20；containerd.io-**1.7.27**（版本锁生效）。卸载 b03af15c163e SUCCESS（20s）+ 3 节点 ALL CLEAN。静态套件扩至 **56 项全 PASS**。
>
> 实测修复 4 处（均已同步代码与上方 BUNDLE 代码块）：
> 1. **dnf download --resolve 多架构冲突**：k8s Ali 源无 arch 子层，四架构同仓致 resolve 失败（--forcearch 无效，实测）→ BUNDLE rpms 包名限定 `.$(uname -m)`；同时 containerd.io 锁 1.7.27（裸名拉 2.4.3 latest，2.x config 结构不同会使部署侧 sed 失效）。
> 2. **repo_setup heredoc 结束符未独立成行**：render_repo 尾部无换行致 DKREPOEOF 写进 repo 文件 → 补 `\n` 再拼结束符。
> 3. **--alldeps 闭包含旧版基础包**（p11-kit/selinux-policy 比系统已装旧）直接全装冲突 → 复用离线部署侧 FILTER_SCRIPT NVR 过滤 + 无 python3-rpm 时兜底按包名剔除已安装 RPM。
> 4. **containerd rpm 默认 config 禁用 CRI 插件**，kubeadm config images pull 报 unknown service runtime.v1.ImageService → 与部署侧同口径 `containerd config default` 生成 config 后 restart；清理时删 config.toml。
>
> 另：计划原 cmds 遗漏 flannel-cni-plugin 镜像（flannel manifest init 容器必需）且裸拉 ghcr（blob CDN 实测极慢）→ 实现改为收集三镜像并复用 _pull_image（DaoCloud 代理优先 + tag 回原名 + 直连回退）。

---

### Task 6: 离线 HA 真机闭环 + 全量回归

**Files:**
- 无代码改动（验证性 Task；发现缺陷则修复对应模块并重跑）

- [x] **Step 1: 离线 HA 部署（复用 Task 5 离线包，含 kube-vip 镜像）**

Run: `python .pgtest/mw_real.py deploy kubernetes kubeadm_ha 3 x x '{\"vip\":\"192.168.100.140\",\"offline_bundle\":\"data/bundles/kubernetes-offline-1.30.14-el10-20261214.tar.gz\"}'`
Expected: RESULT: SUCCESS；日志确认离线通道。

- [x] **Step 2: 状态实证**

Expected: 3/3 Ready 且 3 control-plane；VIP .140 通；etcd 快照产物存在。

- [x] **Step 3: 卸载 + 残留**

Run: `python .pgtest/mw_real.py teardown <task_id>`；`python .pgtest/tmp_k8s_residue.py`
Expected: 3 节点全 CLEAN；VIP 释放。

- [x] **Step 4: 全量回归（20 套件）**

Run: 服务重启后逐个 `python .pgtest/check_*.py`（含新增 check_kubernetes.py；排除 tmp_* 与 mw_real）
Expected: 全绿；既有套件零改动（框架扩展缺省行为不变，组件数无硬断言）。若有 FAIL：先判断是否新组件引入的元数据变化，属实则更新断言（同 Task 2 先例），否则修框架。

- [x] **Step 5: aidbm/ 零改动核实**

Run: `git status --short aidbm/`
Expected: 无本次新增改动（仅允许既有已批准 ES track_total_hits 1 行破例）。

- [x] **Step 6: 计划勾选 + 证据注记；Commit（铁律：跳过）**

> 证据（2026-12-14）：离线 HA 部署 task **27bf2cafbd68 SUCCESS（220s，零代码修复一次通过）**；status 三 master 全 running「3/3 Ready · 20/20 Pods」，node1/2/3 均 control-plane v1.30.14；控制端 ping VIP .140 通（0% loss）；快照 snapshot-20261214-015052.db 1.9MB；kube-system 20 Running。卸载 4f14ad43acfd SUCCESS（20s）+ 3 节点 ALL CLEAN + VIP 释放（ping 100% loss）。全量回归 **22 个 check_*.py 套件全绿（FAILED_SUITES: NONE）**，既有套件零改动。`git status --short aidbm/` 仅既有已批准 ES track_total_hits 破例（1 文件 2+/1-），本次零新增。

---

### Task 7: 收尾（3.9.0 / README / 证据汇总）

**Files:**
- Modify: `pgdeploy/__init__.py`（`__version__ = "3.8.0"` → `"3.9.0"`）
- Modify: `server/static/index.html`（3 处 `?v=3.8.0` → `?v=3.9.0`，replace_all）
- Modify: `README.md`（组件矩阵加 Kubernetes 行）
- Modify: 本计划文件（勾选 + 证据表）

- [x] **Step 1: 版本号**

`pgdeploy/__init__.py`：`__version__ = "3.9.0"`；`server/static/index.html`：`?v=3.8.0` 全部替换 `?v=3.9.0`（app.js meta.version 占位默认值不动，实际由 /api/meta 下发）。

- [x] **Step 2: README 组件矩阵**

追加行（对齐既有格式）：

```markdown
| Kubernetes | kubeadm 单 Master（1+N，2~8 台）/ 3 Master HA（kube-vip，3~8 台） | v1.30.14 + containerd 1.7.27 + flannel v0.26.7；核心镜像 Ali 源、flannel/kube-vip 走 ghcr；etcd 每日快照保留 7 天 | 6443（另 10250/2379/2380，flannel 8472/udp） |
```

功能验证行补：K8s 全节点 Ready + 跨节点测试 Pod + etcd 快照。

- [x] **Step 3: 重启服务验证版本**

Run: 重启后经 merge_http.req（带登录会话，裸 urllib 会 401）取 /api/meta
Expected: 3.9.0；components 含 kubernetes（实测 17 组件 = pg + deploykit 16）。

- [x] **Step 4: 证据汇总落盘（本计划末尾追加）**

## 真机证据汇总（2026-12-13/14，Rocky 10.3 · .134/.135/.136）

| 验证项 | 结果 | 耗时 | task_id |
|---|---|---|---|
| kubeadm 在线 3 节点 | SUCCESS（3/3 Ready · 9/9 Pods + 测试 Pod + 快照 1.4MB） | 922s | 2cb3f81f5f99 |
| 在线卸载残留 CLEAN | SUCCESS + ALL CLEAN + swap 恢复 | — | 97af4fe47cb8 |
| kubeadm_ha 在线 3 master | SUCCESS（3/3 Ready · 20/20 Pods，3 control-plane + VIP 通 + 快照 1.9MB） | 681s | e37b55f41379 |
| HA 卸载残留 CLEAN + VIP 释放 | SUCCESS + ALL CLEAN + ping 100% loss + swap 恢复 | 20s | 096a2ab8c480 |
| 离线制包（rpms+镜像 extras） | SUCCESS（380.1MB，148 rpm + 镜像 tar，辅助机零残留） | 230s | f1af38ce4410 |
| kubeadm 离线 3 节点 | SUCCESS（3/3 Ready · 9/9 Pods，无在线 pull，containerd 1.7.27） | 210s | dabdcfea9a37 |
| 离线卸载残留 CLEAN | SUCCESS + ALL CLEAN | 20s | b03af15c163e |
| kubeadm_ha 离线 | SUCCESS（零代码修复一次通过，3 control-plane + VIP 通 + 快照 1.9MB） | 220s | 27bf2cafbd68 |
| 离线 HA 卸载残留 CLEAN | SUCCESS + ALL CLEAN + VIP 释放（ping 100% loss） | 20s | 4f14ad43acfd |
| 全量回归 | 22 个 check_*.py 套件全绿（含 check_kubernetes 56 项），既有套件零改动 | — | FAILED_SUITES: NONE |

关键实操结论：
- **ebtables 豁免未触发**：iptables-nft 替代后 kubeadm preflight 全程未拦（豁免分支保留作兼容兜底）。
- **flannel manifest**：控制端 raw.githubusercontent 直连超时，目标机 curl 回退链路实证有效（1.2s）。
- **镜像拉取**：ghcr blob CDN 直连仅 ~27KB/s，ghcr.m.daocloud.io 代理 28MB/146s；拉取后 tag 回 ghcr.io 原名，manifest 无需改 image 字段。
- **kube-vip 三步死锁链**（五次 HA 部署实测）：admin.conf RBAC 拒 leases → super-admin.conf；mountPath 固定 admin.conf 不可改（flag/env 均无效，ctr 隔离实验实证）→ 只改 hostPath 源；join master 不生成 super-admin.conf → 首 master 分发 + restart kubelet。
- **制包四坑**：k8s Ali 源四架构同仓致 dnf download --resolve 冲突（包名 .$(uname -m) 限定）；containerd.io 裸名拉 2.x latest（锁 1.7.27）；--alldeps 含旧版基础包（NVR 过滤）；rpm 默认 config 禁 CRI（default config 重生成）。
- **卸载兜底**：kube-vip 被杀来不及摘 VIP → ip addr del 兜底（两次 HA 卸载均实证释放）。
- aidbm/ 零新增改动（仅既有已批准 ES track_total_hits 破例）；版本 3.9.0，meta 17 组件。

- [x] **Step 5: 改动清单汇报（不提交，待用户指示）**

汇报范围：deploykit/common.py、deploykit/bundle_generic.py、deploykit/components/kubernetes.py（新）、deploykit/__init__.py、pgdeploy/__init__.py、server/static/index.html、README.md、.pgtest/ 新增脚本、docs/superpowers/ 设计与计划。

- [x] **Step 6: Commit（铁律：跳过，待用户指示）**