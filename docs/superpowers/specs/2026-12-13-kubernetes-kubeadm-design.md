# Kubernetes kubeadm 集群部署设计（第一期）

- 日期：2026-12-13
- 状态：已批准（方案 A：yum/rpm 路线 + v1.30 + flannel + kube-vip + etcd 快照定时器）；探测完成，结论见 §2
- 目标版本：3.9.0
- 交付结构：一个 kubernetes 组件，分期加模式。第一期 `kubeadm`（单 master）+ `kubeadm_ha`（3 master HA）；第二期 sealos、第三期 KubeKey 以新模式追加（各自独立 设计→计划→闭环）

## 1. 背景与目标

平台现有 15 组件均为二进制/源码/rpm 安装范式。本次新增 **Kubernetes 容器编排集群**部署：

- **kubeadm 模式**：1 master + N worker（2~8 台）
- **kubeadm_ha 模式**：3 master + N worker（3~8 台，kube-vip 提供 API VIP；恰 3 台时 master 兼任 worker，去 NoSchedule 污点）

技术选型（用户已批准）：kubeadm v1.30.14 + containerd.io 1.7.27（el10 原生 rpm）+ flannel v0.26.7（CNI）+ kube-vip v0.8.9（HA VIP）。
备份联动：AIDBM 无 k8s 引擎且 aidbm/ 零改动铁律 → 第一期不做 AIDBM 联动，部署侧内置 **etcd 快照定时器**（首 master，每日 03:20，保留 7 天）。

架构原则（沿用）：组件独立模块 `deploykit/components/kubernetes.py`、公共能力收敛 common/bundle_generic；
预览与部署同一渲染来源；不兼容项如实记录。文章链接被微信验证页拦截无法读取，方案按官方 kubeadm 流程 + 国内源适配独立设计（用户已确认工具路线）。

## 2. 真机探测结论（Rocky 10.3，192.168.100.134，2026-12-13）

