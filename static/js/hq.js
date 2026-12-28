/* ════════════════════════════════════════════════════════════════════
   대한민국 육군 인사행정체계 v2 — 인사행정 대시보드 (/hq)
   5단계 RBAC: member · hr · company_cmd · battalion_cmd · admin
   ════════════════════════════════════════════════════════════════════ */
(function () {
  "use strict";
  var A = window.AHR;
  var Fx = window.Fx;
  var esc = A.esc;

  var me = window.AHR_USER || {};
  var perms = {};
  var state = {
    meta: null,
    members: null,
    self: null,
    selfLoaded: false,
    pointScope: null,
    activeTab: window.AHR_DEFAULT_TAB || "overview",
    cdTimer: null,
    summary: null,
    promoMeta: null,
    leaveMeta: null,
    rolesData: null,
    enlistFilter: "all",
    enlistData: null
  };

  function $(id) { return document.getElementById(id); }
  function on(id, evt, fn) { var el = $(id); if (el) el.addEventListener(evt, fn); }
  function has(p) { return !!perms[p]; }
  function setPerms() {
    perms = {};
    (me.permissions || []).forEach(function (p) { perms[p] = true; });
  }
  function handleErr(err) {
    if (err && (err.status === 401 || err.code === "AUTH_REQUIRED")) {
      location.href = "/login?next=/hq";
      return;
    }
    if (err && err.code === "PERMISSION_DENIED") {
      if (Fx) Fx.denied(err.message);
      return;
    }
    if (Fx) Fx.play("error");
    A.toast((err && err.message) || "요청 처리 중 오류가 발생했습니다.", "error");
  }
  function todayKST() {
    var k = new Date(Date.now() + 9 * 3600 * 1000);
    return k.getUTCFullYear() + "-" + A.pad2(k.getUTCMonth() + 1) + "-" + A.pad2(k.getUTCDate());
  }
  function findMember(id) {
    if (!state.members) return null;
    for (var i = 0; i < state.members.length; i++) {
      if (Number(state.members[i].id) === Number(id)) return state.members[i];
    }
    return null;
  }
  function findSelf() {
    return state.self && state.self.id ? state.self : null;
  }
  function candidateMembers() {
    if (has("roster.view")) return state.members || [];
    var s = findSelf();
    if (!s) return [];
    return [{
      id: s.id, display_name: s.display_name, server_tag: s.server_tag, rank: s.rank, rank_info: s.rank_info,
      position: s.position, unit: s.unit,
      points: s.points, period_steps_used: (s.period && s.period.steps_used) || 0
    }];
  }
  // ── 포인트 스코프 (소속 본부: 중대장·대대장은 본인 부대 트리 인원만 지급·차감) ──
  function hasScopedPointGrant() {
    var t = me.effective_tier || me.tier;
    return has("points.view") && (t === "company_cmd" || t === "battalion_cmd");
  }
  function unitSubtreeIds(unitId) {
    var units = (state.meta && state.meta.units) || [];
    var children = {};
    units.forEach(function (u) {
      if (u.parent_id === null || u.parent_id === undefined) return;
      (children[u.parent_id] = children[u.parent_id] || []).push(u.id);
    });
    var out = [], stack = [Number(unitId)];
    while (stack.length) {
      var cur = stack.pop();
      out.push(cur);
      (children[cur] || []).forEach(function (c) { stack.push(c); });
    }
    return out;
  }
  function pointScopeUnitIds() {
    // null = 전체(총관리자·인사과) · 배열 = 소속 부대 트리(서버 point_scope 우선, 없으면 본인 소속 부대 기준)
    if (!hasScopedPointGrant()) return null;
    if (state.pointScope) {
      if (state.pointScope.all) return null;
      if (state.pointScope.unit_ids) return state.pointScope.unit_ids;
    }
    var s = findSelf();
    if (!s || !s.unit || s.unit.id === undefined || s.unit.id === null) return [];
    return unitSubtreeIds(s.unit.id);
  }
  function pointCandidateMembers() {
    var list = candidateMembers();
    var ids = pointScopeUnitIds();
    if (ids === null) return list;
    var allowed = {};
    ids.forEach(function (id) { allowed[Number(id)] = true; });
    return list.filter(function (mb) { return mb.unit && allowed[Number(mb.unit.id)]; });
  }
  function rankLabel(r) { return r ? A.rankBadge(r, { noName: false }) : '<span class="chip chip-muted">미부여</span>'; }

  // ── 4단 표시 체계: 보직(최상위 부대/병과군) · 소속(세부 부대) · 직책(직책명) · 계급 ──
  // 보직 = 육군본부 / 제3보병사단 / 군사경찰단 / 군수부대
  // 소속 = 제1대대 · 1중대 · 인사과 · 특수임무대 · 군사경찰단 본부 등 (최상위 부대 바로 아래면 '본부')
  // 직책 = 대대장 · 중대장 · 행보관 · 군사경찰단장 · 사단장 · 인사과장 · 군수 · 일반병 · 무직책 등
  // 계급 = 이병 ~ 대장 (19계급)
  function unitRoleLabels(chain, unit) {
    var ch = (chain || []).filter(function (u) { return u && u.kind !== "root"; });
    var top = ch[0] || unit || null;
    var sub = ch.slice(1).map(function (u) { return u.name; });
    return {
      post: top ? top.name : "—",
      affil: top ? (sub.length ? sub.join(" ") : "본부") : "—"
    };
  }
  function memberRoleLabels(m) {
    var u = unitRoleLabels(m.unit_chain, m.unit);
    return {
      post: u.post,
      affil: u.affil,
      pos: (m.position && m.position.name) ? m.position.name : "무직책",
      rank: m.rank || "—"
    };
  }
  function enlistmentRoleLabels(x) {
    var top = x.desired_top_unit_name || x.desired_unit_name || "";
    var sub = [x.desired_battalion, x.desired_company].filter(Boolean);
    return {
      post: top || "—",
      affil: top ? (sub.length ? sub.join(" ") : "본부") : "—",
      pos: x.desired_position_name || "—",
      rank: x.desired_rank || "—"
    };
  }

  // ══════════════════════════════════════════════════════════════════
  // 메타 로딩 · 공용 셀렉트
  // ══════════════════════════════════════════════════════════════════
  function loadMeta() {
    if (state.meta) return Promise.resolve(state.meta);
    return A.api("/api/public/meta").then(function (data) {
      state.meta = data;
      fillMetaSelects();
      return data;
    });
  }

  function optionsFrom(list, labelFn, keepValue, blankLabel) {
    var html = blankLabel !== undefined ? '<option value="">' + esc(blankLabel) + "</option>" : "";
    html += list.map(function (x) {
      return '<option value="' + esc(x.value) + '">' + esc(labelFn(x)) + "</option>";
    }).join("");
    return { html: html, keep: keepValue };
  }

  function fillMetaSelects() {
    var m = state.meta;
    if (!m) return;
    // 부대 (루트 제외) — 전입 신청 계층형 선택은 A.bindUnitHierarchy 가 담당한다.
    var units = m.units.filter(function (u) { return u.kind !== "root"; });
    if ($("memberUnitFilter")) {
      $("memberUnitFilter").innerHTML = '<option value="">전체</option>' + units.map(function (u) {
        return '<option value="' + u.id + '">' + esc(u.name) + "</option>";
      }).join("");
    }
    if ($("pointsCategory")) {
      $("pointsCategory").innerHTML = m.rules.point_categories.map(function (c) {
        return '<option value="' + esc(c) + '">' + esc(c) + "</option>";
      }).join("");
    }
    if ($("noticeCategory")) {
      $("noticeCategory").innerHTML = m.rules.notice_categories.map(function (c) {
        return '<option value="' + esc(c) + '">' + esc(c) + "</option>";
      }).join("");
    }
  }

  function fillMemberSelect(select, blankLabel, listOverride) {
    if (!select) return;
    var keep = select.value;
    var list = listOverride || candidateMembers();
    var html = blankLabel !== undefined ? '<option value="">' + esc(blankLabel) + "</option>" : "";
    html += list.map(function (mb) {
      var extra = [];
      if (mb.rank) extra.push(mb.rank);
      if (mb.position && mb.position.name) extra.push(mb.position.name);
      return '<option value="' + mb.id + '">' + esc(mb.display_name) + (extra.length ? " · " + esc(extra.join(" · ")) : "") + "</option>";
    }).join("");
    select.innerHTML = html;
    if (keep && select.querySelector('option[value="' + keep + '"]')) select.value = keep;
    else if (list.length && !blankLabel) select.value = list[0].id;
  }

  function fillAllMemberSelects() {
    fillMemberSelect($("promoMember"));
    fillMemberSelect($("leaveMember"));
    var pointList = pointCandidateMembers();
    fillMemberSelect($("pointsMember"), undefined, pointList);
    fillMemberSelect($("pointsFilter"), "전체 인원", pointList);
    fillMemberSelect($("recMember"));
    fillMemberSelect($("banMember"), "직접 입력");
  }

  function loadMembersCache(force) {
    if (!has("roster.view")) return Promise.resolve([]);
    if (state.members && !force) return Promise.resolve(state.members);
    return A.api("/api/hq/members").then(function (data) {
      state.members = data.items || [];
      fillAllMemberSelects();
      return state.members;
    });
  }

  function ensureSelf(force) {
    if (state.selfLoaded && !force) return Promise.resolve(state.self);
    return A.api("/api/hq/me").then(function (data) {
      state.self = data.self && data.self.id ? data.self : null;
      state.pointScope = data.point_scope || null;
      state.selfLoaded = true;
      fillAllMemberSelects();
      return state.self;
    });
  }

  function ensureDataForSelects() {
    var tasks = [loadMeta(), has("roster.view") ? loadMembersCache(true) : ensureSelf()];
    // 소속 본부(중대장·대대장) 포인트 드롭다운 필터용 — 서버 스코프(point_scope)를 받아 온다
    if (has("roster.view") && hasScopedPointGrant()) tasks.push(ensureSelf());
    return Promise.all(tasks).then(function () {
      fillAllMemberSelects();
    });
  }

  // ══════════════════════════════════════════════════════════════════
  // 권한 UI · 탭 전환
  // ══════════════════════════════════════════════════════════════════
  function applyPermissions() {
    Array.prototype.forEach.call(document.querySelectorAll("#hqNav button[data-perm]"), function (btn) {
      var p = btn.getAttribute("data-perm");
      if (!has(p)) btn.hidden = true;
    });
    var desc = "";
    var effTier = me.effective_tier || me.tier;
    (state.tiers || []).forEach(function (t) { if (t.tier === effTier) desc = t.description; });
    if ($("hqRoleNoteTitle")) $("hqRoleNoteTitle").textContent = "현재 권한 · " + (me.effective_tier_label || me.tier_label || me.tier);
    if ($("hqRoleNoteText")) $("hqRoleNoteText").textContent = desc || "로그인되었습니다.";
    if ($("noticePublished") && !has("notice.manage")) $("noticePublished").disabled = true;
  }

  var navBtns = Array.prototype.slice.call(document.querySelectorAll("#hqNav button"));
  function tabAllowed(tab) {
    var btn = navBtns.filter(function (b) { return b.getAttribute("data-tab") === tab; })[0];
    return !!(btn && !btn.hidden);
  }
  function firstAllowedTab() {
    for (var i = 0; i < navBtns.length; i++) {
      if (!navBtns[i].hidden) return navBtns[i].getAttribute("data-tab");
    }
    return "myinfo";
  }
  function tabIndex(tab) {
    for (var i = 0; i < navBtns.length; i++) {
      if (navBtns[i].getAttribute("data-tab") === tab) return i;
    }
    return -1;
  }

  // ── 사이드바 활성 메뉴 슬라이딩 인디케이터 ──────────────────────────
  function moveNavIndicator() {
    var nav = $("hqNav");
    if (!nav) return;
    var ind = nav.querySelector(".hq-nav-ind");
    if (!ind) {
      ind = document.createElement("span");
      ind.className = "hq-nav-ind";
      ind.setAttribute("aria-hidden", "true");
      nav.insertBefore(ind, nav.firstChild);
    }
    var active = nav.querySelector("button.is-active:not([hidden])");
    if (!active || !active.offsetHeight) { ind.classList.remove("is-ready"); return; }
    ind.style.height = active.offsetHeight + "px";
    ind.style.transform = "translate3d(0," + active.offsetTop + "px,0)";
    ind.classList.add("is-ready");
  }
  window.addEventListener("resize", moveNavIndicator);

  function switchTab(tab) {
    if (!tabAllowed(tab)) tab = firstAllowedTab();
    var prevTab = state.activeTab;
    var fromIdx = tabIndex(prevTab);
    var toIdx = tabIndex(tab);
    var dir = (toIdx >= 0 && fromIdx >= 0 && toIdx < fromIdx) ? "left" : "right";
    state.activeTab = tab;
    navBtns.forEach(function (b) { b.classList.toggle("is-active", b.getAttribute("data-tab") === tab); });
    Array.prototype.forEach.call(document.querySelectorAll(".hq-panel"), function (p) {
      p.classList.remove("fx-panel-in", "fx-panel-in-left", "fx-panel-in-right");
      p.hidden = p.id !== "panel-" + tab;
    });
    try { history.replaceState(null, "", tab === (window.AHR_DEFAULT_TAB || "overview") ? location.pathname : "#" + tab); } catch (e) {}
    var panel = $("panel-" + tab);
    if (panel && !(Fx && Fx.reduceMotion && Fx.reduceMotion())) {
      void panel.offsetWidth;
      var cls = dir === "left" ? "fx-panel-in-left" : "fx-panel-in-right";
      panel.classList.add(cls);
      // 자식 스태거까지 끝난 뒤 클래스 제거 (transform 잔류 방지)
      setTimeout(function () { panel.classList.remove(cls); }, 650);
    }
    moveNavIndicator();
    syncMobileNav(tab);
    closeHqDrawer();
    if (isMobileNav()) {
      try { window.scrollTo({ top: 0, behavior: (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) ? "auto" : "smooth" }); }
      catch (e) { try { window.scrollTo(0, 0); } catch (e2) {} }
    }
    loadTab(tab);
  }
  function loadTab(tab) {
    switch (tab) {
      case "overview": loadSummary(); break;
      case "myinfo": loadMyInfo(); break;
      case "settlement": loadSettlement(); break;
      case "enlistments": loadEnlistments(); setTimeout(function () { A.syncTabs($("panel-enlistments")); }, 60); break;
      case "promotions": ensureDataForSelects().then(initPromotionsTab).catch(handleErr); break;
      case "leaves": ensureDataForSelects().then(initLeavesTab).catch(handleErr); break;
      case "members": loadMeta().then(function () { return loadMembersCache(true); }).then(function () { renderMembersTable(); }).catch(handleErr); break;
      case "points": ensureDataForSelects().then(initPointsTab).catch(handleErr); break;
      case "recommendations": ensureDataForSelects().then(initRecTab).catch(handleErr); break;
      case "bans": ensureDataForSelects().then(initBansTab).catch(handleErr); break;
      case "notices": loadMeta().then(loadNotices).catch(handleErr); break;
      case "roles": loadRolesTab(); break;
      case "users": loadUsers(); break;
      case "audit": loadAudit(); break;
      case "loginlogs": loadLoginLogs(); break;
    }
  }
  navBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (btn.hidden) return;
      switchTab(btn.getAttribute("data-tab"));
    });
  });

  // ══════════════════════════════════════════════════════════════════
  // 모바일 내비게이션 — 하단 탭바 + 좌측 드로어 (권한 필터 결과만 사용)
  // ══════════════════════════════════════════════════════════════════
  var hqTabbar = $("hqTabbar");
  var hqSide = $("hqSide");
  var hqScrim = $("hqScrim");
  var hqMenuBtn = $("hqMenuBtn");

  function isMobileNav() {
    try { return !!(window.matchMedia && window.matchMedia("(max-width: 960px)").matches); } catch (e) { return false; }
  }
  function setHqDrawer(open) {
    document.body.classList.toggle("hq-drawer-open", open);
    if (hqMenuBtn) hqMenuBtn.setAttribute("aria-expanded", open ? "true" : "false");
    if (hqScrim) hqScrim.classList.toggle("is-open", open);
    var more = $("hqMoreBtn");
    if (more) more.setAttribute("aria-expanded", open ? "true" : "false");
    if (open && hqSide) {
      var active = hqSide.querySelector(".hq-nav button.is-active");
      if (active && active.scrollIntoView) { try { active.scrollIntoView({ block: "center" }); } catch (e) {} }
    }
  }
  function closeHqDrawer() { setHqDrawer(false); }
  function toggleHqDrawer() { setHqDrawer(!document.body.classList.contains("hq-drawer-open")); }

  function positionHqTabbarInd() {
    if (!hqTabbar) return;
    var ind = hqTabbar.querySelector(".hq-tabbar__ind");
    if (!ind) return;
    var active = hqTabbar.querySelector(".hq-tabbar__btn.is-active");
    if (!active || !active.offsetWidth) { hqTabbar.classList.remove("has-ind"); return; }
    hqTabbar.style.setProperty("--hq-ind-x", (active.offsetLeft + active.offsetWidth / 2) + "px");
    hqTabbar.classList.add("has-ind");
  }
  function syncMobileNav(tab) {
    if (!hqTabbar) return;
    Array.prototype.forEach.call(hqTabbar.querySelectorAll("[data-go-tab]"), function (b) {
      b.classList.toggle("is-active", b.getAttribute("data-go-tab") === tab);
    });
    var raf = window.requestAnimationFrame || function (fn) { return setTimeout(fn, 16); };
    raf(positionHqTabbarInd);
  }
  window.addEventListener("resize", function () {
    var raf = window.requestAnimationFrame || function (fn) { return setTimeout(fn, 16); };
    raf(positionHqTabbarInd);
  });
  function buildMobileNav() {
    if (!hqTabbar) return;
    // ZERO-LEAK: 서버가 권한 필터 후 렌더한 #hqNav 버튼 중 hidden 이 아닌 것만 사용한다.
    var allowed = navBtns.filter(function (b) { return !b.hidden; });
    var primary = allowed.slice(0, 4);
    var html = primary.map(function (b) {
      var key = b.getAttribute("data-tab");
      var lbl = b.querySelector("span") ? b.querySelector("span").textContent : key;
      return '<button type="button" class="hq-tabbar__btn" data-go-tab="' + esc(key) + '"><span>' + esc(lbl) + '</span></button>';
    }).join("");
    html += '<button type="button" class="hq-tabbar__btn hq-tabbar__more" id="hqMoreBtn" aria-controls="hqSide" aria-expanded="false"><span>메뉴</span></button>';
    html += '<span class="hq-tabbar__ind" aria-hidden="true"></span>';
    hqTabbar.innerHTML = html;
    Array.prototype.forEach.call(hqTabbar.querySelectorAll("[data-go-tab]"), function (b) {
      b.addEventListener("click", function () { switchTab(b.getAttribute("data-go-tab")); });
    });
    var more = $("hqMoreBtn");
    if (more) more.addEventListener("click", toggleHqDrawer);
    syncMobileNav(state.activeTab);
  }
  if (hqMenuBtn) hqMenuBtn.addEventListener("click", toggleHqDrawer);
  var hqSideClose = $("hqSideClose");
  if (hqSideClose) hqSideClose.addEventListener("click", closeHqDrawer);
  if (hqScrim) hqScrim.addEventListener("click", closeHqDrawer);
  document.addEventListener("keydown", function (ev) { if (ev.key === "Escape") closeHqDrawer(); });

  // ══════════════════════════════════════════════════════════════════
  // 개요
  // ══════════════════════════════════════════════════════════════════
  function ovStat(label, value, unit, sub, accent) {
    return '<div class="stat ' + (accent || "") + '"><div class="stat-label">' + esc(label) + "</div>" +
      '<div class="stat-value"><span data-count="' + Number(value) + '" data-suffix="' + esc(unit || "") + '">0</span>' +
      (unit ? "<small>" + esc(unit) + "</small>" : "") + "</div>" +
      (sub ? '<div class="stat-sub">' + sub + "</div>" : "") + "</div>";
  }
  function runCountUps(root) {
    if (!root || !Fx) return;
    Array.prototype.forEach.call(root.querySelectorAll("[data-count]"), function (el) {
      Fx.countUp(el, Number(el.getAttribute("data-count")), { suffix: "", duration: 650 });
    });
  }

  function loadSummary() {
    return A.api("/api/hq/summary").then(function (data) {
      state.summary = data;
      var s = data.stats;
      var st0 = data.settlement || {};
      var next0 = st0.next_settlement;
      if ($("hqNextChip")) $("hqNextChip").textContent = next0 ? "다음 결산 · " + next0.label + " · " + A.settleDateLabel(next0) : "예정된 결산 없음";
      var bE = $("badgeEnlistments"), bP = $("badgePromotions"), bL = $("badgeLeaves");
      if (bE) { bE.hidden = !s.pending_enlistments; bE.textContent = s.pending_enlistments; }
      if (bP) { bP.hidden = !s.pending_promotions; bP.textContent = s.pending_promotions; }
      if (bL) { bL.hidden = !s.pending_leaves; bL.textContent = s.pending_leaves; }
      var root = $("ovStats");
      if (!root) return; // 개요 탭이 없는 역할 — 상단 결산 칩·배지만 갱신
      root.innerHTML =
        ovStat("총 인원", s.members_total, "명", "전입 대기 " + s.members_pending + " · 재적 " + s.members_active + " · 휴가 " + s.members_vacation + " · 전출 " + s.members_transferred + " · 제명 " + s.members_banned, "") +
        ovStat("대기 전입 신청", s.pending_enlistments, "건", "승인 대기", "accent-navy") +
        ovStat("대기 진급 신청", s.pending_promotions, "건", "추천 · 최종 승인 대기", "accent-navy") +
        ovStat("대기 휴가·전출", s.pending_leaves, "건", "승인 대기", "accent-navy") +
        ovStat("오늘 지급 포인트", s.points_granted_today, "P", "기록 " + s.points_entries_today + "건 · 일일 한도 없음", "accent-ok");
      runCountUps(root);
      if (Fx) Fx.stagger(root, ".stat");

      var st = data.settlement;
      var next = st.next_settlement;
      $("ovPeriodChip").textContent = "기간 " + st.period_id + " · " + st.phase_label;
      if ($("hqNextChip")) $("hqNextChip").textContent = next ? "다음 결산 · " + next.label + " · " + A.settleDateLabel(next) : "예정된 결산 없음";
      if (next) {
        $("ovCdTitle").textContent = next.label + " · " + A.settleDateLabel(next);
        $("ovCdAt").textContent = "결산 시각: " + A.fmtKST(next.at) + " KST";
        if (state.cdTimer) clearInterval(state.cdTimer);
        state.cdTimer = A.startCountdown($("ovCdCells"), next.at, function () { setTimeout(loadSummary, 1500); });
      }
      $("ovSchedule").innerHTML = (st.upcoming || []).map(function (x) {
        var dday = x.d_day === 0 ? "오늘" : "D-" + x.d_day;
        return '<li class="' + (x.is_first ? "is-first" : "") + '"><span class="sch-date">' + esc(A.settleDateLabel(x)) +
          '</span><span class="sch-label">' + esc(x.label) + '</span><span class="sch-dday">' + esc(dday) + "</span></li>";
      }).join("");

      var recentRoot = $("ovRecentAudit");
      if (recentRoot) {
        if (!has("roster.view")) {
          recentRoot.innerHTML = '<span class="muted small">최근 인사 활동 기록이 없습니다.</span>';
        } else if (!data.recent_audit || !data.recent_audit.length) {
          recentRoot.innerHTML = '<span class="muted small">최근 활동 기록이 없습니다.</span>';
        } else {
          recentRoot.innerHTML = data.recent_audit.map(function (a) {
            var detail = a.detail || "";
            if (detail.length > 90) detail = detail.slice(0, 90) + "…";
            return '<div style="border-bottom: 1px dashed var(--line-2); padding-bottom: 8px;">' +
              '<div class="row" style="justify-content: space-between; gap: 6px;"><span class="chip chip-info">' + esc(a.action) + "</span>" +
              '<span class="small muted">' + esc(a.actor_name || "system") + " · " + esc(a.created_at_kst || A.fmtKST(a.created_at)) + "</span></div>" +
              (detail ? '<div class="small muted mono" style="margin-top: 3px; word-break: break-all;">' + esc(detail) + "</div>" : "") + "</div>";
          }).join("");
        }
      }
    }).catch(handleErr);
  }

  // ══════════════════════════════════════════════════════════════════
  // 내 정보
  // ══════════════════════════════════════════════════════════════════
  function loadMyInfo() {
    var root = $("myInfoRoot");
    root.innerHTML = A.skeleton(4);
    A.api("/api/hq/me").then(function (data) {
      state.self = data.self && data.self.id ? data.self : null;
      state.selfLoaded = true;
      var s = state.self;
      var html = "";
      var myEffTier = me.effective_tier || me.tier;
      var myEffLabel = me.effective_tier_label || me.tier_label || me.tier;
      html += '<div class="card" style="margin-bottom: 16px;"><div class="card-head"><h3>로그인 계정</h3>' +
        '<span class="tier-chip tier-' + esc(myEffTier) + '">' + esc(myEffLabel) + "</span></div>" +
        '<dl class="kv"><dt>표시명</dt><dd>' + esc(me.display_name) + '</dd><dt>디스코드</dt><dd>@' + esc(me.username) +
        (me.is_demo ? " · DEMO" : "") + '</dd><dt>서버 구성원</dt><dd>' + (me.in_guild ? "예" : "아니오") +
        '</dd><dt>권한</dt><dd>' + esc(myEffLabel) + " (" + esc(myEffTier) + ")" +
        (me.position_name && myEffTier !== me.tier ? " · " + esc(me.position_name) + " 직책" : "") + "</dd></dl></div>";

      if (!s) {
        html += '<div class="callout callout-gold" style="margin-bottom: 16px;"><strong>명부에 연결된 인원이 없습니다.</strong> — ' +
          '관리자에게 계정 연결을 요청하거나 <a href="/register">전입 신청 페이지</a>를 이용하세요.</div>';
        root.innerHTML = html;
        return;
      }

      // 최신 전입 신청 상태 배너 (대기/반려/수리)
      var enlList = s.enlistments || [];
      var latestEnl = enlList[0] || null;
      if (latestEnl) {
        var latestRole = enlistmentRoleLabels(latestEnl);
        var enlPath = [latestRole.post, latestRole.affil].filter(function (v) { return v && v !== "—"; }).join(" · ");
        var enlTail = [latestRole.pos !== "—" ? latestRole.pos : "", latestRole.rank !== "—" ? latestRole.rank : ""].filter(Boolean).join(" · ");
        if (latestEnl.status === "pending") {
          html += '<div class="callout callout-gold enl-status-banner" style="margin-bottom: 16px;"><strong>전입 승인 대기 중</strong> — ' +
            esc(enlPath || "부대") + (enlTail ? " · " + esc(enlTail) : "") +
            (latestEnl.approver_label ? '<br><span class="small muted">승인권자: ' + esc(latestEnl.approver_label) + "</span>" : "") +
            '<br><span class="small muted">소속 본부 승인권자가 승인하면 명부에 정식 편입됩니다. 결과는 Discord DM으로 안내됩니다.</span></div>';
        } else if (latestEnl.status === "rejected") {
          html += '<div class="callout callout-danger enl-status-banner" style="margin-bottom: 16px;"><strong>전입 신청이 반려되었습니다.</strong>' +
            (latestEnl.review_note ? " — " + esc(latestEnl.review_note) : "") +
            '<br><span class="small muted">문의: 소속 본부 승인권자 · 결과는 Discord DM으로도 안내됩니다.</span></div>';
        }
      }

      var p = s.points;
      var pTodayStat = p.daily_limit
        ? '<div class="stat accent-ok"><div class="stat-label">오늘 지급</div><div class="stat-value">' + p.today_granted + "<small>/ " + p.daily_limit + 'P</small></div><div class="meter"><span style="width:' + Math.min(100, Math.round(p.today_granted / p.daily_limit * 100)) + '%"></span></div></div>'
        : '<div class="stat accent-ok"><div class="stat-label">오늘 지급</div><div class="stat-value"><span data-count="' + p.today_granted + '">0</span><small>P</small></div><div class="stat-sub">일일 한도 없음</div></div>';
      var myRole = memberRoleLabels(s);
      var myActiveLeave = (s.leaves || []).filter(function (x) { return x.type === "휴가" && x.status === "approved"; })[0] || null;
      html += '<div class="card" style="margin-bottom: 16px;">' +
        '<div class="card-head"><h3>' + esc(s.display_name) + (s.server_tag ? ' <span class="chip chip-navy">' + esc(s.server_tag) + "</span>" : "") + " " + A.statusChip(s.status, "member") + "</h3>" +
        rankLabel(s.rank) + "</div>" +
        '<dl class="kv" style="margin-top: 4px;">' +
        "<dt>보직</dt><dd>" + esc(myRole.post) + "</dd>" +
        "<dt>소속</dt><dd>" + esc(myRole.affil) + "</dd>" +
        "<dt>직책</dt><dd>" + A.positionChip(s.position) + "</dd>" +
        "<dt>계급</dt><dd>" + esc(myRole.rank) + "</dd></dl>" +
        '<div class="stat-grid cols-3" style="margin-top: 10px;">' +
        '<div class="stat"><div class="stat-label">보유 포인트</div><div class="stat-value"><span data-count="' + p.total + '">0</span><small>P</small></div><div class="stat-sub">누적 합계</div></div>' +
        pTodayStat +
        '<div class="stat accent-navy"><div class="stat-label">이번 기간 진급 단계</div><div class="stat-value">' + s.period.steps_used + "<small>/ " + s.period.max_steps + '단계</small></div><div class="stat-sub">' + esc(s.period.period_id) + "</div></div>" +
        "</div>" +
        '<div class="btn-row" style="margin-top: 14px;">' +
        '<button class="btn btn-sm btn-outline" type="button" data-go="leaves">휴가·전출 신청</button>' +
        '<button class="btn btn-sm btn-outline" type="button" data-go="promotions">진급 신청</button>' +
        (s.status === "vacation" && myActiveLeave
          ? '<button class="btn btn-sm btn-ok" type="button" data-release-self="' + myActiveLeave.id + '" data-period="' + esc(myActiveLeave.start_date + (myActiveLeave.end_date ? " ~ " + myActiveLeave.end_date : "")) + '">복귀(휴가 해제)</button>'
          : "") +
        "</div></div>";
      root.innerHTML = html;
      runCountUps(root);

      // 진급 / 휴가 / 전입 / 포인트 최근 기록
      function listBlock(title, items, renderFn, emptyMsg) {
        var body = items && items.length ? items.map(renderFn).join("") : '<div class="small muted">' + esc(emptyMsg) + "</div>";
        return '<div class="card card-tight" style="margin-bottom: 12px;"><div class="card-head" style="margin-bottom: 6px;"><h3 style="font-size: 1rem;">' + esc(title) + "</h3></div>" + body + "</div>";
      }
      html += '<div class="grid-2">';
      html += listBlock("진급 기록", s.promotions, function (x) {
        return '<div class="row small" style="justify-content: space-between; padding: 4px 0; border-bottom: 1px dashed var(--line-2);"><span>' +
          esc(x.from_rank) + " → " + esc(x.to_rank) + " (" + x.steps + "단계) · " + esc(x.period_id) + "</span>" + A.statusChip(x.status) + "</div>";
      }, "진급 기록이 없습니다.");
      html += listBlock("휴가 · 전출 기록", s.leaves, function (x) {
        return '<div class="row small" style="justify-content: space-between; padding: 4px 0; border-bottom: 1px dashed var(--line-2);"><span>' +
          esc(x.type) + " · " + esc(x.start_date) + (x.end_date ? " ~ " + esc(x.end_date) : "") + "</span>" + A.statusChip(x.status, "leave") + "</div>";
      }, "휴가·전출 기록이 없습니다.");
      html += listBlock("전입 신청 기록", s.enlistments, function (x) {
        var er = enlistmentRoleLabels(x);
        var enlPath = [er.post, er.affil].filter(function (v) { return v && v !== "—"; }).join(" · ") || "부대";
        return '<div class="row small" style="justify-content: space-between; padding: 4px 0; border-bottom: 1px dashed var(--line-2);"><span>' +
          esc(enlPath) + (er.pos !== "—" ? " · " + esc(er.pos) : "") + (er.rank !== "—" ? " · " + esc(er.rank) : "") + "</span>" + A.statusChip(x.status) + "</div>";
      }, "전입 신청 기록이 없습니다.");
      html += listBlock("포인트 기록", s.points_ledger, function (x) {
        return '<div class="row small" style="justify-content: space-between; padding: 4px 0; border-bottom: 1px dashed var(--line-2);"><span>' +
          esc(x.reason) + " · " + esc(x.granted_by) + '</span><span class="' + (x.delta > 0 ? "delta-plus" : "delta-minus") + '">' + (x.delta > 0 ? "+" : "") + x.delta + "P</span></div>";
      }, "포인트 기록이 없습니다.");
      html += "</div>";
      root.innerHTML = html;
      Array.prototype.forEach.call(root.querySelectorAll("[data-go]"), function (btn) {
        btn.addEventListener("click", function () { switchTab(btn.getAttribute("data-go")); });
      });
      Array.prototype.forEach.call(root.querySelectorAll("[data-release-self]"), function (btn) {
        btn.addEventListener("click", function () {
          var period = btn.getAttribute("data-period") || "";
          if (!window.confirm("휴가" + (period ? " (" + period + ")" : "") + "를 해제하고 지금 복귀 처리하시겠습니까?")) return;
          btn.disabled = true;
          A.api("/api/hq/leaves/" + btn.getAttribute("data-release-self") + "/release", { method: "POST", body: { note: "본인 조기 복귀" } }).then(function () {
            if (Fx) Fx.stamp("복귀", "휴가 해제");
            A.toast("복귀 처리되었습니다. (휴가 해제)", "ok");
            loadMyInfo(); loadSummary();
            if (has("roster.view")) loadMembersCache(true).catch(function () {});
          }).catch(function (err) { btn.disabled = false; handleErr(err); });
        });
      });
    }).catch(function (err) {
      root.innerHTML = '<div class="error-box">' + esc(err.message) + "</div>";
    });
  }

  // ══════════════════════════════════════════════════════════════════
  // 행정결산
  // ══════════════════════════════════════════════════════════════════
  function loadSettlement() {
    var root = $("settlementContent");
    root.innerHTML = A.skeleton(4);
    A.api("/api/hq/settlement/current").then(function (data) {
      var st = data.settlement;
      var p = data.period;
      var t = p.totals;
      var sch = (st.settlements || []).map(function (s) {
        var stateChip = s.state === "passed" ? '<span class="chip chip-muted">완료</span>' : '<span class="chip chip-warn">예정</span>';
        return '<div class="row" style="justify-content: space-between; border-bottom: 1px dashed var(--line-2); padding: 8px 0;">' +
          "<div><strong>" + esc(s.label) + '</strong><div class="small muted">' + esc(A.settleDateLabel(s)) + " (" + esc(s.date) + ") · " + esc(s.at) + "</div></div>" + stateChip + "</div>";
      }).join("");

      var html = '<div class="grid-2">' +
        '<div class="card"><div class="card-head"><h3>이번 기간</h3><span class="chip chip-gold">' + esc(p.period_id) + "</span></div>" +
        '<dl class="kv">' +
        "<dt>기간</dt><dd>" + esc(p.start_kst) + " ~ " + esc(p.end_kst) + " (KST)</dd>" +
        "<dt>현재 단계</dt><dd>" + esc(st.phase_label) + "</dd>" +
        "<dt>기간 포인트 지급</dt><dd>" + A.fmtNumber(t.points_granted) + "P</dd>" +
        "<dt>진급 단계 사용</dt><dd>승인 " + t.steps_approved + "단계 · 대기 " + t.steps_pending + "단계</dd>" +
        "<dt>대기 진급 신청</dt><dd>" + t.pending_requests + "건</dd>" +
        "<dt>운영 규칙</dt><dd>포인트 일일 한도 없음 · 기간당 최대 2단계 진급 (19계급)</dd>" +
        "</dl></div>" +
        '<div class="card"><div class="card-head"><h3>이번 주 결산 일정</h3><span class="chip chip-gold">KST</span></div>' +
        sch +
        '<p class="small muted" style="margin-top: 10px;">행정결산 1차(진급)는 목요일 22:00, 2차는 일요일 22:00에 KST 기준으로 자동 계산됩니다.</p>' +
        "</div></div>";

      if (data.members && data.members.length) {
        html += '<div class="card-head" style="margin-top: 18px;"><h3>인원별 기간 현황</h3><span class="small muted">기간(' + esc(p.period_id) + ")당 최대 " + data.members[0].max_steps + "단계</span></div>" +
          '<div class="table-wrap"><table class="data"><thead><tr><th>인원</th><th>계급</th><th>직책</th><th>소속</th><th>상태</th><th class="num">기간 포인트</th><th class="num">승인</th><th class="num">대기</th><th class="num">사용 / 한도</th><th class="num">잔여</th><th class="num">대기 신청</th></tr></thead><tbody>' +
          data.members.map(function (m) {
            var use = "";
            for (var i = 0; i < m.max_steps; i++) use += i < m.steps_used ? "●" : "○";
            return "<tr><td><strong>" + esc(m.display_name) + "</strong>" + (m.server_tag ? ' <span class="small muted">[' + esc(m.server_tag) + "]</span>" : "") + "</td>" +
              "<td>" + rankLabel(m.rank) + "</td><td>" + A.positionChip({ name: m.position_name, scope: "etc" }) + "</td><td>" + esc(m.unit_name || "—") + "</td><td>" + A.statusChip(m.status, "member") + "</td>" +
              '<td class="num">' + A.fmtNumber(m.points_granted) + "P</td>" +
              '<td class="num">' + m.steps_approved + '</td><td class="num">' + m.steps_pending + "</td>" +
              '<td class="num"><span class="mono" style="letter-spacing: 2px;">' + use + "</span> " + m.steps_used + " / " + m.max_steps + "</td>" +
              '<td class="num">' + m.steps_remaining + '</td><td class="num">' + m.pending_requests + "</td></tr>";
          }).join("") + "</tbody></table></div>";
      } else {
        html += '<div class="callout callout-info" style="margin-top: 16px;">인원별 상세 현황은 <strong>인사과 이상</strong>만 볼 수 있습니다. <button class="btn btn-sm btn-outline" type="button" data-go="myinfo">내 정보 보기</button></div>';
      }
      root.innerHTML = html;
      var go = root.querySelector("[data-go]");
      if (go) go.addEventListener("click", function () { switchTab("myinfo"); });
    }).catch(function (err) {
      if (err.status === 401) return handleErr(err);
      root.innerHTML = '<div class="error-box">' + esc(err.message) + "</div>";
    });
  }

  // ══════════════════════════════════════════════════════════════════
  // 전입 심사 (enlistment.review 승인 권한자 전용 — 신청 폼 없이 들어온 신청 목록만)
  // ══════════════════════════════════════════════════════════════════
  var ENL_FILTERS = { all: "전체", pending: "대기", approved: "승인", rejected: "반려" };

  function loadEnlistments() {
    return A.api("/api/hq/enlistments").then(function (data) {
      state.enlistData = data;
      renderEnlistments();
    }).catch(function (err) {
      if ($("enlistTable")) $("enlistTable").innerHTML = '<tr><td colspan="11" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }

  function renderEnlistments() {
    var data = state.enlistData;
    var tbody = $("enlistTable");
    if (!data || !tbody) return;
    var items = data.items || [];
    var filter = state.enlistFilter || "all";
    Array.prototype.forEach.call(document.querySelectorAll("#enlFilterTabs [data-enl-filter]"), function (b) {
      var key = b.getAttribute("data-enl-filter");
      var countEl = b.querySelector("[data-enl-count]");
      if (countEl) countEl.textContent = key === "all" ? items.length : items.filter(function (x) { return x.status === key; }).length;
      var on = key === filter;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    var rows = filter === "all" ? items : items.filter(function (x) { return x.status === filter; });
    if ($("enlistListInfo")) {
      $("enlistListInfo").textContent = "전체 " + items.length + "건" +
        (filter !== "all" ? " · " + (ENL_FILTERS[filter] || filter) + " " + rows.length + "건" : "") +
        (data.can_review ? " · 소속 본부 승인권자만 승인/반려 가능" : " · 소속 본부 승인권자만 승인/반려 가능");
    }
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="11"><div class="empty enl-empty"><strong>' +
        (filter === "all" ? "아직 들어온 전입 신청이 없습니다." : (ENL_FILTERS[filter] || filter) + " 상태의 전입 신청이 없습니다.") +
        "</strong><span>신규 입대자가 Discord 로그인 직후 전입 신청 페이지에서 제출하면 이 목록에 바로 나타납니다.</span></div></td></tr>";
      return;
    }
    tbody.innerHTML = rows.map(function (x) {
      var actions = "";
      if (x.status === "pending") {
        if (x.can_review) {
          actions = '<div class="row-actions"><input type="text" data-note="' + x.id + '" placeholder="처리 메모(선택)">' +
            '<button class="btn btn-sm btn-ok" data-approve="' + x.id + '" data-name="' + esc(x.applicant_name) + '">승인</button>' +
            '<button class="btn btn-sm btn-danger" data-reject="' + x.id + '" data-name="' + esc(x.applicant_name) + '">반려</button></div>';
        } else {
          actions = '<span class="small muted"' + (x.approver_reason ? ' title="' + esc(x.approver_reason) + '"' : "") + '>소속 본부 대기</span>';
        }
      } else {
        actions = '<span class="small muted">' + esc(x.reviewed_by || "") + " · " + esc(x.reviewed_at_kst || "") + (x.review_note ? "<br>" + esc(x.review_note) : "") + "</span>";
      }
      var er = enlistmentRoleLabels(x);
      return "<tr data-row=\"" + x.id + "\"><td>" + x.id + "</td><td><strong>" + esc(x.applicant_name) + "</strong>" +
        (x.discord_handle ? '<div class="small muted">@' + esc(x.discord_handle) + "</div>" : "") + "</td>" +
        "<td>" + esc(er.post) + "</td>" +
        "<td>" + esc(er.affil) + "</td>" +
        "<td>" + esc(er.pos) + "</td>" +
        "<td>" + esc(er.rank) + "</td><td>" + esc(x.note || "—") + "</td>" +
        "<td>" + A.statusChip(x.status) + "</td>" +
        '<td><span class="chip approver-chip"' + (x.approver_reason ? ' title="' + esc(x.approver_reason) + '"' : "") + ">" + esc(x.approver_label || "—") + "</span></td>" +
        '<td class="small">' + esc(x.created_at_kst || A.fmtKST(x.created_at)) + "</td><td>" + actions + "</td></tr>";
    }).join("");
    bindEnlistActions(tbody);
  }

  (function bindEnlistFilter() {
    var box = $("enlFilterTabs");
    if (!box) return;
    box.addEventListener("click", function (ev) {
      var el = ev.target;
      var btn = null;
      while (el && el !== box) {
        if (el.getAttribute && el.getAttribute("data-enl-filter")) { btn = el; break; }
        el = el.parentNode;
      }
      if (!btn) return;
      state.enlistFilter = btn.getAttribute("data-enl-filter") || "all";
      if (state.enlistData) renderEnlistments();
    });
  })();

  function bindEnlistActions(tbody) {
    Array.prototype.forEach.call(tbody.querySelectorAll("[data-approve]"), function (btn) {
      btn.addEventListener("click", function () {
        var id = btn.getAttribute("data-approve");
        var noteEl = tbody.querySelector('[data-note="' + id + '"]');
        btn.disabled = true;
        A.api("/api/hq/enlistments/" + id + "/approve", { method: "POST", body: { note: noteEl ? noteEl.value : null } }).then(function (res) {
          if (Fx) Fx.stamp("승인", "전입 · " + res.member.display_name);
          A.toast("전입을 승인했습니다 — " + res.member.display_name + " (" + (res.member.position ? res.member.position.name : "") + ", " + (res.member.rank || "") + ")", "ok");
          loadEnlistments(); loadSummary();
          if (has("roster.view")) loadMembersCache(true).catch(function () {});
        }).catch(function (err) { btn.disabled = false; handleErr(err); });
      });
    });
    Array.prototype.forEach.call(tbody.querySelectorAll("[data-reject]"), function (btn) {
      btn.addEventListener("click", function () {
        var id = btn.getAttribute("data-reject");
        var name = btn.getAttribute("data-name") || "";
        var noteEl = tbody.querySelector('[data-note="' + id + '"]');
        btn.disabled = true;
        A.api("/api/hq/enlistments/" + id + "/reject", { method: "POST", body: { note: noteEl ? noteEl.value : null } }).then(function () {
          if (Fx) Fx.stamp("반려", "전입 · " + name, "reject");
          A.toast("전입 신청을 반려했습니다.", "ok");
          loadEnlistments(); loadSummary();
        }).catch(function (err) { btn.disabled = false; handleErr(err); });
      });
    });
  }

  // ══════════════════════════════════════════════════════════════════
  // 진급
  // ══════════════════════════════════════════════════════════════════
  function initPromotionsTab() {
    fillAllMemberSelects();
    syncPromoMember();
    loadPromotions();
  }
  function promoMemberObj() {
    var id = $("promoMember").value;
    var m = findMember(id);
    if (m) return m;
    var cands = candidateMembers();
    for (var i = 0; i < cands.length; i++) if (Number(cands[i].id) === Number(id)) return cands[i];
    return null;
  }
  function syncPromoMember() {
    var mb = promoMemberObj();
    var fromEl = $("promoFromBadge");
    if (!mb) { fromEl.innerHTML = '<span class="muted small">대상 인원을 선택하세요</span>'; $("promoTo").innerHTML = ""; updatePromoHint(); return; }
    fromEl.innerHTML = mb.rank ? rankLabel(mb.rank) : '<span class="chip chip-muted">계급 미부여</span>';
    fillPromoTo(mb.rank);
    updatePromoHint();
  }
  function fillPromoTo(currentRank) {
    var ladder = A.RANK_LADDER;
    var idx = ladder.indexOf(currentRank);
    var toSelect = $("promoTo");
    var keep = toSelect.value;
    if (idx < 0) { toSelect.innerHTML = '<option value="">계급 미부여 — 신청 불가</option>'; return; }
    var opts = ladder.slice(idx + 1, idx + 1 + 2);
    toSelect.innerHTML = opts.length
      ? opts.map(function (r) { return '<option value="' + r + '">' + r + " (" + (ladder.indexOf(r) - idx) + "단계)</option>"; }).join("")
      : '<option value="">최고 계급(대장) — 진급 불가</option>';
    if (keep && toSelect.querySelector('option[value="' + keep + '"]')) toSelect.value = keep;
  }
  function updatePromoHint() {
    var mb = promoMemberObj();
    var hint = $("promoHint");
    var btn = $("promoSubmit");
    if (!mb) { hint.textContent = ""; btn.disabled = true; return; }
    var pid = state.promoMeta ? state.promoMeta.period_id : "이번 기간";
    var maxSteps = state.promoMeta ? state.promoMeta.max_steps : 2;
    var used = mb.period_steps_used || 0;
    var remain = Math.max(0, maxSteps - used);
    var to = $("promoTo").value;
    var ladder = A.RANK_LADDER;
    var steps = (to && mb.rank) ? ladder.indexOf(to) - ladder.indexOf(mb.rank) : 0;
    var msg = "기간(" + pid + ") 사용 " + used + " / " + maxSteps + "단계 · 잔여 " + remain + "단계 · 19계급 사다리 기준";
    if (!mb.rank) msg += " — 계급이 부여되지 않아 신청할 수 없습니다.";
    else if (!to) msg += " — 진급 가능한 상위 계급이 없습니다.";
    else if (steps > remain) msg += " — 요청 " + steps + "단계는 기간 한도를 초과합니다.";
    hint.textContent = msg;
    btn.disabled = !to || steps <= 0 || steps > remain;
  }
  on("promoMember", "change", syncPromoMember);
  on("promoTo", "change", updatePromoHint);

  function loadPromotions() {
    A.api("/api/hq/promotions").then(function (data) {
      state.promoMeta = { period_id: data.period_id, max_steps: data.max_steps };
      $("promoListInfo").textContent = "이번 기간 " + data.period_id + " · 기간당 최대 " + data.max_steps + "단계 · 19계급 (이병 ~ 대장)";
      var tbody = $("promoTable");
      if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="10" class="muted">진급 신청 기록이 없습니다.</td></tr>';
      } else {
        tbody.innerHTML = data.items.map(function (x) {
          var actions = "";
          if (x.status === "pending" || x.status === "recommended") {
            var parts = [];
            if (x.status === "pending" && has("promotion.review")) {
              parts.push('<input type="text" data-note="' + x.id + '" placeholder="검토 메모"><button class="btn btn-sm btn-primary" data-recommend="' + x.id + '" data-name="' + esc(x.member_name) + '" data-to="' + esc(x.to_rank) + '">추천</button>');
            }
            if (has("promotion.approve")) {
              parts.push('<input type="text" data-note-ap="' + x.id + '" placeholder="처리 메모(선택)"><button class="btn btn-sm btn-ok" data-approve="' + x.id + '" data-name="' + esc(x.member_name) + '" data-to="' + esc(x.to_rank) + '">최종 승인</button><button class="btn btn-sm btn-danger" data-reject="' + x.id + '" data-name="' + esc(x.member_name) + '">반려</button>');
            }
            if (!parts.length) {
              if (x.status === "pending") parts.push('<span class="small muted">검토 중</span>');
              if (x.status === "recommended") parts.push('<span class="small muted">최종 승인 대기</span>');
            }
            actions = '<div class="row-actions">' + parts.join("") + "</div>";
          } else {
            actions = '<span class="small muted">' + esc(x.reviewed_by || "") + " · " + esc(x.reviewed_at_kst || "") + (x.review_note ? "<br>" + esc(x.review_note) : "") + "</span>";
          }
          var reco = x.recommended_by
            ? '<span class="small">' + esc(x.recommended_by) + '<br><span class="muted">' + esc(x.recommended_at_kst || "") + "</span>" + (x.recommend_note ? "<br>" + esc(x.recommend_note) : "") + "</span>"
            : '<span class="small muted">—</span>';
          return "<tr><td>" + x.id + "</td><td><strong>" + esc(x.member_name) + "</strong></td>" +
            "<td>" + esc(x.from_rank) + " → <strong>" + esc(x.to_rank) + "</strong></td>" +
            '<td class="num">' + x.steps + "</td><td>" + esc(x.period_id) + "</td><td>" + esc(x.reason || "—") + "</td>" +
            "<td>" + A.statusChip(x.status) + '</td><td class="small">' + esc(x.requested_by) + "<br>" + esc(x.created_at_kst || A.fmtKST(x.created_at)) + "</td>" +
            "<td>" + reco + "</td><td>" + actions + "</td></tr>";
        }).join("");
        bindPromoActions(tbody);
      }
      syncPromoMember();
    }).catch(function (err) {
      $("promoTable").innerHTML = '<tr><td colspan="10" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }
  function bindPromoActions(tbody) {
    Array.prototype.forEach.call(tbody.querySelectorAll("[data-recommend]"), function (btn) {
      btn.addEventListener("click", function () {
        var id = btn.getAttribute("data-recommend");
        var noteEl = tbody.querySelector('[data-note="' + id + '"]');
        btn.disabled = true;
        A.api("/api/hq/promotions/" + id + "/recommend", { method: "POST", body: { note: noteEl ? noteEl.value : null } }).then(function () {
          if (Fx) Fx.stamp("추천", "진급 · " + btn.getAttribute("data-name"));
          A.toast("진급 신청을 인사과 추천으로 넘겼습니다. 대대장 최종 승인을 기다립니다.", "ok");
          loadPromotions(); loadSummary();
        }).catch(function (err) { btn.disabled = false; handleErr(err); });
      });
    });
    Array.prototype.forEach.call(tbody.querySelectorAll("[data-approve]"), function (btn) {
      btn.addEventListener("click", function () {
        var id = btn.getAttribute("data-approve");
        var noteEl = tbody.querySelector('[data-note-ap="' + id + '"]');
        btn.disabled = true;
        A.api("/api/hq/promotions/" + id + "/approve", { method: "POST", body: { note: noteEl ? noteEl.value : null } }).then(function () {
          if (Fx) Fx.stamp("승인", "진급 · " + btn.getAttribute("data-name") + " → " + btn.getAttribute("data-to"));
          A.toast("진급을 최종 승인했습니다.", "ok");
          loadPromotions(); loadSummary();
          if (has("roster.view")) loadMembersCache(true).catch(function () {});
          ensureSelf(true).catch(function () {});
        }).catch(function (err) { btn.disabled = false; handleErr(err); });
      });
    });
    Array.prototype.forEach.call(tbody.querySelectorAll("[data-reject]"), function (btn) {
      btn.addEventListener("click", function () {
        var id = btn.getAttribute("data-reject");
        var noteEl = tbody.querySelector('[data-note-ap="' + id + '"]') || tbody.querySelector('[data-note="' + id + '"]');
        btn.disabled = true;
        A.api("/api/hq/promotions/" + id + "/reject", { method: "POST", body: { note: noteEl ? noteEl.value : null } }).then(function () {
          if (Fx) Fx.stamp("반려", "진급 · " + btn.getAttribute("data-name"), "reject");
          A.toast("진급 신청을 반려했습니다.", "ok");
          loadPromotions(); loadSummary();
        }).catch(function (err) { btn.disabled = false; handleErr(err); });
      });
    });
  }
  on("promoForm", "submit", function (ev) {
    ev.preventDefault();
    var mb = promoMemberObj();
    if (!mb) return A.toast("대상 인원을 선택하세요.", "error");
    var payload = {
      member_id: Number(mb.id),
      to_rank: $("promoTo").value,
      reason: $("promoReason").value.trim() || null
    };
    if (!payload.to_rank) return A.toast("진급 후 계급을 선택하세요.", "error");
    var btn = $("promoSubmit");
    btn.disabled = true;
    A.api("/api/hq/promotions", { method: "POST", body: payload }).then(function (data) {
      A.toast("진급 신청을 접수했습니다. (" + data.promotion.from_rank + " → " + data.promotion.to_rank + ", " + data.promotion.steps + "단계)", "ok");
      $("promoReason").value = "";
      loadPromotions(); loadSummary();
      ensureSelf(true).catch(function () {});
      if (has("roster.view")) loadMembersCache(true).catch(function () {});
    }).catch(function (err) {
      handleErr(err);
      updatePromoHint();
    });
  });

  // ══════════════════════════════════════════════════════════════════
  // 휴가 · 전출
  // ══════════════════════════════════════════════════════════════════
  function initLeavesTab() {
    fillAllMemberSelects();
    $("leaveScopeChip").textContent = has("roster.view") ? "인원 선택 가능" : "본인 신청";
    if (!$("leaveStart").value) {
      $("leaveStart").value = todayKST();
      $("leaveEnd").value = todayKST();
    }
    $("leaveMember").disabled = !has("roster.view");
    syncLeaveType();
    loadLeaves();
  }
  function syncLeaveType() {
    var isTransfer = $("leaveType").value === "전출";
    $("leaveEnd").disabled = isTransfer;
    if (isTransfer) $("leaveEnd").value = "";
    else if (!$("leaveEnd").value) $("leaveEnd").value = $("leaveStart").value || todayKST();
  }
  on("leaveType", "change", syncLeaveType);

  function loadLeaves() {
    A.api("/api/hq/leaves").then(function (data) {
      state.leaveMeta = { can_approve_leave: data.can_approve_leave, can_approve_transfer: data.can_approve_transfer };
      var tbody = $("leaveTable");
      if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="8" class="muted">휴가·전출 신청 기록이 없습니다.</td></tr>';
        return;
      }
      tbody.innerHTML = data.items.map(function (x) {
        var period = esc(x.start_date) + (x.end_date ? " ~ " + esc(x.end_date) : "");
        var actions = "";
        if (x.status === "pending") {
          var can = x.type === "휴가" ? data.can_approve_leave : data.can_approve_transfer;
          if (can) {
            actions = '<div class="row-actions"><input type="text" data-note="' + x.id + '" placeholder="처리 메모(선택)">' +
              '<button class="btn btn-sm btn-ok" data-approve="' + x.id + '" data-type="' + esc(x.type) + '" data-name="' + esc(x.member_name) + '">승인</button>' +
              '<button class="btn btn-sm btn-danger" data-reject="' + x.id + '" data-type="' + esc(x.type) + '" data-name="' + esc(x.member_name) + '">반려</button></div>';
          } else {
            actions = '<span class="small muted">검토 중</span>';
          }
        } else {
          actions = '<span class="small muted">' + esc(x.reviewed_by || "") + " · " + esc(x.reviewed_at_kst || "") + (x.review_note ? "<br>" + esc(x.review_note) : "") + "</span>";
          var isOwnLeave = data.self_member_id && Number(x.member_id) === Number(data.self_member_id);
          if (x.status === "approved" && x.type === "휴가" && (data.can_approve_leave || isOwnLeave)) {
            var isSelfOnly = isOwnLeave && !data.can_approve_leave;
            actions += '<div class="row-actions"><button class="btn btn-sm btn-ok" data-release="' + x.id + '" data-name="' + esc(x.member_name) + '" data-period="' + period + '" data-self="' + (isSelfOnly ? "1" : "0") + '">' + (isSelfOnly ? "복귀(휴가 해제)" : "휴가 해제") + "</button></div>";
          }
        }
        var typeChip = x.type === "휴가" ? '<span class="chip chip-info">휴가</span>' : '<span class="chip chip-muted">전출</span>';
        return "<tr><td>" + x.id + "</td><td><strong>" + esc(x.member_name) + "</strong></td><td>" + typeChip + '</td><td class="nowrap">' + period + "</td>" +
          "<td>" + esc(x.reason || "—") + "</td><td>" + A.statusChip(x.status, "leave") + '</td><td class="small">' + esc(x.requested_by) + "<br>" + esc(x.created_at_kst || A.fmtKST(x.created_at)) + "</td><td>" + actions + "</td></tr>";
      }).join("");
      bindLeaveActions(tbody);
    }).catch(function (err) {
      $("leaveTable").innerHTML = '<tr><td colspan="8" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }
  function bindLeaveActions(tbody) {
    Array.prototype.forEach.call(tbody.querySelectorAll("[data-approve]"), function (btn) {
      btn.addEventListener("click", function () {
        var id = btn.getAttribute("data-approve");
        var noteEl = tbody.querySelector('[data-note="' + id + '"]');
        btn.disabled = true;
        A.api("/api/hq/leaves/" + id + "/approve", { method: "POST", body: { note: noteEl ? noteEl.value : null } }).then(function () {
          if (Fx) Fx.stamp("승인", (btn.getAttribute("data-type") || "휴가") + " · " + btn.getAttribute("data-name"));
          A.toast((btn.getAttribute("data-type") || "휴가") + " 신청을 승인했습니다.", "ok");
          loadLeaves(); loadSummary();
          if (has("roster.view")) loadMembersCache(true).catch(function () {});
        }).catch(function (err) { btn.disabled = false; handleErr(err); });
      });
    });
    Array.prototype.forEach.call(tbody.querySelectorAll("[data-reject]"), function (btn) {
      btn.addEventListener("click", function () {
        var id = btn.getAttribute("data-reject");
        var noteEl = tbody.querySelector('[data-note="' + id + '"]');
        btn.disabled = true;
        A.api("/api/hq/leaves/" + id + "/reject", { method: "POST", body: { note: noteEl ? noteEl.value : null } }).then(function () {
          if (Fx) Fx.stamp("반려", (btn.getAttribute("data-type") || "휴가") + " · " + btn.getAttribute("data-name"), "reject");
          A.toast("신청을 반려했습니다.", "ok");
          loadLeaves(); loadSummary();
        }).catch(function (err) { btn.disabled = false; handleErr(err); });
      });
    });
    Array.prototype.forEach.call(tbody.querySelectorAll("[data-release]"), function (btn) {
      btn.addEventListener("click", function () {
        var id = btn.getAttribute("data-release");
        var nm = btn.getAttribute("data-name") || "";
        var period = btn.getAttribute("data-period") || "";
        if (!window.confirm(nm + " 님의 휴가" + (period ? " (" + period + ")" : "") + "를 해제하고 복귀 처리하시겠습니까?")) return;
        btn.disabled = true;
        A.api("/api/hq/leaves/" + id + "/release", { method: "POST", body: { note: btn.getAttribute("data-self") === "1" ? "본인 조기 복귀" : null } }).then(function () {
          if (Fx) Fx.stamp("복귀", "휴가 해제 · " + nm);
          A.toast("휴가를 해제했습니다. (복귀 처리)", "ok");
          loadLeaves(); loadSummary();
          if (has("roster.view")) loadMembersCache(true).catch(function () {});
          else ensureSelf(true).catch(function () {});
        }).catch(function (err) { btn.disabled = false; handleErr(err); });
      });
    });
  }
  on("leaveForm", "submit", function (ev) {
    ev.preventDefault();
    var type = $("leaveType").value;
    var payload = {
      member_id: Number($("leaveMember").value) || null,
      type: type,
      start_date: $("leaveStart").value,
      end_date: type === "휴가" ? $("leaveEnd").value : null,
      reason: $("leaveReason").value.trim() || null
    };
    if (!payload.member_id) return A.toast("대상 인원을 선택하세요.", "error");
    if (!payload.start_date) return A.toast("시작일을 입력하세요.", "error");
    if (type === "휴가" && !payload.end_date) return A.toast("휴가 종료일을 입력하세요.", "error");
    var btn = $("leaveSubmit");
    btn.disabled = true;
    A.api("/api/hq/leaves", { method: "POST", body: payload }).then(function () {
      btn.disabled = false;
      A.toast("휴가·전출 신청을 접수했습니다.", "ok");
      $("leaveReason").value = "";
      loadLeaves(); loadSummary();
    }).catch(function (err) { btn.disabled = false; handleErr(err); });
  });

  // ══════════════════════════════════════════════════════════════════
  // 인원·보직
  // ══════════════════════════════════════════════════════════════════
  function renderMembersTable() {
    var tbody = $("membersTable");
    if (!tbody) return;
    var q = ($("memberSearch").value || "").trim().toLowerCase();
    var st = $("memberStatusFilter").value;
    var unitId = $("memberUnitFilter").value;
    var rows = (state.members || []).filter(function (m) {
      if (st && m.status !== st) return false;
      if (unitId) {
        var chainIds = (m.unit_chain || []).map(function (u) { return String(u.id); });
        if (chainIds.indexOf(String(unitId)) < 0) return false;
      }
      if (!q) return true;
      var hay = [m.display_name, m.server_nickname, m.server_tag, m.verification_nickname, m.discord_handle, m.rank,
        m.position ? m.position.name : "", m.unit ? m.unit.name : ""]
        .concat((m.unit_chain || []).map(function (u) { return u.name; }))
        .join(" ").toLowerCase();
      return hay.indexOf(q) >= 0;
    });
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="muted">조건에 맞는 인원이 없습니다.</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map(function (m) {
      var pts = m.points ? '<td class="num">' + A.fmtNumber(m.points.total) + "P</td>" : '<td class="num muted">—</td>';
      var rl = memberRoleLabels(m);
      return "<tr>" +
        '<td><button type="button" class="btn btn-sm btn-outline" data-member-open="' + m.id + '"><strong>' + esc(m.display_name) + "</strong></button>" +
        (m.server_tag ? ' <span class="chip chip-navy">' + esc(m.server_tag) + "</span>" : "") + "</td>" +
        "<td>" + esc(rl.post) + "</td>" +
        '<td class="small">' + esc(rl.affil) + "</td>" +
        "<td>" + A.positionChip(m.position) + "</td>" +
        "<td>" + rankLabel(m.rank) + "</td>" +
        "<td>" + A.statusChip(m.status, "member") + "</td>" + pts +
        '<td class="num">' + (m.period_steps_used || 0) + " / 2</td>" +
        '<td class="nowrap small">' + esc(m.joined_at || "미확인") + "</td></tr>";
    }).join("");
    Array.prototype.forEach.call(tbody.querySelectorAll("[data-member-open]"), function (btn) {
      btn.addEventListener("click", function () { openMemberModal(btn.getAttribute("data-member-open")); });
    });
  }

  function openMemberModal(memberId) {
    var modal = $("memberModal");
    var body = $("memberModalBody");
    modal.classList.remove("is-closing");
    modal.hidden = false;
    document.body.style.overflow = "hidden";
    body.innerHTML = '<div class="empty"><strong>불러오는 중…</strong></div>';
    Promise.all([A.api("/api/hq/members/" + memberId), loadMeta()]).then(function (res) {
      renderMemberModal(res[0].member, res[1]);
    }).catch(function (err) {
      body.innerHTML = '<div class="error-box">' + esc(err.message) + "</div>";
    });
  }
  function closeMemberModal() {
    var mm = $("memberModal");
    if (!mm || mm.hidden) return;
    var close = function () { document.body.style.overflow = ""; };
    if (Fx && Fx.hideOverlay) Fx.hideOverlay(mm, close);
    else { mm.hidden = true; close(); }
  }
  on("memberModalClose", "click", closeMemberModal);
  on("memberModal", "click", function (ev) { if (ev.target === $("memberModal")) closeMemberModal(); });
  document.addEventListener("keydown", function (ev) { var mm = $("memberModal"); if (ev.key === "Escape" && mm && !mm.hidden) closeMemberModal(); });

  function assignmentOptions(meta) {
    var tier = me.effective_tier || me.tier;
    var positions = meta.positions.slice();
    var units = meta.units.filter(function (u) { return u.kind !== "root"; });
    if (tier === "company_cmd") {
      positions = positions.filter(function (p) { return p.scope === "company" || p.scope === "any"; });
      units = units.filter(function (u) { return u.kind === "company"; });
    } else if (tier === "battalion_cmd") {
      positions = positions.filter(function (p) { return p.scope !== "division" && p.scope !== "corps" && p.scope !== "hq"; });
    }
    return { positions: positions, units: units };
  }

  function renderMemberModal(m, meta) {
    $("memberModalTitle").innerHTML = esc(m.display_name) + (m.server_tag ? ' <span class="chip chip-navy">' + esc(m.server_tag) + "</span>" : "") + " " + A.statusChip(m.status, "member");
    var mRole = memberRoleLabels(m);
    var html = "";

    // 요약 — 보직 · 소속 · 직책 · 계급 4단 표시
    html += '<div class="card card-tight" style="margin-bottom: 14px;">' +
      '<dl class="kv" style="margin-bottom: 4px;">' +
      "<dt>보직</dt><dd>" + esc(mRole.post) + "</dd>" +
      "<dt>소속</dt><dd>" + esc(mRole.affil) + "</dd>" +
      "<dt>직책</dt><dd>" + A.positionChip(m.position) + "</dd>" +
      "<dt>계급</dt><dd>" + rankLabel(m.rank) + "</dd></dl>" +
      '<div class="stat-grid cols-3" style="margin-top: 12px;">' +
      (m.points
        ? '<div class="stat"><div class="stat-label">보유 포인트</div><div class="stat-value">' + A.fmtNumber(m.points.total) + '<small>P</small></div><div class="stat-sub">누적 합계</div></div>' +
          (m.points.daily_limit
            ? '<div class="stat accent-ok"><div class="stat-label">오늘 지급</div><div class="stat-value">' + m.points.today_granted + "<small>/ " + m.points.daily_limit + 'P</small></div><div class="meter"><span style="width:' + Math.min(100, Math.round(m.points.today_granted / m.points.daily_limit * 100)) + '%"></span></div></div>'
            : '<div class="stat accent-ok"><div class="stat-label">오늘 지급</div><div class="stat-value">' + m.points.today_granted + '<small>P</small></div><div class="stat-sub">일일 한도 없음</div></div>')
        : '<div class="stat"><div class="stat-label">포인트</div><div class="stat-value">—</div></div>') +
      '<div class="stat accent-navy"><div class="stat-label">이번 기간 진급 단계</div><div class="stat-value">' + m.period.steps_used + "<small>/ " + m.period.max_steps + '단계</small></div><div class="stat-sub">' + esc(m.period.period_id) + "</div></div>" +
      "</div></div>";

    if (m.active_ban) {
      html += '<div class="callout callout-danger" style="margin-bottom: 14px;"><strong>제명 중</strong> — ' + esc(m.active_ban.reason) +
        (m.active_ban.detail ? " · " + esc(m.active_ban.detail) : "") + " (" + esc(A.fmtKST(m.active_ban.banned_at)) + ", " + esc(m.active_ban.banned_by) + ")</div>";
    }

    // 기본 정보 (명부 수정: 인사과·총관리자)
    html += '<div class="card card-tight" style="margin-bottom: 14px;"><h3 style="font-size: 1rem;">기본 정보</h3>';
    if (has("member.edit")) {
      var rankOpts = '<option value="">계급 미부여</option>' + A.RANK_LADDER.map(function (r) {
        return '<option value="' + esc(r) + '"' + (m.rank === r ? " selected" : "") + ">" + esc(r) + "</option>";
      }).join("");
      html += '<form id="memberEditForm" class="form-grid cols-3" autocomplete="off">' +
        '<div class="field"><label for="meFieldDisplay">표시명</label><input type="text" id="meFieldDisplay" maxlength="80" value="' + esc(m.display_name || "") + '"></div>' +
        '<div class="field"><label for="meFieldTag">서버 태그</label><input type="text" id="meFieldTag" maxlength="40" value="' + esc(m.server_tag || "") + '"></div>' +
        '<div class="field"><label for="meFieldHandle">디스코드 핸들</label><input type="text" id="meFieldHandle" maxlength="60" value="' + esc(m.discord_handle || "") + '"></div>' +
        '<div class="field"><label for="meFieldDiscordId">디스코드 사용자 ID</label><input type="text" id="meFieldDiscordId" maxlength="40" value="' + esc(m.discord_id || "") + '"></div>' +
        '<div class="field"><label for="meFieldVerif">인증 닉네임</label><input type="text" id="meFieldVerif" maxlength="60" value="' + esc(m.verification_nickname || "") + '"></div>' +
        '<div class="field"><label for="meFieldEvidence">인증 증거</label><input type="text" id="meFieldEvidence" maxlength="60" value="' + esc(m.verification_evidence || "") + '"></div>' +
        '<div class="field"><label for="meFieldJoined">전입 시각</label><input type="text" id="meFieldJoined" maxlength="40" value="' + esc(m.joined_at || "") + '" placeholder="2026-12-27 16:23"></div>' +
        '<div class="field"><label for="meFieldRank">계급 (19계급)</label><select id="meFieldRank">' + rankOpts + "</select></div>" +
        '<div class="field"><label for="meFieldNote">메모</label><input type="text" id="meFieldNote" maxlength="200" value="' + esc(m.note || "") + '"></div>' +
        '<div class="full row" style="justify-content: space-between;"><span class="small muted">수정 이력은 감사 로그에 기록됩니다. (인사과 이상)</span><button class="btn btn-primary btn-sm" type="submit">기본 정보 저장</button></div>' +
        "</form>";
    } else {
      html += '<dl class="kv">' +
        "<dt>서버 표시명</dt><dd>" + esc(m.server_nickname || "—") + "</dd>" +
        "<dt>디스코드 핸들</dt><dd>" + esc(m.discord_handle || "—") + "</dd>" +
        "<dt>인증 닉네임</dt><dd>" + esc(m.verification_nickname || "미확인") + (m.verification_evidence ? " (증거: " + esc(m.verification_evidence) + ")" : "") + "</dd>" +
        "<dt>전입 시각</dt><dd>" + esc(m.joined_at || "미확인") + "</dd>" +
        "<dt>계급</dt><dd>" + esc(m.rank || "미부여") + "</dd>" +
        "<dt>메모</dt><dd>" + esc(m.note || "—") + "</dd></dl>";
    }
    html += "</div>";

    // 보직·소속·직책·계급 변경 (중대장 이상)
    var assignGroups = null;
    if (has("member.position.edit")) {
      var ao = assignmentOptions(meta);
      var unitById = {};
      meta.units.forEach(function (u) { unitById[u.id] = u; });
      function topOfUnit(uid) {
        var cur = unitById[uid], guard = 0;
        while (cur && cur.parent_id !== null && unitById[cur.parent_id] && unitById[cur.parent_id].kind !== "root" && guard < 12) {
          cur = unitById[cur.parent_id]; guard++;
        }
        return cur;
      }
      var topGroups = {};
      ao.units.forEach(function (u) {
        var t = topOfUnit(u.id) || u;
        if (!topGroups[t.id]) topGroups[t.id] = { unit: t, units: [] };
        topGroups[t.id].units.push(u);
      });
      assignGroups = Object.keys(topGroups).map(function (k) { return topGroups[k]; })
        .sort(function (a, b) { return (a.unit.sort_order || 0) - (b.unit.sort_order || 0); });
      var chainNoRoot = (m.unit_chain || []).filter(function (u) { return u.kind !== "root"; });
      var curTopId = chainNoRoot.length ? chainNoRoot[0].id : (assignGroups.length ? assignGroups[0].unit.id : "");
      var curUnitId = m.unit ? m.unit.id : "";
      function groupOf(topId) {
        var found = null;
        assignGroups.forEach(function (x) { if (String(x.unit.id) === String(topId)) found = x; });
        return found;
      }
      function unitOptionsFor(topId) {
        var g = groupOf(topId);
        var list = g ? g.units : [];
        return '<option value="">소속 선택</option>' + list.map(function (u) {
          var label = (g && u.id === g.unit.id) ? "본부" : u.name;
          return '<option value="' + u.id + '"' + (String(u.id) === String(curUnitId) ? " selected" : "") + ">" + esc(label) + " (" + esc(u.kind_label) + ")</option>";
        }).join("");
      }
      var topOpts = assignGroups.map(function (x) {
        return '<option value="' + x.unit.id + '"' + (String(x.unit.id) === String(curTopId) ? " selected" : "") + ">" + esc(x.unit.name) + "</option>";
      }).join("");
      var posOpts = '<option value="">직책 선택</option>' + ao.positions.map(function (p) {
        return '<option value="' + p.id + '"' + (m.position && m.position.id === p.id ? " selected" : "") + ">" + esc(p.name) + "</option>";
      }).join("");
      var effCmdTier = me.effective_tier || me.tier;
      var scopeNote = effCmdTier === "company_cmd" ? "중대장은 중대급 직책/소속만 변경할 수 있습니다." :
        effCmdTier === "battalion_cmd" ? "대대장은 사단·군사경찰단·최고지휘부 직책을 제외한 모든 직책(중대장 임명 포함)을 변경할 수 있습니다." :
        "총관리자는 모든 보직·소속·직책을 변경할 수 있습니다.";
      html += '<div class="card card-tight" style="margin-bottom: 14px;"><h3 style="font-size: 1rem;">보직 · 소속 · 직책 변경</h3>' +
        '<form id="memberAssignForm" class="form-grid cols-3" autocomplete="off">' +
        '<div class="field"><label for="meFieldTop">보직 (최상위 부대)</label><select id="meFieldTop">' + topOpts + "</select></div>" +
        '<div class="field"><label for="meFieldUnit">소속</label><select id="meFieldUnit">' + unitOptionsFor(curTopId) + "</select></div>" +
        '<div class="field"><label for="meFieldPosition">직책</label><select id="meFieldPosition">' + posOpts + "</select></div>" +
        '<div class="field"><label>계급</label><div style="min-height: 44px; display: flex; align-items: center;">' + rankLabel(m.rank) +
          '<span class="small muted" style="margin-left: 8px;">' + (has("member.edit") ? "기본 정보에서 변경" : "계급 변경은 인사과 이상") + "</span></div></div>" +
        '<div class="full btn-row"><button class="btn btn-primary btn-sm" type="submit">보직 · 소속 · 직책 저장</button>' +
        '<span class="small muted">' + esc(scopeNote) + "</span></div>" +
        "</form></div>";
    }

    // 최근 기록
    html += '<div class="card card-tight"><h3 style="font-size: 1rem;">최근 기록</h3>';
    if (m.points_ledger && m.points_ledger.length) {
      html += '<div class="small muted" style="margin: 6px 0 4px;">포인트</div><div class="table-wrap"><table class="data" style="min-width: 420px;"><thead><tr><th>#</th><th class="num">증감</th><th>사유</th><th>처리자</th><th>시각</th></tr></thead><tbody>' +
        m.points_ledger.map(function (x) {
          return "<tr><td>" + x.id + '</td><td class="num"><span class="' + (x.delta > 0 ? "delta-plus" : "delta-minus") + '">' + (x.delta > 0 ? "+" : "") + x.delta + "P</span></td><td>" + esc(x.reason) + "</td><td>" + esc(x.granted_by) + '</td><td class="nowrap small">' + esc(x.created_at_kst || A.fmtKST(x.created_at)) + "</td></tr>";
        }).join("") + "</tbody></table></div>";
    }
    html += '<div class="small muted" style="margin: 12px 0 4px;">진급</div>';
    html += m.promotions && m.promotions.length
      ? m.promotions.map(function (x) {
          return '<div class="row small" style="justify-content: space-between; padding: 4px 0; border-bottom: 1px dashed var(--line-2);"><span>' + esc(x.from_rank) + " → " + esc(x.to_rank) + " (" + x.steps + "단계) · " + esc(x.period_id) + " · " + esc(x.requested_by) + "</span>" + A.statusChip(x.status) + "</div>";
        }).join("")
      : '<div class="small muted">진급 기록이 없습니다.</div>';
    html += '<div class="small muted" style="margin: 12px 0 4px;">휴가 · 전출</div>';
    html += m.leaves && m.leaves.length
      ? m.leaves.map(function (x) {
          return '<div class="row small" style="justify-content: space-between; padding: 4px 0; border-bottom: 1px dashed var(--line-2);"><span>' + esc(x.type) + " · " + esc(x.start_date) + (x.end_date ? " ~ " + esc(x.end_date) : "") + " · " + esc(x.requested_by) + "</span>" + A.statusChip(x.status, "leave") + "</div>";
        }).join("")
      : '<div class="small muted">휴가·전출 기록이 없습니다.</div>';
    if (m.recommendations && m.recommendations.length) {
      html += '<div class="small muted" style="margin: 12px 0 4px;">상벌 추천</div>' + m.recommendations.map(function (x) {
        return '<div class="row small" style="justify-content: space-between; padding: 4px 0; border-bottom: 1px dashed var(--line-2);"><span>' + esc(x.kind) + " · " + esc(x.reason) + " · " + esc(x.recommended_by) + "</span>" + A.statusChip(x.status) + "</div>";
      }).join("");
    }
    if (m.enlistments && m.enlistments.length) {
      html += '<div class="small muted" style="margin: 12px 0 4px;">전입</div>' + m.enlistments.map(function (x) {
        return '<div class="row small" style="justify-content: space-between; padding: 4px 0; border-bottom: 1px dashed var(--line-2);"><span>#' + x.id + " " + esc(x.desired_unit_path || x.desired_unit_name || "") + " · " + esc(x.desired_position_name || "") + " · " + esc(x.desired_rank || "") + "</span>" + A.statusChip(x.status) + "</div>";
      }).join("");
    }
    html += "</div>";

    $("memberModalBody").innerHTML = html;

    if (has("member.edit")) {
      var editForm = $("memberEditForm");
      editForm.addEventListener("submit", function (ev) {
        ev.preventDefault();
        var payload = {
          display_name: $("meFieldDisplay").value.trim(),
          server_tag: $("meFieldTag").value.trim() || null,
          discord_handle: $("meFieldHandle").value.trim() || null,
          discord_id: $("meFieldDiscordId").value.trim() || null,
          verification_nickname: $("meFieldVerif").value.trim() || null,
          verification_evidence: $("meFieldEvidence").value.trim() || null,
          joined_at: $("meFieldJoined").value.trim() || null,
          note: $("meFieldNote").value.trim() || null,
          rank: $("meFieldRank").value || null
        };
        if (!payload.display_name) return A.toast("표시명을 입력하세요.", "error");
        A.api("/api/hq/members/" + m.id, { method: "PATCH", body: payload }).then(function () {
          A.toast("인원 정보를 저장했습니다.", "ok");
          loadMembersCache(true).then(renderMembersTable).catch(function () {});
          openMemberModal(m.id);
        }).catch(handleErr);
      });
    }
    if (has("member.position.edit")) {
      var assignForm = $("memberAssignForm");
      var topSel = $("meFieldTop");
      var unitSel = $("meFieldUnit");
      var roleGroups = assignGroups || [];
      if (topSel && unitSel) {
        topSel.addEventListener("change", function () {
          var g = null;
          roleGroups.forEach(function (x) { if (String(x.unit.id) === String(topSel.value)) g = x; });
          var list = g ? g.units : [];
          unitSel.innerHTML = '<option value="">소속 선택</option>' + list.map(function (u) {
            var label = (g && u.id === g.unit.id) ? "본부" : u.name;
            return '<option value="' + u.id + '">' + esc(label) + " (" + esc(u.kind_label) + ")</option>";
          }).join("");
        });
      }
      assignForm.addEventListener("submit", function (ev) {
        ev.preventDefault();
        var pid = $("meFieldPosition").value;
        var uid = $("meFieldUnit").value;
        if (!pid || !uid) return A.toast("소속과 직책을 모두 선택하세요.", "error");
        var payload = {};
        if (Number(pid) !== (m.position ? m.position.id : null)) payload.position_id = Number(pid);
        if (Number(uid) !== (m.unit ? m.unit.id : null)) payload.unit_id = Number(uid);
        if (!Object.keys(payload).length) return A.toast("변경된 내용이 없습니다.", "info");
        A.api("/api/hq/members/" + m.id + "/assignment", { method: "PATCH", body: payload }).then(function (res) {
          if (Fx) Fx.play("point");
          var rr = memberRoleLabels(res.member);
          A.toast("보직·소속·직책을 변경했습니다. (" + rr.post + " · " + rr.affil + " · " + rr.pos + ")", "ok");
          loadMembersCache(true).then(renderMembersTable).catch(function () {});
          openMemberModal(m.id);
        }).catch(function (err) { handleErr(err); openMemberModal(m.id); });
      });
    }
  }

  on("memberSearchBtn", "click", function () { loadMembersCache(true).then(renderMembersTable).catch(handleErr); });
  on("memberSearch", "keydown", function (ev) {
    if (ev.key === "Enter") { ev.preventDefault(); loadMembersCache(true).then(renderMembersTable).catch(handleErr); }
  });
  on("memberStatusFilter", "change", renderMembersTable);
  on("memberUnitFilter", "change", renderMembersTable);

  // ══════════════════════════════════════════════════════════════════
  // 포인트 (인사과)
  // ══════════════════════════════════════════════════════════════════
  function initPointsTab() {
    fillAllMemberSelects();
    updatePointsHint();
    loadPoints();
  }
  function updatePointsHint() {
    var mid = $("pointsMember").value;
    var mb = findMember(mid);
    var hintText = $("pointsHintText");
    var meter = $("pointsMeter");
    if (!mb || !mb.points) {
      hintText.textContent = pointScopeUnitIds() === null ? "인원을 선택하세요" : "소속 부대(산하 포함) 인원만 지급·차감할 수 있습니다";
      meter.hidden = true;
      meter.querySelector("span").style.width = "0%";
      return;
    }
    var used = mb.points.today_granted;
    var limit = mb.points.daily_limit;
    if (!limit) {
      hintText.textContent = "오늘 지급 " + used + "P · 일일 한도 없음 (잔액 " + A.fmtNumber(mb.points.total) + "P)";
      meter.hidden = true;
      meter.querySelector("span").style.width = "0%";
      meter.classList.remove("is-over");
      return;
    }
    meter.hidden = false;
    var remain = Math.max(0, limit - used);
    hintText.textContent = "오늘 지급 " + used + "P / " + limit + "P · 잔여 " + remain + "P (잔액 " + A.fmtNumber(mb.points.total) + "P)";
    var pct = Math.min(100, Math.round(used / limit * 100));
    meter.classList.toggle("is-over", used >= limit);
    meter.querySelector("span").style.width = pct + "%";
  }
  function loadPoints() {
    var filter = $("pointsFilter").value;
    var url = "/api/hq/points?limit=100" + (filter ? "&member_id=" + encodeURIComponent(filter) : "");
    A.api(url).then(function (data) {
      $("pointsTodayTotal").textContent = A.fmtNumber(data.granted_today_total) + " P";
      $("pointsListInfo").textContent = "총 " + data.total + "건 표시 · " + (data.daily_limit ? "1인 일일 한도 " + data.daily_limit + "P" : "일일 지급 한도 없음");
      var tbody = $("pointsTable");
      if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="muted">포인트 내역이 없습니다. 위에서 첫 포인트를 기록해 보세요.</td></tr>';
        return;
      }
      tbody.innerHTML = data.items.map(function (x) {
        return "<tr><td>" + x.id + "</td><td><strong>" + esc(x.member_name) + "</strong>" + (x.member_tag ? ' <span class="small muted">[' + esc(x.member_tag) + "]</span>" : "") + "</td>" +
          '<td class="num"><span class="' + (x.delta > 0 ? "delta-plus" : "delta-minus") + '">' + (x.delta > 0 ? "+" : "") + A.fmtNumber(x.delta) + "P</span></td>" +
          '<td><span class="chip">' + esc(x.category) + "</span></td><td>" + esc(x.reason) + "</td><td>" + esc(x.granted_by) + '</td><td class="nowrap small">' + esc(x.created_at_kst || A.fmtKST(x.created_at)) + "</td></tr>";
      }).join("");
    }).catch(function (err) {
      $("pointsTable").innerHTML = '<tr><td colspan="7" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }
  on("pointsMember", "change", updatePointsHint);
  on("pointsFilter", "change", loadPoints);
  on("pointsForm", "submit", function (ev) {
    ev.preventDefault();
    var memberId = Number($("pointsMember").value);
    var delta = Number($("pointsDelta").value);
    var reason = $("pointsReason").value.trim();
    if (!memberId) return A.toast("대상 인원을 선택하세요.", "error");
    if (!delta) return A.toast("증감 포인트 값을 입력하세요.", "error");
    if (!reason) return A.toast("사유를 입력하세요.", "error");
    var btn = $("pointsSubmit");
    btn.disabled = true;
    A.api("/api/hq/points", { method: "POST", body: { member_id: memberId, delta: delta, reason: reason, category: $("pointsCategory").value } }).then(function (data) {
      btn.disabled = false;
      var s = data.summary;
      if (Fx) Fx.play("point");
      A.toast((delta > 0 ? "+" : "") + delta + "P 기록 완료 · 오늘 지급 " + s.today_granted + "P" + (s.daily_limit ? " / " + s.daily_limit + "P" : " (일일 한도 없음)"), "ok");
      $("pointsDelta").value = "";
      $("pointsReason").value = "";
      loadMembersCache(true).then(function () { updatePointsHint(); }).catch(function () {});
      loadPoints();
      loadSummary();
    }).catch(function (err) {
      btn.disabled = false;
      handleErr(err);
    });
  });

  // ══════════════════════════════════════════════════════════════════
  // 상벌 추천
  // ══════════════════════════════════════════════════════════════════
  function initRecTab() {
    fillAllMemberSelects();
    loadRecommendations();
  }
  function loadRecommendations() {
    A.api("/api/hq/recommendations").then(function (data) {
      var tbody = $("recTable");
      if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="muted">상벌 추천 기록이 없습니다.</td></tr>';
        return;
      }
      tbody.innerHTML = data.items.map(function (x) {
        var actions = "";
        if (x.status === "pending") {
          actions = data.can_review
            ? '<div class="row-actions"><input type="text" data-note="' + x.id + '" placeholder="심의 메모"><button class="btn btn-sm btn-ok" data-approve="' + x.id + '" data-kind="' + esc(x.kind) + '" data-name="' + esc(x.member_name) + '">승인</button><button class="btn btn-sm btn-danger" data-reject="' + x.id + '" data-name="' + esc(x.member_name) + '">반려</button></div>'
            : '<span class="small muted">심의 대기</span>';
        } else {
          actions = '<span class="small muted">' + esc(x.reviewed_by || "") + " · " + esc(x.reviewed_at_kst || "") + (x.review_note ? "<br>" + esc(x.review_note) : "") + "</span>";
        }
        var kindChip = x.kind === "상" ? '<span class="chip chip-gold">상</span>' : '<span class="chip chip-danger">벌</span>';
        return "<tr><td>" + x.id + "</td><td><strong>" + esc(x.member_name) + "</strong></td><td>" + kindChip + "</td>" +
          "<td>" + esc(x.reason) + (x.detail ? '<div class="small muted">' + esc(x.detail) + "</div>" : "") + "</td>" +
          "<td>" + A.statusChip(x.status) + '</td><td class="small">' + esc(x.recommended_by) + "<br>" + esc(x.created_at_kst || A.fmtKST(x.created_at)) + "</td><td>" + actions + "</td></tr>";
      }).join("");
      Array.prototype.forEach.call(tbody.querySelectorAll("[data-approve]"), function (btn) {
        btn.addEventListener("click", function () {
          var id = btn.getAttribute("data-approve");
          var noteEl = tbody.querySelector('[data-note="' + id + '"]');
          btn.disabled = true;
          A.api("/api/hq/recommendations/" + id + "/approve", { method: "POST", body: { note: noteEl ? noteEl.value : null } }).then(function () {
            if (Fx) Fx.stamp("심의 승인", btn.getAttribute("data-kind") + " · " + btn.getAttribute("data-name"));
            A.toast("상벌 추천을 승인했습니다.", "ok");
            loadRecommendations(); loadSummary();
          }).catch(function (err) { btn.disabled = false; handleErr(err); });
        });
      });
      Array.prototype.forEach.call(tbody.querySelectorAll("[data-reject]"), function (btn) {
        btn.addEventListener("click", function () {
          var id = btn.getAttribute("data-reject");
          var noteEl = tbody.querySelector('[data-note="' + id + '"]');
          btn.disabled = true;
          A.api("/api/hq/recommendations/" + id + "/reject", { method: "POST", body: { note: noteEl ? noteEl.value : null } }).then(function () {
            if (Fx) Fx.stamp("심의 반려", btn.getAttribute("data-name"), "reject");
            A.toast("상벌 추천을 반려했습니다.", "ok");
            loadRecommendations(); loadSummary();
          }).catch(function (err) { btn.disabled = false; handleErr(err); });
        });
      });
    }).catch(function (err) {
      $("recTable").innerHTML = '<tr><td colspan="7" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }
  on("recForm", "submit", function (ev) {
    ev.preventDefault();
    var payload = {
      member_id: Number($("recMember").value),
      kind: $("recKind").value,
      reason: $("recReason").value.trim(),
      detail: $("recDetail").value.trim() || null
    };
    if (!payload.member_id) return A.toast("대상 인원을 선택하세요.", "error");
    if (!payload.reason) return A.toast("추천 사유를 입력하세요.", "error");
    var btn = $("recSubmit");
    btn.disabled = true;
    A.api("/api/hq/recommendations", { method: "POST", body: payload }).then(function () {
      btn.disabled = false;
      A.toast("상벌 추천을 등록했습니다.", "ok");
      $("recReason").value = ""; $("recDetail").value = "";
      loadRecommendations(); loadSummary();
    }).catch(function (err) { btn.disabled = false; handleErr(err); });
  });

  // ══════════════════════════════════════════════════════════════════
  // 제명
  // ══════════════════════════════════════════════════════════════════
  function initBansTab() {
    fillAllMemberSelects();
    loadBans();
  }
  on("banMember", "change", function () {
    var m = findMember($("banMember").value);
    if (m) {
      $("banName").value = m.display_name || "";
      $("banHandle").value = m.discord_handle || "";
    }
  });
  function loadBans() {
    A.api("/api/hq/bans").then(function (data) {
      var tbody = $("banTable");
      if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="muted">제명 기록이 없습니다.</td></tr>';
        return;
      }
      tbody.innerHTML = data.items.map(function (b) {
        var actions = "";
        if (b.status === "active") {
          actions = '<button class="btn btn-sm btn-outline" data-release="' + b.id + '" data-name="' + esc(b.name) + '">해제</button>';
        } else {
          actions = '<span class="small muted">' + esc(b.released_by || "") + " · " + esc(b.released_at_kst || "") + "</span>";
        }
        return "<tr><td>" + b.id + "</td><td><strong>" + esc(b.name) + "</strong></td><td>" + esc(b.discord_handle || "—") + "</td>" +
          "<td>" + esc(b.reason) + (b.detail ? '<div class="small muted">' + esc(b.detail) + "</div>" : "") + "</td>" +
          "<td>" + A.statusChip(b.status) + '</td><td class="small">' + esc(b.banned_at_kst || "") + "<br>" + esc(b.banned_by) + "</td><td>" + actions + "</td></tr>";
      }).join("");
      Array.prototype.forEach.call(tbody.querySelectorAll("[data-release]"), function (btn) {
        btn.addEventListener("click", function () {
          var note = window.prompt("제명 해제 사유 (선택, 비워도 됩니다)", "");
          if (note === null) return;
          A.api("/api/hq/bans/" + btn.getAttribute("data-release") + "/release", { method: "POST", body: { note: note || null } }).then(function () {
            if (Fx) Fx.stamp("해제", "제명 · " + btn.getAttribute("data-name"));
            A.toast("제명을 해제했습니다.", "ok");
            loadBans(); loadSummary();
            if (has("roster.view")) loadMembersCache(true).catch(function () {});
          }).catch(handleErr);
        });
      });
    }).catch(function (err) {
      $("banTable").innerHTML = '<tr><td colspan="7" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }
  on("banForm", "submit", function (ev) {
    ev.preventDefault();
    var memberId = $("banMember").value ? Number($("banMember").value) : null;
    var payload = {
      member_id: memberId,
      name: $("banName").value.trim() || null,
      discord_handle: $("banHandle").value.trim() || null,
      reason: $("banReason").value.trim(),
      detail: $("banDetail").value.trim() || null
    };
    if (!payload.reason) return A.toast("제명 사유를 입력하세요.", "error");
    if (!payload.member_id && !payload.name) return A.toast("제명 대상 이름을 입력하거나 구성원을 선택하세요.", "error");
    var btn = $("banSubmit");
    btn.disabled = true;
    A.api("/api/hq/bans", { method: "POST", body: payload }).then(function () {
      btn.disabled = false;
      if (Fx) Fx.stamp("제명", payload.name || "대상");
      A.toast("제명을 등록했습니다.", "ok");
      $("banReason").value = ""; $("banDetail").value = "";
      loadBans(); loadSummary();
      if (has("roster.view")) loadMembersCache(true).catch(function () {});
    }).catch(function (err) { btn.disabled = false; handleErr(err); });
  });

  // ══════════════════════════════════════════════════════════════════
  // 공지
  // ══════════════════════════════════════════════════════════════════
  function loadNotices() {
    A.api("/api/hq/notices").then(function (data) {
      var tbody = $("noticeTable");
      if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="8" class="muted">등록된 공지가 없습니다.</td></tr>';
        return;
      }
      tbody.innerHTML = data.items.map(function (n) {
        var statusChip = n.published ? '<span class="chip chip-ok">게시</span>' : '<span class="chip chip-warn">초안</span>';
        var actions = data.can_manage
          ? '<div class="row-actions"><button class="btn btn-sm btn-outline" data-toggle="' + n.id + '" data-published="' + (n.published ? "1" : "0") + '">' + (n.published ? "초안으로" : "게시") + '</button><button class="btn btn-sm btn-danger" data-delete="' + n.id + '">삭제</button></div>'
          : '<span class="small muted">게시 대기</span>';
        return "<tr><td>" + n.id + "</td><td><strong>" + esc(n.title) + '</strong></td><td><span class="chip">' + esc(n.category) + "</span></td><td>" + statusChip + "</td>" +
          "<td>" + (n.pinned ? '<span class="chip chip-gold">고정</span>' : '<span class="muted">—</span>') + "</td><td>" + esc(n.author) + '</td><td class="small nowrap">' + esc(n.created_at_kst || A.fmtKST(n.created_at)) + "</td><td>" + actions + "</td></tr>";
      }).join("");
      Array.prototype.forEach.call(tbody.querySelectorAll("[data-toggle]"), function (btn) {
        btn.addEventListener("click", function () {
          var pub = btn.getAttribute("data-published") === "1";
          A.api("/api/hq/notices/" + btn.getAttribute("data-toggle"), { method: "PATCH", body: { published: !pub } }).then(function () {
            A.toast(pub ? "공지를 초안으로 되돌렸습니다." : "공지를 게시했습니다.", "ok");
            loadNotices();
          }).catch(handleErr);
        });
      });
      Array.prototype.forEach.call(tbody.querySelectorAll("[data-delete]"), function (btn) {
        btn.addEventListener("click", function () {
          if (!window.confirm("이 공지를 삭제할까요? 되돌릴 수 없습니다.")) return;
          A.api("/api/hq/notices/" + btn.getAttribute("data-delete"), { method: "DELETE" }).then(function () {
            A.toast("공지를 삭제했습니다.", "ok");
            loadNotices();
          }).catch(handleErr);
        });
      });
    }).catch(function (err) {
      $("noticeTable").innerHTML = '<tr><td colspan="8" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }
  on("noticeForm", "submit", function (ev) {
    ev.preventDefault();
    var payload = {
      title: $("noticeTitle").value.trim(),
      body: $("noticeBody").value.trim(),
      category: $("noticeCategory").value,
      pinned: $("noticePinned").checked,
      published: has("notice.manage") ? $("noticePublished").checked : false
    };
    if (!payload.title || !payload.body) return A.toast("제목과 본문을 모두 입력하세요.", "error");
    var btn = $("noticeSubmit");
    btn.disabled = true;
    A.api("/api/hq/notices", { method: "POST", body: payload }).then(function (data) {
      btn.disabled = false;
      A.toast(data.notice.published ? "공지를 게시했습니다." : "공지를 초안으로 저장했습니다. 게시는 대대장 이상이 합니다.", "ok");
      $("noticeTitle").value = ""; $("noticeBody").value = ""; $("noticePinned").checked = false;
      if (!has("notice.manage")) $("noticePublished").checked = false;
      loadNotices();
    }).catch(function (err) { btn.disabled = false; handleErr(err); });
  });

  // ══════════════════════════════════════════════════════════════════
  // 역할·권한 (총관리자)
  // ══════════════════════════════════════════════════════════════════
  function loadRolesTab() {
    var root = $("roleMappingRoot");
    if (!root) return;
    A.api("/api/hq/role_mappings").then(function (data) {
      state.rolesData = data;
      root.innerHTML = data.tiers.map(function (t) {
        var ids = t.mappings.map(function (m) { return m.discord_role_id; });
        var envLine = t.env_role_ids.length ? '<div class="small muted">.env 적용: ' + esc(t.env_role_ids.join(", ")) + "</div>" : "";
        return '<div><div class="row" style="justify-content: space-between; gap: 8px;">' +
          '<span class="tier-chip tier-' + esc(t.tier) + '">' + esc(t.label) + " · " + esc(t.tier) + "</span>" +
          '<span class="small muted">' + esc(t.description) + "</span></div>" +
          '<div class="inline-form" style="margin-top: 6px;">' +
          '<div class="field" style="flex: 1 1 420px;"><input type="text" id="roleMapInput-' + esc(t.tier) + '" value="' + esc(ids.join(", ")) + '" placeholder="디스코드 역할 ID (쉼표로 구분, 비우면 매핑 해제)"></div>' +
          '<button class="btn btn-primary btn-sm" type="button" data-save-tier="' + esc(t.tier) + '">매핑 저장</button></div>' + envLine + "</div>";
      }).join("");
      Array.prototype.forEach.call(root.querySelectorAll("[data-save-tier]"), function (btn) {
        btn.addEventListener("click", function () {
          var tier = btn.getAttribute("data-save-tier");
          var raw = ($("roleMapInput-" + tier).value || "").split(",").map(function (s) { return s.trim(); }).filter(Boolean);
          btn.disabled = true;
          A.api("/api/hq/role_mappings", { method: "PUT", body: { tier: tier, role_ids: raw } }).then(function (res) {
            btn.disabled = false;
            A.toast(tier + " 역할 매핑을 저장했습니다. (" + res.role_ids.length + "개)", "ok");
            loadRolesTab();
          }).catch(function (err) { btn.disabled = false; handleErr(err); });
        });
      });

      if ($("permMatrix")) $("permMatrix").innerHTML = data.role_permission_matrix.filter(function (row) {
        return row.tiers.admin || row.tiers.hr || row.tiers.company_cmd || row.tiers.battalion_cmd;
      }).map(function (row) {
        return "<tr><td><strong>" + esc(row.label) + '</strong><div class="small muted mono">' + esc(row.permission) + "</div></td>" +
          ["member", "hr", "company_cmd", "battalion_cmd", "admin"].map(function (t) {
            return '<td class="center">' + (row.tiers[t] ? '<span class="yes">●</span>' : '<span class="no">—</span>') + "</td>";
          }).join("") + "</tr>";
      }).join("");
    }).catch(function (err) {
      root.innerHTML = '<div class="error-box">' + esc(err.message) + "</div>";
    });
  }

  function loadUsers() {
    var tbody = $("usersTable");
    if (!tbody) return;
    A.api("/api/hq/users").then(function (data) {
      if ($("usersInfo")) $("usersInfo").textContent = "총 " + data.total + "명 · 권한 변경 시 감사 로그 기록";
      if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="8" class="muted">사용자가 없습니다.</td></tr>';
        return;
      }
      tbody.innerHTML = data.items.map(function (u) {
        var opts = data.tiers.map(function (t) {
          return '<option value="' + t + '"' + (u.tier === t ? " selected" : "") + ">" + esc(A.tierLabel(t)) + "</option>";
        }).join("");
        return "<tr><td><strong>" + esc(u.display_name) + '</strong><div class="small muted">@' + esc(u.username) + (u.is_demo ? " · 데모" : u.auth_type === "local" ? " · 로컬 계정" : " · Discord") + "</div></td>" +
          '<td class="small mono">' + esc(u.discord_id) + "</td><td>" + A.tierChip(u.tier, u.tier_label) + "</td>" +
          '<td class="small">' + esc(u.linked_member_name || "—") + "</td>" +
          "<td>" + (u.in_guild ? '<span class="chip chip-ok">구성원</span>' : '<span class="chip chip-muted">외부</span>') + "</td>" +
          '<td class="small">' + esc(u.consented_at_kst || "미동의") + '</td><td class="small nowrap">' + esc(u.last_login_at_kst || "—") + "</td>" +
          '<td><div class="row-actions"><select data-user-tier="' + u.id + '" style="min-height: 34px; padding: 4px 8px; font-size: .82rem; width: auto;">' + opts + '</select><button class="btn btn-sm btn-outline" data-user-save="' + u.id + '">적용</button></div></td></tr>';
      }).join("");
      Array.prototype.forEach.call(tbody.querySelectorAll("[data-user-save]"), function (btn) {
        btn.addEventListener("click", function () {
          var uid = btn.getAttribute("data-user-save");
          var sel = tbody.querySelector('[data-user-tier="' + uid + '"]');
          btn.disabled = true;
          A.api("/api/hq/users/" + uid + "/tier", { method: "PATCH", body: { tier: sel.value } }).then(function () {
            btn.disabled = false;
            A.toast("사용자 권한을 변경했습니다. (" + sel.value + ")", "ok");
            loadUsers();
          }).catch(function (err) { btn.disabled = false; handleErr(err); });
        });
      });
    }).catch(function (err) {
      tbody.innerHTML = '<tr><td colspan="8" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }

  // ══════════════════════════════════════════════════════════════════
  // 감사 로그 · 접속 기록
  // ══════════════════════════════════════════════════════════════════
  function loadAudit() {
    var action = ($("auditAction").value || "").trim();
    A.api("/api/hq/audit_logs?limit=200" + (action ? "&action=" + encodeURIComponent(action) : "")).then(function (data) {
      var tbody = $("auditTable");
      if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="8" class="muted">감사 기록이 없습니다.</td></tr>';
        return;
      }
      tbody.innerHTML = data.items.map(function (a) {
        return "<tr><td>" + a.id + '</td><td class="small nowrap">' + esc(a.created_at_kst || A.fmtKST(a.created_at)) + "</td><td>" + esc(a.actor_name || "system") + "</td>" +
          "<td>" + (a.actor_tier ? '<span class="tier-chip tier-' + esc(a.actor_tier) + '">' + esc(a.actor_tier) + "</span>" : '<span class="muted">—</span>') + "</td>" +
          '<td><span class="chip chip-info">' + esc(a.action) + "</span></td><td>" + esc(a.target_type || "") + (a.target_id ? " #" + esc(a.target_id) : "") + "</td>" +
          '<td class="small mono" style="max-width: 320px; word-break: break-all;">' + esc(a.detail || "") + '</td><td class="small nowrap">' + esc(a.ip || "") + "</td></tr>";
      }).join("");
    }).catch(function (err) {
      $("auditTable").innerHTML = '<tr><td colspan="8" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }
  on("auditSearchBtn", "click", loadAudit);

  function loadLoginLogs() {
    A.api("/api/hq/login_logs?limit=200").then(function (data) {
      $("loginLogsInfo").textContent = "전체 " + data.total + "건 중 최근 " + data.items.length + "건";
      var tbody = $("loginLogsTable");
      if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="muted">접속 기록이 없습니다.</td></tr>';
        return;
      }
      tbody.innerHTML = data.items.map(function (l) {
        return "<tr><td>" + l.id + '</td><td class="small nowrap">' + esc(l.created_at_kst || A.fmtKST(l.created_at)) + "</td><td>" + esc(l.username || l.discord_id || "—") +
          '</td><td><span class="chip">' + esc(l.action) + '</span></td><td class="small nowrap">' + esc(l.ip || "") + '</td><td class="small" style="max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" title="' + esc(l.user_agent || "") + '">' + esc(l.user_agent || "") + "</td>" +
          '<td class="small">' + esc(l.detail || "") + "</td></tr>";
      }).join("");
    }).catch(function (err) {
      $("loginLogsTable").innerHTML = '<tr><td colspan="7" class="muted">' + esc(err.message) + "</td></tr>";
    });
  }

  // ══════════════════════════════════════════════════════════════════
  // 비밀번호 변경 (로그인한 본인)
  // ══════════════════════════════════════════════════════════════════
  function openPwModal() {
    var modal = $("pwModal");
    if (!modal) return;
    modal.classList.remove("is-closing");
    modal.hidden = false;
    document.body.style.overflow = "hidden";
    if ($("pwCurrent")) $("pwCurrent").value = "";
    if ($("pwNew")) $("pwNew").value = "";
    if ($("pwNew2")) $("pwNew2").value = "";
    var first = $("pwCurrentField") && !$("pwCurrentField").hidden ? $("pwCurrent") : $("pwNew");
    if (first) try { first.focus(); } catch (e) {}
  }
  function closePwModal() {
    var modal = $("pwModal");
    if (!modal || modal.hidden) return;
    var close = function () { document.body.style.overflow = ""; };
    if (Fx && Fx.hideOverlay) Fx.hideOverlay(modal, close);
    else { modal.hidden = true; close(); }
  }
  on("pwOpenBtn", "click", openPwModal);
  on("pwOpenBtnTop", "click", openPwModal);
  on("pwModalClose", "click", closePwModal);
  on("pwCancel", "click", closePwModal);
  on("pwModal", "click", function (ev) { if (ev.target === $("pwModal")) closePwModal(); });
  document.addEventListener("keydown", function (ev) {
    var pm = $("pwModal");
    if (ev.key === "Escape" && pm && !pm.hidden) closePwModal();
  });
  on("pwForm", "submit", function (ev) {
    ev.preventDefault();
    var curEl = $("pwCurrent"), newEl = $("pwNew"), new2El = $("pwNew2");
    var current = curEl && !$("pwCurrentField").hidden ? curEl.value : null;
    var next = newEl ? newEl.value : "";
    if (next.length < 6) return A.toast("새 비밀번호는 6자 이상이어야 합니다.", "error");
    if (new2El && new2El.value !== next) return A.toast("새 비밀번호 확인이 일치하지 않습니다.", "error");
    if (curEl && !$("pwCurrentField").hidden && !current) return A.toast("현재 비밀번호를 입력하십시오.", "error");
    var btn = $("pwSubmit");
    if (btn) btn.disabled = true;
    A.api("/api/auth/change-password", { method: "POST", body: { current_password: current, new_password: next } }).then(function () {
      if (btn) btn.disabled = false;
      if (Fx) Fx.play("approve");
      A.toast("비밀번호를 변경했습니다. 다음 로그인부터 새 비밀번호를 사용하십시오.", "ok");
      closePwModal();
    }).catch(function (err) {
      if (btn) btn.disabled = false;
      if (Fx) Fx.play("denied");
      A.toast(err.message || "비밀번호를 변경하지 못했습니다.", "error");
    });
  });

  // ══════════════════════════════════════════════════════════════════
  // 공용 이벤트 · 초기화
  // ══════════════════════════════════════════════════════════════════
  on("hqRefresh", "click", function () {
    if (has("roster.view")) loadMembersCache(true).catch(function () {});
    ensureSelf(true).catch(function () {});
    loadTab(state.activeTab);
    loadSummary();
  });

  A.api("/auth/me").then(function (am) {
    if (!am.logged_in) { location.href = "/login?next=/hq"; return; }
    if (!am.consented) { location.href = "/consent?next=/hq"; return; }
    me = am.user;
    state.tiers = am.tiers || [];
    setPerms();
    applyPermissions();
    buildMobileNav();
    loadMeta().then(function () { fillAllMemberSelects(); }).catch(function () {});
    (has("roster.view") ? loadMembersCache(true) : ensureSelf()).catch(function () {});
    if (has("roster.view") && hasScopedPointGrant()) ensureSelf().catch(function () {});
    var startTab = window.AHR_DEFAULT_TAB || firstAllowedTab();
    var h = (location.hash || "").replace("#", "");
    if (h && tabAllowed(h)) startTab = h;
    if (!tabAllowed(startTab)) startTab = firstAllowedTab();
    state.activeTab = startTab;
    navBtns.forEach(function (b) { b.classList.toggle("is-active", b.getAttribute("data-tab") === startTab); });
    Array.prototype.forEach.call(document.querySelectorAll(".hq-panel"), function (p) {
      p.hidden = p.id !== "panel-" + startTab;
    });
    var startPanel = $("panel-" + startTab);
    if (startPanel && !(Fx && Fx.reduceMotion && Fx.reduceMotion())) {
      startPanel.classList.add("fx-panel-in");
      setTimeout(function () { startPanel.classList.remove("fx-panel-in"); }, 650);
    }
    moveNavIndicator();
    setTimeout(moveNavIndicator, 80);
    syncMobileNav(startTab);
    loadSummary();
    if (startTab !== "overview") {
      loadTab(startTab);
    }
  }).catch(handleErr);

  window.addEventListener("hashchange", function () {
    var h = (location.hash || "").replace("#", "");
    if (h && tabAllowed(h) && h !== state.activeTab) switchTab(h);
  });
})();
