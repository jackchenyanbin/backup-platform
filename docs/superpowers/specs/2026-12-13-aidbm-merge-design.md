# 合并设计：pgclusterinstall × backup-platform（AIDBM）

日期：2026-12-13 · 状态：六节设计已逐节确认，待用户审阅本文档
方案：**A —— 单端口单进程，AIDBM 占根路径 + 部署平台挂 `/deploy`，git subtree 收编保升级**

## 0. 背景与目标

两个互补平台合并为一个项目：

| | pgclusterinstall（当前仓库，v3.5.1） | backup-platform / AIDBM（v4.2.6） |
|---|---|---|
| 定位 | 组件部署平台（PG/Nginx/Redis/MinIO/MySQL/Kafka/Nacos/JDK） | 数据库备份/灾备平台（26 引擎、CDP、容灾、AI 运维） |
| 技术栈 | FastAPI + Vue3 免构建 SPA + uvicorn，端口 8765 | Flask + Jinja + APScheduler，端口 8080 |
| 规模 | deploykit 组件化引擎，20 条路由 | 838 个 Python 文件、332 条 REST 路由、RBAC |
| 认证 | 无登录 | Flask session 登录 + 25 权限点 RBAC |

**目标**（用户确认）：
1. 一个仓库、一个进程、一个端口（8765），统一登录鉴权
2. 模块化合并：AIDBM 作为独立子目录模块，**代码零改动**
3. 保留后续上游升级合并能力（git subtree pull）
4. 双向导航入口，AIDBM 模板零侵入

**非目标**：不重写 AIDBM 为 FastAPI；不合并两边元数据库；部署 API 不支持 Bearer/AK 外部令牌；不新增 RBAC 权限点；不做旧数据自动搬迁。

### 已核实的关键事实（设计依据）

- AIDBM 前端 JS 数百处硬编码绝对路径 `/api/...` → 必须占根路径，不可挂子路径
- 部署前端仅一个 `api()` 入口函数 + 一处 WS 拼 URL + index.html 4 处资源引用 → 前缀化约 6 行改动
- AIDBM 会话：标准 Flask session cookie（HttpOnly/SameSite=Lax），登录设 `session.permanent=True`，`session["user"]={id,username,display_name,role}`；`SECRET_KEY` 持久化于 `instance/auth_secret.json`；`PERMANENT_SESSION_LIFETIME=SESSION_TIMEOUT`（默认 28800s）
- `/login` 原生支持 `?next=` 站内相对路径回跳（校验 `/` 开头且非 `//`）；`/logout` 清 session
- 内置账号 `admin/admin123`（`WEB_USERNAME/WEB_PASSWORD` 可覆盖）；首次登录 `rbac.seed_admin_if_empty()` 种子超管
- CSP：`script-src 'self' 'unsafe-inline'` → 内联注入脚本可行；gzip 预压缩仅 `/static/vendor/`，HTML 页面不压缩
- AIDBM 数据路径全部支持环境变量：`INSTANCE_DIR/BACKUP_ROOT/LOG_DIR/META_DB_PATH/RT_LOG_ROOT/RT_FILE_ROOT`；`BASE_DIR=Path(__file__).parent`
- AIDBM `run.py` 启动顺序：日志 → **单实例锁（必须先于调度器**，防「HTTP 与实时守护分裂」事故）→ oplog 清理 → scheduler → ferry_inbox → volume_cdp.resume_all；`run.py` 模块级 `app=create_app()`，不可 import 复用
- backup-platform 为独立 git 仓库（origin=github.com/Zhh9126/backup-platform，HEAD=v4.2.6，工作区干净）
- 当前项目根目录无 `config.py/core/api/auth` 同名顶层模块，sys.path 插入 aidbm/ 无遮蔽冲突
- 部署侧数据：`PG_DEPLOY_DATA_DIR`（默认 `data/`）下 `pgdeploy.db/secret.key/packages/bundles/`；desktop.py 已用 setdefault 隔离数据目录

## 1. 目录结构

