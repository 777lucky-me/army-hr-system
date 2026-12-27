/* 조직도 — 접이식 트리 (계급장·보직 표시) */
(function () {
  "use strict";
  var A = window.AHR;
  var treeRoot = document.getElementById("orgTreeRoot");

  function personChip(m) {
    var ch = (m.display_name || "?").trim().charAt(0);
    var statusChip = m.status && m.status !== "active" ? " " + A.statusChip(m.status, "member") : "";
    return '<span class="org-person"><span class="avatar" aria-hidden="true">' + A.esc(ch) + "</span>" +
      A.esc(m.display_name) + " " + A.rankBadge(m.rank, { noName: false }) +
      (m.position_name ? ' <span class="chip chip-gold">' + A.esc(m.position_name) + "</span>" : "") +
      (m.server_tag ? ' <span class="tag">' + A.esc(m.server_tag) + "</span>" : "") + statusChip + "</span>";
  }

  function nodeHtml(u) {
    var children = u.children || [];
    var hasChildren = children.length > 0;
    var head =
      '<div class="org-node-head">' +
      '<a class="org-link" href="/units/' + encodeURIComponent(u.slug) + '"><span>' + A.esc(u.name) + "</span></a>" +
      '<span class="chip">' + A.esc(u.kind_label) + "</span>" +
      (u.name_en ? '<span class="org-en">' + A.esc(u.name_en) + "</span>" : "") +
      '<span class="org-count">직속 ' + A.fmtNumber(u.member_count) + "명 · 전체 " + A.fmtNumber(u.total_count) + "명</span>" +
      (hasChildren
        ? '<button class="org-toggle" type="button" aria-expanded="true" aria-label="' + A.esc(u.name) + " 아래 " + children.length + '개 접기">하위 ' + children.length + '개 <span class="caret" aria-hidden="true">▾</span></button>'
        : "") +
      "</div>";

    var members;
    if (u.members && u.members.length) {
      members = '<div class="org-members">' + u.members.map(personChip).join("") + "</div>";
    } else {
      members = '<div class="org-vacant">직속 배정된 인원이 없습니다 (공석)</div>';
    }

    var kids = "";
    if (hasChildren) {
      kids = '<ul class="org-children">' + children.map(nodeHtml).join("") + "</ul>";
    }
    return '<li class="org-node">' + head + members + kids + "</li>";
  }

  function bindToggles(scope) {
    Array.prototype.forEach.call(scope.querySelectorAll(".org-toggle"), function (btn) {
      btn.addEventListener("click", function () {
        var li = btn.closest(".org-node");
        var ul = li ? li.querySelector(":scope > .org-children") : null;
        if (!ul) return;
        var expanded = btn.getAttribute("aria-expanded") === "true";
        btn.setAttribute("aria-expanded", expanded ? "false" : "true");
        ul.hidden = expanded;
      });
    });
  }

  function setAll(expanded) {
    Array.prototype.forEach.call(treeRoot.querySelectorAll(".org-toggle"), function (btn) {
      btn.setAttribute("aria-expanded", expanded ? "true" : "false");
      var li = btn.closest(".org-node");
      var ul = li ? li.querySelector(":scope > .org-children") : null;
      if (ul) ul.hidden = !expanded;
    });
  }

  function renderCommand(positions) {
    var el = document.getElementById("orgCommand");
    if (!el) return;
    el.innerHTML = positions.map(function (p) {
      var holder = p.filled
        ? p.holders.map(function (h) {
            return '<a class="chip chip-gold" href="/lookup?q=' + encodeURIComponent(h.display_name) + '">' +
              A.esc(h.display_name) + " · " + A.esc(h.rank || "") + "</a>";
          }).join(" ")
        : '<span class="chip chip-muted">공석</span>';
      return '<div class="row" style="justify-content: space-between; gap: 8px;">' +
        '<span class="small" style="font-weight: 700;">' + A.esc(p.position_name) +
        ' <span class="muted" style="font-weight: 500;">' + A.esc(p.rank_hint || "") + "</span></span>" + holder + "</div>";
    }).join("") || '<div class="muted small">지휘부 보직 정보가 없습니다.</div>';
  }

  function load() {
    A.api("/api/public/org").then(function (data) {
      var org = data.org;
      var root = org.root;
      var s = org.summary;
      var ps = s.position_summary;
      document.getElementById("orgLead").textContent =
        "육군본부 → 제3보병사단 → 제3보병사단 군사경찰단(3사단 군경) 편제입니다. 소속 부대 " + s.unit_count +
        "개 · 복무 인원 " + s.total_members + "명 · 보직 " + ps.total + "종(충원 " + ps.filled + " / 공석 " + ps.vacant + ").";

      renderCommand(org.command_positions);

      var summaryEl = document.getElementById("orgSummary");
      if (summaryEl) {
        summaryEl.innerHTML =
          "<dt>총 인원</dt><dd>" + A.fmtNumber(s.total_members) + "명</dd>" +
          "<dt>편제 부대</dt><dd>" + s.unit_count + "개 (대대 " + s.kind_counts.battalion + " · 중대 " + s.kind_counts.company +
          " · 소대 " + s.kind_counts.platoon + " · 특수임무대 " + s.kind_counts.detachment + " · 참모부 " + s.kind_counts.staff + ")</dd>" +
          "<dt>부대 미배속</dt><dd>" + s.unassigned_members + "명</dd>" +
          "<dt>공식 보직</dt><dd>" + ps.total + "종 (충원 " + ps.filled + " · 공석 " + ps.vacant + ")</dd>" +
          "<dt>보직 충원율</dt><dd>" + ps.fill_rate + "%</dd>" +
          "<dt>기준 시각</dt><dd>" + A.esc(data.generated_at_kst) + "</dd>";
      }

      if (!root) {
        treeRoot.innerHTML = A.emptyBox("조직도 정보가 없습니다");
        return;
      }
      var children = root.children || [];
      treeRoot.innerHTML =
        '<div class="org-root">' +
        '<div class="org-node-head" style="padding: 2px 4px 10px;">' +
        '<a class="org-link" href="/units/' + encodeURIComponent(root.slug) + '" style="font-size: 1.15rem;">' + A.esc(root.name) + "</a>" +
        '<span class="org-en">' + A.esc(root.name_en || "") + "</span>" +
        '<span class="org-count">총원 ' + A.fmtNumber(root.total_count) + "명</span>" +
        (root.description ? '<span class="chip chip-gold">' + A.esc(root.description) + "</span>" : "") +
        "</div>" +
        '<ul class="org-tree">' + children.map(nodeHtml).join("") + "</ul>" +
        "</div>";
      bindToggles(treeRoot);
      if (window.Fx) window.Fx.stagger(treeRoot.querySelector(".org-tree"), ".org-node");
    }).catch(function (err) {
      treeRoot.innerHTML = '<div class="error-box">조직도를 불러오지 못했습니다: ' + A.esc(err.message) + "</div>";
    });
  }

  var expandAll = document.getElementById("orgExpandAll");
  var collapseAll = document.getElementById("orgCollapseAll");
  if (expandAll) expandAll.addEventListener("click", function () { setAll(true); });
  if (collapseAll) collapseAll.addEventListener("click", function () { setAll(false); });

  load();
})();
