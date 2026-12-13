# pgclusterinstall × AIDBM 合并实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 backup-platform（AIDBM v4.2.6）以 git subtree 零改动收编进当前仓库，单端口单进程统一登录，部署平台挂 `/deploy`，AIDBM 占根路径。

**Architecture:** FastAPI 主应用 = `/deploy` 部署子应用（原生 ASGI，WS 无损）+ 根路径 `a2wsgi.WSGIMiddleware` 挂载 AIDBM Flask；唯一桥接点 `server/aidbm_bridge.py`（引导/验票/导航注入）；AIDBM 数据经其原生环境变量重定向到 `data/aidbm/`。

**Tech Stack:** FastAPI + uvicorn + a2wsgi / Flask + APScheduler（AIDBM 自带）/ git subtree / Vue3 免构建前端

**设计依据:** `docs/superpowers/specs/2026-12-13-aidbm-merge-design.md`（已批准，含全部已核实事实）

## 全局约定

- **提交策略**：按项目惯例不主动 git commit；唯一例外 Task 1 的 `git subtree add`（该命令本身产生提交，属合并操作必需）。其余任务完成后统一等用户指示提交。
- **服务重启套路**（Windows PowerShell）：
  ```powershell
  # 找 PID：python -c "import subprocess,re; out=subprocess.run(['netstat','-ano'],capture_output=True,text=True).stdout; print([l.split()[-1] for l in out.splitlines() if ':8765' in l and 'LISTENING' in l])"
  taskkill /F /PID <pid>
  # 后台启动（Bash is_background=true）：python server/app.py
  ```
  PowerShell 中 `python -c` 含管道/复杂引号会解析失败 → 写临时 .py 脚本执行。
- **测试基线**：服务默认 `http://127.0.0.1:8765`；AIDBM 内置账号 `admin/admin123`（全新 meta.db 首次登录种子）；三台 VM `192.168.100.134/135/136` root/123456。
- **铁律**：`aidbm/` 内任何文件禁止修改（Task 7 用 `git status --porcelain aidbm/` 验证为空）。
- **已核实事实**（实现时直接依赖，勿再怀疑）：AIDBM 调度器关闭函数为 `core.scheduler.stop_scheduler()`；`/login` POST JSON 返回 `{"ok":true,...}`、表单 POST 才走 `?next=` 302 回跳；`/api/*` 全局钩子未登录返回 401 JSON、CSRF 为 Origin/Referer 同源校验（无 token）；RBAC 建用户 `POST /api/rbac/users` 字段 `{username,password,role,display_name}`（强口令策略开启时需 ≥8 位含大小写数字）；AIDBM HTML 响应无 gzip、CSP 允许 unsafe-inline。

## 文件结构总览

| 文件 | 动作 | 职责 |
|---|---|---|
| `aidbm/`（整目录） | subtree 新增 | AIDBM v4.2.6 原样，零改动 |
| `server/aidbm_bridge.py` | 新建 | 引导（env/锁/create_app/后台）+ 验票 + 鉴权中间件 + 导航注入 |
| `server/app.py` | 改造 | `app`→`deploy_app` 机械改名；新增 `build_app()` 组装主应用；WS 自验 |
| `server/static/index.html` | 修改 | 4 处资源引用加 `/deploy` 前缀；侧边栏「备份灾备」入口；?v=3.6.0 |
| `server/static/app.js` | 修改 | api() 前缀+401 跳转；WS URL 前缀+4401 跳转 |
| `pgdeploy/__init__.py` | 修改 | 版本 3.5.1→3.6.0 |
| `.pgtest/merge_http.py` | 新建 | 测试共享助手：/deploy 前缀 + 登录 cookie + 直连 opener |
| `.pgtest/web_deploy.py` | 修改 | api() 委托 merge_http |
| `.pgtest/check_*.py`（11 个） | 修改 | 本地 req 替换为 merge_http.req |
| `.pgtest/check_merge.py` | 新建 | 合并专项 API 校验套件 |
| `desktop.py` / `main.spec` / `README.md` / `requirements.txt` | 修改 | 入口/打包/文档/依赖 |

---

### Task 1: subtree 收编 + 依赖合并（P1）

**Files:**
- Create: `aidbm/`（整目录，来自上游 v4.2.6）
- Modify: `requirements.txt`、`.gitignore`（核对）

- [ ] **Step 1: 收编上游标签**

```powershell
git remote add aidbm-upstream https://github.com/Zhh9126/backup-platform.git
git fetch aidbm-upstream --tags
git subtree add --prefix=aidbm aidbm-upstream v4.2.6 --squash
```

预期：产生一条 squash 收编提交；`aidbm/app.py`、`aidbm/run.py`、`aidbm/config.py` 存在。
若 fetch 慢/失败：上游仓库在本机 `D:\maven\project\database\backup-platform`（HEAD 即 v4.2.6），可改用本地路径作 remote：`git remote add aidbm-upstream D:/maven/project/database/backup-platform`。