```
pgclusterinstall/                    # 合并后唯一仓库（当前仓库为主体）
├── server/                          # 统一 Web 入口
│   ├── app.py                       # 改造：主 FastAPI = /deploy 子应用 + 根路径 WSGI 挂载
│   ├── aidbm_bridge.py              # 新增：引导/验票/导航注入，唯一桥接点
│   ├── store.py                     # 不动
│   └── static/                      # 部署前端：仅改资源引用前缀（/deploy/static/...）
├── deploykit/  pgdeploy/            # 部署引擎，零改动
├── aidbm/                           # ★ git subtree 收编 v4.2.6，代码零改动（铁律）
│   ├── app.py  run.py  config.py  auth.py  api/  core/  agent/
│   └── static/  templates/  drivers/  tools/  scripts/  docs/ ...
├── data/                            # 统一数据根（.gitignore 覆盖）
│   ├── pgdeploy.db  secret.key  packages/  bundles/  events/   # 现有，不动
│   └── aidbm/                       # AIDBM 运行数据（环境变量重定向）
│       ├── instance/                # meta.db / auth_secret.json / app.lock / brand/
│       ├── backups/                 # 备份产物（rt_logs/ rt_files/ 自动派生）
│       └── logs/
├── requirements.txt                 # 合并双方依赖
├── main.py  desktop.py  main.spec  README.md
└── .pgtest/                         # 回归脚本（请求助手统一加 /deploy 前缀）
```

边界规则（符合模块化规范）：部署侧与备份侧互不 import 业务代码；桥接逻辑全部收敛在 `server/aidbm_bridge.py`（引导 + 验票 + 注入三件事）。`aidbm/` 内禁止任何本地修改。

## 2. 启动链

入口不变：`python server/app.py`（桌面壳 `python desktop.py`），单进程单端口 8765（`WEB_PORT` 可改）。

```
1. bridge.prepare_env()        # 最先：setdefault INSTANCE_DIR/BACKUP_ROOT/LOG_DIR → data/aidbm/*
                               #   必须在 import aidbm.config 之前（其路径为模块级求值）
2. bridge.init_aidbm()
   ├─ sys.path.insert(0, aidbm/)
   ├─ 抢单实例锁 instance/app.lock（复刻 run.py flock 逻辑；Windows 无 fcntl 自动跳过）
   │    ★ 先于调度器，防双进程「HTTP 与实时守护分裂」
   ├─ create_app()             # 元数据库初始化/蓝图/日志基础设施
   └─ 返回 flask_app
3. bridge.start_background()   # 逐项 try/except，失败告警不阻断（与 run.py 同语义）
   ├─ scheduler.start_scheduler()
   ├─ ferry_inbox.start_bg_worker()
   └─ volume_cdp.resume_all()  # + atexit stop_all
4. 组装主 FastAPI：
   ├─ deploy_app = 现有全部路由原样搬入子应用（/api/*、/ws/*、/static、/、/favicon.ico）
   ├─ app.mount("/deploy", deploy_app)          # 原生 ASGI，WebSocket 无损
   ├─ app.mount("/", WSGIMiddleware(flask_app)) # a2wsgi，兜底根路径
   └─ 中间件：统一登录校验（§3）+ 导航注入（§4）
5. uvicorn.run(app, host=0.0.0.0, port=8765)
关闭钩子：scheduler.shutdown(wait=False) + volume_cdp.stop_all()
```

决策：
- 不复用 `run.py main()`（结尾 app.run 另起服务器；模块级 create_app 导致 import 即建 app）；bridge 按同顺序复刻，全部调用 AIDBM 公开函数
- 路由分发靠 Starlette 挂载顺序：`/deploy` 精确在前、`/` WSGI 兜底在后；两边 `/api` 命名空间天然隔离
- WSGI 桥接 `a2wsgi.WSGIMiddleware`（新增纯 Python 依赖）：Flask 请求跑 uvicorn 线程池，与 APScheduler 线程共存；send_file/流式响应按 iterable 透传——**主要技术风险点，测试专项覆盖**
- 并发模型不变：部署侧 TaskManager 单任务锁（409）；AIDBM 持久化队列/租约照旧
- AIDBM 初始化失败 → 如实报错退出，不静默降级成「只有部署平台」
- 依赖合并：Flask/APScheduler/cryptography/oracledb/zstandard/watchdog/minio/openpyxl/python-docx/reportlab/a2wsgi 等；jpype1 维持 AIDBM 可选不装策略

