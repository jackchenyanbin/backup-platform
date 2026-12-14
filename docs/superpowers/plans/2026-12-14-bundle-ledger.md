# 离线包台账与默认保存路径 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 离线包制作落库台账（路径/制作人/时间/所属应用/版本/大小），可配置默认保存目录，切换目录后历史记录仍可查。

**Architecture:** store.py 新增 bundles/settings 两表（三后端同构）；app.py 制包成功登记 + 默认目录 API + 列表改查台账（惰性回填历史包）；前端离线包页表格扩列 + 保存位置设置。

**Tech Stack:** FastAPI + sqlite/PG/MySQL（_StoreConn 包装）+ Vue3。

设计文档：`docs/superpowers/specs/2026-12-14-bundle-ledger-design.md`

---

### Task 1: 数据层（server/store.py）

**Files:**
- Modify: `server/store.py`（init_db 末尾追加两表 + 文件末尾追加 6 个函数）

- [x] **Step 1: init_db 追加建表（三后端）**

```python
        # 离线包台账 + 平台设置（默认离线包目录等），三后端同构
        if BACKEND == "sqlite":
            c.execute("""CREATE TABLE IF NOT EXISTS bundles(
                id TEXT PRIMARY KEY, task_id TEXT, component TEXT, version TEXT,
                name TEXT, path TEXT, size_bytes INTEGER, created_by TEXT,
                created_at TEXT)""")
            c.execute("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)")
        elif BACKEND == "postgresql":
            c.execute("""CREATE TABLE IF NOT EXISTS bundles(
                id TEXT PRIMARY KEY, task_id TEXT, component TEXT, version TEXT,
                name TEXT, path TEXT, size_bytes BIGINT, created_by TEXT,
                created_at TEXT, seq BIGSERIAL)""")
            c.execute("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)")
        else:
            c.execute("""CREATE TABLE IF NOT EXISTS bundles(
                id VARCHAR(64) PRIMARY KEY, task_id VARCHAR(32), component VARCHAR(32),
                version VARCHAR(64), name TEXT, path TEXT, size_bytes BIGINT,
                created_by VARCHAR(64), created_at VARCHAR(32),
                seq BIGINT AUTO_INCREMENT UNIQUE) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
            c.execute("CREATE TABLE IF NOT EXISTS settings(k VARCHAR(64) PRIMARY KEY, v TEXT)")
```

- [x] **Step 2: 台账/设置函数**

```python
def add_bundle(bid, task_id, component, version, name, path, size_bytes, created_by, created_at=""):
    """登记离线包台账（按 id 幂等，重复制包/回填不产生重复行）。"""
    with _LOCK, _conn() as c:
        if c.one("SELECT id FROM bundles WHERE id=?", (bid,)):
            return
        c.execute("INSERT INTO bundles(id,task_id,component,version,name,path,"
                  "size_bytes,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (bid, task_id, component, version, name, path, int(size_bytes),
                   created_by, created_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")))


def list_bundles(page=1, page_size=20, component=None):
    where, args = "", []
    if component:
        where, args = "WHERE component=?", [component]
    tie = "rowid" if BACKEND == "sqlite" else "seq"
    with _conn() as c:
        total = c.scalar(f"SELECT COUNT(*) FROM bundles {where}", args)
        rows = c.rows(f"SELECT * FROM bundles {where} "
                      f"ORDER BY created_at DESC, {tie} DESC LIMIT ? OFFSET ?",
                      args + [page_size, (page - 1) * page_size])
    for d in rows:
        d.pop("seq", None)
    return rows, total


def bundle_paths():
    with _conn() as c:
        return {r["path"] for r in c.rows("SELECT path FROM bundles")}


def get_setting(key, default=""):
    with _conn() as c:
        r = c.one("SELECT v FROM settings WHERE k=?", (key,))
    return (r["v"] if r and r["v"] else default)


def set_setting(key, value):
    with _LOCK, _conn() as c:
        c.execute("DELETE FROM settings WHERE k=?", (key,))
        c.execute("INSERT INTO settings(k,v) VALUES(?,?)", (key, value))
```

### Task 2: 后端 API（server/app.py + deploykit/bundle_generic.py）

**Files:**
- Modify: `server/app.py`（import Request/hashlib/tarfile；mgr.start created_by；worker 登记；api_bundle；bundle-dir GET/POST；api_bundles 重写）
- Modify: `deploykit/bundle_generic.py:84`（out_dir 尊重 params.output_dir）

