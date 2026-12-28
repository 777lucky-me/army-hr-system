/* 육군 소식 목록 */
(function () {
  "use strict";
  var A = window.AHR;
  var state = { category: "전체", q: "" };

  function renderTabs(categories) {
    var root = document.getElementById("newsTabs");
    if (!root) return;
    var cats = ["전체"].concat(categories || []);
    root.innerHTML = cats.map(function (c) {
      return '<a class="tab' + (c === state.category ? " is-active" : "") + '" href="/news" data-cat="' + A.esc(c) + '">' + A.esc(c) + "</a>";
    }).join("");
    Array.prototype.forEach.call(root.querySelectorAll(".tab"), function (tab) {
      tab.addEventListener("click", function (ev) {
        ev.preventDefault();
        state.category = tab.getAttribute("data-cat");
        load();
      });
    });
    if (window.AHR && window.AHR.syncTabs) window.AHR.syncTabs(root);
  }

  function load() {
    var root = document.getElementById("newsList");
    var params = [];
    if (state.category && state.category !== "전체") params.push("category=" + encodeURIComponent(state.category));
    if (state.q) params.push("q=" + encodeURIComponent(state.q));
    var url = "/api/public/news" + (params.length ? "?" + params.join("&") : "");
    root.innerHTML = '<div class="empty"><strong>불러오는 중…</strong></div>';
    A.api(url).then(function (data) {
      renderTabs(data.categories);
      if (!data.items.length) {
        root.innerHTML = A.emptyBox("등록된 소식이 없습니다", state.q ? "다른 검색어로 다시 시도해 보세요." : "새 소식이 올라오면 이곳에 보입니다.");
        return;
      }
      root.innerHTML = data.items.map(function (n) {
        return '<a class="notice-item" href="/news/' + n.id + '">' +
          '<div class="ni-title">' + (n.pinned ? '<span class="chip chip-gold">고정</span>' : "") + A.esc(n.title) + "</div>" +
          '<div class="ni-meta"><span class="chip">' + A.esc(n.category) + "</span><span>" + A.esc(n.created_at_kst || A.fmtKST(n.created_at)) + "</span><span>" + A.esc(n.author) + "</span></div>" +
          '<div class="ni-excerpt">' + A.esc(n.excerpt) + "</div></a>";
      }).join("");
      if (window.Fx) window.Fx.stagger(root, ".notice-item");
    }).catch(function (err) {
      if (err.code === "QUERY_TOO_SHORT") {
        A.toast(err.message, "error");
        state.q = "";
        load();
        return;
      }
      root.innerHTML = '<div class="error-box">소식을 불러오지 못했습니다: ' + A.esc(err.message) + "</div>";
    });
  }

  var form = document.getElementById("newsSearchForm");
  if (form) {
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var q = document.getElementById("newsQuery").value.trim();
      if (q && q.length < 2) {
        A.toast("검색어를 2글자 이상 입력하십시오.", "error");
        return;
      }
      state.q = q;
      load();
    });
  }

  load();
})();