## 3. 统一登录桥接

原则：**不发明第二套鉴权**。AIDBM 的 Flask session cookie 是唯一凭据；部署侧只验票，发票/续期/吊销归 AIDBM。

```
/deploy/* → FastAPI 鉴权中间件（bridge.verify_session）
  ├─ 取 request.cookies[SESSION_COOKIE_NAME]（默认 "session"）
  ├─ SecureCookieSessionInterface().get_signing_serializer(flask_app)
  │     .loads(cookie, max_age=PERMANENT_SESSION_LIFETIME)   ← 同进程复用官方签名器，
  │     解出 session["user"]                                    密钥/算法/超时零漂移
  ├─ 无效/过期/缺失：
  │    ├─ HTML → 302 /login?next=/deploy/（原生 next 回跳已核实）
  │    ├─ API  → 401 {"detail":"未登录"}
  │    └─ WS   → 端点内 accept 前自验，失败 close(4401)（WS 不经 HTTP 中间件）
  └─ 有效 → 放行，request.state.user={username, role}
```

决策：
1. 验票零自研：直接用 Flask session 签名器，AIDBM 升级改会话实现自动跟随
2. 超时对齐：登录必设 permanent=True，统一按 PERMANENT_SESSION_LIFETIME 校验
3. 角色映射（最小 RBAC）：admin/operator 全功能；viewer 只读（GET/HEAD 放行，写操作 403）；旧版字符串 session 按 AIDBM 兼容语义回退 admin
4. 豁免：仅 `/deploy/static/*`（静态资源无敏感数据，且前端 401 跳转逻辑依赖 app.js 可加载）
5. 前端配合约 5 行：`api()` 401 → `location.href="/login?next=/deploy/"`；WS 4401 同样跳转
6. 轻量 CSRF：部署侧写操作校验 Origin/Referer 同源；AIDBM 自己的 CSRF 钩子不动
7. 登出即全失效（同一 cookie）；不做双登录页/会话同步表

## 4. 导航注入

A. **AIDBM → 部署**：主应用中间件 `bridge.inject_nav`
- 条件：路径非 /deploy 开头 + GET + 200 + Content-Type text/html + 非 /login、/logout
- 动作：缓冲 HTML（页面几十 KB），`</body>` 前插入自包含内联脚本；找不到 `</body>` 追加末尾；重算 Content-Length
- 脚本渲染右下角悬浮胶囊「⧉ 组件部署」→ `/deploy/`；内联样式自包含，AIDBM 品牌青 #0D9488，默认半透明悬停高亮；脚本标签带固定 `id="pgdeploy-nav"`（注入标记，供测试断言与幂等去重）
- 已核实 CSP 允许 unsafe-inline、HTML 无 gzip；其余响应（JSON/下载/静态/WS）原样透传零开销
- 容错：全程 try/except，异常原样返回；开关 `NAV_INJECT=off`

B. **部署 → AIDBM**：index.html 侧边栏加「备份灾备」→ `/`（约 3 行，自有代码）

C. 升级安全：注入只依赖 `</body>`，与页面内容解耦；代码全在 server/ 与部署侧前端，aidbm/ 零改动。若上游 CSP 收紧去掉 unsafe-inline → 改外链 `/deploy/static/nav.js`（一行切换，登记于升级检查清单）。

## 5. 数据目录

原则：源码目录只读化，运行数据全落 `data/`；AIDBM 路径开关全走其原生环境变量。

`bridge.prepare_env()`（setdefault 语义，进程已有环境变量优先）：

| 变量 | 默认设为 | 说明 |
|---|---|---|
| INSTANCE_DIR | data/aidbm/instance | meta.db/会话密钥/单实例锁随迁 |
| BACKUP_ROOT | data/aidbm/backups | RT_LOG_ROOT/RT_FILE_ROOT 自动派生，不显式设 |
| LOG_DIR | data/aidbm/logs | |
| META_DB_PATH | 不设 | 按 INSTANCE_DIR 派生；外接 PG/MySQL 元数据库仍用 AIDBM 原生 META_DB_* |
| WEB_PORT | 读给 uvicorn（默认 8765） | 沿用 AIDBM 变量名，一个开关管全进程 |

