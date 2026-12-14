---
kind: configuration_system
name: 基于环境变量 + config.json 覆盖的扁平配置系统
category: configuration_system
scope:
    - '**'
source_files:
    - config.py
    - app.py
    - run.py
    - start.sh
---

## 1. 采用的方案

备份平台使用一个**纯 Python 模块 `config.py`** 作为全局配置中心，不依赖任何第三方配置库（如 Pydantic Settings、dynaconf、python-dotenv）。配置加载遵循以下优先级：

1. **代码默认值**（硬编码在 `config.py`）
2. **环境变量**（通过 `os.environ.get("KEY", default)` 读取）
3. **可选的 `config.json`**（项目根目录下的 JSON 文件，启动时一次性覆盖顶层变量）

该模式在 `config.py` 第 5–7 行注释中明确声明：
```
优先级：代码默认值 < 环境变量 < config.json（若存在）。
生产环境请通过环境变量或 config.json 覆盖 SECRET_KEY / WEB_PASSWORD 等敏感项，不要直接把明文提交到版本库。
```

## 2. 关键文件

- `config.py` — 唯一配置源，定义所有运行时常量（路径、Web、安全、调度、RT 实时备份、通知、存储等）。
- `app.py` — Flask 应用入口，从 `config` 模块注入 `SECRET_KEY`、会话超时、监听地址等。
- `run.py` — 实际启动脚本，调用 `create_app()` 并启动调度器。
- `start.sh` — 部署脚本示例，演示通过 `export BACKUP_ROOT=...` 设置运行参数。

## 3. 架构与约定

### 3.1 运行时根目录自适应
`BASE_DIR` 根据是否被 PyInstaller 冻结自动切换：源码模式下为 `config.py` 所在目录；one-file 冻结模式下为可执行文件所在目录，确保 `backups/instance/logs` 等持久化目录不被放在临时解压目录 `_MEIPASS` 下。

### 3.2 路径类配置
所有路径型配置统一通过 `os.environ.get` 提供默认值，并以 `Path` 包装：
- `BACKUP_ROOT` → `backups/`
- `INSTANCE_DIR` → `instance/`
- `META_DB_PATH` → `instance/meta.db`
- `LOG_DIR` → `logs/`
- RT 相关：`RT_LOG_ROOT`、`RT_FILE_ROOT`、`RT_LOCK_FILE`

### 3.3 敏感信息处理
`SECRET_KEY` 不走普通环境变量直读，而是通过 `_load_or_create_secret_key()` 函数按以下顺序获取：
1. 环境变量 `SECRET_KEY`
2. `instance/auth_secret.json`（首次启动自动生成并持久化，保证重启会话不失效）
3. 兜底随机值（每次启动不同，会话会失效）

`WEB_USERNAME` / `WEB_PASSWORD` 同样支持环境变量覆盖，默认值为 `admin` / `admin123`，并在注释中强调生产环境必须覆盖。

### 3.4 布尔型配置
所有布尔开关统一采用 `.lower() == "true"` 判断，允许大小写不敏感的字符串输入，例如：
- `SCHEDULER_ENABLED`
- `COMPRESS_BY_DEFAULT`
- `RT_BACKUP_ENABLED`
- `RT_DB_FLUSH_LOGS`
- `RT_PG_CREATE_SLOT`
- `NOTIFY_ENABLED` / `NOTIFY_ON_SUCCESS` / `NOTIFY_ON_FAILURE`

### 3.5 分组式默认字典
非布尔配置以字典形式组织，便于前端/后端共享默认值：
- `NOTIFY_DEFAULTS`（通知通道）
- `REMOTE_DEFAULTS`（远程存储 SFTP 默认）
- `DEFAULT_PORTS`（各数据库默认端口）
- `DB_DISPLAY_NAMES`、`BACKUP_TYPE_DISPLAY_NAMES`、`BACKUP_MODE_DISPLAY_NAMES`、`BACKUP_STATUS_DISPLAY_NAMES`（国际化展示映射）

### 3.6 准 CDP 实时备份（Phase RT）独立配置域
从第 141 行开始集中管理 RT 相关开关，包括总开关、日志仓库、Supervisor tick、锁文件、RPO/RTO 目标、磁盘配额、告警抑制窗口等，全部可通过环境变量覆盖。

### 3.7 config.json 覆盖机制
文件末尾（第 184–193 行）实现了一个极简的 JSON 覆盖层：如果项目根存在 `config.json`，则解析其键值对，仅当键名存在于当前模块的 `globals()` 中时才进行覆盖。异常会被静默吞掉（`except Exception: pass`），保证即使 JSON 格式错误也不会阻止启动。

## 4. 约定与约束

- **所有配置项集中在 `config.py` 一个文件中**，没有分层配置文件（无 YAML/TOML/env 文件加载逻辑）。
- **新增配置项的统一写法**：使用 `os.environ.get("ENV_VAR_NAME", default_value)`，其中 `default_value` 是代码内合理的默认值。
- **敏感字段（SECRET_KEY、WEB_PASSWORD）禁止硬编码**：`config.py` 注释明确要求生产环境通过环境变量或 `config.json` 覆盖。
- **config.json 是可选且幂等的**：不存在时不影响启动；存在但格式错误时静默忽略；只覆盖已定义的顶层变量。
- **PyInstaller 兼容**：`BASE_DIR` 检测 `sys.frozen`，确保打包后数据目录位于可执行文件同级而非临时目录。
- **Flask 应用侧的配置注入**：`app.py` 将 `config.SECRET_KEY`、`config.SESSION_TIMEOUT`、`config.WEB_HOST`、`config.WEB_PORT` 等注入到 Flask app.config 或直接使用，未引入额外的配置中间件。
- **部署脚本约定**：`start.sh` 通过 `export BACKUP_ROOT=...` 暴露给 Python 进程，体现“环境变量优先”的部署约定。