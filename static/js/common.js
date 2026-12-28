/* 대한민국 육군 인사행정체계 v4 — 공용 스크립트 (테마 · 모바일 드로어 · 토스트 · API · 계급장 뱃지 · 카운트다운 · 반응형 표 · 탭 인디케이터) */
(function () {
  "use strict";

  // ── 대한민국 육군 공식 19계급 메타 (서버 seed_data 와 동일) ──────────
  var RANK_LADDER = [
    "이병", "일병", "상병", "병장",
    "하사", "중사", "상사", "원사",
    "준위",
    "소위", "중위", "대위",
    "소령", "중령", "대령",
    "준장", "소장", "중장", "대장"
  ];
  var RANK_META = {
    "이병": { group: "병", level: 1 }, "일병": { group: "병", level: 2 }, "상병": { group: "병", level: 3 }, "병장": { group: "병", level: 4 },
    "하사": { group: "부사관", level: 1 }, "중사": { group: "부사관", level: 2 }, "상사": { group: "부사관", level: 3 }, "원사": { group: "부사관", level: 4 },
    "준위": { group: "준사관", level: 1 },
    "소위": { group: "위관", level: 1 }, "중위": { group: "위관", level: 2 }, "대위": { group: "위관", level: 3 },
    "소령": { group: "영관", level: 1 }, "중령": { group: "영관", level: 2 }, "대령": { group: "영관", level: 3 },
    "준장": { group: "장성", level: 1 }, "소장": { group: "장성", level: 2 }, "중장": { group: "장성", level: 3 }, "대장": { group: "장성", level: 4 }
  };
  var GROUP_CLASS = { "병": "enlisted", "부사관": "nco", "준사관": "warrant", "위관": "company", "영관": "field", "장성": "general" };

  function starPoints(cx, cy, outer, inner) {
    var pts = [];
    for (var i = 0; i < 10; i++) {
      var r = i % 2 === 0 ? outer : inner;
      var a = -Math.PI / 2 + i * Math.PI / 5;
      pts.push((cx + r * Math.cos(a)).toFixed(1) + "," + (cy + r * Math.sin(a)).toFixed(1));
    }
    return pts.join(" ");
  }

  function insigniaSvg(rank) {
    var meta = RANK_META[rank];
    if (!meta) return "";
    var g = meta.group, lv = meta.level, i, out = [];
    var gold = 'fill="#d4a63a" stroke="#d4a63a"';
    if (g === "병") {
      for (i = 0; i < lv; i++) {
        var y = 21.5 - i * 4.4;
        out.push('<polyline points="11,' + y + " 20," + (y - 5.6) + " 29," + y + '" fill="none" stroke="#d4a63a" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>');
      }
    } else if (g === "부사관") {
      for (i = 0; i < lv; i++) {
        var yy = 17.5 - i * 3.6;
        out.push('<polyline points="12,' + yy + " 20," + (yy - 4.8) + " 28," + yy + '" fill="none" stroke="#d4a63a" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>');
      }
      out.push('<path d="M9,23.5 Q20,27.5 31,23.5" fill="none" stroke="#d4a63a" stroke-width="1.8" stroke-linecap="round"/>');
    } else if (g === "준사관") {
      out.push('<polygon points="20,3.5 29,14 20,24.5 11,14" ' + gold + ' stroke-width="1.4"/>');
      out.push('<polygon points="20,9 24,14 20,19 16,14" fill="#0b2240"/>');
    } else if (g === "위관") {
      for (i = 0; i < lv; i++) {
        var x = 20 + (i - (lv - 1) / 2) * 9;
        out.push('<polygon points="' + x + ',8.5 ' + (x + 4.2) + ',14 ' + x + ',19.5 ' + (x - 4.2) + ',14" ' + gold + ' stroke-width="1"/>');
      }
    } else if (g === "영관") {
      for (i = 0; i < lv; i++) {
        var xf = 20 + (i - (lv - 1) / 2) * 10;
        out.push('<polygon points="' + starPoints(xf, 14, 4.6, 1.9) + '" ' + gold + ' stroke-width="0.6"/>');
      }
    } else if (g === "장성") {
      out.push('<path d="M7,22 Q20,29 33,22" fill="none" stroke="#d4a63a" stroke-width="1.5" stroke-linecap="round" opacity="0.85"/>');
      for (i = 0; i < lv; i++) {
        var xg = 20 + (i - (lv - 1) / 2) * 8.2;
        out.push('<polygon points="' + starPoints(xg, 12.5, 4.2, 1.75) + '" ' + gold + ' stroke-width="0.5"/>');
      }
    }
    return '<svg class="rank-insignia" viewBox="0 0 40 28" aria-hidden="true">' + out.join("") + "</svg>";
  }

  function rankBadge(rank, opts) {
    opts = opts || {};
    if (!rank) return '<span class="rank-badge is-empty"><span class="rank-badge-name">미부여</span></span>';
    var meta = RANK_META[rank];
    var cls = meta ? "grp-" + GROUP_CLASS[meta.group] : "";
    var nameHtml = opts.noName ? "" : '<span class="rank-badge-name">' + esc(rank) + "</span>";
    return '<span class="rank-badge ' + cls + '" title="' + esc(rank) + (meta ? " · " + esc(meta.group) + " " + meta.level : "") + '">' +
      insigniaSvg(rank) + nameHtml + "</span>";
  }

  function positionChip(pos) {
    if (!pos || !pos.name) return '<span class="chip chip-muted">직책 미부여</span>';
    return '<span class="pos-chip pos-' + esc(pos.scope || "etc") + '" title="' + esc(pos.scope_label || pos.scope || "") + '">' + esc(pos.name) + "</span>";
  }

  function tierLabel(tier) {
    var labels = { member: "단원", hr: "인사과", company_cmd: "중대장", battalion_cmd: "대대장", admin: "총관리자" };
    return labels[tier] || tier;
  }

  function tierChip(tier, label) {
    return '<span class="tier-chip tier-' + esc(tier) + '">' + esc(label || tierLabel(tier)) + "</span>";
  }

  function reduceMotion() {
    try { return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches); } catch (e) { return false; }
  }

  // ── 테마 (라이트/다크) — 헤더·드로어 다중 토글 ──────────────────────
  var root = document.documentElement;
  var THEME_KEY = "army-hr-theme";

  function currentTheme() {
    return root.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }
  function applyTheme(theme) {
    root.setAttribute("data-theme", theme);
    try { localStorage.setItem(THEME_KEY, theme); } catch (e) {}
    var dark = theme === "dark";
    var btns = document.querySelectorAll("#themeToggle, [data-theme-toggle]");
    Array.prototype.forEach.call(btns, function (btn) {
      btn.setAttribute("aria-label", dark ? "밝은 화면으로 전환" : "어두운 화면으로 전환");
      btn.setAttribute("title", dark ? "밝은 화면으로 전환" : "어두운 화면으로 전환");
      btn.setAttribute("aria-pressed", dark ? "true" : "false");
      var icon = btn.querySelector(".theme-icon");
      if (icon) icon.textContent = dark ? "밝은 화면" : "어두운 화면";
    });
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", dark ? "#0b0b0b" : "#efefed");
  }
  applyTheme(currentTheme());
  Array.prototype.forEach.call(document.querySelectorAll("#themeToggle, [data-theme-toggle]"), function (btn) {
    btn.addEventListener("click", function () {
      applyTheme(currentTheme() === "dark" ? "light" : "dark");
    });
  });

  // ── 모바일 드로어 메뉴 (#mainNav) ───────────────────────────────────
  var navToggle = document.getElementById("navToggle");
  var mainNav = document.getElementById("mainNav");
  var navScrim = document.getElementById("navScrim");
  var navClose = document.getElementById("navClose");
  function setNavOpen(open) {
    if (!navToggle || !mainNav) return;
    mainNav.classList.toggle("is-open", open);
    navToggle.setAttribute("aria-expanded", open ? "true" : "false");
    navToggle.setAttribute("aria-label", open ? "메뉴 닫기" : "전체메뉴");
    document.body.classList.toggle("nav-open", open);
    if (navScrim) navScrim.classList.toggle("is-open", open);
  }
  if (navToggle && mainNav) {
    navToggle.addEventListener("click", function () {
      setNavOpen(!mainNav.classList.contains("is-open"));
    });
    if (navClose) navClose.addEventListener("click", function () { setNavOpen(false); });
    if (navScrim) navScrim.addEventListener("click", function () { setNavOpen(false); });
    // 드로어 안의 링크 이동 시 닫기
    mainNav.addEventListener("click", function (ev) {
      var el = ev.target;
      while (el && el !== mainNav) {
        if (el.tagName === "A" && el.getAttribute("href")) { setNavOpen(false); break; }
        el = el.parentNode;
      }
    });
    document.addEventListener("click", function (ev) {
      if (!mainNav.classList.contains("is-open")) return;
      if (!mainNav.contains(ev.target) && !navToggle.contains(ev.target)) setNavOpen(false);
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") setNavOpen(false);
    });
    if (window.matchMedia) {
      var mqDesktop = window.matchMedia("(min-width: 961px)");
      var onMq = function () { if (mqDesktop.matches) setNavOpen(false); };
      if (mqDesktop.addEventListener) mqDesktop.addEventListener("change", onMq);
      else if (mqDesktop.addListener) mqDesktop.addListener(onMq);
    }
  }

  // ── 로그아웃 (헤더 · 드로어) ────────────────────────────────────────
  Array.prototype.forEach.call(document.querySelectorAll("#logoutBtn, [data-logout]"), function (btn) {
    btn.addEventListener("click", function () {
      window.AHR.api("/auth/logout", { method: "POST" }).then(function () {
        location.href = "/";
      }).catch(function (err) {
        window.AHR.toast(err.message || "로그아웃 실패", "error");
      });
    });
  });

  // ── 토스트 ─────────────────────────────────────────────────────────
  function toast(message, kind) {
    var rootEl = document.getElementById("toastRoot");
    if (rootEl) {
      var el = document.createElement("div");
      el.className = "toast" + (kind === "error" ? " is-error" : kind === "ok" ? " is-ok" : "");
      el.setAttribute("role", kind === "error" ? "alert" : "status");
      el.textContent = message;
      rootEl.appendChild(el);
      setTimeout(function () {
        el.classList.add("is-leaving");
        setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 260);
      }, kind === "error" ? 5200 : 3200);
    } else {
      try { console.log("[toast]", message); } catch (e) {}
    }
    if (window.Fx && kind !== "error") { try { window.Fx.play("toast"); } catch (e) {} }
  }

  // ── HTML 이스케이프 ────────────────────────────────────────────────
  function esc(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  // ── API 래퍼 ───────────────────────────────────────────────────────
  function api(path, options) {
    options = options || {};
    var init = {
      method: options.method || "GET",
      credentials: "same-origin",
      headers: { "Accept": "application/json" }
    };
    if (options.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.body);
    }
    return fetch(path, init).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!res.ok || (data && data.ok === false)) {
          var err = new Error((data && data.error && data.error.message) || ("요청 실패 (" + res.status + ")"));
          err.status = res.status;
          err.code = data && data.error && data.error.code;
          err.data = data && data.error;
          throw err;
        }
        if (data === null) throw new Error("응답을 해석할 수 없습니다.");
        return data;
      });
    });
  }

  // ── 날짜·숫자 ──────────────────────────────────────────────────────
  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  function fmtKST(iso, withTime) {
    if (!iso) return "—";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    var k = new Date(d.getTime() + (d.getTimezoneOffset() + 540) * 60000);
    var s = k.getFullYear() + "." + pad2(k.getMonth() + 1) + "." + pad2(k.getDate());
    if (withTime !== false) s += " " + pad2(k.getHours()) + ":" + pad2(k.getMinutes());
    return s;
  }
  function fmtDate(iso) {
    if (!iso) return "—";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    var k = new Date(d.getTime() + (d.getTimezoneOffset() + 540) * 60000);
    return k.getFullYear() + "." + pad2(k.getMonth() + 1) + "." + pad2(k.getDate());
  }
  function fmtNumber(n) {
    if (n === null || n === undefined) return "—";
    return Number(n).toLocaleString("ko-KR");
  }
  function settleDateLabel(s) {
    if (!s || !s.date) return "";
    var parts = s.date.split("-");
    var y = parts[0], m = Number(parts[1]), d = Number(parts[2]);
    var nowY = new Date(Date.now() + 9 * 3600 * 1000).getUTCFullYear();
    var head = (String(y) !== String(nowY) ? y + "." : "") + pad2(m) + "." + pad2(d) + ".";
    return head + (s.weekday ? "(" + s.weekday + ") " : " ") + (s.time || "22:00");
  }

  // ── 카운트다운 (60초 미만 시 펄스) ─────────────────────────────────
  function startCountdown(el, targetIso, onDone) {
    if (!el) return null;
    var target = new Date(targetIso).getTime();
    var cells = {
      d: el.querySelector('[data-unit="d"]'),
      h: el.querySelector('[data-unit="h"]'),
      m: el.querySelector('[data-unit="m"]'),
      s: el.querySelector('[data-unit="s"]')
    };
    function tick() {
      var diff = target - Date.now();
      if (diff <= 0) {
        if (cells.d) cells.d.textContent = "00";
        if (cells.h) cells.h.textContent = "00";
        if (cells.m) cells.m.textContent = "00";
        if (cells.s) cells.s.textContent = "00";
        el.classList.remove("is-urgent");
        if (onDone) { onDone(); onDone = null; }
        return;
      }
      var sec = Math.floor(diff / 1000);
      var days = Math.floor(sec / 86400); sec %= 86400;
      var hours = Math.floor(sec / 3600); sec %= 3600;
      var mins = Math.floor(sec / 60); var secs = sec % 60;
      if (cells.d) cells.d.textContent = pad2(days);
      if (cells.h) cells.h.textContent = pad2(hours);
      if (cells.m) cells.m.textContent = pad2(mins);
      if (cells.s) cells.s.textContent = pad2(secs);
      el.classList.toggle("is-urgent", diff < 3600 * 1000);
    }
    tick();
    return setInterval(tick, 1000);
  }

  function statusChip(status, kind) {
    if (status === "pending" && kind === "member") return '<span class="chip chip-warn">전입 대기</span>';
    if (kind === "leave") {
      var lmap = {
        pending: ["검토 대기", "chip-warn"],
        approved: ["승인", "chip-ok"],
        rejected: ["반려", "chip-danger"],
        released: ["복귀(해제)", "chip-ok"]
      };
      var lv = lmap[status] || [status, ""];
      return '<span class="chip ' + lv[1] + '">' + esc(lv[0]) + "</span>";
    }
    var map = {
      pending: ["검토 대기", "chip-warn"],
      recommended: ["인사과 추천", "chip-info"],
      approved: ["승인", "chip-ok"],
      rejected: ["반려", "chip-danger"],
      active: ["재적", "chip-ok"],
      vacation: ["휴가", "chip-info"],
      transferred: ["전출", "chip-muted"],
      banned: ["제명", "chip-danger"],
      released: ["해제", "chip-muted"]
    };
    var v = map[status] || [status, ""];
    return '<span class="chip ' + v[1] + '">' + esc(v[0]) + "</span>";
  }

  function emptyBox(title, sub) {
    return '<div class="empty"><strong>' + esc(title) + "</strong>" + (sub ? "<span>" + esc(sub) + "</span>" : "") + "</div>";
  }

  // ── 스켈레톤 로딩 블록 ─────────────────────────────────────────────
  function skeleton(lines) {
    var n = lines || 3;
    var widths = [92, 78, 84, 64, 70, 58];
    var out = '<div class="skeleton" aria-hidden="true">';
    for (var i = 0; i < n; i++) {
      var cls = i === 0 ? "sk-line sk-lg" : (i === n - 1 ? "sk-line sk-sm" : "sk-line");
      out += '<div class="' + cls + '" style="width:' + widths[i % widths.length] + '%"></div>';
    }
    return out + "</div>";
  }

  // ── 반응형 표: 모바일 카드형 리스트용 data-label 자동 부여 + 행 스태거 ──
  function labelTable(table) {
    if (!table) return;
    var heads = [];
    var thead = table.tHead;
    if (thead && thead.rows.length) {
      var hr = thead.rows[thead.rows.length - 1];
      Array.prototype.forEach.call(hr.cells, function (th) { heads.push((th.textContent || "").replace(/\s+/g, " ").trim()); });
    }
    var bodies = table.tBodies;
    for (var b = 0; b < bodies.length; b++) {
      var rows = bodies[b].rows;
      for (var r = 0; r < rows.length; r++) {
        var cells = rows[r].cells;
        for (var c = 0; c < cells.length; c++) {
          var td = cells[c];
          if (td.tagName !== "TD") continue;
          if (td.colSpan > 1) continue;
          if (!td.hasAttribute("data-label")) td.setAttribute("data-label", heads[c] || "");
        }
      }
    }
  }

  function staggerRows(scope) {
    if (!scope || reduceMotion()) return;
    var bodies = scope.querySelectorAll("tbody");
    Array.prototype.forEach.call(bodies, function (tb) {
      var rows = tb.children;
      for (var i = 0; i < rows.length; i++) {
        var tr = rows[i];
        if (tr.tagName !== "TR") continue;
        if (tr.classList.contains("fx-row")) continue;
        if (tr.cells.length === 1 && tr.cells[0].colSpan > 1) continue;
        tr.style.setProperty("--fx-i", String(Math.min(i, 12)));
        tr.classList.add("fx-row");
      }
    });
  }

  var tableRaf = null;
  function refreshTables() {
    if (tableRaf) return;
    var raf = window.requestAnimationFrame || function (fn) { return setTimeout(fn, 16); };
    tableRaf = raf(function () {
      tableRaf = null;
      var scope = document.getElementById("main") || document.body;
      Array.prototype.forEach.call(scope.querySelectorAll("table.data"), labelTable);
      staggerRows(scope);
    });
  }
  refreshTables();
  (function observeTables() {
    var scope = document.getElementById("main") || document.body;
    if (!("MutationObserver" in window) || !scope) return;
    var mo = new MutationObserver(function (muts) {
      for (var i = 0; i < muts.length; i++) {
        if (muts[i].addedNodes && muts[i].addedNodes.length) { refreshTables(); break; }
      }
    });
    mo.observe(scope, { childList: true, subtree: true });
  })();

  // ── 탭 슬라이딩 인디케이터 (.tabs > .tab-indicator) ─────────────────
  function positionIndicator(tabsEl) {
    if (!tabsEl) return;
    var ind = tabsEl.querySelector(".tab-indicator");
    if (!ind) {
      ind = document.createElement("span");
      ind.className = "tab-indicator";
      ind.setAttribute("aria-hidden", "true");
      tabsEl.appendChild(ind);
    }
    tabsEl.classList.add("has-indicator");
    var active = tabsEl.querySelector(".tab.is-active");
    if (!active || !active.offsetWidth) { ind.style.opacity = "0"; return; }
    ind.style.opacity = "1";
    ind.style.width = active.offsetWidth + "px";
    ind.style.transform = "translate3d(" + active.offsetLeft + "px,0,0)";
    if (tabsEl.scrollWidth > tabsEl.clientWidth + 2) {
      var target = active.offsetLeft - Math.max(0, (tabsEl.clientWidth - active.offsetWidth) / 2);
      try { tabsEl.scrollTo({ left: Math.max(0, target), behavior: reduceMotion() ? "auto" : "smooth" }); }
      catch (e) { try { tabsEl.scrollLeft = Math.max(0, target); } catch (e2) {} }
    }
  }
  var tabsRaf = {};
  function scheduleTabs(tabsEl) {
    if (!tabsEl) return;
    var key = tabsEl.id || ("tabs-" + Math.random().toString(36).slice(2, 7));
    if (tabsRaf[key]) return;
    var raf = window.requestAnimationFrame || function (fn) { return setTimeout(fn, 16); };
    tabsRaf[key] = raf(function () {
      tabsRaf[key] = null;
      positionIndicator(tabsEl);
    });
  }
  function syncTabs(scope) {
    var list = (scope || document).querySelectorAll(".tabs");
    Array.prototype.forEach.call(list, scheduleTabs);
  }
  function initTabs() {
    var list = document.querySelectorAll(".tabs");
    Array.prototype.forEach.call(list, function (tabsEl) {
      scheduleTabs(tabsEl);
      if ("MutationObserver" in window) {
        var mo = new MutationObserver(function () { scheduleTabs(tabsEl); });
        mo.observe(tabsEl, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
      }
    });
    document.addEventListener("click", function (ev) {
      var el = ev.target;
      while (el && el !== document.body) {
        if (el.classList && el.classList.contains("tab")) {
          var box = el.closest ? el.closest(".tabs") : null;
          if (box) { setTimeout(function () { scheduleTabs(box); }, 0); }
          break;
        }
        el = el.parentNode;
      }
    });
    window.addEventListener("resize", function () { syncTabs(); });
    window.addEventListener("load", function () { syncTabs(); });
    if (document.fonts && document.fonts.ready) {
      try { document.fonts.ready.then(function () { syncTabs(); }); } catch (e) {}
    }
  }
  initTabs();

  // ── 모바일 하단 탭바 활성 인디케이터 슬라이드 + 아이콘 바운스 ─────────
  (function initMobileTabbarIndicator() {
    var tabbar = document.getElementById("mobileTabbar");
    if (!tabbar) return;
    var ind = tabbar.querySelector(".m-tabbar__ind");
    if (!ind) {
      ind = document.createElement("span");
      ind.className = "m-tabbar__ind";
      ind.setAttribute("aria-hidden", "true");
      tabbar.appendChild(ind);
    }
    function position() {
      var active = tabbar.querySelector(".m-tabbar__item.is-active");
      if (!active || !active.offsetWidth) { tabbar.classList.remove("has-ind"); return; }
      var x = active.offsetLeft + active.offsetWidth / 2;
      tabbar.style.setProperty("--ind-x", x + "px");
      tabbar.classList.add("has-ind");
    }
    var raf = null;
    function schedule() {
      if (raf) return;
      var r = window.requestAnimationFrame || function (fn) { return setTimeout(fn, 16); };
      raf = r(function () { raf = null; position(); });
    }
    schedule();
    window.addEventListener("resize", schedule);
    window.addEventListener("load", schedule);
    window.addEventListener("orientationchange", schedule);
    document.addEventListener("visibilitychange", schedule);
    if (document.fonts && document.fonts.ready) {
      try { document.fonts.ready.then(schedule); } catch (e) {}
    }
  })();

  // ── 계층형 전입 선택 (부대(보직군) → 대대 → 중대 → 배치 보직 → 배치 계급) ──
  // 소대(platoon) 단계는 없다. 상위 선택이 바뀌면 하위 드롭다운을 자동으로 다시 채운다.
  function bindUnitHierarchy(cfg) {
    var meta = cfg.meta || {};
    var byId = {};
    (meta.units || []).forEach(function (u) { byId[u.id] = u; });
    var root = (meta.units || []).filter(function (u) { return u.kind === "root"; })[0];
    var rootId = root ? root.id : null;
    function childrenOf(id) {
      return (meta.units || []).filter(function (u) { return u.parent_id === id; });
    }
    var TOP_KINDS = ["division", "corps", "logistics", "headquarters"];
    var topUnits = root ? childrenOf(rootId).filter(function (u) { return TOP_KINDS.indexOf(u.kind) >= 0; }) : [];
    var unitSel = cfg.unit, batSel = cfg.battalion, compSel = cfg.company, posSel = cfg.position, rankSel = cfg.rank;

    function scopeOf(u) {
      if (!u) return null;
      if (u.kind === "battalion" || u.kind === "company" || u.kind === "staff" || u.kind === "detachment") return u.kind;
      if (u.kind === "command") {
        var p = byId[u.parent_id];
        if (p && (p.kind === "division" || p.kind === "corps" || p.kind === "logistics")) return p.kind;
        return p && p.kind === "headquarters" ? "hq" : null;
      }
      if (u.kind === "division" || u.kind === "corps" || u.kind === "logistics") return u.kind;
      if (u.kind === "headquarters") return "hq";
      return null;
    }
    // 서버 seed_data.allowed_position_scopes 와 동일 규칙:
    // any(무직책) 전 부대 · logistics(군수) 군수부대·사단·군사경찰단 산하 모든 부대 · hq(육군 주임원사·최고지휘) 육군본부·군수부대
    function scopesOf(u) {
      if (!u) return [];
      var out = ["any"];
      var sc = scopeOf(u);
      if (sc) out.push(sc);
      var top = u, guard = 0;
      while (top && top.parent_id !== rootId && guard < 20) { top = byId[top.parent_id]; guard++; }
      var tk = top ? top.kind : u.kind;
      if (sc === "logistics" || tk === "division" || tk === "corps" || tk === "logistics") out.push("logistics");
      if (sc === "hq" || tk === "headquarters" || tk === "logistics") out.push("hq");
      return out;
    }
    function setOptions(sel, list, placeholder) {
      if (!sel) return;
      var html = placeholder !== null && placeholder !== undefined ? '<option value="">' + esc(placeholder) + "</option>" : "";
      html += list.map(function (o) {
        return '<option value="' + esc(o.value) + '">' + esc(o.label) + "</option>";
      }).join("");
      sel.innerHTML = html;
      sel.value = "";
      sel.disabled = list.length === 0;
    }
    function stepLabel(u) {
      if (u.kind === "command") return u.name + " (본부/직할)";
      if (u.kind === "staff") return u.name + " (참모부)";
      if (u.kind === "detachment") return u.name + " (특수임무대)";
      if (u.kind === "battalion") return u.name + " (대대)";
      return u.name + (u.kind_label ? " (" + u.kind_label + ")" : "");
    }
    function fillPositions(u) {
      if (!posSel) return;
      if (!u) {
        posSel.innerHTML = '<option value="">상위 부대를 먼저 선택하십시오</option>';
        posSel.value = "";
        posSel.disabled = true;
        return;
      }
      var scopes = scopesOf(u);
      var list = (meta.positions || []).filter(function (p) { return scopes.indexOf(p.scope) >= 0; });
      setOptions(posSel, list.map(function (p) {
        return { value: p.id, label: p.name + (p.rank_hint ? " · " + p.rank_hint : "") };
      }), list.length ? "직책을 선택하십시오" : "선택 가능한 직책 없음");
      if (list.length) {
        var def = null;
        if (cfg.defaultPositionName) {
          def = list.filter(function (p) { return p.name === cfg.defaultPositionName; })[0];
        }
        posSel.value = String((def || list[0]).id);
      }
    }
    function onCompany() {
      var c = byId[Number(compSel && compSel.value)];
      fillPositions(c || null);
      if (cfg.onChange) cfg.onChange(selection());
    }
    function onBattalion() {
      var b = byId[Number(batSel && batSel.value)];
      var companies = b ? childrenOf(b.id).filter(function (c) { return c.kind === "company"; }) : [];
      if (compSel) {
        compSel.setAttribute("data-has-companies", companies.length ? "1" : "0");
        if (companies.length) {
          setOptions(compSel, companies.map(function (c) { return { value: c.id, label: c.name }; }), "중대를 선택하십시오");
        } else {
          compSel.innerHTML = '<option value="">해당 없음 (본부/직할)</option>';
          compSel.value = "";
          compSel.disabled = true;
        }
      }
      if (companies.length) fillPositions(null); else fillPositions(b || null);
      if (cfg.onChange) cfg.onChange(selection());
    }
    function onUnit() {
      var u = byId[Number(unitSel && unitSel.value)];
      var list = u ? childrenOf(u.id) : [];
      if (list.length) {
        setOptions(batSel, list.map(function (b) { return { value: b.id, label: stepLabel(b) }; }), "대대를 선택하십시오");
      } else if (batSel) {
        // 육군본부처럼 하위 대대가 없는 최상위 부대 — 최상위 부대 자체를 선택 단위로 쓴다.
        batSel.innerHTML = '<option value="">해당 없음 (본부/직할)</option>';
        batSel.value = "";
        batSel.disabled = true;
      }
      if (compSel) {
        compSel.innerHTML = '<option value="">대대를 먼저 선택하십시오</option>';
        compSel.value = "";
        compSel.disabled = true;
        compSel.setAttribute("data-has-companies", "0");
      }
      fillPositions(list.length ? null : (u || null));
      if (cfg.onChange) cfg.onChange(selection());
    }
    function selection() {
      var u = byId[Number(unitSel && unitSel.value)];
      var b = byId[Number(batSel && batSel.value)];
      var hasChildren = !!(u && childrenOf(u.id).length);
      var needCo = !!(compSel && compSel.getAttribute("data-has-companies") === "1");
      var c = needCo ? byId[Number(compSel && compSel.value)] : null;
      var deepest = needCo ? c : (hasChildren ? (b || null) : (u || null));
      var pos = posSel && posSel.value ? Number(posSel.value) : null;
      var posName = null;
      if (pos) {
        var found = (meta.positions || []).filter(function (p) { return Number(p.id) === pos; })[0];
        posName = found ? found.name : null;
      }
      return {
        top_unit_id: u ? u.id : null,
        top_unit_name: u ? u.name : null,
        has_children: hasChildren,
        battalion: b ? b.name : null,
        company: c ? c.name : null,
        unit_id: deepest ? deepest.id : null,
        unit_name: deepest ? deepest.name : null,
        position_id: pos,
        position_name: posName,
        rank: rankSel ? rankSel.value : null,
        valid: !!(u && deepest && pos && (!hasChildren || b))
      };
    }

    if (unitSel) {
      setOptions(unitSel, topUnits.map(function (u) { return { value: u.id, label: u.name }; }), "부대를 선택하십시오");
    }
    if (batSel) {
      batSel.innerHTML = '<option value="">부대를 먼저 선택하십시오</option>';
      batSel.value = "";
      batSel.disabled = true;
    }
    if (compSel) {
      compSel.innerHTML = '<option value="">대대를 먼저 선택하십시오</option>';
      compSel.value = "";
      compSel.disabled = true;
      compSel.setAttribute("data-has-companies", "0");
    }
    if (rankSel) {
      rankSel.innerHTML = (meta.rank_ladder || []).map(function (r) {
        return '<option value="' + esc(r) + '">' + esc(r) + "</option>";
      }).join("");
      rankSel.value = cfg.defaultRank || "이병";
    }
    fillPositions(null);
    if (unitSel) unitSel.addEventListener("change", onUnit);
    if (batSel) batSel.addEventListener("change", onBattalion);
    if (compSel) compSel.addEventListener("change", onCompany);
    return { selection: selection, refresh: function () { onUnit(); } };
  }

  // ── 전입 승인권자 라벨 계산 (서버 rules.enlistment_approver_rule 과 동일 규칙) ──
  function enlistmentApproverLabel(meta, sel) {
    if (!meta || !sel || !sel.top_unit_id) return "";
    var byId = {};
    (meta.units || []).forEach(function (u) { byId[u.id] = u; });
    var top = byId[sel.top_unit_id] || null;
    var deepest = byId[sel.unit_id] || null;
    var pos = null;
    if (sel.position_id) {
      pos = (meta.positions || []).filter(function (p) { return Number(p.id) === Number(sel.position_id); })[0] || null;
    }
    var posScope = pos ? pos.scope : null;
    var posName = pos ? pos.name : null;
    if ((top && top.kind === "logistics") || posScope === "logistics" || posName === "군수") return "총괄(군수)";
    var HQ_POS = ["육군 주임원사", "참모차장", "참모총장", "국방부 차관", "국방부 장관", "국무총리", "국군통수권자"];
    if ((top && top.kind === "headquarters") || posScope === "hq" || HQ_POS.indexOf(posName) >= 0) return "총괄(육군본부)";
    var chain = [];
    var cur = deepest, guard = 0;
    while (cur && guard < 20) { chain.unshift(cur); cur = byId[cur.parent_id]; guard++; }
    var batStep = chain.filter(function (u) { return ["battalion", "command", "staff", "detachment"].indexOf(u.kind) >= 0; })[0] || null;
    var compStep = chain.filter(function (u) { return u.kind === "company"; })[0] || null;
    var uk = deepest ? deepest.kind : null;
    var topName = top ? top.name : null;
    if (uk === "company") {
      return [topName, batStep && batStep.name, compStep && compStep.name].filter(Boolean).join(" ") + " 본부";
    }
    if (uk === "battalion") {
      return [topName, batStep && batStep.name].filter(Boolean).join(" ") + " 본부";
    }
    if (["division", "corps", "command", "staff", "detachment"].indexOf(uk) >= 0) {
      return (topName || "단") + "장 / 총괄";
    }
    return "총괄";
  }

  window.AHR = {
    api: api,
    bindUnitHierarchy: bindUnitHierarchy,
    enlistmentApproverLabel: enlistmentApproverLabel,
    toast: toast,
    esc: esc,
    fmtKST: fmtKST,
    fmtDate: fmtDate,
    fmtNumber: fmtNumber,
    settleDateLabel: settleDateLabel,
    startCountdown: startCountdown,
    statusChip: statusChip,
    emptyBox: emptyBox,
    skeleton: skeleton,
    syncTabs: syncTabs,
    refreshTables: refreshTables,
    pad2: pad2,
    RANK_LADDER: RANK_LADDER,
    RANK_META: RANK_META,
    rankBadge: rankBadge,
    positionChip: positionChip,
    tierChip: tierChip,
    tierLabel: tierLabel,
    counts: function (n) { return Number(n || 0).toLocaleString("ko-KR"); }
  };
  // 하위 호환 별칭
  window.IPSG = window.AHR;
})();
