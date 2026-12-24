/* Apex Forge Website Checkup: paid report page.
   All API data is rendered with textContent / text nodes only. */
(function () {
  "use strict";

  var C = (typeof module !== "undefined" && module.exports) ? require("./common.js") : window.ApexCommon;

  var PDF_PATH_RE = /^\/api\/report\.pdf\?order_id=[A-Za-z0-9_-]{10,64}$/;

  function isValidOrderId(id) {
    return C.isOrderId(id);
  }

  function pdfHref(cfg, pdfUrl, orderId) {
    if (typeof pdfUrl === "string" && PDF_PATH_RE.test(pdfUrl)) return cfg.apiBase + pdfUrl;
    return cfg.apiBase + "/api/report.pdf?order_id=" + encodeURIComponent(orderId);
  }

  /* The order this page is for: Square's own redirect parameter, our link's, or the one
     this browser saved before going to checkout (Square's test mode may not add it). */
  function orderIdFrom(win) {
    return C.orderIdFrom(win);
  }

  function section(doc, title, id) {
    var s = C.el(doc, "section", { attrs: id ? { "aria-labelledby": id } : {} });
    s.appendChild(C.el(doc, "h2", { text: title, attrs: id ? { id: id } : {} }));
    return s;
  }

  /* One plain sentence per grade (audit_pipeline.GRADE_LINES has the same ones), for reports from before the
     checker sent its own: report.grade_line, which also names a problem that holds the grade down. */
  var GRADE_LINES = {
    a: "Your website does well on almost everything we could check.",
    b: "Your website is in good shape, with a few things to fix.",
    c: "The basics are there, but several things need work.",
    d: "Many things need work. Start with the first three below.",
    f: "Most of what we checked needs work. Start with the first three below."
  };
  var SECTION_LINES = {
    "Accessibility": "Can people with weak eyesight, or who can't use a mouse, use your website?",
    "Security and email trust": "Is your website locked, and can others send email that pretends to be from you?"
  };
  var SEVERITY_LINE = "Urgent means: fix it this week. Important means: fix it this month. A small fix can wait until you have time.";

  var LINK_CARE = "Anyone who has the link to this page can open this report and your dashboard. With Monthly Monitoring, they could also cancel it there. " +
    "So keep the link to yourself, and send people the PDF instead.";

  /* "We didn't spot it" is not "it isn't there" (audit_pipeline.SUGGESTION_LINE is the same sentence). */
  var SUGGESTION_LINE = "These cost you nothing in your grade. We look for the usual words and can miss yours. So look for yourself first.";

  function isSuggestion(f) {
    return !!f && f.suggestion === true;
  }

  /* A "fix" text is the steps, then this mark, then one message to send as it is (audit_pipeline.ASK). */
  var ASK = " Send this to your web person: ";

  function splitFix(fix) {
    var s = C.str(fix, 2000), i = s.indexOf(ASK);
    return i < 0 ? { steps: s, ask: "" } : { steps: s.slice(0, i), ask: s.slice(i + ASK.length).trim().replace(/^"|"$/g, "") };
  }

  /* "About 2 to 4 hours" -> 240, to put quick jobs first. */
  function effortMinutes(effort) {
    var m = /(\d+)(?: to (\d+))? (minute|hour)/.exec(C.str(effort, 200));
    return m ? Number(m[2] || m[1]) * (m[3] === "hour" ? 60 : 1) : 1000000;
  }

  /* The things to do first: the most important, and of those the quickest. Same rule as the PDF. */
  function firstThings(list, n) {
    return list.map(function (f, i) { return { f: f || {}, i: i }; }).sort(function (a, b) {
      return C.severityLevel(a.f.severity) - C.severityLevel(b.f.severity) || effortMinutes(a.f.effort) - effortMinutes(b.f.effort) || a.i - b.i;
    }).slice(0, n).map(function (x) { return x.f; });
  }

  function findingCard(doc, f) {
    var el = C.el;
    f = f || {};
    var key = C.severityKey(isSuggestion(f) ? "MINOR" : f.severity);
    var card = el(doc, "article", { className: "finding sev-border-" + key });
    var head = el(doc, "div", {}, [isSuggestion(f) ? el(doc, "span", { className: "sev sev-" + key, text: "Suggestion" }) : C.severityBadge(doc, f.severity)]);
    card.appendChild(head);
    card.appendChild(el(doc, "h3", { text: C.str(f.title, 300) }));
    var dl = el(doc, "dl");
    var todo = splitFix(f.fix);
    [["What we saw", f.measured], ["Why it matters", f.why], ["What to do", todo.steps],
      ["Send this to your web person", todo.ask ? "\"" + todo.ask + "\"" : ""], ["Time", f.effort]]
      .forEach(function (pair) {
        if (pair[1] === undefined || pair[1] === null || pair[1] === "") return;
        dl.appendChild(el(doc, "dt", { text: pair[0] }));
        dl.appendChild(el(doc, "dd", { text: C.str(pair[1], 2000) }));
      });
    card.appendChild(dl);
    return card;
  }

  /* Pro: the extra pages, each checked for the basics. Not part of the grade. */
  function renderPages(doc, pages) {
    var el = C.el;
    var list = (Array.isArray(pages) ? pages : []).filter(function (x) { return x && typeof x === "object"; }).slice(0, 10);
    if (!list.length) return null;
    var s = section(doc, "More pages we checked (" + list.length + ")", "h-pages");
    s.appendChild(el(doc, "p", { className: "muted small", text:
      "On each page we looked at ten basic things. Does it open, and may Google list it? Is there a title, a short text for Google, one headline, " +
      "enough text and a main address? Do pictures have a description? Is it ready for phones, and does it say which language it is in? " +
      "These pages are not part of the grade." }));
    list.forEach(function (pg) {
      var issues = (Array.isArray(pg.issues) ? pg.issues : []).filter(function (x) { return x && typeof x === "object"; });
      // [{id, label, reason}]: group the things that have the same reason
      var nm = (Array.isArray(pg.not_measured) ? pg.not_measured : []).map(function (x) {
        return x && typeof x === "object" ? { label: C.str(x.label, 120), reason: C.str(x.reason, 300) } : { label: C.str(x, 120), reason: "" };
      }).filter(function (x) { return x.label; });
      var passed = C.num(pg.passed);
      var card = el(doc, "article", { className: "page-card" });
      card.appendChild(el(doc, "h3", { text: C.str(pg.path || pg.url, 200).replace(/\s+/g, "%20") || "Page" }));
      if (pg.url && pg.url !== pg.path) card.appendChild(el(doc, "p", { className: "muted small", text: C.str(pg.url, 300) }));
      if (pg.title) card.appendChild(el(doc, "p", { className: "small", text: "Its title: \"" + C.str(pg.title, 300).replace(/["\u201c\u201d]/g, "'") + "\"" }));
      if (issues.length) {
        var ul = el(doc, "ul", { className: "issues" });
        issues.slice(0, 30).forEach(function (it) {
          var d = splitFix(it.detail);
          var body = el(doc, "span", {}, [el(doc, "strong", { text: C.str(it.title, 300) })]);
          if (d.steps) body.appendChild(doc.createTextNode(". " + d.steps));
          if (d.ask) body.appendChild(el(doc, "span", { className: "ask small", text: ASK + "\"" + d.ask + "\"" }));
          ul.appendChild(el(doc, "li", {}, [C.severityBadge(doc, it.severity), body]));
        });
        card.appendChild(ul);
      } else {
        card.appendChild(el(doc, "p", { text: passed ? "We found nothing to fix here." : "We could not check this page." }));
      }
      var counts = [];
      if (passed) counts.push(Math.round(passed) + (Math.round(passed) === 1 ? " thing is fine." : " things are fine."));
      var reasons = [];
      nm.slice(0, 12).forEach(function (x) { if (reasons.indexOf(x.reason) < 0) reasons.push(x.reason); });
      reasons.forEach(function (why) {
        counts.push("Not checked: " + nm.filter(function (x) { return x.reason === why; }).map(function (x) { return x.label; }).join(", ") +
          (why ? ". The reason: " + why : "") + ".");
      });
      if (counts.length) card.appendChild(el(doc, "p", { className: "muted small", text: counts.join(" ") }));
      s.appendChild(card);
    });
    return s;
  }

  function limitedWhy(rep, data) {
    var lim = (rep && rep.limited) || data.limited;
    var why = lim && typeof lim === "object" ? C.str(lim.reason, 300).trim().replace(/[.]+$/, "") : "";
    return why ? " The reason: " + why + "." : "";
  }

  /* Pure: build the full report node from a 200 response. */
  function renderReport(doc, data, cfg, orderId) {
    var el = C.el;
    var rep = (data && data.report) || {};
    var site = C.str(data.site, 200) || "your website";
    var categories = Array.isArray(rep.categories) ? rep.categories : [];
    var allFindings = Array.isArray(rep.findings) ? rep.findings : [];
    var findings = allFindings.filter(function (f) { return !isSuggestion(f); });
    var suggestions = allFindings.filter(isSuggestion);
    var sections = (Array.isArray(rep.sections) ? rep.sections : []).filter(function (x) { return x && typeof x === "object"; });
    var passed = Array.isArray(rep.passed) ? rep.passed : [];
    var notMeasured = Array.isArray(rep.not_measured) ? rep.not_measured : [];
    var when = C.formatDate(data.measured_at);

    var root = el(doc, "div", { className: "report" });

    // Header
    var head = el(doc, "section", { className: "report-head" });
    head.appendChild(el(doc, "h1", { text: "Website report for " + site }));
    head.appendChild(el(doc, "div", { className: "report-meta" }, [
      C.gradeBadge(doc, data.grade),
      el(doc, "div", {}, [
        el(doc, "p", { className: "score", text: C.gradeKey(data.grade) ? "Your grade: " + C.str(data.grade, 3).trim().toUpperCase() +
          (C.num(data.score) === null ? "" : " (" + C.scoreText(data.score) + " out of 100)") : "No grade this time" }),
        el(doc, "p", { attrs: { "data-grade-line": "" }, text: C.gradeKey(data.grade) ? C.str(rep.grade_line, 500) || GRADE_LINES[C.gradeKey(data.grade)] : "We could not check enough of this website for a fair grade." + limitedWhy(rep, data) }),
        typeof data.final_url === "string" && data.final_url
          ? el(doc, "p", { className: "muted small", text: "Your address sent us on to " + C.str(data.final_url, 200) + ", so that is the page we checked." })
          : null,
        el(doc, "p", { className: "muted small", text: "This was an automatic check" + (when ? " on " + when : "") + ". A computer looked at your website once, from one place. " +
          "No person looked at it. Your website can look or act differently at another time or in another place." })
      ])
    ]));
    head.appendChild(el(doc, "p", { className: "notice no-print", text: "Save this page as a bookmark. Your report link works for 30 days, or for as long as Monthly Monitoring is active. Lost it? Use Find my report at the bottom of any page." }));
    head.appendChild(el(doc, "p", { className: "muted small no-print", text: LINK_CARE }));
    head.appendChild(el(doc, "div", { className: "btn-row no-print" }, [
      el(doc, "a", { className: "btn", href: pdfHref(cfg, data.pdf_url, orderId), text: "Download PDF", attrs: { rel: "noopener" } }),
      el(doc, "button", { className: "btn btn-secondary", text: "Print", attrs: { type: "button", "data-action": "print" } }),
      C.dashboardHref(orderId) ? C.localLink(doc, C.dashboardHref(orderId), "Your dashboard", "btn btn-secondary") : null
    ]));
    root.appendChild(head);

    // The things to do first, from everything we found
    var everything = findings.slice();
    sections.forEach(function (x) { if (Array.isArray(x.findings)) everything = everything.concat(x.findings); });
    var first = firstThings(everything, 3);
    var ts = section(doc, first.length > 1 ? "Do these " + first.length + " things first" : first.length ? "Do this first" : "Nothing to fix", "h-top");
    if (first.length) {
      var ol = el(doc, "ol");
      first.forEach(function (f) {
        var li = el(doc, "li", {}, [
          C.severityBadge(doc, f.severity), " ",
          el(doc, "strong", { text: C.str(f.title, 300) })
        ]);
        if (f.fix) li.appendChild(el(doc, "p", { text: splitFix(f.fix).steps }));
        if (f.effort) li.appendChild(el(doc, "p", { className: "muted small", text: C.str(f.effort, 200) }));
        ol.appendChild(li);
      });
      ts.appendChild(ol);
      if (first.length > 1) ts.appendChild(el(doc, "p", { className: "muted small", text: "These are the most important ones, with the quickest first. You can read more about each one below." }));
    } else {
      ts.appendChild(el(doc, "p", { text: "We found nothing to fix in what we could check." }));
    }
    root.appendChild(ts);

    // Categories, then the separate sections (scored, but not part of the grade)
    categories = categories.concat(sections.map(function (x) { return { name: x.name, score: x.score, ungraded: true }; }));
    if (categories.length) {
      var cs = section(doc, "Score by area", "h-cats");
      var table = el(doc, "table");
      table.appendChild(el(doc, "thead", {}, [el(doc, "tr", {}, [
        el(doc, "th", { text: "Area", attrs: { scope: "col" } }),
        el(doc, "th", { className: "num", text: "Score", attrs: { scope: "col" } }),
        el(doc, "th", { text: "", attrs: { scope: "col", "aria-hidden": "true" } }),
        el(doc, "th", { className: "num", text: "Part of grade", attrs: { scope: "col" } })
      ])]));
      var tbody = el(doc, "tbody");
      categories.forEach(function (c) {
        c = c || {};
        var s = C.num(c.score);
        var bar = el(doc, "div", { className: "bar", attrs: { "aria-hidden": "true" } });
        var fill = el(doc, "span");
        if (fill.style) fill.style.width = (s === null ? 0 : Math.max(0, Math.min(100, s))) + "%";
        bar.appendChild(fill);
        var w = C.num(c.weight);
        tbody.appendChild(el(doc, "tr", {}, [
          el(doc, "th", { text: C.str(c.name, 60), attrs: { scope: "row" } }),
          el(doc, "td", { className: "num", text: s === null ? (c.note === "nothing to score" ? c.note : "not checked") : C.scoreText(c.score) + " of 100" }),
          el(doc, "td", {}, [bar]),
          el(doc, "td", { className: "num", text: c.ungraded ? "not in grade" : (w === null ? "" : Math.round(w) + "%") })
        ]));
      });
      table.appendChild(tbody);
      cs.appendChild(el(doc, "div", { className: "table-wrap" }, [table]));
      root.appendChild(cs);
    }

    // All findings
    if (findings.length) {
      var fs = section(doc, "What to fix, most important first (" + findings.length + ")", "h-all");
      fs.appendChild(el(doc, "p", { className: "muted", text: SEVERITY_LINE }));
      findings.forEach(function (f) { fs.appendChild(findingCard(doc, f)); });
      root.appendChild(fs);
    }

    // Words we looked for and didn't spot: no fault, and nothing in the grade
    if (suggestions.length) {
      var sg = section(doc, "Worth a look (" + suggestions.length + ")", "h-suggest");
      sg.appendChild(el(doc, "p", { className: "muted", text: SUGGESTION_LINE }));
      suggestions.forEach(function (f) { sg.appendChild(findingCard(doc, f)); });
      root.appendChild(sg);
    }

    // Separate sections: accessibility; security and email trust
    sections.forEach(function (sec, i) {
      var list = Array.isArray(sec.findings) ? sec.findings : [];
      var sn = C.str(sec.name, 60) || "More checks";
      var sc = C.num(sec.score);
      var ss = section(doc, sn + (sc === null ? "" : " (" + C.scoreText(sec.score) + " of 100)"), "h-sec-" + i);
      ss.appendChild(el(doc, "p", { className: "muted small", text:
        (Object.prototype.hasOwnProperty.call(SECTION_LINES, sn) ? SECTION_LINES[sn] + " " : "") + "This has its own score. It is not part of the grade." }));
      if (list.length) {
        list.forEach(function (f) { ss.appendChild(findingCard(doc, f)); });
      } else {
        ss.appendChild(el(doc, "p", { text: sc === null
          ? "We could check too little here this time. The reasons are in the last part of this report."
          : "We found nothing to fix here." }));
      }
      root.appendChild(ss);
    });

    // Pro: the extra pages
    var pagesSection = renderPages(doc, rep.pages);
    if (pagesSection) root.appendChild(pagesSection);

    // Passed
    var ps = section(doc, "What is already fine (" + passed.length + ")", "h-pass");
    if (passed.length) {
      var pl = el(doc, "ul", { className: "passed-list" });
      passed.forEach(function (p) {
        p = p || {};
        var li = el(doc, "li", {}, [el(doc, "strong", { text: C.str(p.title, 300) })]);
        if (p.measured) li.appendChild(doc.createTextNode(": " + C.str(p.measured, 900)));
        pl.appendChild(li);
      });
      ps.appendChild(pl);
    } else {
      ps.appendChild(el(doc, "p", { text: "Nothing passed this time." }));
    }
    root.appendChild(ps);

    // Not checked
    var ns = section(doc, "What we could not check (" + notMeasured.length + ")", "h-nm");
    ns.appendChild(el(doc, "p", {
      className: "muted",
      text: "Nothing here counts against you. Where you can look for yourself, we say how."
    }));
    if (notMeasured.length) {
      var nl = el(doc, "ul", { className: "nm-list" });
      notMeasured.forEach(function (n) {
        n = n || {};
        var li = el(doc, "li", {}, [el(doc, "strong", { text: C.str(n.label, 300) })]);
        if (n.reason) li.appendChild(doc.createTextNode(": " + C.str(n.reason, 900)));
        nl.appendChild(li);
      });
      ns.appendChild(nl);
    }
    root.appendChild(ns);

    // Monthly Monitoring: the renewal terms, printable with the report
    if (data.plan === "monitor") root.appendChild(C.renewalTerms(doc, orderId, null));

    root.appendChild(el(doc, "p", {
      className: "muted small",
      text: "The times we give are rough guesses. This report is automated information about your public website, not professional advice. " +
        "It makes no promise about search rankings or sales."
    }));
    return root;
  }

  function init(doc, win) {
    var cfg = C.getConfig(win);
    var out = doc.getElementById("report-root");
    var status = doc.getElementById("report-status");
    if (!out || !status) return;

    var found = orderIdFrom(win);
    var orderId = found.id;

    function showStatus(text, isError, spinning) {
      C.clear(status);
      if (spinning) status.appendChild(C.el(doc, "span", { className: "spinner", attrs: { "aria-hidden": "true" } }));
      status.appendChild(doc.createTextNode(text));
      status.className = "status" + (isError ? " error" : "");
      status.hidden = false;
    }

    function actions(buttons) {
      var row = C.el(doc, "div", { className: "btn-row" });
      buttons.forEach(function (b) { row.appendChild(b); });
      C.clear(out);
      out.appendChild(row);
      if (cfg.supportEmail) {                      // several messages say "write to us"
        var a = C.el(doc, "a", { text: cfg.supportEmail });
        a.setAttribute("href", "mailto:" + cfg.supportEmail);        // checked in getConfig
        out.appendChild(C.el(doc, "p", { className: "small" }, ["Need a person? Write to ", a,
          " from the email address you paid with."]));
      }
    }

    function button(label, onClick, secondary) {
      var b = C.el(doc, "button", { className: "btn" + (secondary ? " btn-secondary" : ""), text: label, attrs: { type: "button" } });
      b.addEventListener("click", onClick);
      return b;
    }

    if (!isValidOrderId(orderId)) {
      showStatus("This link is not complete, so we can't tell which report it is for. If you have paid, use Find my report at the bottom of this page.", true, false);
      return;
    }
    // Keep a link that can be bookmarked: report.html?order_id=...
    try {
      var params = new URLSearchParams(win.location.search);
      if (params.get("order_id") !== orderId && win.history && win.history.replaceState) {
        win.history.replaceState(null, "", "report.html?order_id=" + encodeURIComponent(orderId));
      }
    } catch (e) { /* ignore */ }
    if (!cfg.apiOk) {
      showStatus("Reports aren't switched on yet. Please try again later.", true, false);
      return;
    }

    function refund(btn) {
      btn.disabled = true;
      showStatus("Requesting your refund…", false, true);
      C.fetchJson(cfg.apiBase + "/api/refund", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ order_id: orderId })
      }, 60000, null)
        .then(function (r) {
          if (r.status === 200 && r.data && r.data.ok === true) {
            showStatus("Refund issued. Square sends it back to the card or Cash App account you paid with. It can take a few business days to show.", false, false);
            C.clear(out);
          } else {
            showStatus(C.errorText(r.data, "The refund didn't go through (code " + r.status + ")."), true, false);
            btn.disabled = false;
          }
        }, function () {
          showStatus(C.NETWORK_MESSAGE, true, false);
          btn.disabled = false;
        });
    }

    function load() {
      C.clear(out);
      showStatus("Loading your report. If we are still checking your website, this can take a minute or two.", false, true);
      C.fetchJson(cfg.apiBase + "/api/report?order_id=" + encodeURIComponent(orderId), { method: "GET" },
        200000, function () { showStatus(C.WAKE_MESSAGE, false, true); }, 8000)
        .then(function (r) {
          var d = r.data || {};
          if (r.status === 200 && d.ok === true) {
            status.hidden = true;
            C.forgetOrder(win);                    // the address bar has it now
            C.clear(out);
            out.appendChild(renderReport(doc, d, cfg, orderId));
            Array.prototype.forEach.call(out.querySelectorAll('[data-action="print"]'), function (b) {
              b.addEventListener("click", function () { win.print(); });
            });
            if (d.plan === "monitor") {
              C.loadPlans(cfg).then(function (plans) { if (plans && plans.monitor) C.fillRenewalPrice(out, plans.monitor); });
            }
            if (d.site) doc.title = "Report for " + C.str(d.site, 100) + " — Apex Forge Website Checkup";
            var h1 = out.querySelector("h1");
            if (h1) { h1.setAttribute("tabindex", "-1"); h1.focus(); }
          } else if (r.status === 402) {
            showStatus(C.errorText(d, "We couldn't find a completed payment for this link."), true, false);
            actions([button("Try again", load, true)]);
          } else if (r.status === 422 && d.refundable === true) {
            showStatus(C.errorText(d, "We couldn't check this website."), true, false);
            var refundBtn = button("Refund me automatically", function () { refund(refundBtn); }, false);
            actions([button("Try again", load, true), refundBtn]);
          } else {
            showStatus(C.errorText(d, "Something went wrong loading your report (code " + r.status + ")."), true, false);
            actions([button("Try again", load, true)]);
          }
        }, function (err) {
          showStatus(err && err.kind === "timeout"
            ? "Your report is taking longer than usual. Please try again. Your link still works."
            : C.NETWORK_MESSAGE, true, false);
          actions([button("Try again", load, true)]);
        })
        .catch(function () {
          showStatus("Something went wrong showing your report. Please try again.", true, false);
          actions([button("Try again", load, true)]);
        });
    }

    load();
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { isValidOrderId: isValidOrderId, orderIdFrom: orderIdFrom, renderReport: renderReport, renderPages: renderPages, pdfHref: pdfHref, findingCard: findingCard, splitFix: splitFix, firstThings: firstThings, GRADE_LINES: GRADE_LINES, SUGGESTION_LINE: SUGGESTION_LINE, ASK: ASK, init: init };
  } else {
    init(document, window);
  }
})();
