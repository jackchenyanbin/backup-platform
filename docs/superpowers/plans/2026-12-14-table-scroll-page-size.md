# 表格横向滚动 + 分页条数可调 实施计划

> 用户需求："表格宽度不够导致内容错位，加一个滑动，所有请求的分页大小可调支持 10 20 30 40 50 100"
> 版本：3.12.0 → 3.12.1

**目标**：① 全部数据表格宽度不足时整体横向滚动，避免列被挤压错位；② 所有分页列表每页条数可调（10/20/30/40/50/100 六档），切换后回到第 1 页重新拉取。

**设计要点**：
- 后端 `_pager(page, page_size, max_size=100)` 已支持 1~100（/api/fs 上限 200），**后端零改动**。
- CSS：`.table-wrap { overflow-x: auto; }` + `.table-wrap > table { width: 100%; min-width: max-content; }`——窄屏出滚动条，宽屏仍铺满；既有 `.title-cell max-width` / `.ops nowrap` 保证 max-content 不无限膨胀。
- index.html：12 处表格（向导 host-table、确认 kv、状态 grid、PG 节点/复制链/Patroni、通用节点/kv、卸载 grid+host-table、历史 grid、台账 grid）全部包 `<div class="table-wrap">`；5 处 pager 绑定 per-list 条数 + `@size-change`。
- app.js：`PAGE_SIZE` 常量拆为 `histSize/depSize/bundleSize` 三个 ref（默认 20）；picker 加 `size: 50`；pager 组件加 `<select>` 六档，emits `size-change`；切档处理形如 `histSize=$event; loadHistory(1)`。
- 静态资源缓存版本号 `?v=3.12.1`；`pgdeploy.__version__ = 3.12.1`。
- aidbm/ 零改动。

---

### Task 1: CSS 滚动与 select 样式
- [x] `server/static/css/style.css`：`.grid` 后加 `.table-wrap` 两条规则；`.pager` 后加 `.pager select { width: auto; padding: 3px 6px; font-size: 12px; border-radius: 6px; }`

### Task 2: index.html 表格包裹 + pager 绑定
- [x] 12 处表格包 `<div class="table-wrap">`；4 组 pager（hist/dep×2/bundle/picker）改 `:page-size` 绑定 + `@size-change`；`?v=3.12.0` → `?v=3.12.1`（3 处）

### Task 3: app.js 条数状态与 pager 组件
- [x] `const histSize = ref(20), depSize = ref(20), bundleSize = ref(20);` 替换 PAGE_SIZE
- [x] loadHistory/loadDeployTasks/loadBundles 请求用对应 `.value`；picker 加 `size: 50`，loadFs 用 `picker.size`
- [x] return 暴露三个 size；pager 组件 emits 加 `size-change`，模板加六档 select

### Task 4: 版本 + 测试套件
- [x] `pgdeploy/__init__.py` → 3.12.1；README 分页行补说明
- [x] 新增 `.pgtest/check_page_size.py`（40 项）：tasks/bundles/fs 六档逐档回显+行数上限、越界钳位（500→100/200、-5→1）、前端静态断言（table-wrap≥12、size-change=5、绑定齐全、PAGE_SIZE 移除、六档选项）、meta 3.12.1

### Task 5: 重启服务 + 全量回归
- [x] 重启后 check_page_size 40 项全 PASS；tmp_ck_regress 26 套件全 GREEN

---

## 证据表

| 验证项 | 结果 |
| --- | --- |
| check_page_size.py | 40/40 PASS（六档×3 API 回显、钳位、前端静态、meta 3.12.1） |
| 全量回归 tmp_ck_regress.py | 26 套件全 GREEN，FAILED_SUITES: NONE |
| server/static 残留 PAGE_SIZE | 0（仅 aidbm/ 既有，零改动） |
| index.html table-wrap / size-change | 12 处包裹 / 5 处绑定 |
| 版本 | pgdeploy 3.12.1，静态资源 ?v=3.12.1 |