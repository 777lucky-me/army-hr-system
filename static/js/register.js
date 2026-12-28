/* 회원가입(Discord 전용) — Discord 인증 후 계층형 전입 신청 제출 */
(function () {
  "use strict";
  var A = window.AHR;
  var form = document.getElementById("registerForm");
  if (!form) return;

  var unitSel = document.getElementById("regUnit");
  var batSel = document.getElementById("regBattalion");
  var compSel = document.getElementById("regCompany");
  var posSel = document.getElementById("regPosition");
  var rankSel = document.getElementById("regRank");
  var summaryEl = document.getElementById("regSummary");
  var hierarchy = null;
  var metaCache = null;
  var lastSummaryHtml = "";

  function renderSummary(sel) {
    if (!summaryEl) return;
    var html;
    if (!sel || !sel.top_unit_id) {
      html = '<span class="summary-placeholder">부대(보직군) → 대대 → 중대 → 배치 보직 → 배치 계급을 선택하십시오.</span>';
    } else {
      var path = [sel.top_unit_name, sel.battalion, sel.company].filter(Boolean).join(" · ");
      var tail = [sel.position_name, sel.rank].filter(Boolean).join(" · ");
      var approver = A.enlistmentApproverLabel(metaCache, sel);
      html = '<span class="summary-key">선택</span><strong>' + A.esc(path) + "</strong>" +
        (tail ? '<span class="summary-sep">—</span><span>' + A.esc(tail) + "</span>" : "") +
        (approver ? '<span class="approver-badge">승인권자 · ' + A.esc(approver) + "</span>" : "");
    }
    if (html === lastSummaryHtml) return;
    lastSummaryHtml = html;
    summaryEl.innerHTML = html;
    if (window.Fx && window.Fx.flash) window.Fx.flash(summaryEl);
  }

  // 공개 메타로 계층형 선택기 구성 (부대 → 대대 → 중대 → 직책 → 계급)
  A.api("/api/public/meta").then(function (meta) {
    metaCache = meta;
    hierarchy = A.bindUnitHierarchy({
      meta: meta,
      unit: unitSel,
      battalion: batSel,
      company: compSel,
      position: posSel,
      rank: rankSel,
      defaultPositionName: "일반병",
      defaultRank: "이병",
      onChange: renderSummary
    });
    renderSummary(hierarchy.selection());
  }).catch(function (err) {
    A.toast("전입 신청 양식을 불러오지 못했습니다: " + err.message, "error");
  });

  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    if (!hierarchy) { A.toast("양식을 불러오는 중입니다. 잠시 후 다시 시도하십시오.", "error"); return; }
    var sel = hierarchy.selection();
    if (!sel.top_unit_id) { A.toast("부대(보직군)를 선택하십시오.", "error"); return; }
    if (sel.has_children && !sel.battalion) { A.toast("대대를 선택하십시오.", "error"); return; }
    if (!sel.unit_id) { A.toast("중대를 선택하십시오.", "error"); return; }
    if (!sel.position_id) { A.toast("배치 보직을 선택하십시오.", "error"); return; }
    if (!sel.rank) { A.toast("배치 계급을 선택하십시오.", "error"); return; }

    var btn = document.getElementById("registerSubmit");
    btn.disabled = true;
    A.api("/api/hq/enlistments", {
      method: "POST",
      body: {
        desired_unit_id: sel.unit_id,
        battalion: sel.battalion,
        company: sel.company,
        desired_position_id: sel.position_id,
        desired_rank: sel.rank,
        note: document.getElementById("regNote").value.trim() || null
      }
    }).then(function () {
      if (window.Fx) { window.Fx.play("login"); window.Fx.stamp("전입", sel.top_unit_name || "신청"); }
      A.toast("전입 신청을 접수했습니다. 소속 본부 승인권자의 승인을 기다려 주십시오.", "ok");
      setTimeout(function () { location.href = "/hq"; }, 900);
    }).catch(function (err) {
      btn.disabled = false;
      if (window.Fx) window.Fx.play("error");
      A.toast(err.message || "전입 신청 실패", "error");
    });
  });
})();
