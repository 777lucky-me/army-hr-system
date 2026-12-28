/* ════════════════════════════════════════════════════════════════════
   대한민국 육군 인사행정체계 v4 — 모션 + 사운드 엔진 (fx.js)
   · Web Audio API 기반 효과음 (AudioContext 가드 — 미지원·차단 환경에서도 0예외)
   · 상단·드로어 음소거 토글 (localStorage 'army-hr-sfx' 저장)
   · 승인 도장(스탬프) 쾅 오버레이 · 반려 쉐이크 · 숫자 카운트업(팝) · 카드 스태거
   · 결산 타이머 펄스 · 스크롤 등장(fx-reveal) · 헤더 스크롤 상태·높이 측정
   외부 CDN/네트워크 호출 0
   ════════════════════════════════════════════════════════════════════ */
(function () {
  "use strict";

  var STORAGE_KEY = "army-hr-sfx";
  var audioCtx = null;

  function reduceMotion() {
    try { return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches); } catch (e) { return false; }
  }

  // ── 음소거 설정 ─────────────────────────────────────────────────────
  function isMuted() {
    try { return localStorage.getItem(STORAGE_KEY) === "muted"; } catch (e) { return false; }
  }
  function setMuted(muted) {
    try { localStorage.setItem(STORAGE_KEY, muted ? "muted" : "on"); } catch (e) {}
    syncToggle();
    if (!muted) { try { play("click"); } catch (e) {} }
  }
  function syncToggle() {
    var muted = isMuted();
    var btns = document.querySelectorAll("#sfxToggle, [data-sfx-toggle]");
    Array.prototype.forEach.call(btns, function (btn) {
      btn.setAttribute("aria-pressed", muted ? "true" : "false");
      btn.setAttribute("aria-label", muted ? "효과음 켜기" : "효과음 끄기");
      btn.setAttribute("title", muted ? "효과음 켜기" : "효과음 끄기");
      var icon = btn.querySelector(".sfx-icon");
      if (icon) icon.textContent = muted ? "효과음 꺼짐" : "효과음";
      btn.classList.toggle("is-muted", muted);
    });
  }

  // ── AudioContext (가드) ─────────────────────────────────────────────
  function getCtx() {
    if (isMuted()) return null;
    if (audioCtx) return audioCtx;
    try {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      audioCtx = new AC();
    } catch (e) {
      audioCtx = null;
    }
    return audioCtx;
  }

  function tone(freq, startAt, dur, type, gainVal, endFreq) {
    var c = audioCtx;
    if (!c) return;
    try {
      var osc = c.createOscillator();
      var g = c.createGain();
      osc.type = type || "sine";
      osc.frequency.setValueAtTime(freq, startAt);
      if (endFreq) osc.frequency.exponentialRampToValueAtTime(Math.max(20, endFreq), startAt + dur);
      g.gain.setValueAtTime(0.0001, startAt);
      g.gain.exponentialRampToValueAtTime(gainVal || 0.1, startAt + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, startAt + dur);
      osc.connect(g);
      g.connect(c.destination);
      osc.start(startAt);
      osc.stop(startAt + dur + 0.03);
    } catch (e) {}
  }

  var SFX = {
    click: function (t) {
      tone(880, t, 0.05, "triangle", 0.045);
    },
    login: function (t) {
      var notes = [523.25, 659.25, 783.99, 1046.5];
      for (var i = 0; i < notes.length; i++) tone(notes[i], t + i * 0.085, 0.22, "sine", 0.11);
    },
    point: function (t) {
      // 챠링 — 동전 두 번 + 반짝임
      tone(1567.98, t, 0.09, "triangle", 0.13);
      tone(2093.0, t + 0.07, 0.12, "triangle", 0.12);
      tone(1567.98, t + 0.16, 0.09, "triangle", 0.1);
      tone(2637.02, t + 0.23, 0.28, "sine", 0.09);
    },
    approve: function (t) {
      // 도장 쾅 (저음 쿵)
      tone(150, t, 0.28, "sine", 0.4, 42);
      tone(90, t, 0.22, "square", 0.08, 40);
      // 짧은 팡파레
      var fan = [523.25, 659.25, 783.99, 1046.5];
      for (var i = 0; i < fan.length; i++) tone(fan[i], t + 0.16 + i * 0.08, 0.26, "triangle", 0.11);
      tone(1318.51, t + 0.48, 0.42, "sine", 0.1);
    },
    reject: function (t) {
      tone(330, t, 0.16, "square", 0.09, 220);
      tone(220, t + 0.17, 0.26, "square", 0.09, 110);
    },
    denied: function (t) {
      tone(130, t, 0.12, "square", 0.1);
      tone(110, t + 0.14, 0.16, "square", 0.1);
    },
    error: function (t) {
      tone(180, t, 0.14, "sawtooth", 0.08);
      tone(140, t + 0.12, 0.16, "sawtooth", 0.07);
    },
    toast: function (t) {
      tone(660, t, 0.09, "sine", 0.06);
    },
    page: function (t) {
      tone(392, t, 0.1, "sine", 0.05);
      tone(587.33, t + 0.06, 0.14, "sine", 0.05);
    }
  };

  function play(name) {
    try {
      var c = getCtx();
      if (!c) return false;
      if (c.state === "suspended" && c.resume) { try { c.resume(); } catch (e) {} }
      var fn = SFX[name] || SFX.click;
      fn(c.currentTime + 0.01);
      return true;
    } catch (e) {
      return false;
    }
  }

  // ── 승인 도장(스탬프) 오버레이 ──────────────────────────────────────
  function stamp(title, sub, kind) {
    if (document.getElementById("fxStampOverlay")) {
      var old = document.getElementById("fxStampOverlay");
      old.parentNode.removeChild(old);
    }
    var overlay = document.createElement("div");
    overlay.id = "fxStampOverlay";
    overlay.className = "fx-stamp-overlay fx-stamp-" + (kind === "reject" ? "reject" : "ok");
    overlay.setAttribute("role", "status");
    overlay.setAttribute("aria-live", "assertive");
    var seal = document.createElement("div");
    seal.className = "fx-stamp-seal";
    var t = document.createElement("div");
    t.className = "fx-stamp-title";
    t.textContent = title || "승인";
    seal.appendChild(t);
    if (sub) {
      var s = document.createElement("div");
      s.className = "fx-stamp-sub";
      s.textContent = sub;
      seal.appendChild(s);
    }
    overlay.appendChild(seal);
    document.body.appendChild(overlay);
    play(kind === "reject" ? "reject" : "approve");
    setTimeout(function () {
      if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
    }, kind === "reject" ? 1100 : 1500);
  }

  // ── 쉐이크 (반려·권한 거부) ─────────────────────────────────────────
  function shake(el) {
    if (!el || !el.classList) return;
    el.classList.remove("fx-shake");
    // 강제 리플로우로 애니메이션 재시작
    void el.offsetWidth;
    el.classList.add("fx-shake");
    setTimeout(function () { el.classList.remove("fx-shake"); }, 520);
  }

  // ── 숫자 카운트업 (+ 완료 시 살짝 팝) ───────────────────────────────
  function countUp(el, target, opts) {
    if (!el) return;
    opts = opts || {};
    var duration = opts.duration || 700;
    var suffix = opts.suffix || "";
    var prefix = opts.prefix || "";
    var n = Number(target);
    if (isNaN(n)) { el.textContent = prefix + String(target) + suffix; return; }
    if (reduceMotion()) { el.textContent = prefix + n.toLocaleString("ko-KR") + suffix; return; }
    var start = null;
    var from = 0;
    try {
      var cur = Number(String(el.textContent).replace(/[^0-9.-]/g, ""));
      if (!isNaN(cur) && cur > 0 && cur < n) from = cur;
    } catch (e) {}
    function pop() {
      try {
        el.classList.remove("fx-count-pop");
        void el.offsetWidth;
        el.classList.add("fx-count-pop");
        setTimeout(function () { el.classList.remove("fx-count-pop"); }, 380);
      } catch (e) {}
    }
    function frame(ts) {
      if (start === null) start = ts;
      var p = Math.min(1, (ts - start) / duration);
      var eased = 1 - Math.pow(1 - p, 3);
      var val = Math.round(from + (n - from) * eased);
      el.textContent = prefix + val.toLocaleString("ko-KR") + suffix;
      if (p < 1) requestAnimationFrame(frame);
      else pop();
    }
    if (window.requestAnimationFrame) requestAnimationFrame(frame);
    else el.textContent = prefix + n.toLocaleString("ko-KR") + suffix;
  }

  // ── 카드 스태거 등장 ────────────────────────────────────────────────
  function stagger(root, selector) {
    if (!root || reduceMotion()) return;
    var items = selector ? root.querySelectorAll(selector) : root.children;
    Array.prototype.forEach.call(items, function (el, i) {
      el.style.setProperty("--fx-i", String(Math.min(i, 14)));
      el.classList.remove("fx-stagger-item");
      void el.offsetWidth;
      el.classList.add("fx-stagger-item");
    });
  }

  // ── 펄스 강조 ───────────────────────────────────────────────────────
  function pulse(el) {
    if (!el || !el.classList) return;
    el.classList.remove("fx-pulse");
    void el.offsetWidth;
    el.classList.add("fx-pulse");
    setTimeout(function () { el.classList.remove("fx-pulse"); }, 1200);
  }

  // ── 값 변경 하이라이트 펄스 (승인권자 힌트·요약 줄 등) ──────────────
  function flash(el) {
    if (!el || !el.classList) return;
    el.classList.remove("fx-flash");
    void el.offsetWidth;
    el.classList.add("fx-flash");
    setTimeout(function () { el.classList.remove("fx-flash"); }, 800);
  }

  // ── 오버레이(모달·바텀시트) 닫힘 exit 애니메이션 헬퍼 ────────────────
  function hideOverlay(el, cb) {
    if (!el || el.hidden) { if (cb) cb(); return; }
    if (el.classList.contains("is-closing")) return;
    var called = false;
    function done() {
      if (called) return;
      called = true;
      el.removeEventListener("animationend", onEnd);
      el.classList.remove("is-closing");
      el.hidden = true;
      if (cb) cb();
    }
    function onEnd(ev) {
      var t = ev.target;
      if (t === el || (t && t.classList && t.classList.contains("modal"))) done();
    }
    if (reduceMotion()) { done(); return; }
    el.classList.add("is-closing");
    el.addEventListener("animationend", onEnd);
    setTimeout(done, 320);
  }

  // ── 페이지 진입 모션 ────────────────────────────────────────────────
  // #main 에는 opacity 페이드만, 자식들에 fx-page-in(translate) 을 적용한다.
  // → #main 자체에 transform 이 남지 않아 fixed 자식(HQ 탭바·모달)의 기준이 깨지지 않는다.
  //   (클래스는 애니메이션 종료/타임아웃 후 반드시 제거, fill-mode: both 미사용)
  var pageInTimer = null;
  function pageIn() {
    var main = document.getElementById("main");
    if (!main) return;
    main.classList.remove("fx-page-out", "fx-page-in");
    if (reduceMotion()) return;
    if (pageInTimer) { clearTimeout(pageInTimer); pageInTimer = null; }
    void main.offsetWidth;
    main.classList.add("fx-page-in");
    var cleared = false;
    function clear() {
      if (cleared) return;
      cleared = true;
      main.classList.remove("fx-page-in");
      main.removeEventListener("animationend", onEnd);
    }
    function onEnd(ev) {
      if (ev.target && ev.target.parentNode === main) clear();
    }
    main.addEventListener("animationend", onEnd);
    pageInTimer = setTimeout(clear, 480);
  }

  // ── 상단 2px 진행 바 (페이지 전환 + 스크롤 진행률) ──────────────────
  var progressEl = null;
  var progressNav = false;
  var scrollRaf = null;
  var scrollHideTimer = null;
  function ensureProgress() {
    if (progressEl && progressEl.parentNode) return progressEl;
    progressEl = document.getElementById("fxProgress");
    if (!progressEl) {
      progressEl = document.createElement("div");
      progressEl.id = "fxProgress";
      progressEl.className = "fx-progress";
      progressEl.setAttribute("aria-hidden", "true");
      document.body.appendChild(progressEl);
    }
    return progressEl;
  }
  function progressReset() {
    var el = ensureProgress();
    progressNav = false;
    clearTimeout(scrollHideTimer);
    el.classList.remove("is-active", "is-nav");
    el.style.transform = "scaleX(0)";
  }
  function progressEnter() {
    if (reduceMotion()) return;
    var el = ensureProgress();
    progressNav = true;
    el.classList.remove("is-active");
    el.classList.add("is-nav");
    el.style.transform = "scaleX(0.08)";
    void el.offsetWidth;
    el.classList.add("is-active");
    el.style.transform = "scaleX(1)";
    setTimeout(function () { progressNav = false; }, 430);
    setTimeout(function () {
      el.classList.remove("is-active");
      setTimeout(function () {
        if (progressNav) return;
        el.style.transform = "scaleX(0)";
        el.classList.remove("is-nav");
      }, 260);
    }, 450);
  }
  function progressExit() {
    if (reduceMotion()) return;
    var el = ensureProgress();
    progressNav = true;
    el.classList.remove("is-active");
    el.classList.add("is-nav");
    el.style.transform = "scaleX(0.55)";
    void el.offsetWidth;
    el.classList.add("is-active");
    el.style.transform = "scaleX(1)";
  }
  function onScrollProgress() {
    if (progressNav || reduceMotion() || scrollRaf) return;
    var raf = window.requestAnimationFrame || function (fn) { return setTimeout(fn, 16); };
    scrollRaf = raf(function () {
      scrollRaf = null;
      if (progressNav) return;
      var el = ensureProgress();
      var doc = document.documentElement;
      var max = (doc.scrollHeight || 0) - window.innerHeight;
      var y = window.scrollY || window.pageYOffset || 0;
      var p = max > 4 ? Math.min(1, Math.max(0, y / max)) : 0;
      el.classList.remove("is-nav");
      el.style.transform = "scaleX(" + p.toFixed(4) + ")";
      el.classList.add("is-active");
      clearTimeout(scrollHideTimer);
      scrollHideTimer = setTimeout(function () {
        if (!progressNav) el.classList.remove("is-active");
      }, 700);
    });
  }

  // ── 내부 링크 클릭 시 짧은 퇴장(exit) 전환 후 이동 ──────────────────
  var navigating = false;
  function isInternalNavLink(a) {
    if (!a || a.tagName !== "A") return false;
    if (a.hasAttribute("download") || a.hasAttribute("data-no-transition")) return false;
    var target = a.getAttribute("target");
    if (target && target !== "_self") return false;
    var rel = a.getAttribute("rel") || "";
    if (rel.indexOf("external") >= 0) return false;
    var href = a.getAttribute("href");
    if (!href || href.charAt(0) !== "/" || href.indexOf("//") === 0) return false;
    try {
      var url = new URL(href, location.href);
      if (url.origin !== location.origin) return false;
      if (url.pathname === location.pathname && url.search === location.search) {
        if (url.hash) return false;
        if (url.href === location.href) return false;
      }
    } catch (e) { return false; }
    return true;
  }
  function resetAfterNav() {
    navigating = false;
    document.documentElement.classList.remove("fx-leaving");
    var main = document.getElementById("main");
    if (main) main.classList.remove("fx-page-out", "fx-page-in");
    progressReset();
  }
  document.addEventListener("click", function (ev) {
    if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    var el = ev.target;
    var a = null;
    while (el && el !== document.body) {
      if (el.tagName === "A") { a = el; break; }
      el = el.parentNode;
    }
    if (!a || !isInternalNavLink(a)) return;
    if (navigating) { ev.preventDefault(); return; }
    navigating = true;
    ev.preventDefault();
    var dest = a.href;
    var main = document.getElementById("main");
    var animate = !!(main && !reduceMotion());
    document.documentElement.classList.add("fx-leaving");
    progressExit();
    if (animate) {
      main.classList.remove("fx-page-in");
      main.classList.add("fx-page-out");
    }
    play("page");
    // 안전장치 — 이동이 취소/지연되어도 퇴장 상태에 갇히지 않도록 복구
    setTimeout(function () { if (navigating) resetAfterNav(); }, 3200);
    setTimeout(function () { window.location.href = dest; }, animate ? 140 : 0);
  }, false);
  // 뒤로가기 bfcache 복원 시 퇴장(fx-page-out) 상태 해제 + 재진입 모션
  window.addEventListener("pageshow", function (ev) {
    if (!ev.persisted && !navigating) return;
    resetAfterNav();
    if (ev.persisted) {
      pageIn();
      progressEnter();
    }
  });

  // ── 버튼 미세 리플 (pointerdown) ────────────────────────────────────
  document.addEventListener("pointerdown", function (ev) {
    if (reduceMotion() || ev.button > 0) return;
    var el = ev.target;
    var host = null;
    while (el && el !== document.body) {
      if (el.matches && el.matches(".btn, .pubh__btn, .icon-btn, .modal-close, .org-toggle, .hq-tabbar__btn, .m-tabbar__item, .tab, .hq-nav button, .util-btn, .pubh__drawer-close")) {
        host = el; break;
      }
      el = el.parentNode;
    }
    if (!host || host.disabled || host.classList.contains("is-disabled")) return;
    try {
      var rect = host.getBoundingClientRect();
      var size = Math.max(rect.width, rect.height) * 1.9;
      var rip = document.createElement("span");
      rip.className = "fx-ripple";
      rip.setAttribute("aria-hidden", "true");
      rip.style.width = size + "px";
      rip.style.height = size + "px";
      rip.style.left = (ev.clientX - rect.left) + "px";
      rip.style.top = (ev.clientY - rect.top) + "px";
      host.classList.add("fx-ripple-host");
      host.appendChild(rip);
      setTimeout(function () { if (rip.parentNode) rip.parentNode.removeChild(rip); }, 560);
    } catch (e) {}
  }, { passive: true });

  // ── 스크롤 등장 (IntersectionObserver → .fx-reveal.is-in) ───────────
  var revealIO = null;
  function markReveal(root) {
    if (!revealIO || !root || root.nodeType !== 1) return;
    var sel = "main .card, main .org-node, main .ph-quick a, main .notice-item, main .lookup-card, main .section-head, main .page-head h1";
    var nodes = [];
    if (root.matches && root.matches(sel)) nodes.push(root);
    if (root.querySelectorAll) nodes = nodes.concat(Array.prototype.slice.call(root.querySelectorAll(sel)));
    nodes.forEach(function (el) {
      if (el.classList.contains("fx-reveal")) return;
      if (el.classList.contains("fx-stagger-item")) return;
      if (el.closest && (el.closest(".hq-panel") || el.closest(".modal") || el.closest(".hq-side"))) return;
      el.classList.add("fx-reveal");
      revealIO.observe(el);
      setTimeout(function () { if (!el.classList.contains("is-in")) el.classList.add("is-in"); }, 1800);
    });
  }
  function initReveal() {
    if (reduceMotion() || !("IntersectionObserver" in window)) return;
    var batch = 0;
    revealIO = new IntersectionObserver(function (entries) {
      var idx = 0;
      entries.forEach(function (en) {
        if (!en.isIntersecting) return;
        var el = en.target;
        el.style.setProperty("--fx-delay", String(Math.min(idx, 5) * 55) + "ms");
        el.classList.add("is-in");
        revealIO.unobserve(el);
        idx++;
      });
      batch++;
    }, { rootMargin: "0px 0px -5% 0px", threshold: 0.05 });
    var main = document.getElementById("main");
    markReveal(main);
    if (main && "MutationObserver" in window) {
      var mo = new MutationObserver(function (muts) {
        for (var i = 0; i < muts.length; i++) {
          var added = muts[i].addedNodes;
          for (var j = 0; j < added.length; j++) {
            if (added[j].nodeType === 1) markReveal(added[j]);
          }
        }
      });
      mo.observe(main, { childList: true, subtree: true });
    }
  }

  // ── 헤더 스크롤 그림자 · 높이 측정 ──────────────────────────────────
  function initHeader() {
    var header = document.getElementById("siteHeader");
    if (!header) return;
    function syncHeight() {
      try { document.documentElement.style.setProperty("--header-h", header.offsetHeight + "px"); } catch (e) {}
    }
    function onScroll() { header.classList.toggle("is-scrolled", (window.scrollY || window.pageYOffset || 0) > 4); }
    syncHeight();
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", syncHeight);
    window.addEventListener("load", syncHeight);
    if (window.ResizeObserver) { try { new ResizeObserver(syncHeight).observe(header); } catch (e) {} }
  }

  // ── ROKF 부대 로고 시작 인트로 스플래시 (세션당 1회 · 클릭·탭·키 입력 시 즉시 스킵) ──
  var SPLASH_KEY = "rokf_splash_done";
  var SPLASH_AUTO_MS = 1250;
  var SPLASH_OUT_MS = 390;
  function initSplash() {
    var el = document.getElementById("rokfSplash");
    var root = document.documentElement;
    var on = root.classList.contains("rokf-splash-on");
    if (!el) { root.classList.remove("rokf-splash-on", "rokf-splash-leaving"); return; }
    if (!on || reduceMotion()) {
      root.classList.remove("rokf-splash-on", "rokf-splash-leaving");
      if (el.parentNode) el.parentNode.removeChild(el);
      return;
    }
    try { sessionStorage.setItem(SPLASH_KEY, "1"); } catch (e) {}
    var done = false;
    var autoTimer = null;
    function finish() {
      if (done) return;
      done = true;
      clearTimeout(autoTimer);
      document.removeEventListener("keydown", onKey, true);
      el.removeEventListener("pointerdown", finish);
      el.removeEventListener("click", finish);
      el.classList.add("is-leaving");
      root.classList.add("rokf-splash-leaving");
      setTimeout(function () {
        if (el.parentNode) el.parentNode.removeChild(el);
        root.classList.remove("rokf-splash-on", "rokf-splash-leaving");
      }, SPLASH_OUT_MS);
    }
    function onKey() { finish(); }
    el.addEventListener("pointerdown", finish, { passive: true });
    el.addEventListener("click", finish);
    document.addEventListener("keydown", onKey, true);
    autoTimer = setTimeout(finish, SPLASH_AUTO_MS);
  }

  // ── 권한 거부 피드백 ────────────────────────────────────────────────
  function denied(message) {
    play("denied");
    if (window.AHR && window.AHR.toast) window.AHR.toast(message || "권한이 없습니다.", "error");
    var active = document.querySelector(".hq-panel:not([hidden])");
    if (active) shake(active);
  }

  // ── 전역 클릭 효과음 (버튼·탭) ──────────────────────────────────────
  document.addEventListener("click", function (ev) {
    var el = ev.target;
    while (el && el !== document.body) {
      if (el.matches && el.matches(".btn, .tab, .hq-nav button, .hq-tabbar__btn, .m-tabbar__item, .main-nav a, .icon-btn, .org-toggle, .pubh__btn, button")) {
        if (!el.disabled && !el.classList.contains("fx-no-sound")) play("click");
        break;
      }
      el = el.parentNode;
    }
  }, true);

  // 첫 사용자 제스처에서 AudioContext 활성화 (브라우저 자동재생 정책 대응)
  function unlock() {
    try {
      var c = getCtx();
      if (c && c.state === "suspended" && c.resume) c.resume();
    } catch (e) {}
  }
  document.addEventListener("pointerdown", unlock, { once: true, passive: true });
  document.addEventListener("keydown", unlock, { once: true });

  var booted = false;
  function boot() {
    if (booted) return;
    booted = true;
    initSplash();
    syncToggle();
    var btns = document.querySelectorAll("#sfxToggle, [data-sfx-toggle]");
    Array.prototype.forEach.call(btns, function (btn) {
      btn.addEventListener("click", function () { setMuted(!isMuted()); });
    });
    pageIn();
    progressEnter();
    window.addEventListener("scroll", onScrollProgress, { passive: true });
    initReveal();
    initHeader();
  }
  document.addEventListener("DOMContentLoaded", boot);
  if (document.readyState !== "loading") boot();

  window.Fx = {
    play: play,
    stamp: stamp,
    shake: shake,
    countUp: countUp,
    stagger: stagger,
    pulse: pulse,
    flash: flash,
    pageIn: pageIn,
    hideOverlay: hideOverlay,
    reduceMotion: reduceMotion,
    denied: denied,
    isMuted: isMuted,
    setMuted: setMuted,
    syncToggle: syncToggle
  };
})();
