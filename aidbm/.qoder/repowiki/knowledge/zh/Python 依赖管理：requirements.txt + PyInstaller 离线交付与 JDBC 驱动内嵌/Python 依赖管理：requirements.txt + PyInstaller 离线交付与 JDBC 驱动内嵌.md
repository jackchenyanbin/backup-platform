---
kind: dependency_management
name: Python 依赖管理：requirements.txt + PyInstaller 离线交付与 JDBC 驱动内嵌
category: dependency_management
scope:
    - '**'
source_files:
    - requirements.txt
    - backup_platform.spec
    - scripts/export_offline_deps.py
    - drivers/README.md
---

## 1. 使用的系统与工具

- **包管理器**：`pip`，通过根目录 `requirements.txt` 声明 Python 运行时依赖。
- **打包工具**：PyInstaller，通过 `backup_platform.spec` 将应用打包为单文件可执行（Windows/Linux 通用）。
- **JDBC 驱动**：以 `.jar` 形式直接存放在 `drivers/` 目录，随 PyInstaller 产物一起分发。
- **离线交付脚本**：`scripts/export_offline_deps.py` 在联网构建机上导出 wheelhouse、生成 PyInstaller 可执行并校验 JDBC jar。
- **无 lockfile**：仓库中不存在 `requirements.lock` / `Pipfile.lock` / `poetry.lock` 等锁定文件；版本约束使用 `>=` 宽松范围。

## 2. 关键文件

- `requirements.txt` — Python 依赖清单（Flask、APScheduler、jpype1、jaydebeapi、paramiko、PyYAML、watchdog 等）。
- `backup_platform.spec` — PyInstaller 打包配置，声明 data 资源与 hiddenimports。
- `scripts/export_offline_deps.py` — 离线部署资产导出脚本（pip download → wheelhouse/，可选调用 `_pyi_build.py` 构建 dist）。 
- `drivers/README.md` — JDBC 驱动清单、下载地址与 Java 运行时代码路径探测规则。
- `drivers/*.jar` — 已内嵌的数据库 JDBC 驱动（postgresql-42.7.5.jar、mysql-connector-j-8.4.0.jar、mariadb-java-client-3.4.1.jar、ojdbc11-23.4.0.24.05.jar、DmJdbcDriver18-8.1.3.62.jar 等）。

## 3. 架构与约定

### 3.1 Python 依赖分层

`requirements.txt` 明确区分三类依赖：

- **必选依赖**：Flask、APScheduler、jpype1、jaydebeapi（JDBC 桥接必需）。
- **可选依赖**：paramiko（SFTP）、PyYAML（config.yaml），注释掉不影响核心功能。
- **准 CDP 实时备份加速依赖**：watchdog，未安装时自动降级为轮询模式，RPO 变差但功能不缺失。
- **T06 信创 CDC 驱动**：oracledb/cx_Oracle、ksycopg2、psycopg2-binary、dmPython 等全部保持注释，由代码层 `try/except ImportError` 探测，缺失时回退到仿真模式并在 UI 给出安装指引。

### 3.2 外部二进制与 JDBC 驱动

- 平台通过 JPype + JayDeBeApi 桥接 Java JDBC。JDBC 驱动 jar 不是 pip 依赖，而是作为静态资源放入 `drivers/`。
- `backup_platform.spec` 将 `drivers/` 作为 `datas` 打入 PyInstaller 产物，使离线部署免下载。
- `export_offline_deps.py::check_jars()` 对每个 `drivers/*.jar` 做大小检查（>100KB 视为正常），异常时告警重新下载。
- Java 运行时探测顺序（见 `drivers/README.md`）：冻结环境同目录下的 `jdk/`、`jre/`、`java/`、`runtime/` → `JAVA_HOME`/`JDK_HOME` → 常见系统路径。

### 3.3 离线交付流程

`scripts/export_offline_deps.py` 是统一的离线构建入口：

1. `pip download -r requirements.txt -d wheelhouse/` 导出所有 wheel/sdist。
2. 校验 `drivers/*.jar` 完整性。
3. 可选调用 `_pyi_build.py` 执行 `pyinstaller backup_platform.spec` 生成 `dist/backup_platform(.exe)`。

目标机安装命令为：`pip install --no-index --find-links=<wheelhouse> -r requirements.txt`。

### 3.4 隐藏导入与运行时资源

`backup_platform.spec` 通过 `hiddenimports` 显式声明动态导入的可选模块：`oracledb`、`cx_Oracle`、`ksycopg2`、`psycopg2`、`dmPython`、`pymysql`、`pymongo`、`redis`、`paramiko`、`apscheduler`、`watchdog`、`yaml`、`jpype`、`jaydebeapi`，确保这些可选依赖被打包进单文件可执行。

## 4. 约定与约束

- **版本约束风格**：`requirements.txt` 统一使用 `>=` 宽松下限（如 `Flask>=3.0`、`APScheduler>=3.10`、`jpype1>=1.5`），不锁定上限，也不存在 lockfile —— 因此同一份清单在不同时间或不同 pip 环境下可能解析出不同具体版本。
- **可选依赖必须可注释**：除 Flask/APScheduler/jpype1/jaydebeapi 外，其余依赖均可注释而不破坏核心功能；CDC 相关驱动一律保持注释，由代码层 `ImportError` 捕获后降级。
- **JDBC 驱动必须手动维护**：`drivers/` 中的 jar 不在版本控制之外（从 gitignore 推断），需按 `drivers/README.md` 提供的 Maven Central 链接手动下载更新；`export_offline_deps.py` 仅做大小校验，不做 checksum 校验。
- **Java 运行时非项目依赖**：JDK/JRE 8+ 是运行前提，但不随项目分发；推荐在可执行文件同目录放置 `jdk/` 或 `jre/` 子目录实现完全离线。
- **PyInstaller 打包产物跨平台不可混用**：`export_offline_deps.py` 文档明确指出 wheelhouse 与最终可执行需与目标机系统（Windows/Linux x64）及相近 Python 版本（3.10–3.14）一致。
- **无私有源/代理配置**：仓库中未发现 `pip.conf`、`setup.cfg`、`.netrc`、`PYPI_URL` 等私有 PyPI 或代理配置；JDBC jar 来源为 Maven Central 与厂商官网。
- **无前端依赖管理**：前端静态资源（Bootstrap、jQuery 等）以 `static/vendor/` 下预置的 min 文件形式提供，未见 `package.json` / `yarn.lock` / `npm-shrinkwrap.json`。