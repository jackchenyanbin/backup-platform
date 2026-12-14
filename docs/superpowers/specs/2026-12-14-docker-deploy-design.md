# Docker / Docker Compose 容器化部署 设计

> 用户需求："支持一下docker 部署和docker compose部署，注意打包时不要把不必要的文件打包进去，比如 docs下的设计文档，截图，日志等"
> 版本：3.12.1 → 3.13.0

## 目标
合并平台（AIDBM 备份灾备 + 组件部署，单端口 8765）支持两种容器化运行方式：
1. `docker build` + `docker run`（单容器）
2. `docker compose up -d`（编排，含数据卷/重启策略/健康检查）

镜像打包**排除一切非运行时文件**：docs 设计文档、qa-screenshots/verify-screenshots 截图、
data 运行数据（库/日志/离线包）、.pgtest 测试、build/dist 构建产物、.git/.idea、__pycache__、探针脚本等。

## 关键决策
- **基础镜像 python:3.11-slim-bookworm**：与 aidbm 上游 Dockerfile 一致（dmPython 仅 cp311 预编译扩展；3.14 无 wheel 会构建失败——上游已实测）。
- **入口 `python server/app.py`**（合并入口 build_app），容器内必须 `PG_DEPLOY_HOST=0.0.0.0`（默认 127.0.0.1 只监听回环，端口映射失效）。
- **数据卷 /app/data**：DATA_ROOT 默认 ROOT/data，容器内即 /app/data；bridge.prepare_env 将 AIDBM 数据重定向到 data/aidbm/*，随同一卷持久化（任务库/备份/日志/离线包全在一个卷）。compose 默认绑定宿主机 `./data`（复用现有数据、离线包可直接查看）。
- **依赖**：根 requirements.txt（**过滤 pywebview**——桌面专用，headless 容器无意义）+ aidbm/requirements.txt（含 jpype1/jaydebeapi/pymssql/pymongo/redis/mysql-replication）。
- **aidbm 运行时资源随镜像**（对齐上游 Dockerfile 清单）：app.py/run.py/init_db.py/config.py/auth.py/start.sh + core/api/static/templates/drivers/tools/skills/dm-driver/.docker-bake；**skills/*/SKILL.md 是运行时备份技能定义，必须保留**（排除 md 只限 aidbm 根层）。aidbm/dist（agent 二进制）本仓库不存在，不 COPY（上游缺包时返回结构化提示）。
- **dm-driver 布局复刻上游**：lib/ → /app/lib（LD_LIBRARY_PATH），dmPython/ → /opt/dm_pyext（PYTHONPATH）。
- **tools 烘焙**：mongodump/mongorestore/redis-cli 软链 /usr/local/bin + libjemalloc + chmod（git 落地丢 +x 位）。
- **apt 依赖对齐上游**：tzdata/gzip/zstd/postgresql-client/default-jre-headless（JDBC 兜底）/perl/libdbi-perl/libdbd-mysql-perl/libaio1/libnuma1/mt-st/mtx/lsscsi/sg3-utils。
- **.docker-bake 仅 .keep**：构建"纯应用"镜像（MySQL 烘焙工具需平台机先跑 docker_prep_tools.sh，非本次范围；相关功能按既有提示降级）。
- **离线交付**：README 说明 `docker save` / `docker load` 流程，断网环境可用。
- aidbm/ 源码零改动（.dockerignore 排除是构建上下文行为，不改文件）。

## 交付物
| 文件 | 职责 |
| --- | --- |
| `Dockerfile` | 合并平台镜像（依赖烘焙 + 双侧运行时资源 + 健康检查） |
| `.dockerignore` | 构建上下文排除（docs/截图/日志/数据/测试/构建产物/探针） |
| `docker-compose.yml` | 一键编排：8765 端口、./data 卷、restart、环境变量 |
| `.pgtest/check_docker_deploy.py` | 静态断言 + compose config 校验 + （daemon 可用时）真构建/运行/HTTP/镜像内容验证 |
| `README.md` | 容器化部署章节（docker run / compose / 离线 save-load） |

## 验收标准
1. 套件静态断言全 PASS；`docker compose config` 语法通过。
2. Docker daemon 可用时：`docker build` 成功；`docker compose up -d` 后 /login 200、登录态 /deploy/api/meta 200 且版本 3.13.0。
3. 镜像内无 docs/、data/、.pgtest/、qa-screenshots/、verify-screenshots/、build/、dist/、__pycache__、*.log。
4. 全量回归套件全 GREEN；本机服务不受影响。