- [x] **Step 1: mgr.start 增加 created_by，worker 成功制包后登记**

```python
    def start(self, kind, mode, title, params, runner, component="pg", created_by=""):
        ...
        rec = {..., "created_by": created_by}
        def worker():
            ...
            finally:
                st = ...
                store.finish_task(...)
                if ok and kind == "bundle":
                    try:
                        _register_bundle(task_id, component, rec["done"].get("bundle", ""),
                                         rec.get("created_by") or "local")
                    except Exception as e:
                        print(f"离线包台账登记失败（不影响制包结果）: {e}")
```

- [x] **Step 2: _register_bundle / _read_manifest / _bundle_dir / bundle-dir API**

```python
def _bundle_dir():
    return store.get_setting("bundle_dir") or BUNDLE_DIR

def _read_manifest(path):
    try:
        with tarfile.open(path, "r:gz") as tf:
            return json.load(tf.extractfile("manifest.json"))
    except Exception:
        return {}

def _register_bundle(task_id, component, path, created_by):
    if not path or not os.path.exists(path):
        return
    mf = _read_manifest(path)
    comp = mf.get("component") or component
    ver = mf.get(f"{comp}_version") or mf.get("pg_version") or ""
    store.add_bundle(task_id, task_id, comp, ver, os.path.basename(path),
                     os.path.abspath(path), os.path.getsize(path), created_by)

@deploy_app.get("/api/bundle-dir")
def api_bundle_dir_get():
    cur = _bundle_dir()
    return {"path": cur, "default": BUNDLE_DIR, "is_default": cur == BUNDLE_DIR}

@deploy_app.post("/api/bundle-dir")
def api_bundle_dir_set(body: dict):
    path = (body.get("path") or "").strip()
    if path:
        if not os.path.isabs(path):
            raise HTTPException(400, "默认离线包路径必须是绝对路径")
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            raise HTTPException(400, f"目录不可用: {e}")
    store.set_setting("bundle_dir", path)
    return api_bundle_dir_get()
```

- [x] **Step 3: api_bundle 注入 output_dir + 制作人**

```python
@deploy_app.post("/api/bundle")
def api_bundle(body: dict, request: Request):
    ...
    params["output_dir"] = params.get("output_dir") or _bundle_dir()
    u = getattr(request.state, "user", None) or bridge.session_user(request.cookies.get("session"))
    created_by = (u or {}).get("username") or "local"
    task_id = mgr.start("bundle", "bundle", title, params, runner, component=component,
                        created_by=created_by)
```

- [x] **Step 4: api_bundles 改台账查询 + 惰性回填**

```python
def _backfill_bundles():
    known = store.bundle_paths()
    for d in {BUNDLE_DIR, _bundle_dir()}:
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            p = os.path.join(d, f)
            if not f.endswith(".tar.gz") or p in known or not os.path.isfile(p):
                continue
            mf = _read_manifest(p)
            comp = mf.get("component") or ("pg" if f.startswith("pg-offline") else "")
            ver = mf.get(f"{comp}_version") or mf.get("pg_version") or ""
            bid = "hist-" + hashlib.sha1(os.path.abspath(p).encode("utf-8")).hexdigest()[:12]
            store.add_bundle(bid, "", comp, ver, f, os.path.abspath(p),
                             os.path.getsize(p), "(历史导入)", mf.get("created_at", ""))

@deploy_app.get("/api/bundles")
def api_bundles(page: int = 1, page_size: int = 20, component: str = ""):
    page, page_size = _pager(page, page_size)
    _backfill_bundles()
    rows, total = store.list_bundles(page, page_size, component or None)
    out = []
    for r in rows:
        r["size_mb"] = round((r.get("size_bytes") or 0) / 1048576, 1)
        r["exists"] = os.path.exists(r["path"])
        out.append(r)
    return {"bundles": out, "total": total, "page": page, "page_size": page_size,
            "bundle_dir": _bundle_dir()}
```

- [x] **Step 5: bundle_generic.make_bundle out_dir**

```python
    out_dir = params.get("output_dir") or os.path.join(
        os.environ.get("PG_DEPLOY_DATA_DIR", "data"), "bundles")
```

### Task 3: 前端（index.html + app.js）

- [x] **Step 1: app.js 保存位置状态 + pickBundles 过滤 + return 暴露**

