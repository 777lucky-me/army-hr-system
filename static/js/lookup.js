/* 공개 조회 — 인원 조회 · 제명 현황 */
(function () {
  "use strict";
  var A = window.AHR;
  var state = { tab: "people", q: "" };

  var tabPeople = document.getElementById("tabPeople");
  var tabBans = document.getElementById("tabBans");
  var panelPeople = document.getElementById("panelPeople");
  var panelBans = document.getElementById("panelBans");

  function switchTab(tab) {
    state.tab = tab;
    var isBans = tab === "bans";
    tabPeople.classList.toggle("is-active", !isBans);
    tabBans.classList.toggle("is-active", isBans);
    tabPeople.setAttribute("aria-selected", String(!isBans));
    tabBans.setAttribute("aria-selected", String(isBans));
    panelPeople.hidden = isBans;
    panelBans.hidden = !isBans;
    var shown = isBans ? panelBans : panelPeople;
    shown.classList.remove("fx-panel-in");
    void shown.offsetWidth;
    shown.classList.add("fx-panel-in");
    if (window.AHR && window.AHR.syncTabs) window.AHR.syncTabs(document.getElementById("lookupTabs"));
    if (isBans) loadBans();
    try { history.replaceState(null, "", isBans ? "/lookup#bans" : "/lookup"); } catch (e) {}
  }
  tabPeople.addEventListener("click", function () { switchTab("people"); });
  tabBans.addEventListener("click", function () { switchTab("bans"); });

  function memberCard(m) {
    var unitLine = m.unit
      ? '<a class="chip chip-gold" href="/units/' + encodeURIComponent(m.unit.slug) + '">' + A.esc(m.unit.name) + "</a>"
      : '<span class="chip chip-muted">부대 미배속</span>';
    var chain = (m.unit_chain && m.unit_chain.length)
      ? '<div class="small muted" style="margin-top: 4px;">' + m.unit_chain.map(function (u) { return A.esc(u.name); }).join(" › ") + "</div>"
      : "";
    var banRow = m.is_banned
      ? '<span class="chip chip-danger">제명</span>' + (m.ban ? ' <span class="small muted">' + A.esc(m.ban.reason) + " · " + A.esc(A.fmtDate(m.ban.banned_at)) + "</span>" : "")
      : '<span class="chip chip-ok">제명 아님</span>';
    return '<div class="lookup-card">' +
      '<div class="lc-name">' + A.esc(m.display_name) +
      (m.server_tag ? ' <span class="chip chip-navy">' + A.esc(m.server_tag) + "</span>" : "") +
      (m.status && m.status !== "active" ? " " + A.statusChip(m.status, "member") : "") + "</div>" +
      "<dl>" +
      "<dt>서버 표시명</dt><dd>" + A.esc(m.server_nickname || "—") + "</dd>" +
      "<dt>인증 닉네임</dt><dd>" + A.esc(m.verification_nickname || "미확인") + "</dd>" +
      "<dt>계급</dt><dd>" + A.rankBadge(m.rank) + "</dd>" +
      "<dt>직책</dt><dd>" + A.positionChip(m.position) + "</dd>" +
      "<dt>소속(편제)</dt><dd>" + unitLine + chain + "</dd>" +
      "<dt>전입 시각</dt><dd>" + A.esc(m.joined_at || "미확인") + "</dd>" +
      "<dt>제명 여부</dt><dd>" + banRow + "</dd>" +
      "</dl></div>";
  }

  function doLookup(q) {
    var head = document.getElementById("lookupResultHead");
    var results = document.getElementById("lookupResults");
    q = (q || "").trim();
    if (q.length < 2) {
      A.toast("닉네임을 2글자 이상 입력하십시오.", "error");
      return;
    }
    state.q = q;
    head.textContent = "조회 중…";
    A.api("/api/public/lookup?q=" + encodeURIComponent(q)).then(function (data) {
      head.textContent = "‘" + data.query + "’ 검색 결과 — " + data.total + "명";
      if (!data.items.length) {
        results.innerHTML = A.emptyBox("조회 결과가 없습니다", "닉네임의 일부만 입력해도 됩니다. 2글자 이상 입력하십시오.");
        return;
      }
      results.innerHTML = data.items.map(memberCard).join("");
      if (window.Fx) window.Fx.stagger(results, ".lookup-card");
    }).catch(function (err) {
      head.textContent = "";
      results.innerHTML = '<div class="error-box">' + A.esc(err.message) + "</div>";
    });
  }

  function loadBans() {
    var results = document.getElementById("bansResults");
    var notice = document.getElementById("bansNotice");
    A.api("/api/public/bans").then(function (data) {
      document.getElementById("banCount").textContent = data.total_active;
      if (notice) notice.textContent = data.notice || "공개 제명 현황입니다.";
      if (!data.items.length) {
        results.innerHTML = A.emptyBox("등록된 제명 기록이 없습니다", "현재 공개된 유효 제명 기록이 없습니다.");
        return;
      }
      results.innerHTML = '<div class="table-wrap"><table class="data"><thead><tr><th>이름</th><th>사유</th><th>제명일</th></tr></thead><tbody>' +
        data.items.map(function (b) {
          return "<tr><td><strong>" + A.esc(b.name) + "</strong></td><td>" + A.esc(b.reason) + '</td><td class="nowrap">' + A.esc(b.banned_at_kst || "—") + "</td></tr>";
        }).join("") + "</tbody></table></div>";
    }).catch(function (err) {
      results.innerHTML = '<div class="error-box">제명 현황을 불러오지 못했습니다: ' + A.esc(err.message) + "</div>";
    });
  }

  var form = document.getElementById("lookupForm");
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    doLookup(document.getElementById("lookupQuery").value);
  });
  var refresh = document.getElementById("bansRefresh");
  if (refresh) refresh.addEventListener("click", loadBans);

  var params = new URLSearchParams(location.search);
  var initialQ = params.get("q") || "";
  if (initialQ) {
    document.getElementById("lookupQuery").value = initialQ;
    doLookup(initialQ);
  }
  A.api("/api/public/bans").then(function (data) {
    document.getElementById("banCount").textContent = data.total_active;
  }).catch(function () {});
  if (location.hash === "#bans") switchTab("bans");
})();