| 项 | 结论 | 证据 |
|---|---|---|
| 系统前提 | ✅ 内核 6.12；overlay/br_netfilter 可加载；SELinux Permissive；**swap 开启（2 项）需部署时关闭** | tmp_k8s_probe.py |
| containerd 安装源 | ✅ Ali docker-ce **el10 原生源**有 containerd.io（1.7.23~2.4.3），选 1.7.27-3.1.el10（k8s 1.30 成熟搭配） | tmp_k8s_probe5.py（控制端 zstd 解析 primary） |
| k8s yum 源 | ✅ Ali kubernetes-new/core/stable/**v1.30/rpm/**（无 x86_64 子层，首探 404 为路径错）；包齐全：kubeadm/kubelet/kubectl/cri-tools/kubernetes-cni，kubeadm 至 **1.30.14** | probe2/probe4 |
| 核心镜像源 | ✅ registry.aliyuncs.com/google_containers 匿名 token 后 pause:3.9 manifest **HTTP 200** | tmp_k8s_probe6.py |
| flannel/kube-vip 镜像 | ⚠️ ghcr.io manifest 可达但 **blob CDN 实测仅 ~27KB/s**（28MB 需 18 分钟）；改走 **ghcr.m.daocloud.io 代理**（实测 28MB/146s，flannel/cni-plugin/kube-vip 三镜像均验证）拉取后 tag 回 ghcr.io 原名，失败回退直连；docker.io 不可达 | probe4 + 部署实测 |
| kubeadm 依赖 | ✅ conntrack-tools/socat/iproute-tc/ethtool/nftables EL10 有；**ebtables、iptables(legacy) EL10 无** → 装 iptables-nft 提供 iptables 命令；kubeadm preflight 若仍拦 ebtables 则 `--ignore-preflight-errors=FileExisting--ebtables` 如实记录 | probe/probe4 |
| 端口 | ✅ 6443/10250/2379/179/8472 全空闲；无 k8s 残留 | probe |
| 目标机无 zstd | ⚠️ el10 源 primary 为 .zst，目标机解不了 → 探测改控制端；**部署走 dnf 原生解析，不受影响** | probe4/probe5 |

**不兼容记录**：①EL10 无 ebtables/legacy iptables（iptables-nft 替代 + 必要时 preflight 豁免）；②docker.io 不可达且 ghcr blob CDN 极慢（flannel/cni-plugin/kube-vip 镜像优先 ghcr.m.daocloud.io 代理拉取后 tag 回 ghcr.io 原名，manifest 内 image 字段保持 ghcr 前缀）；③swap 开启需关闭并在卸载时恢复；④控制端 raw.githubusercontent 直连超时（目标机 curl 1.2s 可达，_apply_flannel 回退链路实证有效）；⑤kube-vip v0.8.9 **固定读容器内 /etc/kubernetes/admin.conf**（KUBECONFIG env / --kubeconfig / --k8sConfigPath 均无效，ctr 隔离实验实证），而 init 阶段 admin.conf（kubernetes-admin）被 RBAC 拒 leases → manifest 只把 hostPath **源** sed 为 super-admin.conf（system:masters），mountPath 保持 admin.conf；⑥`kubeadm join --control-plane` **不生成 super-admin.conf**（仅 init 生成），hostPath 缺失时 kubelet 自建目录致 kube-vip in-cluster fatal → init 后从首 master cat 分发到各 join master（先 rmdir 自建目录，mode 0600）并 restart kubelet 清 backoff；⑦teardown 时 kube-vip 被杀可能来不及摘除 VIP 地址 → extra_cmd 补 `ip addr del {vip}/32` 兜底（实测残留已清理）。其余全兼容。

## 3. 框架层小扩展（向后兼容，全部可选参数）

1. `common.firewall_open(ssh, ports, udp=())`：追加可选 UDP 端口（flannel vxlan 8472/udp）；缺省行为不变
2. `common._teardown_cmd`：td 支持可选 `pre_cmd`，在 stop units **之前**执行（kubeadm reset 需先于目录删除）；缺省行为不变
3. `bundle_generic.collect_rpms`：新增可选 `repo_setup=None` 命令列表，在 dnf download **之前**执行（k8s 辅助机注入 yum repo 用）；`make_bundle` 透传 `bspec.get("repo_setup")`
4. `bundle_generic.make_bundle`：bspec 支持可选 `extras(helper, params, work, ctx) -> [(key, 本地路径)]`，在 rpms 收集后调用，产物并入 files/sha256（k8s 镜像 tar 用）；缺省行为均不变

四处均为现网 15 组件零影响的增量；回归套件验证既有组件不受影响。

## 4. 组件设计（deploykit/components/kubernetes.py）

### 4.1 常量与版本
```
K8S_VERSION = "1.30.14"        # 表单可改，仓库粒度 v1.30
CONTAINERD_VERSION = "1.7.27"  # el10 rpm
FLANNEL_VERSION = "v0.26.7"    # ghcr.io/flannel-io/flannel
KUBEVIP_VERSION = "v0.8.9"     # ghcr.io/kube-vip/kube-vip
IMAGE_REPO = "registry.aliyuncs.com/google_containers"
DEPS = "conntrack-tools socat iproute-tc ethtool iptables-nft"
K8S_RPM_REPO = "https://mirrors.aliyun.com/kubernetes-new/core/stable/v1.30/rpm/"
DOCKER_RPM_REPO = "https://mirrors.aliyun.com/docker-ce/linux/centos/$releasever/$basearch/stable/"
```
repo 文件写 `/etc/yum.repos.d/dk-kubernetes.repo`（kubernetes 段 gpgcheck=0 + docker-ce 段，Ali 镜像站无独立 gpg key 路径，与既有组件 wget 直下范式一致）。

### 4.2 模式与表单
- `MODES["kubeadm"]`：label「Kubeadm 单 Master」，hosts min=2 max=8，role「node」，hint「第 1 台为 master，其余为 worker」，stage_weights {"hosts":100}
- `MODES["kubeadm_ha"]`：label「Kubeadm 高可用（3 Master）」，hosts min=3 max=8，role「node」，hint「前 3 台为 master（kube-vip），其余 worker；恰 3 台时 master 兼任 worker」
- FORM（7 字段）：
  1. `version` text 默认 1.30.14（watch/summary）
  2. `api_port` number 默认 6443（port，watch/summary）
  3. `pod_subnet` text 默认 10.244.0.0/16（flannel Network 随改）
  4. `vip` text **show_if=["kubeadm_ha"] required**，placeholder 192.168.100.140（同网段空闲 IP，校验 IPv4 且不在 hosts 内）
  5. `images_tar` file online_only wide（本地镜像 tar 可选，留空在线拉取）
  6. `url` text online_only wide（flannel manifest 下载地址覆盖，可选）
  7. `offline_bundle` text required offline_only bundle_pick
- BUNDLE_FORM：version + images_tar（本地镜像 tar 可选，填写则不拉取）
- build_config 派生：`master_ips`（kubeadm=[hosts[0]]，ha=hosts[:3]）、`worker_ips`（其余）、`node_ips` 全部、`k8s_ver=v{version}`、`flannel_manifest_url`（github raw 固定 tag，可 url 覆盖）
- validate_params：schema 校验 + ha 模式 vip IPv4 格式且 ∉ hosts

### 4.3 配置渲染（预览与部署同源）
- `render_kubeadm_config(config, node_ip)` → InitConfiguration（advertiseAddress=node_ip、nodeRegistration.name=node{i}、criSocket=unix:///run/containerd/containerd.sock）+ ClusterConfiguration（kubernetesVersion、imageRepository、networking.podSubnet/serviceSubnet=10.96.0.0/12、apiServer.certSANs=[vip,127.0.0.1]（ha）、controlPlaneEndpoint={vip}:{api_port}（ha））
- `render_containerd_conf(ssh)` → 目标机 `containerd config default` 生成完整 config.toml 后两处 sed：`SystemdCgroup = true`、`sandbox_image = "{IMAGE_REPO}/pause:3.9"`（部署时整文件回写；预览展示这两处关键改动的说明性片段，CONF_OVERRIDES["containerd_conf"] 填写时整文件生效）
- CONF_RULES：`kubeadm_conf`（readonly，两模式，逐台 advertiseAddress 不同）；`containerd_conf`（可编辑，validator 校验含 SystemdCgroup 与 sandbox_image）
- preview：kubeadm_conf（node1 视角 + 逐台派生说明）+ containerd_conf

### 4.4 系统准备 `_system_prep(ssh)`（逐台，幂等标记防重，吸取 system_optimize 教训）
1. swap：`swapoff -a` + fstab 含 swap 行先备份 `/etc/fstab.dk-bak`（仅首次）再注释；卸载时恢复
2. 内核模块：`/etc/modules-load.d/dk-k8s.conf`（overlay/br_netfilter）+ modprobe
3. sysctl：`/etc/sysctl.d/dk-k8s.conf`（net.bridge.bridge-nf-call-iptables=1、ip6tables=1、net.ipv4.ip_forward=1）+ `sysctl --system`
4. SELinux：Enforcing 时 `setenforce 0` + sed config（Permissive 已满足则跳过）
5. DEPS + repo 文件 + `dnf install -y kubeadm-{ver} kubelet-{ver} kubectl-{ver} containerd.io-{CONTAINERD_VERSION}`（在线；离线走 prepare_hosts 的 rpm 闭包）
6. containerd：写渲染 conf → `systemctl enable --now containerd`；kubelet `systemctl enable kubelet`（rpm 自带 unit，不启动，kubeadm 接管）

### 4.5 镜像准备 `_ensure_images(ssh, config)`
- 在线：`kubeadm config images pull --image-repository {IMAGE_REPO} --kubernetes-version {k8s_ver}`（核心 7 镜像）+ flannel v0.26.7 / flannel-cni-plugin v1.6.2-flannel1（+ ha 时 kube-vip）经 `_pull_image`：优先 ghcr.m.daocloud.io 代理拉取并 `ctr images tag --force` 回 ghcr.io 原名，失败回退 ghcr 直连；本地 images_tar 填写则 `ctr -n k8s.io images import` 替代全部拉取
- 离线：`ctr -n k8s.io images import {rd}/k8s-images.tar`（_OFFLINE_FILES["images"]）
- flannel manifest：控制端经 common.probe_http 下载 kube-flannel.yml（github raw，url 可覆盖）→ 改写 `docker.io/flannel/flannel:` → `ghcr.io/flannel-io/flannel:`、`"Network": "10.244.0.0/16"` → pod_subnet → 首 master `kubectl apply`

### 4.6 编排
**deploy_kubeadm（单 master）**：
1. 逐台 `_system_prep` + `_ensure_images`（worker 也导镜像，flannel/kube-proxy 调度即用）
2. 首台：写 kubeadm.yaml → `kubeadm init --config ... --upload-certs`（输出解析 join 命令与 certificate-key；ebtables preflight 被拦则追加豁免参数重试，事件日志如实记录）→ kubeconfig 到 /root/.kube/config → apply flannel
3. 其余：`kubeadm join {master}:{api_port} --token ... --discovery-token-ca-cert-hash ...`
4. 验证：轮询 `kubectl get nodes` 全 Ready（flannel 就绪前 NotReady 属正常，超时 300s）→ kube-system 全 Pod Running/Completed → 建 test 命名空间跑 pause 测试 Pod 至 Running（CNI 跨节点网络实证）→ 删 test 命名空间
5. 首 master：etcd 快照定时器（§4.8）

**deploy_kubeadm_ha**：
1. 逐台准备同上；3 台 master 都在 init/join **前**写 kube-vip static pod manifest：
   `ctr -n k8s.io run --rm --net-host ghcr.io/kube-vip/kube-vip:{ver} vip /kube-vip manifest pod --interface {默认路由网卡,自动探测} --address {vip} --controlplane --arp --leaderElection > /etc/kubernetes/manifests/kube-vip.yaml`；生成后 sed hostPath 源 `admin.conf` → `super-admin.conf`（init 阶段 RBAC 未绑定，见不兼容记录⑤；mountPath 不可改）
2. 首 master `kubeadm init --config ... --upload-certs`（controlPlaneEndpoint={vip}:{api_port}）→ flannel → `cat super-admin.conf` 留存供分发
3. 其余 master：`kubeadm join {vip}:{api_port} --control-plane --certificate-key ...`，成功后分发 super-admin.conf（rmdir kubelet 自建目录 → write_remote_file mode 0600 → restart kubelet 清 backoff，见不兼容记录⑥）+ 补 `cp admin.conf /root/.kube/config`（join master 默认无 kubeconfig，status 需要）；worker：普通 join
4. 恰 3 台时：`kubectl taint nodes --all node-role.kubernetes.io/control-plane-`（master 兼 worker）
5. 验证同单 master + `kubectl get nodes` 3 个 control-plane 角色 + VIP ping 通

失败语义：首 master 失败则其余标记 failed 跳过（同既有集群组件）。
防火墙：firewall_open(tcp=[api_port, 10250, 10251, 10252, 2379, 2380], udp=[8472])。

### 4.7 状态查询
首 master SSH：`kubectl get nodes -o wide` + kube-system Pod 统计 → detail「{ready}/{total} Ready · {pods} Pods」；pre 块 nodes 表 + ha 时 VIP；失败降级 systemctl is-active kubelet/containerd。

### 4.8 etcd 快照定时器（首 master）
- etcdctl 取自 etcd 镜像：`ctr -n k8s.io run --rm --net-host -v /usr/local/bin:/hostbin registry.aliyuncs.com/google_containers/etcd:3.5.15-0 etcdctl cp /usr/local/bin/etcdctl /hostbin/etcdctl`（版本随 kubeadm images list 实际值，部署时解析）
- `/usr/local/bin/dk-etcd-snapshot.sh`：`ETCDCTL_API=3 etcdctl --endpoints=https://127.0.0.1:2379 --cacert=/etc/kubernetes/pki/etcd/ca.crt --cert=/etc/kubernetes/pki/etcd/server.crt --key=/etc/kubernetes/pki/etcd/server.key snapshot save /var/lib/etcd-backup/snapshot-<ts>.db` + 保留 7 天清理
- `dk-etcd-snapshot.service`（oneshot）+ `.timer`（每日 03:20，Persistent=true），enable --now 并立即跑一次验证产物非空
- 日志清理：setup_log_cleanup(comp="kubernetes", log_dirs=["/var/log/pods", "/var/log/containers"])（journal 由 journald 自管不纳入）

### 4.9 卸载（teardown 声明式 + pre_cmd）
- `pre_cmd`：`kubeadm reset -f --cri-socket unix:///run/containerd/containerd.sock`（忽略未初始化报错）
- units：kubelet、containerd、dk-etcd-snapshot（timer 随 _teardown_cmd 的 log-clean 模式需显式列入 units 处理 .timer——实现时 units 列表停 .service，dk-etcd-snapshot.timer 经 extra_cmd 停删）
- extra_cmd：`dnf remove -y kubeadm kubelet kubectl cri-tools kubernetes-cni containerd.io`；`rm -f /etc/yum.repos.d/dk-kubernetes.repo /etc/modules-load.d/dk-k8s.conf /etc/sysctl.d/dk-k8s.conf /usr/local/bin/etcdctl /usr/local/bin/dk-etcd-snapshot.sh`；`ip link del cni0/flannel.1`（忽略不存在）；ha 时 `ip addr del {vip}/32 dev {默认路由网卡}` 兜底清理 kube-vip 残留 VIP（见不兼容记录⑦）；`iptables -F && iptables -t nat -F`（k8s 专用机）；fstab.dk-bak 存在则恢复；`systemctl daemon-reload`
- dirs：/etc/kubernetes /var/lib/etcd /var/lib/kubelet /var/lib/containerd /var/lib/dockershim /etc/cni /var/lib/cni /run/flannel /var/lib/etcd-backup /root/.kube /soft/kubernetes_offline /tmp/dk-k8s-*
- ports：[api_port, 10250, 2379, 2380]；无运行用户（root 体系）
- 派生键全部可从原部署参数重建（吸取 api_teardown 教训）；残留检查脚本覆盖：rpm 包/unit/目录/repo 文件/网卡/端口/etcdctl

### 4.10 离线包（BUNDLE）
- rpms：`kubeadm kubelet kubectl containerd.io conntrack-tools socat iproute-tc ethtool iptables-nft`；bspec `repo_setup` 命令列表在辅助机 collect_rpms 前写同款 dk-kubernetes.repo（§3.3），使 dnf download 能解析 kubeadm/containerd.io 及闭包
- extras：辅助机用已收集 rpms 本地装 kubeadm/containerd.io → 启动 containerd → `kubeadm config images pull` + ctr pull flannel/kube-vip → `ctr -n k8s.io images export k8s-images.tar <全部镜像>` → 停 containerd 并卸载 kubeadm/containerd.io、删 repo 文件（辅助机零残留）→ 返回 [(images, tar 路径)]；本地 images_tar 填写则直接复制不拉取
- downloads：[]（无发行包下载项，全部经 rpms+extras）；manifest 附 k8s_version/flannel_version/kubevip_version
- name：`kubernetes-offline-{ver}-el{el}-{date}.tar.gz`
- offline_prepare：bundle_generic.prepare_hosts(config, ctx, "kubernetes", TOOL_CHECK="kubeadm version && kubelet --version && kubectl version --client && containerd --version")

## 5. 收尾

- `deploykit/__init__.py register_all` 追加 kubernetes.register()
- 新增 `.pgtest/check_kubernetes.py` 静态套件（MODES 两模式/hosts 约束/FORM vip show_if/渲染 kubeadm·containerd/CONF_RULES 只读拒绝/teardown 键/BUNDLE extras/防火墙 udp）；既有套件零改动预期全绿（组件数无硬断言）
- 真机验证矩阵（.134/.135/.136）：
  1. kubeadm 在线（.134 master + .135/.136 worker）→ 3 Ready + 测试 Pod Running + etcd 快照产物 → 卸载残留全净
  2. kubeadm 离线（BUNDLE 制包 → 离线部署）→ 同上
  3. kubeadm_ha 在线（3 master 兼 worker，VIP 192.168.100.140）→ 3 control-plane Ready + VIP 通 + 测试 Pod → 卸载全净
  4. kubeadm_ha 离线 → 同上
- 版本 3.9.0（pgdeploy/__init__.py + index.html 3 处 ?v=）；README 组件矩阵加 Kubernetes 行；全量回归绿
- aidbm/ 零改动；不主动 git commit

## 6. 风险与缓解

| 风险 | 缓解 |
|---|---|
| EL10 无 ebtables，kubeadm preflight 拦截 | iptables-nft 替代；仍拦则 --ignore-preflight-errors 豁免并如实记录 |
| docker.io 不可达、ghcr blob CDN 仅 ~27KB/s | 镜像优先 ghcr.m.daocloud.io 代理拉取后 tag 回 ghcr.io 原名（实测 146s/28MB），失败回退直连 |
| flannel manifest github raw 下载不稳 | url 表单覆盖 + 控制端 probe_http 多试；失败如实报错 |
| swap 关闭影响其他服务 | 真机为 k8s 专用测试机；fstab 备份卸载恢复 |
| kube-vip ARP 模式 VIP 冲突 | vip 表单必填校验 ∉ hosts；部署前 ping 探测 VIP 空闲，占用即失败报错 |
| kube-vip init 阶段 RBAC 拒绝 / join master 缺 super-admin.conf | hostPath 源改 super-admin.conf + 首 master 分发后 restart kubelet（五次 HA 部署实测闭环，见不兼容记录⑤⑥） |
| 辅助机拉镜像耗时/残留 | extras 内 ctr export 后停服卸载 containerd；镜像约 600MB 制包预计 3~5 分钟 |
| worker join 时 flannel 未就绪 NotReady | 轮询 300s 容忍窗口；超时如实报失败可 teardown 重来 |
| 3 台 HA master 污点致测试 Pod 无法调度 | 恰 3 台自动去 control-plane 污点 |