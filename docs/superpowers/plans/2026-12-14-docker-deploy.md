# Docker / Docker Compose 容器化部署 实施计划

> 设计：`docs/superpowers/specs/2026-12-14-docker-deploy-design.md`
> 版本：3.12.1 → 3.13.0

**目标**：合并平台支持 docker build/run 与 docker compose up 两种容器化部署；镜像排除 docs/截图/日志/数据/测试等非运行时文件。

**架构**：根 Dockerfile 以 python:3.11-slim-bookworm 烘焙双侧依赖与运行时资源，入口 `python server/app.py`（PG_DEPLOY_HOST=0.0.0.0），数据卷 /app/data；.dockerignore 控制构建上下文；compose 绑定 ./data 复用宿主机数据。

---

### Task 1: TDD 套件先行
- [x] 新增 `.pgtest/check_docker_deploy.py`：
  - 静态：Dockerfile（FROM python:3.11-slim-bookworm / CMD server/app.py / PG_DEPLOY_HOST=0.0.0.0 / EXPOSE 8765 / HEALTHCHECK / VOLUME /app/data / pywebview 过滤 / skills 与 dm-driver COPY）
  - 静态：.dockerignore 覆盖 docs、qa-screenshots、verify-screenshots、data、.pgtest、build、dist、.git、.idea、__pycache__、*.log、aidbm/tests、aidbm/scratch、probe_*；且不误伤 skills（无全局 *.md 排除）
  - 静态：compose（8765:8765、./data:/app/data、restart、PG_DEPLOY_HOST）
  - `docker compose config -q` 语法校验（CLI 在即可）
  - daemon 可用时：docker build → compose up -d → /login 200 → 登录态 /deploy/api/meta 版本 3.13.0 → 镜像内无 docs/data/.pgtest/截图/__pycache__ → compose down（SKIP 语义：daemon 不在则跳过并明示）
- [x] 运行确认 FAIL（Dockerfile 不存在，33 项 FAIL）

### Task 2: 实现三件套
- [x] `Dockerfile`：apt 对齐上游 → pip（根 req 过滤 pywebview + aidbm req）→ COPY 部署侧（server/deploykit/pgdeploy/main.py/patroni_ha.py）→ COPY aidbm 运行时（对齐上游清单，dist 不存在不 COPY）→ dm-driver/tools 布局复刻 → mkdir /app/data → VOLUME/EXPOSE/HEALTHCHECK/CMD
- [x] `.dockerignore`：根级排除 + aidbm 内部非运行时排除（保留 skills/drivers/tools/dm-driver/.docker-bake/static/templates）
- [x] `docker-compose.yml`：build . / image deploy-backup-platform:3.13.0 / ports 8765 / volumes ./data / environment / restart unless-stopped

### Task 3: 版本 + README
- [x] `pgdeploy/__init__.py` → 3.13.0；index.html ?v=3.13.0（check_page_size 版本断言改为动态读 __version__）
- [x] README 新增「Docker / Docker Compose 部署」章节：build/run、compose up、数据卷说明、离线 save/load、外接元库环境变量

### Task 4: 真构建验证（Docker Desktop 已启动）
- [x] docker build 成功（首次 350s，镜像 1.16GB；层缓存后 1s）
- [x] docker compose up -d（override 18765 + 独立 tmp_docker_data）→ /login 200 → 登录态 meta 3.13.0/19 组件
- [x] 镜像内容核查：/app 无 docs/.pgtest/截图/build/dist/__pycache__；data 为空挂载点；无 *.log；skills/drivers 保留
- [x] compose down 清理；本机 8765 服务不受影响
- 环境陷阱：Docker Desktop 经终端 Start-Process 启动会随命令结束被 job object 连带终止（假性崩溃），改用 WMI Win32_Process.Create 脱离后稳定（已记 memory）

### Task 5: 全量回归 + 收尾
- [x] check_docker_deploy 44 项全 PASS（DOCKER_BUILD_TEST=1）；tmp_ck_regress 27 套件全 GREEN
- [x] 证据表填齐；汇报改动清单（不 commit）

---

## 证据表

| 验证项 | 结果 |
| --- | --- |
| check_docker_deploy.py | 44/44 PASS（DOCKER_BUILD_TEST=1：静态 35 + compose config + 真构建/运行/镜像核查 8） |
| docker build | 首次 350s 成功，镜像 deploy-backup-platform:3.13.0 = 1.16GB；层缓存后 1s |
| compose up + HTTP | override 18765 + 独立数据目录：/login 200，登录态 /deploy/api/meta 版本 3.13.0、19 组件 |
| 镜像排除核查 | /app 无 docs/.pgtest/qa-screenshots/verify-screenshots/build/dist/__pycache__/.git/.idea；data 为空挂载点；无 *.log/缓存/截图；skills/drivers 运行时资源保留 |
| 全量回归 | 27 套件全 GREEN，FAILED_SUITES: NONE；本机 8765 服务 3.13.0 正常 |
| TDD 红→绿 | 先跑 33 项 FAIL（三件套不存在）→ 实现后全 PASS |