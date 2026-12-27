/* 로그인 — 로컬 계정(아이디·비밀번호) + DEMO 총관리자 원클릭 */
(function () {
  "use strict";
  var A = window.AHR;
  var next = window.AHR_NEXT || "/hq";

  // 로컬 로그인
  var form = document.getElementById("localLoginForm");
  if (form) {
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var loginId = document.getElementById("loginId").value.trim();
      var password = document.getElementById("loginPassword").value;
      if (!loginId || !password) { A.toast("아이디와 비밀번호를 입력하세요.", "error"); return; }
      var btn = document.getElementById("loginSubmit");
      btn.disabled = true;
      A.api("/api/auth/login", { method: "POST", body: { login_id: loginId, password: password } }).then(function (data) {
        if (window.Fx) window.Fx.play("login");
        setTimeout(function () { location.href = data.redirect || next; }, 120);
      }).catch(function (err) {
        btn.disabled = false;
        if (window.Fx) window.Fx.play("denied");
        A.toast(err.message || "로그인 실패", "error");
      });
    });
  }

  // DEMO 총관리자 원클릭
  var buttons = document.querySelectorAll("[data-demo-tier]");
  Array.prototype.forEach.call(buttons, function (btn) {
    btn.addEventListener("click", function () {
      var tier = btn.getAttribute("data-demo-tier");
      btn.disabled = true;
      if (window.Fx) window.Fx.play("login");
      A.api("/auth/demo", { method: "POST", body: { tier: tier, next: next } }).then(function (data) {
        if (window.Fx) window.Fx.play("login");
        setTimeout(function () { location.href = data.redirect || next; }, 140);
      }).catch(function (err) {
        btn.disabled = false;
        A.toast(err.message || "데모 로그인 실패", "error");
      });
    });
  });
})();
