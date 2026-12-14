# 插件管理API

<cite>
**本文引用的文件**   
- [api/plugins.py](file://api/plugins.py)
- [core/plugin_installer.py](file://core/plugin_installer.py)
- [core/plugin_catalog.py](file://core/plugin_catalog.py)
- [core/plugin_runtime.py](file://core/plugin_runtime.py)
- [core/plugins/manifests/mariabackup.json](file://core/plugins/manifests/mariabackup.json)
- [core/plugins/manifests/percona-xtrabackup-80.json](file://core/plugins/manifests/percona-xtrabackup-80.json)
- [core/plugins/manifests/pgbackrest.json](file://core/plugins/manifests/pgbackrest.json)
- [core/plugins/manifests/mongodb-database-tools.json](file://core/plugins/manifests/mongodb-database-tools.json)
- [core/plugins/manifests/redis-tools.json](file://core/plugins/manifests/redis-tools.json)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与可靠性](#性能与可靠性)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：API 参考](#附录api-参考)

## 简介
本参考文档面向“备份平台”的插件管理子系统，覆盖以下能力：
- 插件清单解析、分类聚合、推荐安装
- 插件安装、卸载、批量安装、状态查询与日志查看
- 目标主机（SSH）维度操作：远端环境探测、离线包下载与部署、包管理器安装
- 运行时依赖检查、版本探测、状态持久化
- 插件市场浏览、在线安装和本地部署的统一入口

该子系统以 Flask API 为入口，后端由插件目录、安装器与运行时分发模块组成；插件元数据通过 JSON 清单描述，支持 Linux 优先策略，并兼容本机与远端双场景。

## 项目结构
插件管理相关代码主要分布在以下位置：
- API 层：`api/plugins.py`
- 插件目录与清单：`core/plugin_catalog.py` + `core/plugins/manifests/*.json`
- 安装器与状态机：`core/plugin_installer.py`
- 运行时分发与远端探测：`core/plugin_runtime.py`

```mermaid
graph TB
Client["前端/调用方"] --> API["Flask API<br/>api/plugins.py"]
API --> Catalog["插件目录<br/>core/plugin_catalog.py"]
API --> Installer["安装器<br/>core/plugin_installer.py"]
API --> Runtime["运行时分发<br/>core/plugin_runtime.py"]
Catalog --> Manifests["JSON 清单<br/>core/plugins/manifests/*.json"]
Installer --> State["状态与日志<br/>core/plugins/state/*<br/>core/plugins/logs/*"]
Installer --> DB["数据库状态表<br/>plugin_host_state"]
Runtime --> SSH["远端主机<br/>SSH 执行/探测"]
```

**图表来源**
- [api/plugins.py:18-22](file://api/plugins.py#L18-L22)
- [core/plugin_catalog.py:24-25](file://core/plugin_catalog.py#L24-L25)
- [core/plugin_installer.py:39-46](file://core/plugin_installer.py#L39-L46)
- [core/plugin_runtime.py:19-19](file://core/plugin_runtime.py#L19-L19)

**章节来源**
- [api/plugins.py:1-17](file://api/plugins.py#L1-L17)
- [core/plugin_catalog.py:1-13](file://core/plugin_catalog.py#L1-L13)
- [core/plugin_installer.py:1-18](file://core/plugin_installer.py#L1-L18)
- [core/plugin_runtime.py:1-14](file://core/plugin_runtime.py#L1-L14)

## 核心组件
- 插件目录（Plugin Catalog）
  - 负责加载 manifests 目录下的 JSON 清单，提供插件列表、详情、分类、推荐等只读接口。
  - 提供本机与远端的依赖检测能力，返回二进制是否就绪、缺失项与已发现路径。
- 安装器（Plugin Installer）
  - 实现异步安装流程，支持本机与远端（SSH）两种模式。
  - 选择安装策略：离线下载优先，包管理器备选，纯手动指引兜底。
  - 维护状态文件与日志，并通过数据库表持久化安装结果。
- 运行时分发（Plugin Runtime）
  - 维护数据库自带物理工具映射与外部插件推导逻辑。
  - 提供远端 OS、包管理器探测，以及二进制存在性与版本探测。

**章节来源**
- [core/plugin_catalog.py:90-117](file://core/plugin_catalog.py#L90-L117)
- [core/plugin_catalog.py:123-187](file://core/plugin_catalog.py#L123-L187)
- [core/plugin_installer.py:201-257](file://core/plugin_installer.py#L201-L257)
- [core/plugin_runtime.py:25-62](file://core/plugin_runtime.py#L25-L62)
- [core/plugin_runtime.py:91-175](file://core/plugin_runtime.py#L91-L175)

## 架构总览
插件管理 API 的整体交互如下：

```mermaid
sequenceDiagram
participant FE as "前端"
participant API as "Flask API"
participant CAT as "插件目录"
participant INST as "安装器"
participant RUN as "运行时分发"
participant SSH as "远端主机"
participant DB as "数据库"
FE->>API : GET /api/plugins
API->>CAT : list_plugins(host_id?)
CAT-->>API : 插件列表+状态
API-->>FE : {ok, plugins, current_os, package_manager}
FE->>API : POST /api/plugins/{id}/install
API->>INST : install(id, host_id?)
INST->>RUN : remote_detect_os/package_manager(远端)
RUN-->>INST : OS/PM
INST->>INST : 选择策略(离线/包管理器/手动)
INST->>DB : upsert_plugin_host_state(installing)
INST-->>API : {ok, message}
API-->>FE : 200/400
FE->>API : GET /api/plugins/{id}/state
API->>INST : get_state(id, host_key)
INST-->>API : {status, progress, message}
API-->>FE : {ok, state}
```

**图表来源**
- [api/plugins.py:55-76](file://api/plugins.py#L55-L76)
- [api/plugins.py:202-213](file://api/plugins.py#L202-L213)
- [api/plugins.py:229-254](file://api/plugins.py#L229-L254)
- [core/plugin_installer.py:421-564](file://core/plugin_installer.py#L421-L564)
- [core/plugin_installer.py:569-800](file://core/plugin_installer.py#L569-L800)
- [core/plugin_runtime.py:91-118](file://core/plugin_runtime.py#L91-L118)

## 详细组件分析

### 插件清单解析与兼容性验证
- 清单字段要求：id、name、category、required_clients、packages 为必填。
- 每个清单定义：
  - required_clients：运行时必须存在的二进制名集合。
  - supports：关联的数据库类型（用于推荐与外部插件推导）。
  - packages.linux.fallback：离线包 URL、解压目录、binaries。
  - packages.linux.package_managers：apt/yum 安装命令与 binaries。
  - verify_after_install：安装后校验命令。
  - post_install_tips：安装后提示（如 PATH 配置）。
- 兼容性验证：
  - 当前 OS 匹配：根据 platform.system() 判定 linux/windows/macos。
  - 包管理器探测：apt/apt-get/yum/dnf 是否存在。
  - 依赖检查：shutil.which 或远端 _resolve_remote_bin 查找二进制。
  - 版本探测：远端执行 `<bin_path> --version` 取首行。

```mermaid
flowchart TD
Start(["开始"]) --> Load["加载清单 JSON"]
Load --> Validate{"必填字段齐全？"}
Validate --> |否| Error["记录错误并跳过"]
Validate --> |是| DetectOS["探测 OS/包管理器"]
DetectOS --> Strategy{"选择安装策略"}
Strategy --> |离线可用| Offline["下载并解压"]
Strategy --> |包管理器可用| PM["执行包管理器命令"]
Strategy --> |仅手动| Manual["返回手动指引"]
Offline --> Verify["校验 required_clients"]
PM --> Verify
Manual --> End(["结束"])
Verify --> Installed{"全部就绪？"}
Installed --> |是| Success["标记 installed/success"]
Installed --> |否| Warn["标记 success_with_warn 并提示"]
Success --> End
Warn --> End
```

**图表来源**
- [core/plugin_catalog.py:93-105](file://core/plugin_catalog.py#L93-L105)
- [core/plugin_catalog.py:31-56](file://core/plugin_catalog.py#L31-L56)
- [core/plugin_catalog.py:123-187](file://core/plugin_catalog.py#L123-L187)
- [core/plugin_installer.py:201-257](file://core/plugin_installer.py#L201-L257)
- [core/plugin_runtime.py:158-175](file://core/plugin_runtime.py#L158-L175)

**章节来源**
- [core/plugins/manifests/mariabackup.json:1-34](file://core/plugins/manifests/mariabackup.json#L1-L34)
- [core/plugins/manifests/percona-xtrabackup-80.json:1-39](file://core/plugins/manifests/percona-xtrabackup-80.json#L1-L39)
- [core/plugins/manifests/pgbackrest.json:1-38](file://core/plugins/manifests/pgbackrest.json#L1-L38)
- [core/plugins/manifests/mongodb-database-tools.json:1-34](file://core/plugins/manifests/mongodb-database-tools.json#L1-L34)
- [core/plugins/manifests/redis-tools.json:1-34](file://core/plugins/manifests/redis-tools.json#L1-L34)
- [core/plugin_catalog.py:93-117](file://core/plugin_catalog.py#L93-L117)
- [core/plugin_catalog.py:123-187](file://core/plugin_catalog.py#L123-L187)

### 插件安装、卸载与批量安装
- 安装流程（本机）：
  - 写入状态文件（running），落库 installing。
  - 选择策略：离线下载优先，包管理器备选，纯手动兜底。
  - 执行命令或下载解压，完成后校验 required_clients。
  - 写状态（success/success_with_warn/failed/manual），落库对应状态。
- 安装流程（远端）：
  - 探测远端 OS/包管理器。
  - 离线包：下载到本机 → SFTP 上传到远端 → 远端解压到 /opt/backup_plugins/<pid>。
  - 包管理器：远端执行 apt/yum 命令。
  - 验证：remote_check_clients 与 remote_bin_version。
  - 落库：upsert_plugin_host_state。
- 卸载：调用安装器的 uninstall 方法（按主机维度）。
- 批量安装：支持 ids 或 db_types 两种方式，自动拉取推荐列表并逐个派发安装任务。

```mermaid
sequenceDiagram
participant API as "API"
participant INST as "安装器"
participant RUN as "运行时分发"
participant SSH as "远端主机"
participant FS as "文件系统"
participant DB as "数据库"
API->>INST : install(pid, host_id?)
alt 本机
INST->>FS : 写入状态/日志
INST->>INST : 选择策略
INST->>INST : 执行命令/下载解压
INST->>INST : check_installed
INST->>DB : upsert_plugin_host_state
else 远端
INST->>RUN : remote_detect_os/package_manager
RUN-->>INST : OS/PM
INST->>INST : 选择策略
opt 离线包
INST->>FS : 下载离线包
INST->>SSH : SFTP 上传
INST->>SSH : 远端解压
end
opt 包管理器
INST->>SSH : 执行安装命令
end
INST->>RUN : remote_check_clients/bin_version
INST->>DB : upsert_plugin_host_state
end
INST-->>API : {ok, message}
```

**图表来源**
- [core/plugin_installer.py:421-564](file://core/plugin_installer.py#L421-L564)
- [core/plugin_installer.py:569-800](file://core/plugin_installer.py#L569-L800)
- [core/plugin_runtime.py:121-155](file://core/plugin_runtime.py#L121-L155)

**章节来源**
- [api/plugins.py:202-226](file://api/plugins.py#L202-L226)
- [api/plugins.py:144-184](file://api/plugins.py#L144-L184)
- [core/plugin_installer.py:201-257](file://core/plugin_installer.py#L201-L257)
- [core/plugin_installer.py:421-564](file://core/plugin_installer.py#L421-L564)
- [core/plugin_installer.py:569-800](file://core/plugin_installer.py#L569-L800)

### 状态查询与日志查看
- 状态查询：
  - 若存在历史状态文件，返回其 status、progress、message。
  - 若无历史状态，回退到清单中的 installed 标记，返回 idle/success。
- 日志查看：
  - 读取最近 200 行日志内容；若不存在则返回空字符串。
- 状态持久化：
  - 使用 plugin_host_state 表存储 host_key、plugin_id、status、method、extract_dir、found_paths、message 等。

```mermaid
flowchart TD
QStart(["请求状态/日志"]) --> ParseHost["解析 host_id -> host_key"]
ParseHost --> HasState{"存在状态文件？"}
HasState --> |是| ReturnState["返回状态对象"]
HasState --> |否| CheckCatalog["查询清单 installed 标记"]
CheckCatalog --> ReturnFallback["返回 fallback 状态"]
ReturnState --> LogCheck{"请求日志？"}
ReturnFallback --> LogCheck
LogCheck --> |是| ReadLog["读取最近 200 行"]
LogCheck --> |否| End(["结束"])
ReadLog --> End
```

**图表来源**
- [api/plugins.py:229-277](file://api/plugins.py#L229-L277)
- [core/plugin_installer.py:149-195](file://core/plugin_installer.py#L149-L195)

**章节来源**
- [api/plugins.py:229-277](file://api/plugins.py#L229-L277)
- [core/plugin_installer.py:130-162](file://core/plugin_installer.py#L130-L162)

### 插件市场浏览与推荐
- 分类聚合：返回所有 category 及其计数。
- 推荐安装：
  - 根据传入的 db_types 与目标主机 OS，筛选未安装、OS 适配且具备安装策略的插件。
  - 若不传 db_types，则返回全部候选（未安装 + OS 适配 + 策略可用）。
- 主机列表：返回本机选项与 SSH 主机列表，供前端渲染目标主机下拉框。

```mermaid
flowchart TD
Start(["开始"]) --> GetTypes["获取 db_types 参数"]
GetTypes --> ListPlugins["list_plugins(host_id?)"]
ListPlugins --> Filter["过滤：未安装 + OS 适配 + 策略可用"]
Filter --> MatchTypes{"匹配 db_types？"}
MatchTypes --> |是| Include["加入推荐列表"]
MatchTypes --> |否| Exclude["排除"]
Include --> End(["结束"])
Exclude --> End
```

**图表来源**
- [api/plugins.py:79-87](file://api/plugins.py#L79-L87)
- [api/plugins.py:119-141](file://api/plugins.py#L119-L141)
- [api/plugins.py:90-116](file://api/plugins.py#L90-L116)
- [core/plugin_catalog.py:495-543](file://core/plugin_catalog.py#L495-L543)

**章节来源**
- [api/plugins.py:79-116](file://api/plugins.py#L79-L116)
- [api/plugins.py:119-141](file://api/plugins.py#L119-L141)
- [core/plugin_catalog.py:495-543](file://core/plugin_catalog.py#L495-L543)

### 运行时环境检测、资源分配与隔离机制
- 环境检测：
  - 本机：platform.system() 与 shutil.which。
  - 远端：remote_detect_os、remote_detect_package_manager、remote_check_clients。
- 资源分配：
  - 离线包下载到 INSTALL_ROOT 临时文件，解压到 extract_dir（本机）或 /opt/backup_plugins/<pid>（远端）。
  - 状态文件与日志分别保存在 STATE_DIR 与 LOG_DIR。
- 隔离机制：
  - 主机维度：host_key 区分本地与远端，状态文件命名包含 safe_host_key。
  - 插件维度：safe_pid 避免路径冲突。
  - 安全：不直接 shell=True 执行用户输入；仅执行内置清单命令；SSL 证书失败时可按环境变量降级。

```mermaid
classDiagram
class PluginCatalog {
+detect_os() str
+detect_package_manager() Optional[str]
+check_installed(manifest, ssh_host) dict
+list_plugins(filter_category, filter_os, host_id) List[dict]
+get_plugin(pid, host_id) Optional[dict]
+categories() List[dict]
+recommend_for_host(db_types, host_id) List[dict]
}
class PluginInstaller {
+install(pid, host_id) dict
+uninstall(pid, host_id) dict
+get_state(pid, host_key) Optional[dict]
+_select_strategy(manifest) Optional[dict]
+_download_and_extract(strategy, pid, host_key) dict
+_run_command(cmd, pid, host_key, timeout) dict
}
class PluginRuntime {
+bundled_physical_tools(db_type) List[str]
+external_plugins_for_db_type(db_type) List[dict]
+remote_detect_os(ssh_host) str
+remote_detect_package_manager(ssh_host) Optional[str]
+remote_check_clients(ssh_host, tools) dict
+remote_bin_version(ssh_host, bin_path, args) Optional[str]
}
PluginCatalog --> PluginRuntime : "远端探测"
PluginInstaller --> PluginCatalog : "选择策略"
PluginInstaller --> PluginRuntime : "远端验证"
```

**图表来源**
- [core/plugin_catalog.py:31-56](file://core/plugin_catalog.py#L31-L56)
- [core/plugin_catalog.py:123-187](file://core/plugin_catalog.py#L123-L187)
- [core/plugin_installer.py:201-257](file://core/plugin_installer.py#L201-L257)
- [core/plugin_installer.py:345-413](file://core/plugin_installer.py#L345-L413)
- [core/plugin_runtime.py:91-175](file://core/plugin_runtime.py#L91-L175)

**章节来源**
- [core/plugin_catalog.py:31-56](file://core/plugin_catalog.py#L31-L56)
- [core/plugin_catalog.py:123-187](file://core/plugin_catalog.py#L123-L187)
- [core/plugin_installer.py:39-46](file://core/plugin_installer.py#L39-L46)
- [core/plugin_installer.py:345-413](file://core/plugin_installer.py#L345-L413)
- [core/plugin_runtime.py:91-175](file://core/plugin_runtime.py#L91-L175)

## 依赖关系分析
- API 层依赖：
  - auth.login_required：鉴权装饰器。
  - core.plugin_catalog：清单与状态聚合。
  - core.plugin_installer：安装/卸载/状态。
  - core.plugin_runtime：远端探测与工具映射。
- 清单依赖：
  - 各 JSON 清单声明 required_clients、supports、packages 等字段，驱动安装策略与依赖检查。
- 运行时依赖：
  - core.remote_dump：SSH 连接、命令执行、SFTP 上传、远程二进制解析。
  - core.db：插件主机状态持久化。

```mermaid
graph LR
API["api/plugins.py"] --> Catalog["core/plugin_catalog.py"]
API --> Installer["core/plugin_installer.py"]
API --> Runtime["core/plugin_runtime.py"]
Catalog --> Manifests["core/plugins/manifests/*.json"]
Installer --> RemoteDump["core.remote_dump"]
Installer --> DB["core.db"]
Runtime --> RemoteDump
```

**图表来源**
- [api/plugins.py:18-22](file://api/plugins.py#L18-L22)
- [core/plugin_catalog.py:24-25](file://core/plugin_catalog.py#L24-L25)
- [core/plugin_installer.py:36-36](file://core/plugin_installer.py#L36-L36)
- [core/plugin_runtime.py:19-19](file://core/plugin_runtime.py#L19-L19)

**章节来源**
- [api/plugins.py:18-22](file://api/plugins.py#L18-L22)
- [core/plugin_catalog.py:24-25](file://core/plugin_catalog.py#L24-L25)
- [core/plugin_installer.py:36-36](file://core/plugin_installer.py#L36-L36)
- [core/plugin_runtime.py:19-19](file://core/plugin_runtime.py#L19-L19)

## 性能与可靠性
- 异步安装：后台线程执行，避免阻塞 HTTP 请求；前端轮询状态与日志。
- 超时控制：命令执行默认 1800 秒，下载与解压有独立超时。
- SSL 降级：证书验证失败时自动降级为非严格模式，可通过环境变量强制严格校验。
- 状态持久化：安装过程持续更新状态文件与数据库表，确保中断恢复与可观测性。
- 日志保留：每条命令与输出追加到日志文件，便于排错。

**章节来源**
- [core/plugin_installer.py:263-295](file://core/plugin_installer.py#L263-L295)
- [core/plugin_installer.py:317-342](file://core/plugin_installer.py#L317-L342)
- [core/plugin_installer.py:421-564](file://core/plugin_installer.py#L421-L564)
- [core/plugin_installer.py:569-800](file://core/plugin_installer.py#L569-L800)

## 故障排查指南
- 常见错误与处理：
  - 包管理器安装失败：检查 stderr_tail 与日志末尾，确认命令是否正确、权限是否足够。
  - 离线包下载失败：检查网络连通性与 SSL 证书；必要时设置 BACKUP_PLATFORM_STRICT_SSL=1 强制严格校验。
  - 远端解压失败：检查 SFTP 上传与远端 tar 命令执行结果。
  - 依赖二进制未找到：将 extract_dir/bin 加入 PATH 或创建软链接。
- 定位步骤：
  - 通过 /plugins/{id}/log 查看最近 200 行日志。
  - 通过 /plugins/{id}/state 查看当前状态与进度。
  - 检查 plugin_host_state 表中的 method、extract_dir、found_paths、message。

**章节来源**
- [api/plugins.py:257-277](file://api/plugins.py#L257-L277)
- [core/plugin_installer.py:492-503](file://core/plugin_installer.py#L492-L503)
- [core/plugin_installer.py:656-730](file://core/plugin_installer.py#L656-L730)
- [core/plugin_installer.py:528-563](file://core/plugin_installer.py#L528-L563)

## 结论
插件管理 API 提供了完整的插件生命周期管理能力，涵盖清单解析、依赖检查、版本探测、安装策略选择、状态持久化与日志追踪。系统以 Linux 优先为目标，支持本机与远端双场景，并通过 JSON 清单实现可扩展的插件生态。建议在生产环境中：
- 明确目标主机的 OS 与包管理器，确保安装策略可用。
- 合理配置离线包源与网络策略，保障下载稳定性。
- 定期查看插件状态与日志，及时处理 success_with_warn 与 failed 状态。
- 对敏感操作启用严格 SSL 校验，提升安全性。

## 附录：API 参考

### 列出插件
- 方法：GET
- 路径：/api/plugins
- 查询参数：
  - category：按分类过滤
  - host_id：指定目标主机（本机不传或传 0）
- 响应体：
  - ok：布尔
  - plugins：插件列表（不含完整 manifest）
  - current_os：当前操作系统
  - package_manager：当前包管理器
  - host_id：目标主机 ID

**章节来源**
- [api/plugins.py:55-76](file://api/plugins.py#L55-L76)

### 列出分类
- 方法：GET
- 路径：/api/plugins/categories
- 响应体：
  - ok：布尔
  - total：分类总数
  - categories：分类列表（含 count）

**章节来源**
- [api/plugins.py:79-87](file://api/plugins.py#L79-L87)

### 列出目标主机
- 方法：GET
- 路径：/api/plugins/hosts
- 响应体：
  - ok：布尔
  - hosts：主机列表（含本机选项与 SSH 主机）

**章节来源**
- [api/plugins.py:90-116](file://api/plugins.py#L90-L116)

### 推荐插件
- 方法：GET
- 路径：/api/plugins/recommend
- 查询参数：
  - db_types：逗号分隔的数据库类型列表（可选）
  - host_id：指定目标主机
- 响应体：
  - ok：布尔
  - current_os：当前操作系统
  - package_manager：当前包管理器
  - count：推荐数量
  - plugins：推荐插件列表
  - host_id：目标主机 ID

**章节来源**
- [api/plugins.py:119-141](file://api/plugins.py#L119-L141)

### 批量安装
- 方法：POST
- 路径：/api/plugins/batch-install
- 请求体：
  - ids：插件 ID 列表
  - 或 db_types：数据库类型列表（自动拉取推荐）
  - host_id：目标主机 ID（可选）
- 响应体：
  - ok：布尔
  - queued：已排队安装的插件 ID 列表
  - failed：失败的插件信息（含 error）
  - host_id：目标主机 ID

**章节来源**
- [api/plugins.py:144-184](file://api/plugins.py#L144-L184)

### 获取插件详情
- 方法：GET
- 路径：/api/plugins/{id}
- 查询参数：
  - host_id：指定目标主机
- 响应体：
  - ok：布尔
  - plugin：插件详情（含完整 manifest 与当前 OS 匹配策略）

**章节来源**
- [api/plugins.py:187-199](file://api/plugins.py#L187-L199)

### 安装插件
- 方法：POST
- 路径：/api/plugins/{id}/install
- 请求体：
  - host_id：目标主机 ID（可选）
- 响应体：
  - ok：布尔
  - message：安装结果消息

**章节来源**
- [api/plugins.py:202-213](file://api/plugins.py#L202-L213)

### 卸载插件
- 方法：POST
- 路径：/api/plugins/{id}/uninstall
- 请求体：
  - host_id：目标主机 ID（可选）
- 响应体：
  - ok：布尔
  - message：卸载结果消息

**章节来源**
- [api/plugins.py:216-226](file://api/plugins.py#L216-L226)

### 查询安装状态
- 方法：GET
- 路径：/api/plugins/{id}/state
- 查询参数：
  - host_id：指定目标主机
- 响应体：
  - ok：布尔
  - state：状态对象（含 status、progress、message）

**章节来源**
- [api/plugins.py:229-254](file://api/plugins.py#L229-L254)

### 查看安装日志
- 方法：GET
- 路径：/api/plugins/{id}/log
- 查询参数：
  - host_id：指定目标主机
- 响应体：
  - ok：布尔
  - log：最近 200 行日志内容

**章节来源**
- [api/plugins.py:257-277](file://api/plugins.py#L257-L277)