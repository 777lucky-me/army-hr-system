/* 홈(육군 소개) — 공개 개요 API 렌더링 */
(function () {
  "use strict";
  var A = window.AHR;
  var cdTimer = null;

  function setStat(key, value) {
    var el = document.querySelector('[data-stat="' + key + '"]');
    if (el) el.textContent = value;
  }

  function renderCommand(positions) {
    var root = document.getElementById("homeCommand");
    if (!root) return;
    if (!positions || !positions.length) {
      root.innerHTML = A.emptyBox("지휘부 정보 없음");
      return;
    }
    root.innerHTML = positions.map(function (p) {
      var holder = p.holders && p.holders.length
        ? p.holders.map(function (h) { return '<span class="chip chip-gold">' + A.esc(h.display_name) + " · " + A.esc(h.rank || "") + "</span>"; }).join(" ")
        : '<span class="chip chip-muted">공석</span>';
      return '<div class="row" style="justify-content: space-between; gap: 8px;">' +
        '<span class="small" style="font-weight: 700;">' + A.esc(p.position_name) + "</span>" + holder + "</div>";
    }).join("");
  }

  function renderSchedule(upcoming) {
    var root = document.getElementById("homeSchedule");
    if (!root) return;
    if (!upcoming || !upcoming.length) {
      root.innerHTML = '<li class="muted">예정된 일정이 없습니다.</li>';
      return;
    }
    root.innerHTML = upcoming.map(function (s) {
      var dday = s.d_day === 0 ? "오늘" : "D-" + s.d_day;
      return '<li class="' + (s.is_first ? "is-first" : "") + '">' +
        '<span class="sch-date">' + A.esc(A.settleDateLabel(s)) + "</span>" +
        '<span class="sch-label">' + A.esc(s.label) + "</span>" +
        '<span class="sch-dday">' + A.esc(dday) + "</span></li>";
    }).join("");
  }

  function renderCountdown(next) {
    var title = document.getElementById("cdTitle");
    var at = document.getElementById("cdAt");
    var cells = document.getElementById("cdCells");
    if (!next) {
      if (title) title.textContent = "예정된 결산이 없습니다";
      if (cells) cells.classList.add("hidden");
      return;
    }
    if (title) title.textContent = next.label + " · " + A.settleDateLabel(next);
    if (at) at.textContent = "결산 시각: " + A.fmtKST(next.at) + " KST";
    if (cdTimer) clearInterval(cdTimer);
    cdTimer = A.startCountdown(cells, next.at, function () {
      setTimeout(load, 1500);
    });
  }

  function renderRanks(groups) {
    var root = document.getElementById("homeRanks");
    if (!root) return;
    root.innerHTML = (groups || []).map(function (g) {
      return '<div style="width: 100%;"><div class="small muted" style="margin: 6px 0 4px; font-weight: 700;">' + A.esc(g.group) + " <span style=\"opacity: .7;\">" + A.esc(g.en) + "</span></div>" +
        '<div class="chip-list">' + g.ranks.map(function (r) { return A.rankBadge(r); }).join("") + "</div></div>";
    }).join("");
  }

  function load() {
    A.api("/api/public/overview").then(function (data) {
      var s = data.stats;
      setStat("members", s.members + "명");
      setStat("ranks_total", s.ranks_total + "단계");
      setStat("positions_filled", s.positions_filled + " / " + s.positions_total);
      setStat("positions_sub", "보직 충원율 " + s.position_fill_rate + "% · 공석 " + s.positions_vacant + "종");
      setStat("units", s.units + "개");
      setStat("units_sub", "대대 " + s.kind_counts.battalion + " · 중대 " + s.kind_counts.company + " · 특수임무대 " + s.kind_counts.detachment + " · 참모부 " + s.kind_counts.staff);

      renderCountdown(data.settlement.next_settlement);
      renderSchedule(data.settlement.upcoming);
      renderCommand(data.command_positions);
      renderRanks(data.rules.rank_groups);

      var unitsRoot = document.getElementById("homeUnits");
      if (unitsRoot) {
        unitsRoot.innerHTML = data.units.map(function (u) {
          return '<tr><td><a href="/units/' + A.esc(u.slug) + '"><strong>' + A.esc(u.name) + "</strong></a></td>" +
            '<td><span class="chip">' + A.esc(u.kind_label) + "</span></td>" +
            '<td class="num">' + A.fmtNumber(u.total_count) + "명</td></tr>";
        }).join("") || '<tr><td colspan="3" class="muted">편제 정보가 없습니다.</td></tr>';
      }

      var newsRoot = document.getElementById("homeNotices");
      if (newsRoot) {
        if (!data.latest_notices.length) {
          newsRoot.innerHTML = A.emptyBox("등록된 소식이 없습니다", "새 소식이 올라오면 이곳에 보입니다.");
        } else {
          newsRoot.innerHTML = data.latest_notices.map(function (n) {
            return '<a class="notice-item" href="/news/' + n.id + '">' +
              '<div class="ni-title">' + (n.pinned ? '<span class="chip chip-gold">고정</span>' : "") + A.esc(n.title) + "</div>" +
              '<div class="ni-meta"><span>' + A.esc(n.category) + "</span><span>" + A.esc(n.created_at_kst || A.fmtKST(n.created_at)) + "</span><span>" + A.esc(n.author) + "</span></div>" +
              "</a>";
          }).join("");
        }
      }
      if (window.Fx) window.Fx.stagger(document.getElementById("homeStats"), ".stat");
      if (window.Fx && newsRoot) window.Fx.stagger(newsRoot, ".notice-item");
    }).catch(function (err) {
      var newsRoot = document.getElementById("homeNotices");
      if (newsRoot) newsRoot.innerHTML = '<div class="error-box">개요를 불러오지 못했습니다: ' + A.esc(err.message) + "</div>";
    });
  }

  load();
})();
