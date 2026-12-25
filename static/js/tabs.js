/**
 * 多页签工作台控制器（/workspace 壳，iframe 保活适配层）
 *
 * 页签模型（去重/LRU/六类操作/上限钳制/持久化/菜单禁用态）统一由共享内核
 * tabs-core.js 提供，与组件部署平台共用同一套规则与上限配置；
 * 本文件只负责 iframe 渲染适配：
 *   - 侧栏菜单点击 → 打开/激活页签（每页签一个保活 iframe，隐藏不销毁）
 *   - 隐藏页签广播暂停 setInterval 轮询；主题切换广播同步所有 iframe
 *   - 帧内 JS 导航回读同步页签元数据；会话过期/跨子应用破壳顶层跳转
 *
 * 首页（仪表看板 "/"）为固定页签：不可关闭，「关闭所有」后回到首页。
 * 帧内页面（base.html 引导脚本）通过 window.parent.AIDBM_TABS.open 开页签。
 */
(function () {
  "use strict";

  if (!window.TabCore) return;
  var HOME_PATH = "/";
  var HOME_TITLE = "仪表看板";
  var SS_STATE = "aidbm-tabs-state-v1";
  var DEFAULT_TAB_ICON = "bi-window";   // 无对应菜单项（深链等）时页签前导图标兜底

  var scrollBox = document.getElementById("tabScroll");
  var framesBox = document.getElementById("tabFrames");
  var ctxMenu = document.getElementById("tabCtx");
  var menu = document.getElementById("tabMenu");
  var menuBtn = document.getElementById("tabMenuBtn");
  var refreshBtn = document.getElementById("tabRefreshBtn");
  var countEl = document.getElementById("tabCount");
  var maxInput = document.getElementById("tabMaxInput");
  var maxSave = document.getElementById("tabMaxSave");
  var maxRow = document.getElementById("tabMaxRow");
  if (!scrollBox || !framesBox) return;

  var labelMap = buildLabelMap();
  var iconMap = buildIconMap();
  var ctxTab = null;

  function T(s) { return window.T ? window.T(s) : s; }

  /* ---------------- 顶部居中提示（工作台壳专用 toast） ----------------
     替代默认右下角 BKP.toast：只影响页签相关提示（达上限 / 自动回收 / 上限已设）。
     单实例复用：重复触发只更新文案 + 重置计时，不堆叠、不闪烁；
     容器 pointer-events:none，浮于页签栏之上也不拦截点击（不遮挡切换/关闭/锁定）。 */
  var TOAST_ICON = {
    success: "bi-check-circle-fill",
    warning: "bi-exclamation-triangle-fill",
    danger: "bi-x-circle-fill",
    info: "bi-info-circle-fill"
  };
  var toastHost = null, toastCard = null, toastTimer = null, toastOutTimer = null;
  function normalizeKind(kind) {
    kind = String(kind || "info").toLowerCase();
    if (kind === "error") kind = "danger";
    if (!TOAST_ICON[kind]) kind = "info";   // dark / secondary / 未知一律归为 info
    return kind;
  }
  function ensureToastHost() {
    if (toastHost && toastHost.isConnected) return;
    toastHost = document.createElement("div");
    toastHost.className = "tab-toast-host";
    toastHost.setAttribute("role", "status");
    toastHost.setAttribute("aria-live", "polite");
    toastCard = document.createElement("div");
    toastCard.className = "tab-toast";
    toastCard.innerHTML =
      '<span class="tab-toast-ico"><i class="bi"></i></span>' +
      '<span class="tab-toast-msg"></span>';
    toastHost.appendChild(toastCard);
    document.body.appendChild(toastHost);
  }
  function toast(msg, kind) {
    if (!msg) return;
    ensureToastHost();
    var k = normalizeKind(kind);
    var ico = toastCard.querySelector(".tab-toast-ico i");
    var txt = toastCard.querySelector(".tab-toast-msg");
    // 已在显示中（非出场）则仅换文案 + 重置计时 + 轻微脉动，不重放入场动画 → 不闪烁、不堆叠
    var wasVisible = toastCard.classList.contains("show") &&
                     !toastCard.classList.contains("is-out");
    toastCard.setAttribute("data-kind", k);
    if (ico) ico.className = "bi " + TOAST_ICON[k];
    if (txt) txt.textContent = msg;
    if (toastOutTimer) { clearTimeout(toastOutTimer); toastOutTimer = null; }
    if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
    if (wasVisible) {
      toastCard.classList.remove("is-update");
      void toastCard.offsetWidth;            // 重排以重放“已更新”脉动
      toastCard.classList.add("is-update");
    } else {
      toastCard.classList.remove("is-out", "is-update");
      void toastCard.offsetWidth;            // 强制重排，确保从隐藏态重新过渡入场
      toastCard.classList.add("show");
    }
    // 重启底部倒计时条（与自动消失计时同长，重复触发也同步重置）
    toastCard.classList.remove("timing");
    void toastCard.offsetWidth;
    toastCard.classList.add("timing");
    toastTimer = setTimeout(function () {
      toastTimer = null;
      toastCard.classList.remove("timing", "is-update");
      toastCard.classList.add("is-out");
      toastOutTimer = setTimeout(function () {
        toastCard.classList.remove("show", "is-out");
        toastOutTimer = null;
      }, 280);
    }, 3200);
  }
  function splitPath(path) {
    var i = path.indexOf("#");
    return { key: i >= 0 ? path.slice(0, i) : path,
             hash: i >= 0 ? path.slice(i) : "", path: path };
  }
  function validKey(key) {
    return typeof key === "string" && key.charAt(0) === "/" && key.charAt(1) !== "/";
  }

  /* 侧栏 href → 菜单显示名（页签标题优先取菜单名，深链查询参数也能对上） */
  function buildLabelMap() {
    var m = {};
    document.querySelectorAll(".sidebar a.nav-link[href]").forEach(function (a) {
      var href = a.getAttribute("href") || "";
      if (href.charAt(0) !== "/") return;
      var lab = a.querySelector(".nav-label");
      var text = (lab ? lab.textContent : a.textContent || "").trim();
      if (!text) return;
      var u = new URL(href, location.origin);
      if (!m[u.pathname + u.search]) m[u.pathname + u.search] = text;
      if (!m[u.pathname]) m[u.pathname] = text;
    });
    m[HOME_PATH] = HOME_TITLE;
    return m;
  }
  /* 侧栏 href → 菜单图标名（bi-xxx）：页签前导图标与菜单项保持一致 */
  function buildIconMap() {
    var m = {};
    document.querySelectorAll(".sidebar a.nav-link[href]").forEach(function (a) {
      var href = a.getAttribute("href") || "";
      if (href.charAt(0) !== "/") return;
      var ico = a.querySelector("i.bi");
      if (!ico) return;
      var hit = String(ico.className || "").match(/bi-[\w-]+/);
      if (!hit) return;
      var name = hit[0];
      var u = new URL(href, location.origin);
      if (!m[u.pathname + u.search]) m[u.pathname + u.search] = name;
      if (!m[u.pathname]) m[u.pathname] = name;
    });
    return m;
  }
  function iconFor(key) {
    if (iconMap[key]) return iconMap[key];
    return iconMap[key.split("?")[0]] || DEFAULT_TAB_ICON;
  }
  function titleFor(key, doc) {
    if (labelMap[key]) return labelMap[key];
    var pn = key.split("?")[0];
    if (doc && doc.title) {
      var t = String(doc.title)
        .replace(/^AIDBM\s*[·•\-–]\s*/, "")
        .replace(/\s*[·•\-–]\s*AIDBM.*$/, "").trim();
      if (t && t.indexOf("AI 原生") !== 0 && t !== "AIDBM") return t;
    }
    return labelMap[pn] || pn;
  }

  /* ---------------- 页签 DOM ---------------- */
  function renderTabEl(tab, front) {
    var el = document.createElement("div");
    el.className = "tab-item";
    el.setAttribute("role", "tab");
    el.setAttribute("data-id", tab.id);
    el.title = tab.title;
    el.innerHTML =
      '<i class="bi bi-house-door tab-ico tab-pin-ico"></i>' +
      '<i class="bi tab-ico tab-menu-ico"></i>' +
      '<span class="tab-label"></span>' +
      '<button type="button" class="tab-close" tabindex="-1" aria-label="' +
      T("关闭") + '"><i class="bi bi-x"></i></button>';
    el.querySelector(".tab-label").textContent = tab.title;
    el.addEventListener("click", function (e) {
      var btn = e.target.closest ? e.target.closest(".tab-close") : null;
      if (btn) {
        // 锁定态下关闭按钮显示为锁图标：点击解锁（复用内核 toggleLock，锁定逻辑不变）
        if (!tab.pinned && tab.locked) mgr.toggleLock(tab);
        else mgr.close(tab);
        return;
      }
      mgr.activate(tab);
    });
    el.addEventListener("mousedown", function (e) {
      if (e.button === 1 && mgr.closable(tab)) { e.preventDefault(); mgr.close(tab); }
    });
    el.addEventListener("contextmenu", function (e) {
      e.preventDefault();
      openCtx(tab, e.clientX, e.clientY);
    });
    if (front) scrollBox.insertBefore(el, scrollBox.firstChild);
    else scrollBox.appendChild(el);
    tab.el = el;
    syncTabIcons(tab);   // 必须在 tab.el 赋值后：syncTabIcons 首行 !tab.el 即 return，
                         // 否则创建 / F5 恢复的页签图标显隐永不生效（房子+锁+× 全显）
  }
  function refreshTabEl(tab) {
    if (!tab.el) return;
    tab.el.title = tab.title;
    var lab = tab.el.querySelector(".tab-label");
    if (lab) lab.textContent = tab.title;
  }
  /* 固定(首页)前导房子图标 / 菜单前导图标 / 关闭按钮(含锁定态锁图标)随页签态同步 */
  function syncTabIcons(tab) {
    if (!tab.el) return;
    var pin = tab.el.querySelector(".tab-pin-ico");
    var menuIco = tab.el.querySelector(".tab-menu-ico");
    var close = tab.el.querySelector(".tab-close");
    var closeIco = close ? close.querySelector("i") : null;
    var locked = !tab.pinned && tab.locked;
    // 首页固定页签保留房子前导图标；其余页签前导图标同步为对应菜单项图标
    if (pin) pin.style.display = tab.pinned ? "" : "none";
    if (menuIco) {
      menuIco.style.display = tab.pinned ? "none" : "";
      menuIco.className = "bi " + iconFor(tab.key) + " tab-ico tab-menu-ico";
    }
    // 关闭按钮：首页固定→隐藏；锁定→保留按钮位但图标换成锁(点击解锁)；普通→显示 ×
    if (close) {
      if (tab.pinned) {
        close.style.display = "none";
        close.removeAttribute("data-locked");
      } else if (locked) {
        close.style.display = "";
        close.setAttribute("data-locked", "1");
        close.setAttribute("aria-label", T("解锁"));
        close.title = T("解锁页签");
        if (closeIco) closeIco.className = "bi bi-lock";
      } else {
        close.style.display = "";
        close.removeAttribute("data-locked");
        close.setAttribute("aria-label", T("关闭"));
        close.title = T("关闭页签");
        if (closeIco) closeIco.className = "bi bi-x";
      }
    }
  }
  /* 页签壳静态元素的 aria-label 本地化：i18n 的 walk 只自动翻译 title / placeholder，
     aria-label 需在此经 window.T 显式转换（语言切换会整页刷新，刷新后按新 lang 重设）。 */
  function localizeAria() {
    if (scrollBox) scrollBox.setAttribute("aria-label", T("页签"));
    if (refreshBtn) refreshBtn.setAttribute("aria-label", T("刷新当前页签"));
    if (menuBtn) menuBtn.setAttribute("aria-label", T("页签操作"));
    if (maxInput) maxInput.setAttribute("aria-label", T("页签上限"));
  }
  function renderCount() {
    if (countEl) countEl.textContent = mgr.tabs.length + " / " + mgr.getMax();
  }

  /* ---------------- iframe 保活 ---------------- */
  function ensureFrame(tab) {
    if (tab.frame) return;
    var f = document.createElement("iframe");
    f.className = "tab-frame";
    f.setAttribute("name", "aidbm-tab");
    f.setAttribute("title", tab.title);
    f.src = tab.path;
    f.addEventListener("load", function () { onFrameLoad(tab); });
    framesBox.appendChild(f);
    tab.frame = f;
  }
  function postVis(tab, active) {
    if (!tab.frame || !tab.loaded) return;
    try {
      tab.frame.contentWindow.postMessage(
        { type: "aidbm-tab-vis", active: active }, location.origin);
    } catch (e) { /* 帧已销毁 */ }
  }
  function onFrameLoad(tab) {
    if (!tab.frame) return;
    var w = tab.frame.contentWindow, loc, doc;
    try { loc = w.location; doc = w.document; void loc.pathname; }
    catch (e) { return; }
    var p = loc.pathname;
    // 会话过期跳登录 / 退出 / 组件部署（另一子应用）→ 破壳顶层跳转
    if (p === "/login" || p === "/logout" || p.indexOf("/deploy") === 0) {
      window.location.href = p + loc.search + loc.hash;
      return;
    }
    if (p === "/workspace") { w.location.replace(tab.path); return; }
    tab.loaded = true;
    var key = p + loc.search;
    if (key !== tab.key) {
      // 帧内 JS 导航（location.href 赋值等无法拦截）→ 同步页签元数据
      var dup = mgr.find(key);
      if (dup && dup !== tab) {
        var wasActive = mgr.activeTab() === tab;
        mgr.destroy(tab);
        if (wasActive) mgr.activate(dup);
        else { renderCount(); mgr.persist(); }
        return;
      }
      tab.key = key; tab.hash = loc.hash; tab.path = key + loc.hash;
      tab.pinned = key === HOME_PATH;
      mgr.rename(tab, titleFor(key, doc));
      refreshTabEl(tab);
      syncTabIcons(tab);
      if (mgr.activeTab() === tab) { syncSidebar(key); syncHash(tab); }
      mgr.persist();
    } else if (!labelMap[key]) {
      var t = titleFor(key, doc);
      if (t && t !== tab.title) mgr.rename(tab, t);
    }
    postVis(tab, mgr.activeTab() === tab);
  }

  /* ---------------- 共享内核管理器 ---------------- */
  var mgr = window.TabCore.createManager({
    homeKey: HOME_PATH, homeTitle: HOME_TITLE, sessionKey: SS_STATE,
    titleFor: function (key) { return titleFor(key, null); },
    validateKey: validKey,
    splitPath: splitPath,
    onReuse: function (tab, extra) {
      // 同键不同 hash：转发给帧内（页内锚点/筛选定位）
      if (extra && extra.hash && tab.frame && tab.loaded && tab.hash !== extra.hash) {
        try { tab.frame.contentWindow.location.hash = extra.hash; } catch (e) {}
        tab.hash = extra.hash; tab.path = tab.key + extra.hash;
      }
    },
    onFull: function (max) {
      toast(T("页签数已达上限") + " (" + max + ")", "warning");
    },
    onEvict: function (evicted, max) {
      // 达上限时打开新页会按 LRU 自动回收，回收成功后给出明确提示（避免静默关页）
      var names = evicted.map(function (t) { return t.title; }).join("、");
      toast(T("页签数已达上限") + " (" + max + ")，" +
            T("已自动关闭最久未使用页签") + "：" + names, "warning");
    },
    afterActivate: function (tab) {
      if (tab.el && tab.el.scrollIntoView) {
        tab.el.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
      syncSidebar(tab.key);
      syncHash(tab);
    },
    onChange: function () {
      renderCount();
      if (menu.classList.contains("show")) syncMenuState();
    },
    render: {
      create: function (tab, restored, front) { renderTabEl(tab, front); },
      destroy: function (tab) {
        if (tab.frame) { tab.frame.remove(); tab.frame = null; }
        if (tab.el) { tab.el.remove(); tab.el = null; }
      },
      activate: function (tab, on) {
        if (on) ensureFrame(tab);
        if (tab.el) tab.el.classList.toggle("active", on);
        if (tab.frame) {
          tab.frame.classList.toggle("active", on);
          postVis(tab, on);
        }
      },
      refresh: function (tab) {
        if (tab.frame && tab.loaded) {
          try { tab.frame.contentWindow.location.reload(); }
          catch (e) { tab.frame.src = tab.path; }
        } else mgr.activate(tab);
      },
      rename: refreshTabEl,
      lock: syncTabIcons
    }
  });

  /* 对外开页签入口：路径守卫 + 破壳跳转后交内核 */
  function open(path, title) {
    if (!validKey(path)) return;
    var sp = splitPath(path);
    var pn = sp.key.split("?")[0];
    if (pn === "/logout" || pn === "/login" || pn.indexOf("/deploy") === 0) {
      window.location.href = path;
      return;
    }
    if (pn === "/workspace") return;
    var label = labelMap[sp.key] || labelMap[pn] || title;
    mgr.open(sp.key, label, { path: path, hash: sp.hash });
  }

  /* ---------------- 侧栏联动 / URL 同步 ---------------- */
  function syncSidebar(key) {
    var pn = key.split("?")[0];
    var exact = null, loose = null;
    document.querySelectorAll(".sidebar a.nav-link").forEach(function (a) {
      a.classList.remove("active");
      var href = a.getAttribute("href") || "";
      if (href.charAt(0) !== "/") return;
      var u = new URL(href, location.origin);
      if (!exact && u.pathname + u.search === key) exact = a;
      if (!loose && u.pathname === pn) loose = a;
    });
    var hit = exact || loose;
    if (!hit) return;
    hit.classList.add("active");
    var sub = hit.closest(".nav-sub");
    if (sub && sub.id) {
      sub.classList.add("open");
      var parent = document.querySelector(
        '[data-nav-group][data-target="' + sub.id + '"]');
      if (parent) parent.classList.add("open");
    }
  }
  function syncHash(tab) {
    try {
      history.replaceState(null, "", "/workspace#" + encodeURIComponent(tab.path));
    } catch (e) { /* 隐私模式 */ }
  }

  /* ---------------- 右键上下文菜单 ---------------- */
  var CTX_META = [
    { act: "refresh", icon: "bi-arrow-clockwise", label: "刷新页签" },
    { act: "lock", icon: "bi-lock", label: "锁定页签" },
    { act: "close", icon: "bi-x", label: "关闭当前" },
    { act: "left", icon: "bi-arrow-left", label: "关闭左侧" },
    { act: "right", icon: "bi-arrow-right", label: "关闭右侧" },
    { act: "others", icon: "bi-dash", label: "关闭其他" },
    { act: "all", icon: "bi-x-lg", label: "关闭所有" }
  ];
  function openCtx(tab, x, y) {
    ctxTab = tab;
    var dis = mgr.ctxState(tab);
    ctxMenu.innerHTML = CTX_META.map(function (it) {
      var label = it.label, icon = it.icon;
      if (it.act === "lock") {
        label = dis.locked ? "解锁页签" : "锁定页签";
        icon = dis.locked ? "bi-unlock" : "bi-lock";
      }
      return '<button type="button" class="tab-menu-item" data-act="' + it.act + '"' +
        (dis[it.act] ? " disabled" : "") + '><i class="bi ' + icon + '"></i>' +
        "<span>" + T(label) + "</span></button>";
    }).join("");
    ctxMenu.classList.add("show");
    var r = ctxMenu.getBoundingClientRect();
    ctxMenu.style.left = Math.max(4, Math.min(x, window.innerWidth - r.width - 8)) + "px";
    ctxMenu.style.top = Math.max(4, Math.min(y, window.innerHeight - r.height - 8)) + "px";
  }
  function hideCtx() { ctxMenu.classList.remove("show"); ctxTab = null; }
  ctxMenu.addEventListener("click", function (e) {
    var btn = e.target.closest ? e.target.closest(".tab-menu-item[data-act]") : null;
    if (!btn || btn.disabled) return;
    mgr.runAct(btn.getAttribute("data-act"), ctxTab);
    hideCtx();
  });

  /* ---------------- 工具栏下拉菜单 ---------------- */
  function syncMenuState() {
    var tab = mgr.activeTab();
    if (!tab) return;
    var dis = mgr.ctxState(tab);
    menu.querySelectorAll(".tab-menu-item[data-act]").forEach(function (btn) {
      var act = btn.getAttribute("data-act");
      btn.disabled = !!dis[act];
      if (act === "lock") {
        var lab = dis.locked ? "解锁页签" : "锁定页签";
        var ic = btn.querySelector("i"), sp = btn.querySelector("span");
        if (ic) ic.className = "bi " + (dis.locked ? "bi-unlock" : "bi-lock");
        if (sp) { sp.textContent = T(lab); sp.setAttribute("data-i18n", lab); }
      }
    });
    if (maxInput) maxInput.value = String(mgr.getMax());
  }
  function hideMenu() { menu.classList.remove("show"); }
  menuBtn.addEventListener("click", function (e) {
    e.stopPropagation();
    hideCtx();
    var show = !menu.classList.contains("show");
    menu.classList.toggle("show", show);
    if (show) syncMenuState();
  });
  menu.addEventListener("click", function (e) {
    var btn = e.target.closest ? e.target.closest(".tab-menu-item[data-act]") : null;
    if (!btn || btn.disabled) return;
    mgr.runAct(btn.getAttribute("data-act"), mgr.activeTab());
    hideMenu();
  });
  if (maxRow) maxRow.addEventListener("click", function (e) { e.stopPropagation(); });
  function applyMax(v) {
    v = mgr.setMax(v);
    if (maxInput) maxInput.value = String(v);
    toast(T("页签上限已设为") + " " + v + T("（全局最大 50）"), "success");
  }
  if (maxSave) maxSave.addEventListener("click", function () {
    applyMax(maxInput ? maxInput.value : window.TabCore.DEFAULT_MAX);
    hideMenu();
  });
  if (maxInput) maxInput.addEventListener("keydown", function (e) {
    if (e.key === "Enter") { applyMax(maxInput.value); hideMenu(); }
  });
  if (refreshBtn) refreshBtn.addEventListener("click", function () {
    mgr.runAct("refresh", mgr.activeTab());
  });

  /* ---------------- 全局事件 ---------------- */
  document.addEventListener("click", function (e) {
    if (ctxMenu.classList.contains("show") && !ctxMenu.contains(e.target)) hideCtx();
    if (menu.classList.contains("show") &&
        !menu.contains(e.target) && e.target !== menuBtn &&
        !(menuBtn.contains && menuBtn.contains(e.target))) hideMenu();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { hideCtx(); hideMenu(); }
  });
  window.addEventListener("resize", function () { hideCtx(); hideMenu(); });
  window.addEventListener("blur", function () { hideCtx(); hideMenu(); });

  // 侧栏菜单点击 → 开页签（退出登录除外，走整页跳转）
  document.addEventListener("click", function (e) {
    var a = e.target.closest ? e.target.closest(".sidebar a.nav-link") : null;
    if (!a) return;
    var href = a.getAttribute("href") || "";
    if (href.charAt(0) !== "/" || href === "/logout") return;
    e.preventDefault();
    open(href);
  }, true);

  // 页签条：纵向滚轮 → 横向滚动（页签多时不换行）
  scrollBox.addEventListener("wheel", function (e) {
    if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
      e.preventDefault();
      scrollBox.scrollLeft += e.deltaY;
    }
  }, { passive: false });

  // 浏览器前进/后退 / 手工改 hash → 激活对应页签
  window.addEventListener("hashchange", function () {
    if (location.hash.length <= 1) return;
    var p;
    try { p = decodeURIComponent(location.hash.slice(1)); } catch (e) { return; }
    var act = mgr.activeTab();
    if (act && act.path === p) return;
    open(p);
  });

  // 壳层主题切换 → 广播同步所有已加载 iframe（帧内读消息设置 data-theme）
  var themeBtn = document.getElementById("themeToggleTop");
  if (themeBtn) themeBtn.addEventListener("click", function () {
    setTimeout(function () {
      var th = document.documentElement.getAttribute("data-theme") || "light";
      mgr.tabs.forEach(function (t) {
        if (t.frame && t.loaded) {
          try {
            t.frame.contentWindow.postMessage(
              { type: "aidbm-theme", theme: th }, location.origin);
          } catch (e) { /* 帧已销毁 */ }
        }
      });
    }, 0);
  });

  /* 帧内页面 / 通知深链等外部调用入口 */
  window.AIDBM_TABS = {
    open: open,
    refresh: function () { mgr.runAct("refresh", mgr.activeTab()); },
    closeAll: function () { mgr.closeAll(); }
  };

  /* ---------------- 恢复（F5 / 整页跳转 / 深链） ---------------- */
  var saved = null;
  try { saved = JSON.parse(sessionStorage.getItem(SS_STATE) || "null"); }
  catch (e) { saved = null; }
  var target = null;
  if (location.hash.length > 1) {
    try { target = decodeURIComponent(location.hash.slice(1)); } catch (e) {}
  }
  if (!validKey(target)) target = null;
  mgr.restore(saved, target);
  localizeAria();
})();