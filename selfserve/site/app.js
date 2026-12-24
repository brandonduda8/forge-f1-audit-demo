/* Apex Forge Website Checkup: landing page + free mini-check.
   All API data is rendered with textContent / text nodes only. */
(function () {
  "use strict";

  var C = (typeof module !== "undefined" && module.exports) ? require("./common.js") : window.ApexCommon;

  var PRICING_HREFS = ["#price", "index.html#price"];

  /* A website we can't check fairly: say so first, show the little we saw, offer nothing to buy. */
  function isLimited(data) {
    return !!(data.limited && typeof data.limited === "object") || !C.gradeKey(data.grade);
  }

  function renderLimited(doc, data) {
    var el = C.el;
    var site = C.str(data.site, 200) || "this website";
    var lim = data.limited && typeof data.limited === "object" ? data.limited : {};
    var reason = C.str(lim.reason, 300).trim().replace(/[.]+$/, "");
    var wrap = el(doc, "div", { className: "result-inner", attrs: { "data-limited": "" } });
    wrap.appendChild(el(doc, "h3", { text: "We can't check " + site + " fairly" }));
    wrap.appendChild(el(doc, "p", { text: reason ? "The reason: " + reason + "." : "Too little of it can be read by our checker." }));
    wrap.appendChild(el(doc, "p", { text: "This is a limit of our checker, not a fault of your website. So we give no grade, and we won't sell you a report for it." }));
    var found = [];
    (Array.isArray(data.top) ? data.top.slice(0, 3) : []).forEach(function (x) { if (x && x.title) found.push(x); });
    (Array.isArray(data.sections) ? data.sections : []).slice(0, 4).forEach(function (x) { if (x && x.top && x.top.title) found.push(x.top); });
    var passed = C.num(data.passed);
    if (found.length || passed) wrap.appendChild(el(doc, "h4", { text: "The little we could check" }));
    if (found.length) {
      wrap.appendChild(el(doc, "ul", { className: "issues" }, found.map(function (x) {
        return el(doc, "li", {}, [C.severityBadge(doc, x.severity), el(doc, "span", { text: C.str(x.title, 300) })]);
      })));
    }
    if (passed) wrap.appendChild(el(doc, "p", { className: "muted small", text: Math.round(passed) + (Math.round(passed) === 1 ? " thing was fine." : " things were fine.") }));
    var when = C.formatDate(data.measured_at);
    if (when) wrap.appendChild(el(doc, "p", { className: "muted small", text: "Checked " + when + "." }));
    return wrap;
  }

  /* Pure: build the mini-check result node from a 200 response.
     opts.pricingHref: where the plans are ("#price" on the home page, "index.html#price" elsewhere). */
  function renderMiniResult(doc, data, cfg, opts) {
    opts = opts || {};
    data = data || {};
    if (isLimited(data)) return renderLimited(doc, data);
    var pricingHref = PRICING_HREFS.indexOf(opts.pricingHref) >= 0 ? opts.pricingHref : "#price";
    var el = C.el;
    var site = C.str(data.site, 200) || "your site";
    var top = Array.isArray(data.top) ? data.top.slice(0, 3) : [];
    var failing = C.num(data.failing);
    var passed = C.num(data.passed);
    var notMeasured = C.num(data.not_measured);

    var wrap = el(doc, "div", { className: "result-inner" });

    wrap.appendChild(el(doc, "div", { className: "result-head" }, [
      C.gradeBadge(doc, data.grade),
      el(doc, "div", {}, [
        el(doc, "h3", { text: site }),
        el(doc, "p", { className: "score", text: C.scoreText(data.score) + (C.num(data.score) === null ? "" : "/100") }),
        C.str(data.grade_line, 500) ? el(doc, "p", { attrs: { "data-grade-line": "" }, text: C.str(data.grade_line, 500) }) : null
      ])
    ]));

    if (top.length) {
      wrap.appendChild(el(doc, "h4", { text: top.length === 1 ? "One thing to fix" : top.length + " things to fix" }));
      var list = el(doc, "ul", { className: "issues" });
      top.forEach(function (item) {
        item = item || {};
        list.appendChild(el(doc, "li", {}, [
          C.severityBadge(doc, item.severity),
          el(doc, "span", { text: C.str(item.title, 300) })
        ]));
      });
      wrap.appendChild(list);
    } else {
      wrap.appendChild(el(doc, "p", { text: "The free check found nothing to fix in your grade." }));
    }

    if (failing !== null && failing > top.length) {
      var more = Math.round(failing - top.length);
      wrap.appendChild(el(doc, "p", {
        className: "more",
        text: "We found " + more + " more. The full report looks at more things, and explains how to fix each one."
      }));
    }

    // Top problem in each separate section (accessibility; security and email trust)
    var secs = (Array.isArray(data.sections) ? data.sections : []).filter(function (x) { return x && typeof x === "object"; }).slice(0, 4);
    if (secs.length) {
      var sl = el(doc, "ul", { className: "issues sections" });
      secs.forEach(function (sec) {
        var name = C.str(sec.name, 60);
        var t = sec.top && typeof sec.top === "object" ? sec.top : null;
        var n = C.num(sec.failing);
        var extra = (n !== null && n > 1) ? " (" + Math.round(n - 1) + " more in the full report)" : "";
        sl.appendChild(el(doc, "li", {}, t ? [
          el(doc, "strong", { text: name + ": " }),
          C.severityBadge(doc, t.severity),
          el(doc, "span", { text: C.str(t.title, 300) + extra })
        ] : [
          el(doc, "strong", { text: name + ": " }),
          el(doc, "span", { text: C.num(sec.score) === null ? "the free check could not look at this" : "the free check found nothing to fix" })
        ]));
      });
      wrap.appendChild(sl);
    }

    var counts = [];
    if (passed !== null) counts.push(Math.round(passed) + (Math.round(passed) === 1 ? " thing is fine." : " things are fine."));
    if (notMeasured !== null && notMeasured > 0) counts.push("The free check has no answer for " + Math.round(notMeasured) +
      (Math.round(notMeasured) === 1 ? " thing." : " things.") + " The full report looks at more of them, and says why it can't check the rest.");
    if (counts.length) wrap.appendChild(el(doc, "p", { className: "muted small", text: counts.join(" ") }));

    var when = C.formatDate(data.measured_at);
    if (when) wrap.appendChild(el(doc, "p", { className: "muted small", text: "This was an automatic check, made once, on " + when + "." }));

    var cta = el(doc, "div", { className: "btn-row" });
    var canBuy = !!(cfg && cfg.payOk && cfg.sellsCheckup !== false);
    if (canBuy) {
      cta.appendChild(el(doc, "button", {
        className: "btn",
        text: "Get the full report for " + site + " (" + cfg.price + ")",
        attrs: { type: "button", "data-buy-checked": "" }
      }));
      cta.appendChild(C.localLink(doc, pricingHref, "Compare plans", "btn btn-secondary"));
    } else {
      cta.appendChild(C.localLink(doc, pricingHref, "See the full report", "btn"));
    }
    wrap.appendChild(cta);
    wrap.appendChild(el(doc, "p", { className: "status", attrs: { "data-buy-status": "", hidden: "" } }));
    if (canBuy) wrap.appendChild(el(doc, "p", {
      className: "muted small",
      text: "You pay on Square's secure checkout page. We never see your card details."
    }));
    return wrap;
  }

  function each(doc, sel, fn) {
    Array.prototype.forEach.call(doc.querySelectorAll(sel), fn);
  }

  /* Show prices and availability from GET /api/plans (see C.plansById), or, with plans null
     (the request failed), keep the one-time checkup and switch the rest off. */
  function applyPlans(doc, plans, cfg) {
    var ids = Object.keys(C.PLAN_NAMES);
    var anything = !plans || ids.some(function (id) { return !!(plans[id] && plans[id].available); });
    cfg.sellsCheckup = plans ? !!(plans.checkup && plans.checkup.available) : true;
    var payNote = doc.getElementById("pay-unavailable");
    if (payNote) payNote.hidden = cfg.payOk && anything;
    ids.forEach(function (id) {
      var p = plans ? plans[id] : null;
      var known = !!(p && p.cents);
      var available = plans ? !!(p && p.available) : id === "checkup";
      var price = known ? C.dollars(p.cents) : "";
      if (price) each(doc, '[data-plan-price="' + id + '"]', function (n) { n.textContent = price; });
      each(doc, '[data-plan-card="' + id + '"]', function (n) { n.hidden = id === "monitor" && !available; });
      each(doc, '[data-buy-plan="' + id + '"]', function (n) { n.disabled = !(cfg.payOk && available); });
      each(doc, '[data-plan-unavailable="' + id + '"]', function (n) { n.hidden = available || !cfg.payOk || !anything; });
      each(doc, '[data-if-plan="' + id + '"]', function (n) { n.hidden = !available; });
      each(doc, '[data-if-no-plan="' + id + '"]', function (n) { n.hidden = available; });
    });
    C.fillPlanTerms(doc, plans);
    if (plans && plans.checkup && plans.checkup.cents) {
      cfg.price = C.dollars(plans.checkup.cents);
      each(doc, "[data-price]", function (n) { n.textContent = cfg.price; });
    }
  }

  function usesPlans(doc) {
    return ["[data-plan-card]", "[data-buy-plan]", "[data-if-plan]", "[data-if-no-plan]", "[data-plan-price]"]
      .some(function (sel) { return doc.querySelectorAll(sel).length > 0; });
  }

  /* Resolves the plans it applied (plansById), or null when /api/plans couldn't be read. */
  function loadPlans(doc, cfg) {
    return C.loadPlans(cfg).then(function (plans) {
      applyPlans(doc, plans, cfg);
      return plans;
    });
  }

  function friendlyStatusMessage(status, data) {
    if (status === 429) return C.errorText(data, "Too many checks right now. Please wait a minute and try again.");
    if (status === 503) return C.errorText(data, "The checker is busy. Please try again in a minute.");
    if (status === 400 || status === 422) return C.errorText(data, "That website address didn't work. Check it and try again.");
    return C.errorText(data, "Something went wrong (code " + status + "). Please try again.");
  }

  function init(doc, win) {
    var cfg = C.getConfig(win);

    // Wake the free-tier server early; ignore the result.
    if (cfg.apiOk) {
      try { fetch(cfg.apiBase + "/health", { mode: "cors", credentials: "omit", cache: "no-store" }).catch(function () {}); }
      catch (e) { /* ignore */ }
    }

    Array.prototype.forEach.call(doc.querySelectorAll("[data-price]"), function (n) { n.textContent = cfg.price; });
    var payNote = doc.getElementById("pay-unavailable");
    if (payNote) payNote.hidden = cfg.payOk;
    var pricingHref = doc.getElementById("price") ? "#price" : "index.html#price";

    // Until GET /api/plans answers, only the one-time checkup can be bought.
    var plansKnown = false, plansNow = null;
    function initialButtons() {
      each(doc, "[data-buy-plan]", function (n) { n.disabled = !(cfg.payOk && n.getAttribute("data-buy-plan") === "checkup"); });
    }
    if (usesPlans(doc)) {
      initialButtons();
      if (cfg.apiOk) loadPlans(doc, cfg).then(function (p) { plansKnown = true; plansNow = p; });
      else { applyPlans(doc, null, cfg); plansKnown = true; }
    }

    // Back from Square's checkout: the browser may restore this page from its cache with the
    // plan buttons still disabled from the click. Put them back as the plans say.
    if (win && typeof win.addEventListener === "function") {
      win.addEventListener("pageshow", function (ev) {
        if (!ev || !ev.persisted) return;
        if (usesPlans(doc)) { if (plansKnown) applyPlans(doc, plansNow, cfg); else initialButtons(); }
        var bb = doc.getElementById("buy-btn");
        if (bb && !usesPlans(doc)) bb.disabled = !cfg.payOk;
        each(doc, "[data-buy-checked]", function (n) { n.disabled = !(cfg.payOk && cfg.sellsCheckup !== false); });
        [doc.getElementById("buy-status")].concat(Array.prototype.slice.call(doc.querySelectorAll("[data-buy-status]")))
          .forEach(function (n) { if (n) { n.hidden = true; n.textContent = ""; } });
      });
    }

    // Buying: our API makes a Square checkout for the website and plan, then the browser goes there.
    function buy(btn, website, statusNode, plan) {
      if (btn.disabled) return;
      btn.disabled = true;
      if (statusNode) {
        statusNode.textContent = "Opening the secure checkout…";
        statusNode.className = "status";
        statusNode.hidden = false;
      }
      C.startCheckout(win, cfg, website, plan || "checkup").then(function (r) {
        if (r.ok) return;
        btn.disabled = false;
        if (statusNode) {
          statusNode.textContent = r.message;
          statusNode.className = "status error";
          statusNode.hidden = false;
        }
      });
    }
    var buyForm = doc.getElementById("buy-form");
    var buyUrl = doc.getElementById("buy-url");
    var buyBtn = doc.getElementById("buy-btn");
    var buyStatus = doc.getElementById("buy-status");
    if (buyForm && buyUrl && buyBtn) {
      buyBtn.disabled = !cfg.payOk;
      buyForm.addEventListener("submit", function (ev) {
        ev.preventDefault();
        buy(buyBtn, buyUrl.value, buyStatus, "checkup");
      });
      each(doc, "[data-buy-plan]", function (b) {
        var plan = b.getAttribute("data-buy-plan");
        if (b === buyBtn || plan === "checkup") return;      // the form's own submit button
        b.addEventListener("click", function () {
          if (!buyUrl.value || !String(buyUrl.value).trim()) {
            if (buyStatus) {
              buyStatus.textContent = "Type your website address above first, for example yourbusiness.com";
              buyStatus.className = "status error";
              buyStatus.hidden = false;
            }
            if (buyUrl.focus) buyUrl.focus();
            return;
          }
          buy(b, buyUrl.value, buyStatus, plan);
        });
      });
    }

    var form = doc.getElementById("check-form");
    var input = doc.getElementById("site-url");
    var button = doc.getElementById("check-btn");
    var status = doc.getElementById("check-status");
    var result = doc.getElementById("check-result");
    if (!form || !input || !button || !status || !result) return;

    function showStatus(text, isError, spinning) {
      C.clear(status);
      if (spinning) status.appendChild(C.el(doc, "span", { className: "spinner", attrs: { "aria-hidden": "true" } }));
      status.appendChild(doc.createTextNode(text));
      status.className = "status" + (isError ? " error" : "");
      status.hidden = false;
    }

    if (!cfg.apiOk) {
      button.disabled = true;
      showStatus("The free check isn't switched on yet. Please come back soon.", true, false);
      return;
    }

    var busy = false;
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      if (busy) return;
      var value = (input.value || "").trim();
      if (!value) {
        showStatus("Type your website address first, for example yourbusiness.com", true, false);
        input.focus();
        return;
      }
      if (value.length > 300) {
        showStatus("That address is too long. Use just your homepage, for example yourbusiness.com", true, false);
        return;
      }
      busy = true;
      button.disabled = true;
      result.hidden = true;
      C.clear(result);
      showStatus("Checking your website. This usually takes less than a minute.", false, true);

      C.fetchJson(cfg.apiBase + "/api/check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: value })
      }, 150000, function () { showStatus(C.WAKE_MESSAGE, false, true); }, 8000)
        .then(function (r) {
          if (r.status === 200 && r.data && r.data.ok === true) {
            status.hidden = true;
            result.appendChild(renderMiniResult(doc, r.data, cfg, { pricingHref: pricingHref }));
            result.hidden = false;
            if (buyUrl && !buyUrl.value && !isLimited(r.data)) buyUrl.value = value;
            var cb = result.querySelector("[data-buy-checked]");
            if (cb) cb.addEventListener("click", function () { buy(cb, value, result.querySelector("[data-buy-status]"), "checkup"); });
            if (result.focus) result.focus();
          } else {
            showStatus(friendlyStatusMessage(r.status, r.data), true, false);
          }
        }, function (err) {
          if (err && err.kind === "timeout") {
            showStatus("The check took too long. The checker may still be waking up. Please try again.", true, false);
          } else {
            showStatus(C.NETWORK_MESSAGE, true, false);
          }
        })
        .catch(function () { showStatus("Something went wrong showing the result. Please try again.", true, false); })
        .then(function () { busy = false; button.disabled = false; });
    });
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { renderMiniResult: renderMiniResult, isLimited: isLimited, friendlyStatusMessage: friendlyStatusMessage, applyPlans: applyPlans,
      loadPlans: loadPlans, init: init };
  } else {
    init(document, window);
  }
})();
