/* ════════════════════════════════════════════════════════════════════
   대한민국 육군 인사행정체계 v2 — 모션 + 사운드 엔진 (fx.js)
   · Web Audio API 기반 효과음 (AudioContext 가드 — 미지원·차단 환경에서도 0예외)
   · 상단 음소거 토글 (localStorage 'army-hr-sfx' 저장)
   · 승인 도장(스탬프) 쾅 오버레이 · 반려 쉐이크 · 숫자 카운트업 · 카드 스태거 · 결산 타이머 펄스
   외부 CDN/네트워크 호출 0
   ════════════════════════════════════════════════════════════════════ */
(function () {
  "use strict";

  var STORAGE_KEY = "army-hr-sfx";
  var audioCtx = null;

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
    var btn = document.getElementById("sfxToggle");
    if (!btn) return;
    var muted = isMuted();
    btn.setAttribute("aria-pressed", muted ? "true" : "false");
    btn.setAttribute("aria-label", muted ? "효과음 켜기" : "효과음 끄기");
    btn.setAttribute("title", muted ? "효과음 켜기" : "효과음 끄기");
    var icon = btn.querySelector(".sfx-icon");
    if (icon) icon.textContent = muted ? "효과음 꺼짐" : "효과음";
    btn.classList.toggle("is-muted", muted);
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

  // ── 숫자 카운트업 ───────────────────────────────────────────────────
  function countUp(el, target, opts) {
    if (!el) return;
    opts = opts || {};
    var duration = opts.duration || 700;
    var suffix = opts.suffix || "";
    var prefix = opts.prefix || "";
    var n = Number(target);
    if (isNaN(n)) { el.textContent = prefix + String(target) + suffix; return; }
    var reduce = false;
    try { reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (e) {}
    if (reduce) { el.textContent = prefix + n.toLocaleString("ko-KR") + suffix; return; }
    var start = null;
    var from = 0;
    try {
      var cur = Number(String(el.textContent).replace(/[^0-9.-]/g, ""));
      if (!isNaN(cur) && cur > 0 && cur < n) from = cur;
    } catch (e) {}
    function frame(ts) {
      if (start === null) start = ts;
      var p = Math.min(1, (ts - start) / duration);
      var eased = 1 - Math.pow(1 - p, 3);
      var val = Math.round(from + (n - from) * eased);
      el.textContent = prefix + val.toLocaleString("ko-KR") + suffix;
      if (p < 1) requestAnimationFrame(frame);
    }
    if (window.requestAnimationFrame) requestAnimationFrame(frame);
    else el.textContent = prefix + n.toLocaleString("ko-KR") + suffix;
  }

  // ── 카드 스태거 등장 ────────────────────────────────────────────────
  function stagger(root, selector) {
    if (!root) return;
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

  // ── 페이지 진입 모션 ────────────────────────────────────────────────
  function pageIn() {
    var main = document.getElementById("main");
    if (main) main.classList.add("fx-page-in");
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
      if (el.matches && el.matches(".btn, .tab, .hq-nav button, .main-nav a, .icon-btn, .org-toggle, button")) {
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

  document.addEventListener("DOMContentLoaded", function () {
    syncToggle();
    var btn = document.getElementById("sfxToggle");
    if (btn) {
      btn.addEventListener("click", function () { setMuted(!isMuted()); });
    }
    pageIn();
  });
  if (document.readyState !== "loading") { syncToggle(); pageIn(); }

  window.Fx = {
    play: play,
    stamp: stamp,
    shake: shake,
    countUp: countUp,
    stagger: stagger,
    pulse: pulse,
    pageIn: pageIn,
    denied: denied,
    isMuted: isMuted,
    setMuted: setMuted,
    syncToggle: syncToggle
  };
})();
