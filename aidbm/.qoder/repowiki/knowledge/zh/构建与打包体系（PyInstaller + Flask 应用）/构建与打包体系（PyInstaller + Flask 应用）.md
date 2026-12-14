---
kind: build_system
name: 构建与打包体系（PyInstaller + Flask 应用）
category: build_system
scope:
    - '**'
source_files:
    - backup_platform.spec
    - requirements.txt
    - run.py
    - start.sh
    - scripts/export_offline_deps.py
    - scripts/restart.ps1
---

## 1. 使用的构建/打包系统

- **运行时入口**：Flask 应用，通过 `run.py` 启动（也可用 `gunicorn -w 2 -b 0.0.0.0:8080 run:app`，见 `run.py` 注释）。
- **依赖管理**：`requirements.txt`，使用 `pip install -r requirements.txt` 安装。依赖分为必选（Flask、APScheduler、jpype1、jaydebeapi）和可选（paramiko、PyYAML、watchdog），数据库驱动（oracledb/cx_Oracle、ksycopg2、dmPython、psycopg2-binary）全部以注释形式记录，由平台在导入时 try/except 探测缺失并降级。
- **桌面/单文件可执行打包**：PyInstaller，spec 文件为 `backup_platform.spec`。该 spec 将 `run.py` 作为入口，打包 `templates`、`static`、`core/plugins`、`drivers`、`requirements.txt` 为 data 资源，并通过 `hiddenimports` 显式声明 oracledb、cx_Oracle、ksycopg2、psycopg2、dmPython、pymysql、pymongo、redis、paramiko、apscheduler、watchdog、yaml、jpype、jaydebeapi 等动态导入的包。产物为单文件 `dist/backup_platform(.exe)`，启用 UPX 压缩（`upx=True`），无签名（`codesign_identity=None`）。spec 注释明确说明“Windows / Linux 通用”，路径基于 `SPECPATH` 动态推导，无需修改即可跨平台运行。
- **部署脚本**：`start.sh` 是生产启动脚本，硬编码了 JAVA_HOME、PATH、BACKUP_ROOT 环境变量后 `exec .venv/bin/python run.py`；`scripts/restart.ps1` 提供 Windows 重启脚本。
- **离线依赖导出**：`scripts/export_offline_deps.py` 用于导出离线依赖（配合 PyInstaller 打包场景）。

## 2. 关键文件

- `backup_platform.spec` — PyInstaller 打包配置，定义入口、data 资源、hiddenimports、UPX 压缩。
- `requirements.txt` — Python 依赖清单，区分必选/可选依赖与外部二进制工具。
- `run.py` — Flask 应用启动入口，初始化调度器并监听 WEB_HOST:WEB_PORT。
- `start.sh` — Linux 环境一键启动脚本。
- `scripts/export_offline_deps.py` — 离线依赖导出脚本。
- `scripts/restart.ps1` — Windows 环境重启脚本。

## 3. 架构与约定

- **无 Makefile/Dockerfile/GitHub Actions/.gitlab-ci**：仓库根目录不存在 Makefile、Dockerfile、docker-compose.yml、`.github/`、`.gitlab-ci.yml`、Jenkinsfile、tox.ini、pyproject.toml、setup.py 等常见 CI/容器化/发布配置文件。构建流程不是通过 CI 流水线驱动的，而是面向本地开发者和运维人员的手动命令。
- **双形态运行**：
  - 源码运行：`python run.py` 或 `gunicorn ... run:app`。
  - 单文件可执行：`pyinstaller backup_platform.spec` → `dist/backup_platform(.exe)`，适用于无 Python 环境的终端/服务器分发。
- **资源打包约定**：所有模板（`templates/`）、静态资源（`static/`）、插件清单（`core/plugins/`）、JDBC 驱动（`drivers/`）均被 PyInstaller 作为 data 资源打包进可执行文件，运行时由 bootloader 解压到临时目录加载。
- **依赖探测与降级**：对数据库驱动采用“注释掉但代码 try/except ImportError”的策略——未安装对应驱动时自动降级为仿真/轮询模式，UI 给出安装指引，功能不中断（见 `requirements.txt` 注释及 `core/cdc/dameng_logmnr.py` 中的安装提示）。
- **外部二进制依赖**：mysqlbinlog/pg_receivewal/sqlplus/ksql/disql 等外部工具需自行安装并加入 PATH，平台检测缺失时回退到位点采样模式并告警。

## 4. 约定与约束

- **构建命令**：
  - 源码运行：`python run.py` 或 `gunicorn -w 2 -b 0.0.0.0:8080 run:app`（来源：`run.py` 顶部注释）。
  - 打包可执行：`pyinstaller backup_platform.spec`（来源：`backup_platform.spec` 头部用法说明）。
  - 依赖安装：`pip install -r requirements.txt`（来源：`requirements.txt` 首行注释）。
- **跨平台打包**：`backup_platform.spec` 明确声明“Windows / Linux 通用”，路径基于 SPECPATH 动态推导，无需修改即可在任意平台执行（来源：spec 文件 docstring）。
- **可选依赖策略**：数据库驱动（oracledb、cx_Oracle、ksycopg2、dmPython、psycopg2-binary）一律保持 `requirements.txt` 中注释状态，由平台代码在导入时 try/except 探测，缺失时自动降级（来源：`requirements.txt` 第 27–50 行的说明注释）。
- **外部二进制要求**：CDC 实时备份所需的 mysqlbinlog、pg_receivewal、sqlplus、ksql、disql 需用户自行安装至 PATH，缺失时守护进程自动降级为位点采样模式（来源：`requirements.txt` 第 22–26 行注释）。
- **无 CI/容器化**：仓库未发现任何 CI 流水线、Dockerfile、docker-compose 或自动化发布脚本，构建与发布目前为手动流程。