- 时序硬约束：先于 import aidbm.config
- `aidbm/` 零写入 → subtree pull 永远干净
- 旧实例迁移（README 写明，二选一，不自动搬迁）：①零拷贝——环境变量指向旧目录；②停服拷贝 instance/backups/logs 到 data/aidbm/（会话密钥随迁登录态不丢）
- desktop.py：现有独立数据目录机制扩展，setdefault 三个 AIDBM 变量到 `<桌面数据目录>/aidbm/*`
- main.spec：GUI 目标补 flask/apscheduler/a2wsgi 等 hiddenimports；aidbm/ 的 templates/static/drivers 按 datas 打入；数据仍走环境变量
- AIDBM 备份盘空间预检/持久化告警原样生效，启动日志明示备份落点

## 6. 升级流程

铁律：**aidbm/ 本地零改动** → subtree 合并零冲突。升级 = 拉上游标签 + 适配检查清单 + 回归闸。

首次收编：
```bash
git remote add aidbm-upstream https://github.com/Zhh9126/backup-platform.git
git fetch aidbm-upstream
git subtree add --prefix=aidbm aidbm-upstream v4.2.6 --squash
```
按标签收编（可追溯可回退）；--squash 保持本仓库轻量（完整历史在上游）；提交信息与 README 注明内置版本。

日常升级：
```bash
git fetch aidbm-upstream
git log --oneline v4.2.6..vX.Y.Z        # 1. 读上游变更
# 2. 备份 data/aidbm/instance/（meta.db 或被上游迁移，降级不兼容）
git subtree pull --prefix=aidbm aidbm-upstream vX.Y.Z --squash
```

合并后适配检查清单（桥接层是唯一可能动的地方）：

| 检查项 | 看什么 | 动哪里 |
|---|---|---|
| 依赖 | 上游 requirements diff | 根 requirements.txt |
| 启动序列 | run.py 新增 worker/步骤 | bridge.start_background() 镜像 |
| 路径开关 | config.py 新增/改名变量 | bridge.prepare_env() |
| 会话机制 | session 结构/角色名/cookie 名 | 验票自动跟随；仅角色映射核对 |
| CSP | 去掉 unsafe-inline？ | 注入改外链 nav.js |
| 页面结构 | 只依赖 </body> | 基本免疫 |

回归闸：部署侧 run_regression.py 全量 + check_merge.py + AIDBM 冒烟（登录→仪表盘→任务列表→备份下载），全绿才算完成。
回退：squash 单提交 git revert 一步回退；数据用升级前备份还原。
例外：紧急热修放 server/（显式标注猴子补丁），登记清单，上游修复后移除；上游破坏性重构届时重估桥接层。

## 7. 测试计划

### 7.1 check_merge.py（API 级合并校验套件，沿用 .pgtest 惯例）

- 路由隔离：`/api/meta` 返回 AIDBM 响应（未登录 401/重定向语义）；`/deploy/api/meta` 返回部署平台组件矩阵；`/deploy/static/app.js` 200；`/static/...`（AIDBM）200
- 未登录：GET `/deploy/`（Accept: text/html）→ 302 且 Location 含 `/login?next=`；`/deploy/api/tasks` → 401 JSON；WS `/deploy/ws/tasks/x` → close 4401
- 登录闭环：POST `/login`（内置 admin/admin123，JSON）拿 cookie → 带 cookie 访问 `/deploy/api/meta` 200、`/deploy/` 200；`/login?next=/deploy/` 表单登录回跳生效
- 角色：viewer 账号 GET 放行 / POST 403（经 AIDBM RBAC API 建测试账号）
- 登出：`/logout` 后部署 API 401
- 导航注入：AIDBM HTML 页含注入标记与 `/deploy/` 链接；`/login` 页不含；JSON/下载响应体与 Content-Length 不受影响；`NAV_INJECT=off` 时消失
- 数据重定向：启动后 `data/aidbm/instance/meta.db` 存在、`aidbm/` 源码目录无 instance/backups/logs 新增
- CSRF：跨源 Origin 的写请求被拒
- 部署功能回归：登录后经 `/deploy/api/*` 完成 config-preview/test-connection 等无副作用调用

