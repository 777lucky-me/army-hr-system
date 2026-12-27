/* 약관·개인정보 동의 */
(function () {
  "use strict";
  var A = window.AHR;
  var next = window.AHR_NEXT || "/hq";
  var agree = document.getElementById("consentAgree");
  var submit = document.getElementById("consentSubmit");
  var decline = document.getElementById("consentDecline");

  agree.addEventListener("change", function () {
    submit.disabled = !agree.checked;
  });

  submit.addEventListener("click", function () {
    if (!agree.checked) return;
    submit.disabled = true;
    A.api("/api/consent", { method: "POST", body: { agree: true } }).then(function () {
      if (window.Fx) window.Fx.play("login");
      location.href = next;
    }).catch(function (err) {
      submit.disabled = false;
      A.toast(err.message || "동의 처리 실패", "error");
    });
  });

  decline.addEventListener("click", function () {
    A.api("/auth/logout", { method: "POST" }).then(function () {
      location.href = "/";
    }).catch(function () {
      location.href = "/";
    });
  });
})();
