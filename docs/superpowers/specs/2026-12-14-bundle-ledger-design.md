# 离线包台账与默认保存路径 设计文档

日期：2026-12-14 ｜ 版本目标：3.12.0 ｜ 状态：已批准（用户指示按推荐直接执行到验收）

## 1. 背景与需求

现状：离线包生成后只落磁盘（`data/bundles/`），`GET /api/bundles` 每次扫目录返回 文件名/路径/大小 三个字段；无制作人、制作时间、所属应用记录；输出目录写死（PG 支持 params.output_dir，通用组件不支持）；换目录后旧包从列表消失。

需求（用户原话归纳）：
1. 离线包的**路径、制作人、制作时间、所属应用、大小**用表（数据库）记录；
2. 可指定**默认离线包路径**，默认情况下新包都落默认路径；
3. **切换路径后历史记录仍能查到**（台账存绝对路径，与当前目录解耦）。

## 2. 方案

### 2.1 数据层（server/store.py，三后端同构 sqlite/PG/MySQL）

- 新表 `bundles`（台账）：`id`(PK，=task_id；历史导入用 `hist-`+path sha1 前 12 位)、`task_id`、`component`、`version`、`name`、`path`(绝对路径)、`size_bytes`、`created_by`、`created_at`、`seq`（同秒稳定排序，沿用 tasks 范式：sqlite rowid / PG BIGSERIAL / MySQL AUTO_INCREMENT UNIQUE）。
- 新表 `settings`：`k`(PK) / `v`，存 `bundle_dir`（默认离线包目录）；重启持久。
- 新函数：`add_bundle()`（按 id 幂等）、`list_bundles(page,page_size,component)`、`bundle_paths()`、`get_setting()/set_setting()`。
- MySQL 注意：VARCHAR 主键/短列，TEXT 不带 DEFAULT（既有教训）。

### 2.2 默认路径与制包登记（server/app.py + deploykit/bundle_generic.py）

- `_bundle_dir()` = settings.bundle_dir || `DATA_ROOT/bundles`（出厂默认）。
- `GET /api/bundle-dir` → {path, default, is_default}；`POST /api/bundle-dir {path}`：空串=恢复默认；非空必须绝对路径且可创建（makedirs 失败→400）。
- `api_bundle` 注入 `params["output_dir"] = params.output_dir || _bundle_dir()`；`bundle_generic.make_bundle` 改为尊重 `params["output_dir"]`（PG 已支持）。
- 制作人：统一登录 session（`request.state.user` 或 `bridge.session_user(cookie)`），无登录态回落 `local`。`mgr.start` 增加 created_by；worker 结束且 kind=bundle 成功时读包内 manifest.json 取 component/version（`{component}_version`，PG 取 pg_version），连同磁盘实际大小登记台账。登记失败仅告警不影响任务结果。

### 2.3 查询与历史兼容（GET /api/bundles）

- 先**惰性回填**：扫 出厂默认目录 + 当前默认目录 中未登记的 *.tar.gz，读 manifest 补 component/version/created_at，created_by="(历史导入)"，按 path 哈希幂等。
- 再查台账分页返回：id/name/path/size_bytes/size_mb/component/version/created_by/created_at/task_id/**exists**（查询时实时判断文件是否还在）。支持 `?component=` 过滤。响应附 bundle_dir。
- 切换目录只影响新包落点；台账记录绝对路径，旧记录永远可查，文件被移走则 exists=false 明示。

### 2.4 前端（index.html + app.js）

- 离线包制作页新增「保存位置」卡片：显示当前默认路径 + 修改输入框 + 保存/恢复默认按钮。
- 「已制作的离线包」表扩列：文件名 / 所属应用 / 版本 / 大小 / 制作人 / 制作时间 / 路径 / 状态（正常|文件缺失）。
- 部署向导离线包快捷选择：只列 **当前组件且文件存在** 的包（防止跨组件误选）。

## 3. 验证口径

- 静态套件 `.pgtest/check_bundle_ledger.py`：默认路径读写/非法路径 400/恢复默认/台账字段齐全/历史回填/切换目录后旧记录可查/component 过滤/store 幂等与分页（走 store._conn 后端无关）。
- 真机：rocketmq 制包（默认目录）→ 台账记录 created_by=admin、大小与磁盘一致；切换默认目录 → 再制包落新目录；列表两条记录都在（旧记录可查）；恢复默认。
- 全量回归 25 套件全 GREEN；aidbm/ 零改动。

## 4. 风险与对策

- 台账登记在任务线程 finally 中 try/except 包裹，失败不影响制包结果。
- 回填读 manifest 失败（损坏包）跳过不登记，不阻断列表。
- settings 表与 AIDBM 元库互不干扰（独立 pgdeploy 库，既有决策）。