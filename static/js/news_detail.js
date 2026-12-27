/* 소식 상세 */
(function () {
  "use strict";
  var A = window.AHR;
  var id = window.AHR_NOTICE_ID;
  var titleEl = document.getElementById("ndTitle");
  var metaEl = document.getElementById("ndMeta");
  var article = document.getElementById("ndArticle");

  A.api("/api/public/news/" + id).then(function (data) {
    var n = data.notice;
    document.title = n.title + " — 대한민국 육군 인사행정체계";
    titleEl.textContent = n.title;
    metaEl.innerHTML = '<span class="chip">' + A.esc(n.category) + "</span> " + A.esc(n.created_at_kst || A.fmtKST(n.created_at)) + " · " + A.esc(n.author) + (n.pinned ? ' · <span class="chip chip-gold">고정</span>' : "");
    article.innerHTML =
      '<div class="row" style="margin-bottom: 12px;">' + (n.pinned ? '<span class="chip chip-gold">고정</span>' : "") +
      '<span class="chip chip-navy">' + A.esc(n.category) + "</span>" +
      '<span class="small muted">' + A.esc(n.created_at_kst || A.fmtKST(n.created_at)) + " · " + A.esc(n.author) + "</span></div>" +
      '<div class="notice-body">' + A.esc(n.body) + "</div>" +
      (n.updated_at_kst ? '<p class="small muted" style="margin-top: 16px;">수정: ' + A.esc(n.updated_at_kst) + "</p>" : "");
  }).catch(function (err) {
    titleEl.textContent = "소식을 찾을 수 없습니다";
    metaEl.textContent = "";
    article.innerHTML = '<div class="error-box">' + A.esc(err.message) + "</div>";
  });
})();