- [ ] **Step 2: 验证收编完整性**

```powershell
Test-Path aidbm\app.py, aidbm\run.py, aidbm\config.py, aidbm\core\scheduler.py, aidbm\templates\login.html
git status --porcelain aidbm/
```

预期：5 个 True；git status 输出为空（零改动基线）。

- [ ] **Step 3: 合并 requirements.txt（整文件替换为）**

```
paramiko>=3.0
colorama>=0.4
openpyxl>=3.1
fastapi>=0.110
uvicorn>=0.29
websockets>=12.0
cryptography>=42.0
PyYAML>=6.0
pywebview>=5.0
pymysql>=1.1
psycopg2-binary>=2.9
# ---- 合并 AIDBM（aidbm/ subtree）依赖 ----
Flask>=3.0
APScheduler>=3.10
a2wsgi>=1.10
oracledb>=2.0
zstandard>=0.22
watchdog>=4.0
python-docx>=1.1
reportlab>=4.0
minio>=7.1
```

- [ ] **Step 4: 安装并验证依赖**

```powershell
pip install -r requirements.txt
python -c "import flask, apscheduler, a2wsgi, oracledb, zstandard, watchdog, minio; print('deps OK')"
```

预期：`deps OK`。

- [ ] **Step 5: 核对 .gitignore 覆盖 data/**

```powershell
Select-String -Path .gitignore -Pattern 'data'
```

预期：已有 `data/` 或等价条目；若无则追加一行 `data/`。

---

### Task 2: 桥接骨架 + 根路径挂载（P2）

**Files:**
- Create: `server/aidbm_bridge.py`
- Modify: `server/app.py`

- [ ] **Step 1: 新建 server/aidbm_bridge.py（本任务只含引导部分，验票/中间件 Task 4/5 追加）**

```python
# -*- coding: utf-8 -*-
"""AIDBM 桥接层：部署侧与备份侧（aidbm/ subtree，本地零改动）的唯一桥接点。

- prepare_env: AIDBM 数据目录重定向到 data/aidbm/*（必须先于 import aidbm.config）
- init_aidbm: sys.path + 单实例锁 + create_app（锁先于调度器，复刻 run.py 顺序，
  防「HTTP 与实时守护分裂」双进程事故）
- start_background / shutdown_background: 调度器 / 摆渡收件箱 / 卷级保护
"""
import atexit
import logging
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIDBM_DIR = os.path.join(ROOT, "aidbm")

_flask_app = None


def prepare_env(data_root):
    """setdefault 语义：进程已有环境变量优先（保留 AIDBM 全部原生配置旋钮）。"""
    base = os.path.join(data_root, "aidbm")
    os.environ.setdefault("INSTANCE_DIR", os.path.join(base, "instance"))
    os.environ.setdefault("BACKUP_ROOT", os.path.join(base, "backups"))
    os.environ.setdefault("LOG_DIR", os.path.join(base, "logs"))
    os.environ.setdefault("WEB_PORT", "8765")


def _acquire_lock():
    """复刻 aidbm/run.py._acquire_app_lock：flock 单实例锁，非 POSIX 跳过。"""
    try:
        import fcntl
    except ImportError:
        return True
    import config as aidbm_config
    inst = getattr(aidbm_config, "INSTANCE_DIR", None)
    try:
        os.makedirs(str(inst), exist_ok=True)
        fd = os.open(os.path.join(str(inst), "app.lock"), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return None
        os.ftruncate(fd, 0)
        os.write(fd, ("%s\n" % os.getpid()).encode("utf-8"))
        return fd
    except OSError:
        return True


def init_aidbm():
    """引导 AIDBM Flask app（幂等）。失败如实抛错，不静默降级。"""
    global _flask_app
    if _flask_app is not None:
        return _flask_app
    if AIDBM_DIR not in sys.path:
        sys.path.insert(0, AIDBM_DIR)
    if _acquire_lock() is None:
        raise RuntimeError("已有 AIDBM 实例在运行（instance/app.lock 被占用），本进程退出")
    from app import create_app  # aidbm/app.py（sys.path 已指向 aidbm/）
    _flask_app = create_app()
    return _flask_app


def start_background():
    """与 run.py 同语义：调度器必起，其余逐项容错（失败告警不阻断）。"""
    log = logging.getLogger("aidbm.bridge")
    from core import scheduler
    scheduler.start_scheduler()
    try:
        from core import ferry_inbox
        ferry_inbox.start_bg_worker()
    except Exception as e:
        log.warning("摆渡收件箱启动失败: %s", e)
    try:
        from core import volume_cdp
        r = volume_cdp.resume_all()
        if r.get("resumed") or r.get("failed"):
            log.info("卷级持续保护恢复: %s", r)
        atexit.register(volume_cdp.stop_all)
    except Exception as e:
        log.warning("卷级持续保护恢复失败: %s", e)


def shutdown_background():
    try:
        from core import scheduler
        scheduler.stop_scheduler()
    except Exception:
        pass
    try:
        from core import volume_cdp
        volume_cdp.stop_all()
    except Exception:
        pass
```

- [ ] **Step 2: server/app.py 机械改名**

全文将 FastAPI 实例 `app` 改名为 `deploy_app`：
- `app = FastAPI(title="pgdeploy", version=__version__)` → `deploy_app = FastAPI(...)`
- 所有 `@app.get/post/websocket/middleware/on_event` → `@deploy_app....`（约 22 处）
- `app.mount("/static", ...)` → `deploy_app.mount("/static", ...)`
- `_no_cache` 中间件条件改为（挂载后路径语义兼容）：
  ```python
  if request.url.path in ("/", "/deploy/") or "/static" in request.url.path:
  ```
- 顶部 import 区追加：`from server import aidbm_bridge as bridge`（bridge 模块导入期无 aidbm 副作用，安全）

- [ ] **Step 3: 替换 server/app.py 尾部（原 `if __name__ == "__main__":` 块）为**

```python
def build_app():
    """合并入口：/deploy 部署子应用 + 根路径 AIDBM（WSGI 桥接）。

    注意：Starlette 挂载子应用的 lifespan 不传播——deploy_app 的 startup
    （mgr.loop/store.init_db）必须在主应用再注册一次，否则 WS 广播失效。
    """
    bridge.prepare_env(DATA_ROOT)
    flask_app = bridge.init_aidbm()
    bridge.start_background()
    from a2wsgi import WSGIMiddleware
    main = FastAPI(title="pgdeploy+aidbm", version=__version__)
    main.mount("/deploy", deploy_app)
    main.mount("/", WSGIMiddleware(flask_app))

    @main.on_event("startup")
    async def _startup_main():
        mgr.loop = asyncio.get_running_loop()
        store.init_db()

    @main.on_event("shutdown")
    async def _shutdown_main():
        bridge.shutdown_background()

    return main


if __name__ == "__main__":
    application = build_app()
    host = os.environ.get("PG_DEPLOY_HOST", "127.0.0.1")
    port = int(os.environ.get("WEB_PORT") or os.environ.get("PG_DEPLOY_PORT", "8765"))
    print(f"备份灾备平台: http://{host}:{port}/   组件部署平台: http://{host}:{port}/deploy/")
    uvicorn.run(application, host=host, port=port, log_level="warning")
```

- [ ] **Step 4: 启动服务并验证根路径 AIDBM**

重启服务（全局约定套路），然后：

```powershell
python -c "import urllib.request as u; r=u.urlopen('http://127.0.0.1:8765/login', timeout=10); print(r.status, len(r.read()))"
```

预期：`200 <数万字节>`（AIDBM 登录页）。再验证登录闭环（写临时脚本 `.pgtest/tmp_login_probe.py`）：

```python
import json, urllib.request
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
r = op.open(urllib.request.Request("http://127.0.0.1:8765/login",
    data=json.dumps({"username": "admin", "password": "admin123"}).encode(),
    headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:8765"}))
print("login:", r.status, r.read()[:80])
cookie = r.headers.get("Set-Cookie", "").split(";")[0]
r2 = op.open(urllib.request.Request("http://127.0.0.1:8765/", headers={"Cookie": cookie}))
html = r2.read().decode("utf-8", "replace")
print("dashboard:", r2.status, "AIDBM" in html or "仪表盘" in html)
```

预期：login 200 `{"ok":true...}`；dashboard 200 True。

- [ ] **Step 5: 验证数据重定向与部署子应用**

```powershell
Test-Path data\aidbm\instance\meta.db, data\aidbm\logs
Test-Path aidbm\instance, aidbm\backups, aidbm\logs
python -c "import urllib.request as u, json; print(json.loads(u.urlopen('http://127.0.0.1:8765/deploy/api/meta', timeout=10).read())['version'])"
```

预期：前两行 `True True`；第三行 3 个 `False`（源码目录零写入）；版本输出 `3.5.1`（此时尚未 bump，且鉴权未启用）。

---

### Task 3: 部署平台前缀化 + 回归适配（P3）

**Files:**
- Modify: `server/static/index.html`、`server/static/app.js`、`.pgtest/web_deploy.py`、11 个 `.pgtest/check_*.py`、`.pgtest/ws_monitor.py`
- Create: `.pgtest/merge_http.py`

- [ ] **Step 1: index.html 资源引用前缀化（4 处）**

```html
<link rel="icon" href="/deploy/favicon.ico">
<link rel="stylesheet" href="/deploy/static/css/style.css?v=3.5.1">
<script src="/deploy/static/vendor/vue.global.prod.js?v=3.5.1"></script>
<script src="/deploy/static/app.js?v=3.5.1"></script>
```

（?v= 在 Task 6 统一 bump 3.6.0）

- [ ] **Step 2: app.js api() 加前缀（本任务不加 401 跳转，Task 4 加）**

```javascript
async function api(path, method = "GET", body = null) {
  const opt = { method, headers: { "Content-Type": "application/json" } };
  if (body) opt.body = JSON.stringify(body);
  const r = await fetch("/deploy" + path, opt);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `请求失败 (${r.status})`);
  return data;
}
```

WS URL（约 L305）改为：

```javascript
ws = new WebSocket(`${proto}://${location.host}/deploy/ws/tasks/${id}?after=${lastSeq}`);
```

- [ ] **Step 3: 新建 .pgtest/merge_http.py**

```python
# -*- coding: utf-8 -*-
"""合并平台测试共享助手：/deploy 前缀 + AIDBM 登录 cookie + 内网直连 opener。"""
import json
import os
import urllib.request

BASE = os.environ.get("MERGE_TEST_BASE", "http://127.0.0.1:8765")
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_cookie = None


def cookie():
    """内置账号登录取 session cookie（AIDBM_TEST_USER/AIDBM_TEST_PASS 可覆盖）。"""
    global _cookie
    if _cookie is None:
        body = json.dumps({"username": os.environ.get("AIDBM_TEST_USER", "admin"),
                           "password": os.environ.get("AIDBM_TEST_PASS", "admin123")}).encode()
        r = urllib.request.Request(BASE + "/login", data=body, method="POST",
                                   headers={"Content-Type": "application/json", "Origin": BASE})
        with opener.open(r, timeout=30) as resp:
            _cookie = resp.headers.get("Set-Cookie", "").split(";")[0]
        if "=" not in _cookie:
            raise SystemExit("AIDBM 登录失败，无法获取 session cookie")
    return _cookie


def req(path, body=None, method=None, timeout=30, prefix="/deploy", auth=True):
    """返回 (status, json或文本)。prefix=None 走原始路径（AIDBM 侧）；auth=False 不带 cookie。"""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json", "Origin": BASE}
    if auth:
        headers["Cookie"] = cookie()
    r = urllib.request.Request(BASE + (prefix or "") + path, data=data,
                               method=method or ("POST" if data else "GET"), headers=headers)
    try:
        with opener.open(r, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw)
            except ValueError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw
```

- [ ] **Step 4: web_deploy.py api() 替换为（保留其余函数不动）**

```python
import merge_http


def api(path, method="GET", body=None):
    st, data = merge_http.req(path, body, method, timeout=120)
    if st >= 400:
        detail = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        return {"_http_error": st, "detail": detail[:300]}
    return data
```

- [ ] **Step 5: 11 个 check 脚本 req 统一替换**

文件清单：`check_conf_preview.py check_fs_api.py check_jdk.py check_kafka.py check_minio.py check_multi_single.py check_mysql.py check_nacos.py check_nginx.py check_paging.py check_redis.py`

每个文件：删除本地 `def req(path, body=None, method=None):` 整个函数块，在原位置替换为一行：

```python
from merge_http import req  # 合并平台：/deploy 前缀 + 登录 cookie（签名与原 req 兼容）
```

保留各文件的 `BASE`/`opener` 定义（个别脚本另有直连用途）。替换后核对：

```powershell
Select-String -Path .pgtest\check_*.py -Pattern 'BASE \+ path'
```

预期：无输出（所有经 req 的请求已走 merge_http）。若个别脚本存在 req 之外的 `BASE + "/api/..."` 直连调用，同样改为 `merge_http.req` 或加 `/deploy` 前缀与 Cookie 头。

- [ ] **Step 6: ws_monitor.py 适配**

读取该文件，将 WS URL 加 `/deploy` 前缀，并在 connect 时附加 `additional_headers={"Cookie": merge_http.cookie()}`（websockets 库）；其余逻辑不动。

- [ ] **Step 7: 重启服务，全量回归**

```powershell
python .pgtest/run_regression.py
```

预期：11 套件 446 项全 PASS（此时鉴权未启用，cookie 携带不影响）。浏览器打开 `http://127.0.0.1:8765/deploy/` 确认向导页正常渲染、组件切换正常。

---

### Task 4: 统一登录鉴权（P4）

**Files:**
- Modify: `server/aidbm_bridge.py`（追加验票与鉴权中间件）、`server/app.py`（挂中间件 + WS 自验）、`server/static/app.js`（401/4401 跳转）
- Create: `.pgtest/check_merge.py`

- [ ] **Step 1: bridge 追加验票能力**

模块级变量区追加：

```python
_serializer = None
_max_age = None
_cookie_name = "session"
```

`init_aidbm()` 中 `_flask_app = create_app()` 之后追加：

```python
    global _serializer, _max_age, _cookie_name
    from flask.sessions import SecureCookieSessionInterface
    _serializer = SecureCookieSessionInterface().get_signing_serializer(_flask_app)
    _max_age = int(_flask_app.permanent_session_lifetime.total_seconds())
    _cookie_name = _flask_app.config.get("SESSION_COOKIE_NAME", "session")
```

文件末尾追加：

```python
def session_user(cookie_value):
    """验票：复用 Flask 官方 session 签名器（零自研密码学），返回 {username, role} 或 None。"""
    if not cookie_value or _serializer is None:
        return None
    try:
        data = _serializer.loads(cookie_value, max_age=_max_age) or {}
    except Exception:
        return None
    u = data.get("user")
    if isinstance(u, dict) and u.get("username"):
        return {"username": u["username"], "role": u.get("role") or "admin"}
    if isinstance(u, str) and u:      # 旧版字符串 session（AIDBM 自身兼容语义）
        return {"username": u, "role": "admin"}
    return None


def ws_user(ws):
    return session_user(ws.cookies.get(_cookie_name))


def make_auth_middleware():
    """/deploy 统一登录：HTML 302 登录页（next 回跳）/ API 401 / viewer 只读 / 写操作同源校验。"""
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse, RedirectResponse

    class AuthMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            path = request.url.path
            if not path.startswith("/deploy") or path.startswith("/deploy/static/"):
                return await call_next(request)
            user = session_user(request.cookies.get(_cookie_name))
            if user is None:
                if "text/html" in (request.headers.get("accept") or ""):
                    return RedirectResponse("/login?next=/deploy/", status_code=302)
                return JSONResponse({"detail": "未登录"}, status_code=401)
            if user["role"] == "viewer" and request.method not in ("GET", "HEAD", "OPTIONS"):
                return JSONResponse({"detail": "只读角色禁止写操作"}, status_code=403)
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                origin = request.headers.get("origin") or request.headers.get("referer") or ""
                if origin and not origin.startswith(str(request.base_url)):
                    return JSONResponse({"detail": "跨源请求被拒绝"}, status_code=403)
            request.state.user = user
            return await call_next(request)

    return AuthMiddleware
```

- [ ] **Step 2: app.py 挂鉴权中间件 + WS 自验**

`build_app()` 中 `main = FastAPI(...)` 之后、mount 之前加：

```python
    main.add_middleware(bridge.make_auth_middleware())
```

WS 端点改为（accept后自验，确保 4401 close 码能送达客户端；Starlette 在 accept 前 close 会退化为 HTTP 403）：

```python
@deploy_app.websocket("/ws/tasks/{task_id}")
async def ws_task(ws: WebSocket, task_id: str, after: int = 0):
    await ws.accept()
    if bridge.ws_user(ws) is None:
        await ws.close(code=4401)
        return
    q: asyncio.Queue = asyncio.Queue()
    # ……以下原逻辑不变
```

- [ ] **Step 3: app.js 401/4401 跳转**

api() 中 `const r = await fetch("/deploy" + path, opt);` 之后加：

```javascript
  if (r.status === 401) { location.href = "/login?next=/deploy/"; throw new Error("未登录"); }
```

WS 的 onclose 处理器（读 L300-330 定位）开头加（ev 为实际回调参数名）：

```javascript
      if (ev.code === 4401) { location.href = "/login?next=/deploy/"; return; }
```

- [ ] **Step 4: 新建 .pgtest/check_merge.py（完整套件，含导航注入用例，Task 5 实现后全绿）**

```python
# -*- coding: utf-8 -*-
"""合并专项 API 校验：路由隔离/统一登录/角色/CSRF/导航注入/数据重定向。
用法：python .pgtest/check_merge.py [--nav-off]（--nav-off 需服务以 NAV_INJECT=off 启动）"""
import json
import os
import sys
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_http
from merge_http import BASE, req

NAV_OFF = "--nav-off" in sys.argv


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


raw_op = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def raw(path, method="GET", body=None, cookie=None, headers=None, form=False):
    h = {"Origin": BASE}
    if cookie:
        h["Cookie"] = cookie
    if headers:
        h.update(headers)
    data = None
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with raw_op.open(r, timeout=30) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -> {detail}"))
    if not cond:
        fails.append(name)


# 1. 路由隔离
st, _, _ = raw("/api/meta")
check("AIDBM /api/meta 未登录 401", st == 401, st)
st, data = req("/api/meta")
check("部署 /deploy/api/meta 200 含 components", st == 200 and "components" in data, (st, str(data)[:100]))
st, _, body = raw("/deploy/static/app.js")
check("部署静态豁免", st == 200 and b"createApp" in body, st)
st, _, body = raw("/login")
check("AIDBM 登录页 200", st == 200 and b"<html" in body.lower(), st)

# 2. 未登录行为
st, hd, _ = raw("/deploy/", headers={"Accept": "text/html"})
check("未登录 HTML 302 login?next", st == 302 and "/login?next=/deploy/" in hd.get("Location", ""),
      (st, hd.get("Location")))
st, _, body = raw("/deploy/api/tasks")
check("未登录 API 401 JSON", st == 401 and "未登录" in body.decode("utf-8", "replace"), st)

# 3. WS 4401
from websockets.sync.client import connect
from websockets.exceptions import ConnectionClosed
ws_ok = False
try:
    with connect(BASE.replace("http", "ws") + "/deploy/ws/tasks/nonexist") as ws:
        ws.recv(timeout=5)
except ConnectionClosed as e:
    ws_ok = e.rcvd is not None and e.rcvd.code == 4401
except Exception:
    ws_ok = False
check("未登录 WS close 4401", ws_ok)

# 4. 登录闭环
ck = merge_http.cookie()
st, _, body = raw("/deploy/", cookie=ck, headers={"Accept": "text/html"})
check("登录后 /deploy/ 200", st == 200 and b"/deploy/static/app.js" in body, st)
st, hd, _ = raw("/login?next=/deploy/", method="POST",
                body={"username": "admin", "password": "admin123"}, form=True)
check("登录 next 回跳 302 /deploy/", st == 302 and hd.get("Location", "").endswith("/deploy/"),
      (st, hd.get("Location")))

# 5. viewer 只读（幂等：账号已存在时忽略创建失败）
req("/api/rbac/users", {"username": "merge_viewer", "password": "Viewer@2026",
                        "role": "viewer", "display_name": "合并测试只读"}, prefix=None)
_, vhd, _ = raw("/login", method="POST",
                body={"username": "merge_viewer", "password": "Viewer@2026"})
vck = vhd.get("Set-Cookie", "").split(";")[0]
st, _, _ = raw("/deploy/api/meta", cookie=vck)
check("viewer GET 放行", st == 200, st)
st, _, _ = raw("/deploy/api/test-connection", method="POST", body={"ip": "127.0.0.1"}, cookie=vck)
check("viewer POST 403", st == 403, st)

# 6. CSRF
st, _, _ = raw("/deploy/api/test-connection", method="POST", body={"ip": "127.0.0.1"},
               cookie=ck, headers={"Origin": "http://evil.example"})
check("跨源写 403", st == 403, st)

# 7. 导航注入
st, _, body = raw("/", cookie=ck, headers={"Accept": "text/html"})
html = body.decode("utf-8", "replace")
if NAV_OFF:
    check("NAV_INJECT=off 无注入", 'id="pgdeploy-nav"' not in html)
else:
    check("AIDBM 页注入入口", 'id="pgdeploy-nav"' in html and "/deploy/" in html)
st, _, body = raw("/login")
check("登录页不注入", 'id="pgdeploy-nav"' not in body.decode("utf-8", "replace"))
st, hd, body = raw("/api/meta", cookie=ck)
check("JSON 透传 Content-Length 一致", st == 200 and int(hd.get("Content-Length", -1)) == len(body),
      (st, hd.get("Content-Length"), len(body)))

# 8. 数据重定向
check("data/aidbm/instance/meta.db 存在",
      os.path.exists(os.path.join(ROOT, "data", "aidbm", "instance", "meta.db")))
check("aidbm/ 源码目录零写入",
      not any(os.path.exists(os.path.join(ROOT, "aidbm", d))
              for d in ("instance", "backups", "logs")))

# 9. 登出（最后执行：使当前 cookie 失效）
st, _, _ = raw("/logout", cookie=ck)
check("登出 302", st == 302, st)
st, _, _ = raw("/deploy/api/meta", cookie=ck)
check("登出后旧 cookie 401", st == 401, st)

print("ALL PASS" if not fails else f"FAIL {len(fails)}: {fails}")
sys.exit(0 if not fails else 1)
```

- [ ] **Step 5: 重启服务，跑鉴权用例**

```powershell
python .pgtest/check_merge.py
```

预期：除「AIDBM 页注入入口」外全 PASS（注入 Task 5 实现；NAV_OFF 分支此时不适用）。再跑 `python .pgtest/run_regression.py` 确认 446 项仍全 PASS（助手已带 cookie）。

---

### Task 5: 导航注入（P5）

**Files:**
- Modify: `server/aidbm_bridge.py`（追加 NAV_SCRIPT + make_nav_middleware）、`server/app.py`（挂中间件）、`server/static/index.html`（侧边栏入口）

- [ ] **Step 1: bridge 追加注入中间件**

```python
NAV_SCRIPT = (
    '<script id="pgdeploy-nav">(function(){'
    'if(document.getElementById("pgdeploy-nav-fab"))return;'
    'var a=document.createElement("a");a.id="pgdeploy-nav-fab";a.href="/deploy/";'
    'a.textContent="\u29c9 组件部署";'
    'a.style.cssText="position:fixed;right:18px;bottom:18px;z-index:9999;'
    'padding:8px 16px;border-radius:20px;background:#0D9488;color:#fff;'
    'font:13px/1.4 system-ui,sans-serif;text-decoration:none;opacity:.75;'
    'box-shadow:0 2px 8px rgba(0,0,0,.25);transition:opacity .2s";'
    'a.onmouseenter=function(){a.style.opacity="1"};'
    'a.onmouseleave=function(){a.style.opacity=".75"};'
    'document.body.appendChild(a);})();</script>'
)


def make_nav_middleware():
    """向 AIDBM HTML 页注入「组件部署」悬浮入口（模板零侵入，升级零冲突）。"""
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import Response

    class NavMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            resp = await call_next(request)
            path = request.url.path
            if (os.environ.get("NAV_INJECT", "on").lower() == "off"
                    or path.startswith("/deploy") or path in ("/login", "/logout")
                    or request.method != "GET" or resp.status_code != 200
                    or "text/html" not in resp.headers.get("content-type", "")
                    or resp.headers.get("content-encoding")):
                return resp
            body = b""
            ct = resp.headers.get("content-type")
            try:
                async for chunk in resp.body_iterator:
                    body += chunk
                text = body.decode("utf-8", "replace")
                if 'id="pgdeploy-nav"' not in text:
                    if "</body>" in text:
                        text = text.replace("</body>", NAV_SCRIPT + "</body>", 1)
                    else:
                        text += NAV_SCRIPT
                    body = text.encode("utf-8")
                headers = {k: v for k, v in resp.headers.items()
                           if k.lower() not in ("content-length", "content-type")}
                return Response(content=body, status_code=resp.status_code,
                                headers=headers, media_type=ct)
            except Exception:
                # 导航是锦上添花：异常时原样返回已缓冲内容，绝不弄坏页面
                return Response(content=body, status_code=resp.status_code,
                                headers={k: v for k, v in resp.headers.items()
                                         if k.lower() != "content-length"},
                                media_type=ct)

    return NavMiddleware
```

- [ ] **Step 2: app.py build_app() 挂注入中间件（在 auth 行之前插入，保证 auth 最外层）**

```python
    main.add_middleware(bridge.make_nav_middleware())
    main.add_middleware(bridge.make_auth_middleware())
```

- [ ] **Step 3: index.html 侧边栏「备份灾备」入口**

在 `<nav>` 内 v-for 的 `<a>...</a>` 之后插入：

```html
      <a href="/" title="返回备份灾备平台（AIDBM）">
        <span class="nav-ico">&#9729;</span>备份灾备
      </a>
```

- [ ] **Step 4: 重启服务，全量 check_merge**

```powershell
python .pgtest/check_merge.py
```

预期：ALL PASS（含注入用例）。浏览器打开 `http://127.0.0.1:8765/` 登录，确认仪表盘右下角出现青色「⧉ 组件部署」胶囊，点击到达 `/deploy/`；部署侧边栏「备份灾备」可返回。

---

### Task 6: 入口/打包/文档/版本（P6）

**Files:**
- Modify: `desktop.py`、`main.spec`、`pgdeploy/__init__.py`、`server/static/index.html`（?v=）、`README.md`

- [ ] **Step 1: desktop.py 适配**

- `from server.app import app` → `from server.app import build_app`
- `main()` 内 `port = _pick_port()` 之后加 `app = build_app()`
- 窗口标题改为 `"组件部署 × 备份灾备平台"`，URL 保持根路径 `http://127.0.0.1:{port}`（落地 AIDBM 登录页）
- 数据隔离无需额外代码：`PG_DEPLOY_DATA_DIR` 已 setdefault，`bridge.prepare_env(DATA_ROOT)` 自动把 AIDBM 数据落到同一独立目录的 `aidbm/` 下

- [ ] **Step 2: main.spec 适配（GUI 目标）**

在 `server_hiddenimports` 定义后追加：

```python
from PyInstaller.utils.hooks import collect_submodules
aidbm_hiddenimports = [
    'flask', 'apscheduler', 'apscheduler.schedulers.background',
    'apscheduler.triggers.cron', 'apscheduler.triggers.interval',
    'a2wsgi', 'oracledb', 'zstandard', 'watchdog', 'minio',
    'docx', 'reportlab', 'server.aidbm_bridge',
    'config', 'auth', 'app', 'init_db',
] + collect_submodules('core') + collect_submodules('api')
```

`a_gui = Analysis(...)` 改为：`pathex=['.', 'aidbm']`；`datas=[('server/static', 'server/static'), ('aidbm/templates', 'aidbm/templates'), ('aidbm/static', 'aidbm/static'), ('aidbm/drivers', 'aidbm/drivers')]`；`hiddenimports=... + server_hiddenimports + aidbm_hiddenimports + ['webview']`。
构建验证：`pyinstaller main.spec` 后运行 `dist/PGDeploy.exe` 冒烟（登录页可开）；若 AIDBM 动态导入缺失导致冻结包内报错，按报错补 hiddenimports 迭代；仍无法解决则如实记录为已知限制（源码运行不受影响），不阻断合并验收。

- [ ] **Step 3: 版本 bump 3.6.0**

- `pgdeploy/__init__.py`：`__version__ = "3.6.0"`
- `index.html`：3 处 `?v=3.5.1` → `?v=3.6.0`

- [ ] **Step 4: README 追加合并说明（平台特性区后新增一节）**

```markdown
## 内置备份灾备平台（AIDBM）

本仓库已合并 AIDBM（git subtree 收编于 `aidbm/`，本地零改动）：

- 统一入口：`python server/app.py` → 备份灾备 `http://127.0.0.1:8765/`，组件部署 `http://127.0.0.1:8765/deploy/`
- 统一登录：AIDBM 账号体系（内置 admin/admin123，生产务必改密）；部署侧 admin/operator 全功能、viewer 只读
- 数据目录：`data/aidbm/{instance,backups,logs}`（环境变量 INSTANCE_DIR/BACKUP_ROOT/LOG_DIR 可覆盖）
- 旧 backup-platform 实例迁移：①零拷贝——设上述环境变量指向旧目录；②停服拷贝旧 instance/backups/logs 到 data/aidbm/ 对应位置
- 上游升级：`git fetch aidbm-upstream && git subtree pull --prefix=aidbm aidbm-upstream <新标签> --squash`；
  升级前备份 data/aidbm/instance/；合并后按设计文档 §6 检查清单核对桥接层并跑全量回归
- 铁律：禁止修改 aidbm/ 内任何文件，修复一律走上游仓库
```

- [ ] **Step 5: 重启服务验证版本与桌面壳**

```powershell
python -c "import urllib.request as u, json; print(json.loads(u.urlopen('http://127.0.0.1:8765/deploy/api/meta', timeout=10).read())['version'])"
```

预期：`3.6.0`（注意：此时已启用鉴权，该命令会 401——改用 `.pgtest` 助手或先登录；验证目的为版本字段，可用 `python -c "from pgdeploy import __version__; print(__version__)"` 替代）。`python desktop.py` 冒烟：窗口打开 AIDBM 登录页，登录后可进部署平台。

---

### Task 7: 总验收（P7）

**Files:** 无新增代码（验证与修复）

- [ ] **Step 1: 全量回归 + 合并套件**

```powershell
python .pgtest/run_regression.py
python .pgtest/check_merge.py
```

预期：446 项全 PASS + check_merge ALL PASS。

- [ ] **Step 2: NAV_INJECT 开关验证**

以 `NAV_INJECT=off` 环境变量重启服务 → `python .pgtest/check_merge.py --nav-off` 全 PASS → 恢复正常重启 → `python .pgtest/check_merge.py` 全 PASS。

- [ ] **Step 3: 真机端到端闭环（部署 → 备份）**

```powershell
python .pgtest/web_deploy.py single --no-teardown
```

预期：PG 单机部署 .134 成功（端口 5785，postgres/123456），记录 task_id。随后 ComputerUse 浏览器操作 AIDBM：登录 → 无代理/主机纳管页添加主机 192.168.100.134（root/123456）→ 新建 PostgreSQL 备份任务（端口 5785、账号 postgres/123456）→ 立即备份 → 等待任务成功 → 下载备份产物。产物完整性校验（临时脚本）：

```python
import hashlib, os, glob
root = os.path.join("data", "aidbm", "backups")
files = sorted(glob.glob(os.path.join(root, "**", "*"), recursive=True), key=os.path.getmtime)
f = [x for x in files if os.path.isfile(x)][-1]
print(f, hashlib.sha256(open(f, "rb").read()).hexdigest())
```

与浏览器下载文件（默认 Downloads 目录最新文件）的 sha256 比对一致。完成后 `python .pgtest/web_deploy.py teardown <task_id>` 清理 VM，AIDBM 侧删除测试主机/任务。

- [ ] **Step 4: 浏览器 UI 核对（ComputerUse）**

逐项：①未登录直访 /deploy/ → 登录页 → 登录后自动回部署平台；②AIDBM 仪表盘右下角「组件部署」入口可达 /deploy/；③部署侧边栏「备份灾备」返回仪表盘；④部署向导组件切换/测试连接按钮无回归；⑤登出后两平台均回登录态。

- [ ] **Step 5: 零改动铁律验证 + 交付报告**

```powershell
git status --porcelain aidbm/
```

预期：空输出。汇总全部验证证据向用户报告；不主动 git commit（subtree 收编提交除外），等用户指示。

---

## 自检记录（计划 vs 设计文档）

- 覆盖：§1 目录→Task 1/2/6；§2 启动链→Task 2（含 lifespan 不传播坑的显式处理）；§3 登录→Task 4；§4 导航→Task 5；§5 数据→Task 2 Step 1/5 + Task 6；§6 升级→Task 1 + README；§7 测试→Task 4/5/7；§8 顺序→Task 1-7 一一对应
- 类型/命名一致性：`bridge.prepare_env/init_aidbm/start_background/shutdown_background/session_user/ws_user/make_auth_middleware/make_nav_middleware` 各任务引用一致；`merge_http.req` 签名与各 check 脚本原 req 兼容；`stop_scheduler` 已核实存在
- 已知风险点显式化：WS accept 前 close 退化为 HTTP 403（故先 accept 再 close 4401）；挂载子应用 lifespan 不传播（主应用重注册 startup）；冻结包 AIDBM 动态导入（迭代补 hiddenimports，失败如实记录不阻断）
