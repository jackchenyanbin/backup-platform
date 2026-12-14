/**
 * 多页签共享内核 TabCore（2026-12-14 页签规则统一）
 *
 * 备份灾备平台（aidbm /workspace iframe 壳）与组件部署平台（/deploy/ Vue SPA）
 * 共用同一套页签模型：去重 / 激活 / LRU 回收 / 六类关闭操作 / 上限钳制 /
 * sessionStorage 持久化 / 右键菜单禁用态。渲染差异由各平台适配层通过
 * render 钩子注入（iframe 保活 或 Vue v-show 保活）。
 *
 * 规则（全局记忆「多页签界面通用规则」）：
 *   - 全局硬顶 50；用户可设上限 2–50（默认 20），配置值一律钳制
 *   - 上限存 localStorage "aidbm-tabs-max"：两平台共用同一份配置
 *   - 首页页签固定（pinned）：不可关闭、不被回收；关闭所有后回首页
 *   - 超限按 LRU 回收最久未用的非固定页签，不阻塞打开
 *   - 页签列表 + 激活态 sessionStorage 持久化（F5 / 整页跳转不丢）
 */
(function () {
  "use strict";

  var GLOBAL_MAX = 50;          // 全局硬上限（任何配置不得突破）
  var MIN_MAX = 2;              // 首页固定占 1 个，至少再留 1 个可用页签
  var DEFAULT_MAX = 20;
  var LS_MAX = "aidbm-tabs-max";

  function clampMax(v) {
    v = parseInt(v, 10);
    if (isNaN(v)) v = DEFAULT_MAX;
    return Math.max(MIN_MAX, Math.min(GLOBAL_MAX, v));
  }
  function readMax() {
    var v = parseInt(localStorage.getItem(LS_MAX), 10);
    if (!v || isNaN(v)) v = DEFAULT_MAX;
    return clampMax(v);
  }

  /**
   * 创建页签管理器。
   * o = {
   *   homeKey, homeTitle, sessionKey,
   *   titleFor(key)            新页签默认标题
   *   validateKey(key)         键合法性（非法返回 false 拒绝打开）
   *   splitPath(path)          持久化路径 → {key, path, hash, extra}（默认恒等）
   *   onReuse(tab, extra)      打开已存在页签时的适配层补充（如 hash 转发）
   *   onFull(max)              无法回收腾位时的提示（如 toast）
   *   afterActivate(tab)       激活后的适配层联动（侧栏高亮 / URL hash）
   *   onChange(mgr)            任何模型变更后的 UI 同步（计数 / Vue 响应式）
   *   render: { create(tab, restored, front), destroy(tab),
   *             activate(tab, on), refresh(tab), rename(tab) }
   * }
   */
  function createManager(o) {
    var tabs = [];              // {id,key,path,title,pinned,lastActive,+适配层字段}
    var activeId = null;
    var seq = 1;
    var maxTabs = readMax();
    var R = o.render || {};

    function find(key) {
      for (var i = 0; i < tabs.length; i++) if (tabs[i].key === key) return tabs[i];
      return null;
    }
    function activeTab() {
      for (var i = 0; i < tabs.length; i++) if (tabs[i].id === activeId) return tabs[i];
      return null;
    }
    function closable(t) { return !t.pinned; }
    function changed() { if (o.onChange) o.onChange(api); }
    function persist() {
      try {
        var act = activeTab();
        sessionStorage.setItem(o.sessionKey, JSON.stringify({
          tabs: tabs.map(function (t) { return { path: t.path || t.key, title: t.title }; }),
          active: act ? (act.path || act.key) : o.homeKey
        }));
      } catch (e) { /* 隐私模式 */ }
    }
    function add(key, title, extra, front, restored) {
      var t = { id: seq++, key: key, path: key, title: title || key,
                pinned: key === o.homeKey, lastActive: 0 };
      if (extra) for (var k in extra) if (extra.hasOwnProperty(k)) t[k] = extra[k];
      if (front) tabs.unshift(t); else tabs.push(t);
      if (R.create) R.create(t, !!restored, !!front);
      return t;
    }
    function destroy(t) {
      if (R.destroy) R.destroy(t);
      var i = tabs.indexOf(t);
      if (i >= 0) tabs.splice(i, 1);
    }
    function ensureHome() {
      var h = find(o.homeKey);
      if (!h) h = add(o.homeKey, o.homeTitle, null, true, false);
      return h;
    }
    function activate(t) {
      activeId = t.id;
      t.lastActive = Date.now();
      tabs.forEach(function (x) { if (R.activate) R.activate(x, x === t); });
      if (o.afterActivate) o.afterActivate(t);
      persist();
      changed();
    }
    /* 回收到 tabs.length <= limit；优先淘汰非激活页签，兜底含激活页 */
    function evictTo(limit) {
      while (tabs.length > limit) {
        var c = tabs.filter(function (t) { return closable(t) && t.id !== activeId; });
        if (!c.length) c = tabs.filter(closable);
        if (!c.length) return false;
        c.sort(function (a, b) { return a.lastActive - b.lastActive; });
        destroy(c[0]);
      }
      return true;
    }
    function open(key, title, extra) {
      if (o.validateKey && !o.validateKey(key)) return null;
      var t = find(key);
      if (t) {
        if (o.onReuse) o.onReuse(t, extra);
        activate(t);
        return t;
      }
      if (!evictTo(maxTabs - 1)) {   // 打开前腾位：保证新页签加入后不超上限
        if (o.onFull) o.onFull(maxTabs);
        return null;
      }
      t = add(key, title || (o.titleFor ? o.titleFor(key) : key), extra, false, false);
      activate(t);
      return t;
    }
    function close(t, next) {
      if (!t || !closable(t)) return;
      var i = tabs.indexOf(t);
      var was = t.id === activeId;
      destroy(t);
      if (was) activate(next || tabs[Math.min(i, tabs.length - 1)] || ensureHome());
      else { persist(); changed(); }
    }
    function closeMany(list, keep) {
      if (!list.length) return;
      var was = list.some(function (t) { return t.id === activeId; });
      list.forEach(destroy);
      if (was) activate(keep || ensureHome());
      else { persist(); changed(); }
    }
    function closeLeft(t) { closeMany(tabs.slice(0, tabs.indexOf(t)).filter(closable), t); }
    function closeRight(t) { closeMany(tabs.slice(tabs.indexOf(t) + 1).filter(closable), t); }
    function closeOthers(t) {
      closeMany(tabs.filter(function (x) { return x !== t && closable(x); }), t);
    }
    function closeAll() { closeMany(tabs.filter(closable), find(o.homeKey)); }
    function runAct(act, t) {
      if (!t) return;
      if (act === "refresh") { if (R.refresh) R.refresh(t); else activate(t); }
      else if (act === "close") close(t);
      else if (act === "left") closeLeft(t);
      else if (act === "right") closeRight(t);
      else if (act === "others") closeOthers(t);
      else if (act === "all") closeAll();
    }
    function rename(t, title) {
      if (!t || !title || title === t.title) return;
      t.title = title;
      if (R.rename) R.rename(t);
      persist();
      changed();
    }
    function setMax(v) {
      v = clampMax(v);
      maxTabs = v;
      try { localStorage.setItem(LS_MAX, String(v)); } catch (e) { /* 隐私模式 */ }
      evictTo(v);
      persist();
      changed();
      return v;
    }
    /* 右键 / 下拉菜单禁用态（两平台菜单共用同一判定） */
    function ctxState(t) {
      var i = tabs.indexOf(t);
      return {
        close: !closable(t),
        left: !tabs.slice(0, i).some(closable),
        right: !tabs.slice(i + 1).some(closable),
        others: !tabs.some(function (x) { return x !== t && closable(x); }),
        all: !tabs.some(closable)
      };
    }
    function restore(saved, hashTarget) {
      ensureHome();
      var seen = {}; seen[o.homeKey] = true;
      var list = (saved && Array.isArray(saved.tabs)) ? saved.tabs : [];
      list.forEach(function (it) {
        if (!it || typeof it.path !== "string") return;
        var sp = o.splitPath ? o.splitPath(it.path) : { key: it.path, path: it.path };
        if (!sp || seen[sp.key] || tabs.length >= maxTabs) return;
        if (o.validateKey && !o.validateKey(sp.key)) return;
        seen[sp.key] = true;
        add(sp.key, it.title, sp, false, true);
      });
      var target = hashTarget || (saved && typeof saved.active === "string" ? saved.active : null) || o.homeKey;
      if (o.validateKey && !o.validateKey(target)) target = o.homeKey;
      open(target);
    }

    var api = {
      tabs: tabs,
      find: find, activeTab: activeTab, closable: closable,
      open: open, close: close, closeLeft: closeLeft, closeRight: closeRight,
      closeOthers: closeOthers, closeAll: closeAll, runAct: runAct,
      rename: rename, setMax: setMax, ctxState: ctxState,
      restore: restore, ensureHome: ensureHome,
      destroy: destroy, activate: activate, persist: persist, changed: changed,
      getMax: function () { return maxTabs; }
    };
    return api;
  }

  window.TabCore = {
    GLOBAL_MAX: GLOBAL_MAX, MIN_MAX: MIN_MAX, DEFAULT_MAX: DEFAULT_MAX,
    LS_MAX: LS_MAX, clampMax: clampMax, readMax: readMax,
    createManager: createManager
  };
})();