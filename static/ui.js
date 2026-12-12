// Shared UI: dateline + model status badge. Theme follows the
// device setting in CSS (prefers-color-scheme); no toggle, no storage.
(function () {

  document.addEventListener("DOMContentLoaded", function () {
    // Masthead dateline: today's date, set locally, no request made.
    var dateline = document.querySelector("[data-dateline]");
    if (dateline) {
      dateline.textContent = new Date().toLocaleDateString("en-IN", {
        weekday: "long", day: "numeric", month: "long", year: "numeric"
      });
    }

    // Model status badge, fed by the public health endpoint.
    var badge = document.getElementById("api-status");
    if (badge && window.fetch) {
      fetch("/api/v1/health")
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (data.model_ready || data.model_loaded) {
            badge.textContent = "Model ready · v" + data.version;
            badge.classList.add("ok");
          } else {
            badge.textContent = "Model unavailable";
            badge.classList.add("warn");
          }
        })
        .catch(function () {
          badge.textContent = "Status unavailable";
          badge.classList.add("warn");
        });
    }
  });
})();

// Password UX: reward early, punish late. Rules turn green the moment
// they are met; missing rules are only flagged after blur or submit,
// in calm amber, never red. Common passwords rejected here and server.
(function () {
  var COMMON = ("123456 123456789 12345678 12345 1234567 qwerty password " +
    "1234567890 111111 123123 abc123 1234 password1 iloveyou 1q2w3e4r " +
    "000000 qwerty123 zaq12wsx dragon sunshine princess letmein 654321 " +
    "monkey 27653 1qaz2wsx 123321 qwertyuiop superman asdfghjkl master " +
    "hello freepass shadow ashley football jesus michael ninja mustang " +
    "password123 admin welcome login princess1 solo starwars whatever1 " +
    "freedom trustno1 batman passw0rd p@ssw0rd india123 cricket sachin123 " +
    "computer internet samsung google facebook youtube twitter instagram " +
    "whatsapp narendra modi123 rahul123 priya123 anjali123 rohit123 " +
    "virat123 dhoni123 mumbai delhi123 pune123").split(" ");
  var BASES = COMMON.filter(function (w) {
    return /^[a-z]+$/.test(w) && w.length >= 5;
  });
  function isCommon(value) {
    var v = value.toLowerCase();
    if (COMMON.indexOf(v) !== -1) return true;
    if (BASES.indexOf(v.replace(/[0-9!@#$%^&*._-]+$/, "")) !== -1) return true;
    if (v && new Set(v).size <= 2) return true;
    return ["0123456789", "abcdefghijklmnopqrstuvwxyz", "qwertyuiop",
      "asdfghjkl", "zxcvbnm"].some(function (seq) {
        return seq.indexOf(v) !== -1 ||
          seq.split("").reverse().join("").indexOf(v) !== -1;
      });
  }
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-password-toggle]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var input = btn.parentElement.querySelector(".password-input");
        if (!input) return;
        var show = input.type === "password";
        input.type = show ? "text" : "password";
        btn.textContent = show ? "Hide" : "Show";
        btn.setAttribute("aria-pressed", show ? "true" : "false");
        btn.setAttribute("aria-label",
          btn.getAttribute("aria-label").replace(show ? "Show" : "Hide",
                                                show ? "Hide" : "Show"));
        input.focus();
      });
    });

    document.querySelectorAll("[data-new-password]").forEach(function (input) {
      var box = input.closest("form").querySelector("[data-password-feedback]");
      if (!box) return;
      var meter = box.querySelector(".password-meter span");
      var message = box.querySelector(".password-message");
      var touched = false;
      function check() {
        var v = input.value;
        var rules = {
          length: v.length >= 8,
          letter: /[A-Za-z]/.test(v),
          number: /[0-9]/.test(v),
          common: v.length > 0 && !isCommon(v)
        };
        var met = Object.keys(rules).filter(function (k) { return rules[k]; }).length;
        box.querySelectorAll("[data-rule]").forEach(function (li) {
          var ok = rules[li.getAttribute("data-rule")];
          li.classList.toggle("is-met", !!ok);
          li.classList.toggle("is-late", touched && !ok && v.length > 0);
        });
        var score = met;
        if (v.length >= 12) score += 1;
        if (/[^A-Za-z0-9]/.test(v)) score += 1;
        if (/[a-z]/.test(v) && /[A-Z]/.test(v)) score += 1;
        var label = !v ? "" : score <= 2 ? "weak" : score <= 4 ? "fair"
          : score <= 5 ? "good" : "strong";
        input.setAttribute("data-strength", label);
        box.setAttribute("data-strength", label);
        meter.style.transform = "scaleX(" + (!v ? 0 : Math.min(100, score * 15) / 100) + ")";
        message.classList.remove("is-good", "is-late");
        if (!v) {
          message.textContent = "Use 8 or more characters with letters and numbers. Longer is stronger.";
        } else if (met === 4) {
          message.textContent = label === "strong"
            ? "Strong password. Nicely done."
            : "Good password. Longer would be even stronger.";
          message.classList.add("is-good");
        } else if (touched) {
          message.textContent = !rules.common && v.length >= 8
            ? "That one is too common and easy to guess. Try a less predictable phrase."
            : "Nearly there. Check the items below.";
          message.classList.add("is-late");
        } else {
          message.textContent = "Keep going. Longer is stronger.";
        }
        return met === 4;
      }
      input.addEventListener("input", check);
      input.addEventListener("blur", function () { touched = true; check(); });
      input.closest("form").addEventListener("submit", function (event) {
        touched = true;
        if (!check()) { event.preventDefault(); input.focus(); }
      });
      check();
    });

    document.querySelectorAll("[data-confirm-password]").forEach(function (input) {
      var target = document.getElementById(input.getAttribute("data-confirm-password"));
      var message = document.getElementById("confirm-message");
      if (!target || !message) return;
      var touched = false;
      function check() {
        message.classList.remove("is-good", "is-late");
        if (!input.value) { message.textContent = ""; return true; }
        if (input.value === target.value) {
          message.textContent = "Passwords match.";
          message.classList.add("is-good"); return true;
        }
        if (touched) {
          message.textContent = "These do not match yet.";
          message.classList.add("is-late");
        } else { message.textContent = ""; }
        return false;
      }
      input.addEventListener("input", check);
      target.addEventListener("input", check);
      input.addEventListener("blur", function () { touched = true; check(); });
      input.closest("form").addEventListener("submit", function (event) {
        touched = true;
        if (!check()) { event.preventDefault(); input.focus(); }
      });
    });
  });
})();
