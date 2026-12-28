/* 부대 안내 — 일정 + 19계급 + 21보직 + 5단계 권한 매트릭스 */
(function () {
  "use strict";
  var A = window.AHR;

  var schedEl = document.getElementById("guideSchedule");
  A.api("/api/public/overview").then(function (data) {
    var upcoming = data.settlement.upcoming || [];
    if (!upcoming.length) {
      schedEl.innerHTML = '<li class="muted">예정된 일정이 없습니다.</li>';
      return;
    }
    schedEl.innerHTML = upcoming.map(function (s) {
      var dday = s.d_day === 0 ? "오늘" : "D-" + s.d_day;
      return '<li class="' + (s.is_first ? "is-first" : "") + '"><span class="sch-date">' + A.esc(A.settleDateLabel(s)) +
        '</span><span class="sch-label">' + A.esc(s.label) + '</span><span class="sch-dday">' + A.esc(dday) + "</span></li>";
    }).join("");
  }).catch(function () {
    schedEl.innerHTML = '<li class="muted">일정을 불러오지 못했습니다.</li>';
  });

  A.api("/api/public/ranks").then(function (data) {
    document.getElementById("guideRanks").innerHTML = data.items.map(function (r) {
      return '<tr><td class="num muted">' + r.order + "</td><td>" + A.rankBadge(r.name) + "</td>" +
        '<td><span class="chip">' + A.esc(r.group) + '</span></td><td class="small muted">' + r.level + " / " +
        (data.groups.filter(function (g) { return g.group === r.group; })[0] || { ranks: [] }).ranks.length + "</td></tr>";
    }).join("");
  }).catch(function (err) {
    document.getElementById("guideRanks").innerHTML = '<tr><td colspan="4" class="muted">계급 정보를 불러오지 못했습니다: ' + A.esc(err.message) + "</td></tr>";
  });

  A.api("/api/public/positions").then(function (data) {
    var s = data.summary;
    document.getElementById("positionSummaryText").textContent =
      "— 전체 " + s.total + "종 · 보유 " + s.filled + " · 공석 " + s.vacant + " (충원율 " + s.fill_rate + "%)";
    document.getElementById("guidePositions").innerHTML = data.items.map(function (p) {
      var holders = p.holders.length
        ? p.holders.map(function (h) {
            return '<span class="org-person"><span class="avatar" aria-hidden="true">' + A.esc((h.display_name || "?").charAt(0)) + "</span>" +
              A.esc(h.display_name) + " " + A.rankBadge(h.rank, { noName: true }) + "</span>";
          }).join(" ")
        : '<span class="chip chip-muted">공석</span>';
      return '<tr><td class="num muted">' + p.sort_order + "</td><td>" + A.positionChip(p) +
        (p.description ? '<div class="small muted">' + A.esc(p.description) + "</div>" : "") + "</td>" +
        '<td><span class="chip">' + A.esc(p.category) + "</span></td><td>" + A.esc(p.scope_label) + "</td>" +
        '<td class="small">' + A.esc(p.rank_hint || "—") + "</td><td>" + holders + "</td></tr>";
    }).join("");
  }).catch(function (err) {
    document.getElementById("guidePositions").innerHTML = '<tr><td colspan="6" class="muted">보직 정보를 불러오지 못했습니다: ' + A.esc(err.message) + "</td></tr>";
  });

  A.api("/api/public/meta").then(function (meta) {
    var tiers = meta.tiers;
    document.getElementById("guideMatrix").innerHTML = meta.permission_matrix.map(function (row) {
      return "<tr><td><strong>" + A.esc(row.label) + '</strong><div class="small muted mono">' + A.esc(row.permission) + "</div></td>" +
        tiers.map(function (t) {
          return '<td class="center">' + (row.tiers[t.tier] ? '<span class="yes">●</span>' : '<span class="no">—</span>') + "</td>";
        }).join("") + "</tr>";
    }).join("");
  }).catch(function (err) {
    document.getElementById("guideMatrix").innerHTML = '<tr><td colspan="6" class="muted">권한 정보를 불러오지 못했습니다: ' + A.esc(err.message) + "</td></tr>";
  });
})();