```javascript
    const bundleDir = reactive({ path: "", default: "", is_default: true,
                                 edit: "", saving: false, error: "", msg: "" });
    async function loadBundleDir() {
      try {
        const r = await api("/api/bundle-dir");
        Object.assign(bundleDir, { path: r.path, default: r.default,
                                   is_default: r.is_default, edit: r.path });
      } catch (e) { /* ignore */ }
    }
    async function saveBundleDir(reset) {
      bundleDir.saving = true; bundleDir.error = ""; bundleDir.msg = "";
      try {
        const r = await api("/api/bundle-dir", "POST", { path: reset ? "" : bundleDir.edit });
        Object.assign(bundleDir, { path: r.path, default: r.default,
                                   is_default: r.is_default, edit: r.path });
        bundleDir.msg = reset ? "已恢复默认路径" : "默认保存路径已更新，新制作的离线包将保存到该目录";
        loadBundles(1);
      } catch (e) { bundleDir.error = e.message; }
      bundleDir.saving = false;
    }
    const pickBundles = computed(() => bundles.value.filter(
      b => (!b.component || b.component === wizard.component) && b.exists !== false));
```

watch(page) bundle 分支加 loadBundleDir()；onMounted 加 loadBundleDir()。

- [x] **Step 2: index.html 保存位置卡片 + 台账表扩列 + 向导 pickBundles**

保存位置卡片（制作表单卡片之前）；表格列：文件名/所属应用/版本/大小/制作人/制作时间/路径/状态；
向导 `v-if="bundles.length"` → `pickBundles.length`，`v-for="b in bundles"` → `pickBundles`。

### Task 4: 静态套件

**Files:**
- Create: `.pgtest/check_bundle_ledger.py`

- [x] **Step 1: 写套件（先 FAIL 后 GREEN）**：默认目录 GET/非法路径 400（相对路径、非法字符）/设置临时目录生效/切换后历史记录仍可查/字段齐全（component/version/created_by/created_at/size_bytes/exists）/component 过滤/恢复默认/store.add_bundle 幂等/list_bundles 分页/测试数据清理（store._conn）。
- [x] **Step 2: 重启服务跑套件全 GREEN**

### Task 5: 真机验证

- [x] **Step 1: rocketmq 制包（默认目录）** `python .pgtest/mw_real.py bundle rocketmq` → SUCCESS；台账记录 created_by=admin、version=5.3.4、size_bytes 与磁盘一致、path 在默认目录。
- [x] **Step 2: 切换默认目录 → 再制包** POST /api/bundle-dir（data/bundles_alt）→ bundle rocketmq → 新包落新目录；GET /api/bundles 两条记录都在（旧记录可查）。
- [x] **Step 3: 恢复默认目录**，核验 is_default=true；旧记录仍可查。

### Task 6: 全量回归 + 收尾

- [x] **Step 1: 版本 3.12.0**（pgdeploy/__init__.py + index.html ?v= 3 处）
- [x] **Step 2: README 补离线包台账说明**
- [x] **Step 3: 25 套件全量回归全 GREEN；git status aidbm/ 仅既有 ES 破例**
- [x] **Step 4: 证据表填写 + 改动清单汇报（不 commit）**

---

## 证据表

| 场景 | 任务/命令 | 结果 | 耗时 | 关键证据 |
|---|---|---|---|---|
| 静态套件（实现前） | check_bundle_ledger.py | FAIL（404 /api/bundle-dir） | — | 先红后绿 |
| 静态套件（实现后） | check_bundle_ledger.py | 28 项全 GREEN | — | 默认目录读写/非法路径 400/历史回填/切换可查/过滤/幂等分页 |
| 环境恢复 | vmrun start ×3 + mount /dev/sr0 /mnt ×3 | 三台 SSH 就绪 | — | 虚拟机关机导致首次制包失败（8def5b51f730/6d624bdda5a7），开机+恢复 ISO 挂载后重试 |
| 真机制包（默认目录） | 6406a19b448a | SUCCESS | 351s | 台账 created_by=admin、rocketmq 5.3.4、size_bytes=171839294 与磁盘一致、落 data/bundles |
| 切换目录再制包 | 5d5e3e258ac2 | SUCCESS | 230s | 新包落 data/bundles_alt；旧记录（6406a19b448a）仍可查，两目录记录并存 |
| 恢复默认+清理 | tmp_ob_switch.py "" | is_default=true | — | alt 测试产物已清理；同路径重制包覆盖语义（add_bundle 删旧插新） |
| 全量回归 | tmp_ck_regress.py | 25 套件全 GREEN | — | FAILED_SUITES: NONE；aidbm/ 仅既有 ES 破例；/api/meta version=3.12.0、19 组件；README 已补 |