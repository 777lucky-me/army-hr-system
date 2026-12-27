/* 대한민국 육군 인사행정체계 v2 — 공용 스크립트 (테마 · 모바일 메뉴 · 토스트 · API · 계급장 뱃지 · 카운트다운) */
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
    if (!pos || !pos.name) return '<span class="chip chip-muted">보직 미부여</span>';
    return '<span class="pos-chip pos-' + esc(pos.scope || "etc") + '" title="' + esc(pos.scope_label || pos.scope || "") + '">' + esc(pos.name) + "</span>";
  }

  function tierLabel(tier) {
    var labels = { member: "단원", hr: "인사과", company_cmd: "중대장", battalion_cmd: "대대장", admin: "총관리자" };
    return labels[tier] || tier;
  }

  function tierChip(tier, label) {
    return '<span class="tier-chip tier-' + esc(tier) + '">' + esc(label || tierLabel(tier)) + "</span>";
  }

  // ── 테마 (라이트/다크) ──────────────────────────────────────────────
  var root = document.documentElement;
  var themeBtn = document.getElementById("themeToggle");
  var THEME_KEY = "army-hr-theme";

  function currentTheme() {
    return root.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }
  function applyTheme(theme) {
    root.setAttribute("data-theme", theme);
    try { localStorage.setItem(THEME_KEY, theme); } catch (e) {}
    if (themeBtn) {
      var dark = theme === "dark";
      themeBtn.setAttribute("aria-label", dark ? "밝은 화면으로 전환" : "어두운 화면으로 전환");
      themeBtn.setAttribute("title", dark ? "밝은 화면으로 전환" : "어두운 화면으로 전환");
      themeBtn.setAttribute("aria-pressed", dark ? "true" : "false");
      var icon = themeBtn.querySelector(".theme-icon");
      if (icon) icon.textContent = dark ? "밝은 화면" : "어두운 화면";
    }
  }
  applyTheme(currentTheme());
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      applyTheme(currentTheme() === "dark" ? "light" : "dark");
    });
  }

  // ── 모바일 메뉴 ────────────────────────────────────────────────────
  var navToggle = document.getElementById("navToggle");
  var mainNav = document.getElementById("mainNav");
  function setNavOpen(open) {
    if (!navToggle || !mainNav) return;
    mainNav.classList.toggle("is-open", open);
    navToggle.setAttribute("aria-expanded", open ? "true" : "false");
    navToggle.setAttribute("aria-label", open ? "메뉴 닫기" : "전체메뉴");
  }
  if (navToggle && mainNav) {
    navToggle.addEventListener("click", function () {
      setNavOpen(!mainNav.classList.contains("is-open"));
    });
    document.addEventListener("click", function (ev) {
      if (!mainNav.classList.contains("is-open")) return;
      if (!mainNav.contains(ev.target) && !navToggle.contains(ev.target)) setNavOpen(false);
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") setNavOpen(false);
    });
  }

  // ── 로그아웃 ───────────────────────────────────────────────────────
  var logoutBtn = document.getElementById("logoutBtn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", function () {
      window.AHR.api("/auth/logout", { method: "POST" }).then(function () {
        location.href = "/";
      }).catch(function (err) {
        window.AHR.toast(err.message || "로그아웃 실패", "error");
      });
    });
  }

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

  window.AHR = {
    api: api,
    toast: toast,
    esc: esc,
    fmtKST: fmtKST,
    fmtDate: fmtDate,
    fmtNumber: fmtNumber,
    settleDateLabel: settleDateLabel,
    startCountdown: startCountdown,
    statusChip: statusChip,
    emptyBox: emptyBox,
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
