---
kind: error_handling
name: Flask API 层的 ValueError/RuntimeError 捕获与统一 JSON 错误响应
category: error_handling
scope:
    - '**'
source_files:
    - api/__init__.py
    - api/jdbc.py
    - api/clone.py
    - api/storage.py
    - app.py
    - core/clone_service.py
    - core/cdc/polling_base.py
    - core/deploy.py
    - core/crypto_pool.py
    - core/cross_host.py
    - core/data_mining.py
---

## 1. 采用的系统/方式

本项目没有自定义异常类、错误码枚举或全局 `@app.errorhandler`。错误处理完全基于 Python 内置异常（`ValueError`、`RuntimeError`、`FileNotFoundError`、`Exception`）在 Flask 路由层被逐个 `try/except` 捕获，并返回统一的 JSON 结构。

- Web 框架：Flask（蓝图 `api_bp`，前缀 `/api`）。
- 鉴权/CSF：通过 `api/__init__.py` 的 `@api_bp.before_request` 钩子集中拦截未登录和跨站请求，返回 `401` / `403`。
- 无全局异常处理器：`app.py` 中未注册任何 `@app.errorhandler`，未使用 `flask.abort`，也未定义业务异常基类。

## 2. 关键文件

- `api/__init__.py` — 蓝图聚合、全局鉴权/CSF 前置钩子、路径穿越防护 `safe_download_path`。
- `api/jdbc.py` — 典型示例：`_resolve_params` 抛出 `ValueError`，各路由用 `except ValueError` 返回 `400`，`except Exception` 返回 `500`。
- `api/clone.py` — 所有写操作调用 `core.clone_service`，用 `except ValueError as e` 转为 `{"error": str(e)}, 400`。
- `api/storage.py` — 存储后端测试/复制等接口用 `except Exception as e` 兜底，返回 `{"ok": False, "error": str(e)}` 或 `{"error": str(e)}, 400`。
- `core/clone_service.py`、`core/cdc/polling_base.py`、`core/deploy.py`、`core/crypto_pool.py`、`core/cross_host.py`、`core/data_mining.py` — 核心层抛出的业务异常类型。

## 3. 架构与约定

### 3.1 分层职责

| 层级 | 行为 |
|---|---|
| `core/*` | 抛出**语义明确的内置异常**：参数校验失败抛 `ValueError`；运行时故障（驱动不可用、SSH 超时、解密失败、不支持的类型）抛 `RuntimeError`；资源缺失抛 `FileNotFoundError`。 |
| `api/*` | 每个路由函数自行 `try/except`，将 `ValueError` 映射为 HTTP 400 + `{"error": ...}`，将未知异常映射为 400/500 + `{"success": False, "message": ...}` 或 `{"ok": False, "error": ...}`。 |
| `api/__init__._api_security_gate` | 在业务路由之前统一拦截未登录（401）和 CSRF（403）。 |
| `app.py` | 仅设置安全响应头（CSP/X-Frame-Options），不处理业务异常。 |

### 3.2 异常 → HTTP 状态码映射（按观察到的模式）

- `ValueError` → 400（客户端参数错误，如缺少 `db_type`、目标环境为空、克隆请求不存在）。
- `FileNotFoundError` → 404（如 JDBC 驱动下载时 jar 不存在）。
- `RuntimeError` → 通常被外层 `except Exception` 捕获后返回 400 或 500（取决于具体路由）。
- 未捕获异常 → 由 Flask 默认机制返回 500 HTML 页面（项目未覆盖此分支）。

### 3.3 鉴权与 CSRF 的错误路径

`api/__init__.py` 的 `_api_security_gate` 直接返回 `jsonify({"success": False, "error": "..."})`：
- 未登录：`401`，消息 `"未登录或会话已过期"`。
- 跨站 POST/PUT/DELETE/PATCH：`403`，消息 `"CSRF 校验失败：跨站请求被拒绝"`。
- 白名单路径 `/api/meta`、`/api/health` 跳过鉴权。

登录页 (`app.py`) 另有暴力破解保护：连续失败达到 `config.LOGIN_MAX_FAILS` 后锁定 IP，返回 `429`（JSON）或模板中的 `error` 字段。

### 3.4 路径安全

`api/__init__.safe_download_path` 强制要求下载路径必须是绝对路径且位于 `BACKUP_ROOT` 下，否则返回 `None`，调用方据此返回 400/404。这是仓库中唯一一处显式防御路径穿越的代码。

## 4. 约定与约束（描述性）

- **约定：核心层抛 `ValueError` 表示参数/数据无效，抛 `RuntimeError` 表示运行时/基础设施故障。** 证据：`core/clone_service.py` 对“记录不存在”“必填字段缺失”抛 `ValueError`；`core/cdc/polling_base.py`、`core/deploy.py`、`core/crypto_pool.py`、`core/cross_host.py` 对驱动不可用、SSH 超时、解密失败、不支持类型抛 `RuntimeError`。
- **约定：API 路由层对 `ValueError` 返回 400 + `{"error": str(e)}`。** 证据：`api/clone.py`、`api/jdbc.py`、`api/storage.py` 中多处 `except ValueError as e: return jsonify({"error": str(e)}), 400`。
- **约定：API 路由层对未知异常用 `except Exception as e` 兜底，返回 `{"success": False, "message": f"...", ...}` 或 `{"ok": False, "error": str(e)}`，状态码多为 400 或 500。** 证据：`api/jdbc.py` 的 `test-connection`、`list-databases`、`drivers/upload`、`drivers/<name>/delete` 等路由均如此处理。
- **约定：写操作需经 `@login_required` 装饰器，并由 `before_request` 钩子做二次校验。** 注释明确说明“即使个别路由遗漏 `@login_required`，也不会匿名可访问”。
- **约定：CSRF 校验依赖 `Origin`/`Referer` 头，同源放行，跨站返回 403。** 见 `api/__init__.py` 的 `_api_security_gate`。
- **约束：项目未定义自定义异常基类，也未注册全局 `@app.errorhandler`。** 因此未捕获的异常会走 Flask 默认 500 页面，而非结构化 JSON。
- **约束：登录失败次数超过 `config.LOGIN_MAX_FAILS` 后，IP 被锁定 `config.LOGIN_LOCK_MINUTES` 分钟，期间返回 429。** 见 `app.py` 的 `_login_locked` / `_register_login_fail`。
- **约束：下载接口必须通过 `safe_download_path` 校验，禁止任意文件读取。** 该函数是仓库内唯一的防路径穿越实现。