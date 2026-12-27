/* 부대 상세 */
(function () {
  "use strict";
  var A = window.AHR;
  var slug = window.AHR_UNIT_SLUG;

  A.api("/api/public/units/" + encodeURIComponent(slug)).then(function (data) {
    var u = data.unit;
    document.title = u.name + " — 대한민국 육군 인사행정체계";
    document.getElementById("unitName").textContent = u.name;
    document.getElementById("unitLead").textContent = (u.name_en || "") + (u.description ? " · " + u.description : "");
    document.getElementById("unitKind").textContent = u.kind_label || u.kind;
    document.getElementById("unitDesc").textContent = u.description || "이 부대의 소개글은 아직 등록되지 않았습니다.";
    document.getElementById("unitMemberCount").textContent = "직속 " + A.fmtNumber(u.member_count) + "명 · 전체 " + A.fmtNumber(u.total_count) + "명";

    var crumb = document.getElementById("unitBreadcrumb");
    var chain = data.chain || [];
    crumb.innerHTML = '<a href="/">홈</a><span class="sep">›</span><a href="/org">조직도</a>' +
      chain.filter(function (c) { return c.kind !== "root" && c.slug !== u.slug; }).map(function (c) {
        return '<span class="sep">›</span><a href="/units/' + encodeURIComponent(c.slug) + '">' + A.esc(c.name) + "</a>";
      }).join("") +
      '<span class="sep">›</span><span aria-current="page">' + A.esc(u.name) + "</span>";

    var membersEl = document.getElementById("unitMembers");
    if (u.members && u.members.length) {
      membersEl.innerHTML = u.members.map(function (m) {
        var ch = (m.display_name || "?").trim().charAt(0);
        return '<span class="org-person"><span class="avatar" aria-hidden="true">' + A.esc(ch) + "</span>" + A.esc(m.display_name) +
          " " + A.rankBadge(m.rank) +
          (m.position_name ? ' <span class="chip chip-gold">' + A.esc(m.position_name) + "</span>" : "") +
          (m.server_tag ? ' <span class="tag">' + A.esc(m.server_tag) + "</span>" : "") +
          (m.status && m.status !== "active" ? " " + A.statusChip(m.status, "member") : "") + "</span>";
      }).join("");
    } else {
      membersEl.innerHTML = '<span class="muted">직속 배정된 인원이 없습니다 (공석)</span>';
    }

    var kidsCard = document.getElementById("unitChildrenCard");
    if (data.children && data.children.length) {
      kidsCard.hidden = false;
      document.getElementById("unitChildren").innerHTML = data.children.map(function (c) {
        return '<a class="notice-item" href="/units/' + encodeURIComponent(c.slug) + '" style="padding: 10px 14px;">' +
          '<div class="ni-title" style="margin: 0;">' + A.esc(c.name) + ' <span class="chip">' + A.esc(c.kind_label) + '</span> <span class="org-en">' + A.esc(c.name_en || "") + "</span></div>" +
          '<div class="ni-meta"><span>직속 ' + A.fmtNumber(c.member_count) + "명 · 전체 " + A.fmtNumber(c.total_count) + "명</span></div></a>";
      }).join("");
      if (window.Fx) window.Fx.stagger(document.getElementById("unitChildren"), ".notice-item");
    }

    document.getElementById("unitInfo").innerHTML =
      "<dt>이름</dt><dd>" + A.esc(u.name) + "</dd>" +
      "<dt>영문</dt><dd>" + A.esc(u.name_en || "—") + "</dd>" +
      "<dt>구분</dt><dd>" + A.esc(u.kind_label || u.kind) + "</dd>" +
      "<dt>직속 인원</dt><dd>" + A.fmtNumber(u.member_count) + "명</dd>" +
      "<dt>전체 인원</dt><dd>" + A.fmtNumber(u.total_count) + "명</dd>" +
      "<dt>상위 부대</dt><dd>" + (data.parent ? '<a href="/units/' + encodeURIComponent(data.parent.slug) + '">' + A.esc(data.parent.name) + "</a>" : "—") + "</dd>";
  }).catch(function (err) {
    document.getElementById("unitName").textContent = "부대를 찾을 수 없습니다";
    document.getElementById("unitLead").textContent = "";
    document.getElementById("unitDesc").innerHTML = '<span class="error-box">' + A.esc(err.message) + "</span>";
  });
})();
