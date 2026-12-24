/* Apex Forge Website Checkup — ask for a lost report link by email.
   The link itself never comes back to this page: it goes to the inbox that paid. */
(function () {
  "use strict";

  var C = (typeof module !== "undefined" && module.exports) ? require("./common.js") : window.ApexCommon;
  var EMAILED_MESSAGE = "We've emailed the links to that address if we found any. It can take a few minutes; check your spam folder too. " +
    "Use the email you typed at checkout. We send at most two of these an hour for one website.";

  function init(doc, win) {
    var cfg = C.getConfig(win);
    var form = doc.getElementById("find-form");
    var email = doc.getElementById("find-email");
    var site = doc.getElementById("find-site");
    var btn = doc.getElementById("find-btn");
    var status = doc.getElementById("find-status");
    if (!form || !email || !site || !btn || !status) return;

    function showStatus(text, isError, spinning) {
      C.clear(status);
      if (spinning) status.appendChild(C.el(doc, "span", { className: "spinner", attrs: { "aria-hidden": "true" } }));
      status.appendChild(doc.createTextNode(text));
      status.className = "status" + (isError ? " error" : "");
      status.hidden = false;
    }

    if (!cfg.apiOk) {
      btn.disabled = true;
      showStatus("Report lookup isn't switched on yet. Please come back soon.", true, false);
      return;
    }

    var busy = false;
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      if (busy) return;
      var e = (email.value || "").trim(), s = (site.value || "").trim();
      if (!e || !s) {
        showStatus("Enter both the email you paid with and your website.", true, false);
        return;
      }
      busy = true;
      btn.disabled = true;
      showStatus("Sending your request…", false, true);
      C.fetchJson(cfg.apiBase + "/api/find", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: e.slice(0, 254), website: s.slice(0, 300) })
      }, 90000, function () { showStatus(C.WAKE_MESSAGE, false, true); }, 8000)
        .then(function (r) {
          if (r.status === 200 && r.data && r.data.ok === true && r.data.emailed === true) {
            showStatus(EMAILED_MESSAGE, false, false);
          } else if (r.data && r.data.emails_off === true && cfg.supportEmail) {
            showStatus("We can't email report links yet. Write to us from the email address you paid with, " +
              "and we'll send your link there: ", true, false);
            var a = C.el(doc, "a", { text: cfg.supportEmail });
            a.setAttribute("href", "mailto:" + cfg.supportEmail);     // checked in getConfig
            status.appendChild(a);
          } else {
            showStatus(C.errorText(r.data, "Something went wrong. Please try again in a minute."), true, false);
          }
        }, function () { showStatus(C.NETWORK_MESSAGE, true, false); })
        .catch(function () { showStatus("Something went wrong. Please try again.", true, false); })
        .then(function () { busy = false; btn.disabled = false; });
    });
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { init: init, EMAILED_MESSAGE: EMAILED_MESSAGE };
  } else {
    init(document, window);
  }
})();
