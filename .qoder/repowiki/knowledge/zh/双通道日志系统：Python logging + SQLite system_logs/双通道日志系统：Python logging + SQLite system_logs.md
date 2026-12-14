---
kind: logging_system
name: 双通道日志系统：Python logging + SQLite system_logs
category: logging_system
scope:
    - '**'
source_files:
    - core/db.py
    - config.py
    - api/system.py
    - templates/logs.html
---

## 1. 使用的框架与工具

平台采用**两套并行**的日志机制，没有引入第三方日志库（如 loguru、structlog）：

- **进程级文件/控制台日志**：基于 Python 标准库 `logging`，由 `core/db.py::get_logger()` 统一创建。
- **持久化系统日志**：通过 `core/db.py::add_log()` 写入 SQLite 元数据库的 `system_logs` 表，供前端「系统日志」页面展示。

## 2. 关键文件

| 文件 | 作用 |
|---|---|
| `core/db.py` | 定义 `get_logger()`、`add_log()`、`system_logs` 表结构；初始化 `LOG_DIR` |
| `config.py` | 定义 `LOG_DIR = Path(os.environ.get("LOG_DIR", str(BASE_DIR / "logs")))`，默认输出到项目根 `logs/platform.log` |
| `api/system.py` | 暴露 `/api/logs`、`/api/logs/clear` 等 REST 接口，查询并清空 `system_logs` |
| `templates/logs.html` | 前端「系统日志」页面，支持按 level/source 筛选、自动刷新 |
| `core/cdc/base.py`、`core/engines/base.py`、`core/notifier.py` 等 | 通过 `db.get_logger(...)` 获取 logger 实例 |

## 3. 架构与约定

### 3.1 进程级日志（`logging`）

`core/db.py:1119-1131` 中的 `get_logger(name="backup")` 是统一的 logger 工厂：

- 首次调用时设置 `logger.setLevel(logging.INFO)`。
- 附加两个 handler：
  - `FileHandler(LOG_DIR / "platform.log", encoding="utf-8")`
  - `StreamHandler()`（stdout/stderr）
- 格式为 `%(asctime)s [%(levelname)s] %(name)s: %(message)s`。
- 重复调用返回已有 logger（通过检查 `logger.handlers` 是否非空实现幂等）。

各模块以包路径作为 logger name，例如：
- `api.system` → `logging.getLogger("api.system")`
- `core.crypto_pool` → `logging.getLogger("core.crypto_pool")`
- `core.global_dedup` → `logging.getLogger("core.global_dedup")`
- CDC/引擎类通过 `db.get_logger("rt.cdc")`、`db.get_logger(f"engine.{self.db_type}")` 动态命名。

### 3.2 持久化系统日志（SQLite `system_logs`）

`core/db.py:155-161` 定义表结构：

```sql
CREATE TABLE IF NOT EXISTS system_logs (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT,
    level     TEXT,
    source    TEXT,
    message   TEXT
);
```

写入入口 `add_log(level, source, message)`（`core/db.py:1134-1141`）：
- 使用 `now_iso()` 生成 ISO 时间戳。
- 直接 `INSERT INTO system_logs`，异常被吞掉（`try/except pass`），保证业务逻辑不因日志写入失败而中断。

### 3.3 前端展示

`templates/logs.html` 提供「系统日志」页面，字段映射为 `ts`（时间）、`level`（级别）、`source`（来源）、`message`（消息）。支持：
- 按 `level`（INFO/WARN/ERROR/DEBUG/全部）和 `source` 筛选。
- 每页条数（100/200/500/1000）。
- 自动刷新（5 秒间隔）。
- 清空日志（调用 `POST /api/logs/clear`）。

## 4. 约定与约束

- **Logger 获取方式**：模块内统一通过 `import db; logger = db.get_logger("xxx")` 或 `logging.getLogger("xxx")` 获取，避免直接 `logging.basicConfig`。
- **日志级别**：进程级默认 INFO；持久化日志接受任意字符串 level（INFO/WARN/ERROR/DEBUG/UNKNOWN），前端按 level 渲染不同颜色样式。
- **结构化字段**：持久化日志只有四个扁平字段 `ts/level/source/message`，没有 JSON 结构化字段；`source` 字段用于标识日志来源（如 `notify`、`api.system`、`rt.cdc` 等）。
- **日志落盘位置**：默认 `BASE_DIR/logs/platform.log`，可通过环境变量 `LOG_DIR` 覆盖；同时 stdout/stderr 也输出相同内容。
- **持久化日志不可用时的容错**：`add_log()` 对 SQLite 写入异常静默忽略，确保核心流程不受影响。
- **API 路由**：`/api/logs` 返回 `{logs, count, sources}`，`/api/logs/clear` 清空后返回删除条数，由 `api/system.py` 实现。
- **实时备份日志仓库**：另有独立的 `log_repository` 表（`core/db.py:545-554`）管理 RT 备份的 binlog/WAL 物理日志目录及配额，与 `system_logs` 用途不同。