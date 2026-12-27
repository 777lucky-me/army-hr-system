/* 회원가입 — 계정 생성 + 전입 신청 자동 등록 */
(function () {
  "use strict";
  var A = window.AHR;

  // 희망 부대 · 보직 선택지 (공개 메타)
  A.api("/api/public/meta").then(function (meta) {
    var units = meta.units.filter(function (u) { return u.kind !== "root"; });
    var unitSel = document.getElementById("regUnit");
    var posSel = document.getElementById("regPosition");
    if (unitSel) {
      unitSel.innerHTML = units.map(function (u) {
        return '<option value="' + u.id + '">' + A.esc(u.name) + " (" + A.esc(u.kind_label) + ")</option>";
      }).join("");
    }
    if (posSel) {
      posSel.innerHTML = meta.positions.map(function (p) {
        return '<option value="' + p.id + '">' + A.esc(p.name) + " (" + A.esc(p.scope_label) + ")</option>";
      }).join("");
      // 기본 보직: 일반병
      var general = meta.positions.filter(function (p) { return p.name === "일반병"; })[0];
      if (general) posSel.value = general.id;
    }
  }).catch(function (err) {
    A.toast("가입 양식을 불러오지 못했습니다: " + err.message, "error");
  });

  var form = document.getElementById("registerForm");
  if (!form) return;
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var loginId = document.getElementById("regLoginId").value.trim();
    var displayName = document.getElementById("regDisplayName").value.trim();
    var pw = document.getElementById("regPassword").value;
    var pw2 = document.getElementById("regPassword2").value;
    var unitId = Number(document.getElementById("regUnit").value);
    var posId = Number(document.getElementById("regPosition").value);
    if (!/^[A-Za-z0-9_]{3,20}$/.test(loginId)) { A.toast("아이디는 영문·숫자·밑줄(_) 3~20자로 입력하세요.", "error"); return; }
    if (!displayName) { A.toast("표시 이름을 입력하세요.", "error"); return; }
    if (pw.length < 6) { A.toast("비밀번호는 6자 이상이어야 합니다.", "error"); return; }
    if (pw !== pw2) { A.toast("비밀번호 확인이 일치하지 않습니다.", "error"); return; }
    if (!unitId) { A.toast("희망 부대를 선택하세요.", "error"); return; }

    var btn = document.getElementById("registerSubmit");
    btn.disabled = true;
    A.api("/api/auth/register", {
      method: "POST",
      body: {
        login_id: loginId,
        display_name: displayName,
        password: pw,
        desired_unit_id: unitId,
        desired_position_id: posId || null,
        note: document.getElementById("regNote").value.trim() || null
      }
    }).then(function (data) {
      if (window.Fx) { window.Fx.play("login"); window.Fx.stamp("입대", displayName); }
      setTimeout(function () { location.href = data.redirect || "/consent?next=/hq"; }, 900);
    }).catch(function (err) {
      btn.disabled = false;
      if (window.Fx) window.Fx.play("error");
      A.toast(err.message || "회원가입 실패", "error");
    });
  });
})();