### 7.2 全量回归（路径适配后）

- `.pgtest` 请求助手（web_deploy.api/watch/teardown 及各 check_* 共用）统一加 `/deploy` 前缀并携带登录 cookie；run_regression.py 11 套件 446 项全 PASS
- AIDBM 自带 tests/ pytest 冒烟子集（确认合并环境未破坏其自身功能；全量 2900+ 为可选）

### 7.3 真机端到端（三台 Rocky Linux 10 VM：134/135/136）

- 合并平台部署 PG 单机于 .134（WS 实时进度正常、卸载零残留）
- **合并价值闭环**：AIDBM 纳管 .134 → 对刚部署的 PG 发起备份 → 任务成功、产物落 `data/aidbm/backups/`、下载完整（sha256 比对）→ 恢复校验通过
- WSGI 桥接专项：登录页/仪表盘/任务列表渲染正常；备份产物大文件下载字节完整；静态 vendor gzip 资源正常

### 7.4 浏览器 UI 核对（ComputerUse）

- 登录 → 仪表盘右下角「组件部署」入口 → 点击进 /deploy/ 向导
- 部署侧边栏「备份灾备」→ 回 AIDBM 仪表盘
- 未登录直访 /deploy/ → 登录页 → 登录后自动回部署平台
- 部署向导全流程交互（组件切换/测试连接按钮）无回归

### 7.5 验收标准

check_merge 全 PASS + 全量回归全 PASS + 真机闭环成功 + UI 核对通过 + `aidbm/` git diff 为零（零改动铁律验证）。

## 8. 实施顺序

| 阶段 | 内容 | 验收 |
|---|---|---|
| P1 收编 | subtree add v4.2.6；合并 requirements；.gitignore 核对 | aidbm/ 落位、依赖可装、git diff aidbm/ 为零 |
| P2 桥接骨架 | aidbm_bridge（prepare_env/init_aidbm/start_background）+ WSGI 根挂载 | AIDBM 在 8765 根路径可登录/仪表盘/下载；数据落 data/aidbm/ |
| P3 部署前缀化 | 现有路由搬入 /deploy 子应用；前端 6 行前缀；.pgtest 助手适配 | 部署平台 /deploy/ 全功能；run_regression 全 PASS（暂免登录） |
| P4 统一登录 | 验票中间件 + WS 自验 + 角色映射 + 前端 401/4401 + CSRF | check_merge 鉴权用例全 PASS |
| P5 导航 | inject_nav 中间件 + 部署侧边栏入口 + NAV_INJECT 开关 | 注入用例 PASS + 浏览器核对 |
| P6 入口与文档 | desktop.py/main.spec 适配；README 合并说明/迁移指引/升级流程；版本 bump | 桌面壳可用；文档完整 |
| P7 总验收 | 全量回归 + 真机端到端闭环 + UI 核对 + aidbm/ 零 diff | §7.5 全部满足 |

P2/P3 顺序可并行开发但按序验收；P4 之前部署侧暂免登录（P3 回归不受阻），P4 合入后回归助手带 cookie。

## 9. 风险与边界

| 风险 | 缓解 |
|---|---|
| WSGI 桥接对流式/大文件响应兼容性 | P2 即专项实测下载完整性；a2wsgi 为成熟方案，失败可退方案 B（双端口一键启动器，桥接层可替换） |
| BaseHTTPMiddleware 缓冲 HTML 的开销 | 仅 text/html 页面缓冲（几十 KB 级）；下载/JSON/静态透传 |
| AIDBM 后台线程与 uvicorn 共存 | 启动顺序复刻 run.py；单实例锁先于调度器；关闭钩子兜底 |
| 上游升级破坏桥接假设 | §6 检查清单逐项核对 + 回归闸；验票复用官方签名器自动跟随 |
| Windows 开发环境无 fcntl | 与 AIDBM  standalone 行为一致（跳过锁）；Linux 生产正常生效 |
| 冻结包（PyInstaller）体积膨胀 | main.spec 裁剪清单：aidbm/ 的 templates/static/drivers 保留，docs/scratch/tests/.github 排除；数据仍走环境变量 |