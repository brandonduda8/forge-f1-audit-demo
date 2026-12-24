"""mailer.py - the four transactional emails a buyer can get, and notes to the owner, as
plain text (stdlib only).

Buyers get only these, and each goes only to the buyer's own email address as Square
recorded it at checkout:
  * report_ready    after a payment: your report is ready (report link + dashboard link;
                    for Monthly Monitoring also the renewal terms, so the buyer keeps a copy)
  * check_trouble   paid, but we couldn't check the website: the link to try again or get a refund
  * monitor_report  after a monthly monitoring re-check: what changed (report link +
                    dashboard link, where monitoring can be cancelled)
  * find_links      the buyer asked "find my report": the links for their purchases
                    (sent to the address that paid, never shown on the page)
The owner (ALERT_EMAIL) gets: a short alert when something needs a person, and a test email
when the mail server refused something. No marketing, no lists, no other recipients.

Environment:
  MAIL_BACKEND   "off" (default: nothing is sent and nothing is logged) or "smtp"
  SMTP_HOST      the provider's SMTP server
  SMTP_PORT      default 587. Render's free servers block 25, 465 and 587, so render.yaml uses
                 2525, which the provider must offer too. The connection must offer STARTTLS; if it doesn't,
                 nothing is sent (no plain-text login, no plain-text mail).
  SMTP_USER, SMTP_PASSWORD   login (optional if the server needs none)
  MAIL_FROM      the sender address, e.g. checkup@yourdomain.example
  MAIL_REPLY_TO  optional reply-to address
  ALERT_EMAIL    the owner's own inbox, for alerts and test emails
                 (addresses are bare: you@example.com, no name and no < >)
  SITE_ORIGIN    the static site, used for the links in the email (required to send)

enabled() says the settings are filled in and usable; bad_setting() names the one that isn't. works() says emails really go out, as far as we can
know. Without sending anything we can only write one of each email, then sign in: connect, start TLS,
log in, name our sender address. That answer is kept for WORKS_S (or BROKEN_S after a failure). When the server lets us in
but refuses an email, signing in proves nothing, so a test email to ALERT_EMAIL decides whether it
was that one email or all of them. Nothing is sold while works() is False. Every conversation with
the mail server has one hard time limit, however slowly it answers.

send(kind, to, **ctx) never raises: it returns True when the server accepted the
email, None when we sent it but never heard whether it was accepted, and False otherwise. Failures are logged by error type only, never with
an address, an order id or a password.
"""
import hashlib
import os
import re
import smtplib
import socket
import ssl
import sys
import threading
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from urllib.parse import quote

import vault

ADDR_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                     r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
HOST_RE = re.compile(r"^[a-z0-9.-]{1,253}$")
KINDS = ("report_ready", "check_trouble", "monitor_report", "find_links", "owner_test", "owner_alert")
FIND_MAX = 5
STEP_S = 20            # one answer from the mail server
ACCEPT_S = 60          # its answer to the email itself, which may take longer (it is being filtered)
SEND_LIMIT_S = 90      # a whole conversation that sends an email
CHECK_LIMIT_S = 8      # a whole conversation that only signs in
WORKS_S = 900          # a good answer from the mail server is trusted this long
BROKEN_S = 60          # after a failure we ask again this soon
REFUSED_S = 900        # while the server refuses our emails, a new test email this often
DOUBT_S = 3600         # after a test email that went out, other refused emails cause no new one for this long

CAPTURED = []          # MAIL_BACKEND=capture (tests only, needs SELFSERVE_TEST_ALLOW_LOOPBACK=1)


class MailError(Exception):
    pass


def backend():
    b = os.environ.get("MAIL_BACKEND", "off").strip().lower()
    if b == "capture" and os.environ.get("SELFSERVE_TEST_ALLOW_LOOPBACK") == "1":
        return "capture"
    return "smtp" if b == "smtp" else "off"


def origin():
    o = os.environ.get("SITE_ORIGIN", "").strip().rstrip("/")
    return o if re.match(r"^https?://[A-Za-z0-9.:-]+$", o) else ""


def bad_setting():
    """The first setting that keeps emails from being written or sent, or "" when all are usable.
    One wrong address (also MAIL_REPLY_TO or ALERT_EMAIL) counts: with it, emails fail one by one."""
    if not origin():
        return "SITE_ORIGIN"
    if backend() == "smtp" and not os.environ.get("SMTP_HOST", "").strip():
        return "SMTP_HOST"
    for name, needed in (("MAIL_FROM", True), ("MAIL_REPLY_TO", False), ("ALERT_EMAIL", False)):
        v = os.environ.get(name, "").strip()
        if (v or needed) and not valid_address(v):
            return name
    return ""


def enabled():
    """True only when an email could really go out (backend on, sender and links configured)."""
    return backend() != "off" and not bad_setting()


def valid_address(a):
    return isinstance(a, str) and len(a) <= 254 and bool(ADDR_RE.match(a))


def _safe_line(s, limit=200):
    """One line of text: control characters (CR, LF, tabs...) become spaces."""
    return re.sub(r"[\x00-\x1f\x7f  \u0085]+", " ", str(s or "")).strip()[:limit]


def _site(s):
    s = str(s or "").strip().lower()
    return s if HOST_RE.match(s) else "your website"


def links(order_id):
    o, q = origin(), quote(order_id, safe="")
    return o + "/report.html?order_id=" + q, o + "/dashboard.html?order_id=" + q


def money(cents):
    try:
        c = int(cents)
    except (TypeError, ValueError):
        return ""
    return "$%d" % (c // 100) if c % 100 == 0 else "$%d.%02d" % (c // 100, c % 100)


def renewal_terms(terms):
    """The Monthly Monitoring terms, in plain words (also what the buyer keeps in the email)."""
    terms = terms or {}
    first, monthly = money(terms.get("first_cents")), money(terms.get("cents"))
    if first and monthly and first != monthly:
        price = f"{first} for the first month (it includes this full report), then {monthly} a month."
    elif monthly:
        price = f"{monthly} a month (the first month includes this full report)."
    else:
        price = "the price shown at checkout."
    return ["Your Monthly Monitoring plan: " + price,
            "It renews every month until you cancel, and we re-check your website each month.",
            "Cancel online any time from your dashboard (link above). Cancelling takes effect",
            "at the end of the month you have already paid for; there is no charge after that."]


def compose(kind, to, *, order_id=None, site=None, plan="checkup", grade=None, score=None, changes=None,
            terms=None, items=None):
    """(subject, body) for one of the emails. Pure: no network."""
    if kind not in KINDS:
        raise MailError("unknown email kind")
    if kind == "find_links":
        return _compose_find(items)
    if kind == "owner_test":
        return "Test: your checkup emails work", (
            "Hello,\n\nThe mail server refused an email from your website checkup a moment ago. We sent this one to see\n"
            "whether emails still go out. You're reading it, so they do: nothing for you to do, unless this keeps coming.\n")
    if kind == "owner_alert":
        lines = [_safe_line(x, 400) for x in (items or [])] or ["(no details)"]
        return _safe_line("Checkup alert: " + lines[0], 150), "\n".join(["Hello,", ""] + lines) + "\n"
    site = _site(site)
    report, dash = links(order_id or "")
    if kind == "check_trouble":
        subject = f"We couldn't finish the check of {site} yet"
        lines = [
            "Hello,",
            "",
            f"Thank you for your purchase. We tried to check {site}, but couldn't finish.",
            "",
            "Open this link to try again. If it still can't be checked, that page offers you a full",
            "refund:",
            report,
            "",
            "Your dashboard shows your plan and, for monitoring, lets you cancel it at any time:",
            dash,
            "",
            "If anything gets in the way, reply to this email and a person will sort it out. The links",
            "work only for this purchase, so keep this email.",
        ]
        if plan == "monitor":
            lines += [""] + renewal_terms(terms)
    elif kind == "report_ready":
        subject = f"Your website checkup for {site} is ready"
        lines = [
            "Hello,",
            "",
            f"Thank you for your purchase. Your website checkup for {site} is ready:",
            report,
            "",
            "Your dashboard shows your plan, the check history and, for monitoring, lets you",
            "manage or cancel the plan at any time:",
            dash,
            "",
            "These links work only for this purchase, so keep this email.",
        ]
        if plan == "monitor":
            lines += [""] + renewal_terms(terms)
    else:
        subject = f"Monthly check of {site}: " + _headline(changes, grade, score)
        lines = ["Hello,", "", f"We re-checked {site} as part of your Monthly Monitoring plan."]
        if grade is not None and score is not None:
            lines.append(f"Grade now: {_safe_line(grade, 3)} (score {int(score)} out of 100).")
        lines.append("")
        lines += _change_lines(changes)
        lines += ["",
                  "The full, updated report:",
                  report,
                  "",
                  "Manage or cancel your monitoring plan (cancelling takes effect at the end of the paid month):",
                  dash]
    lines += _footer()
    return _safe_line(subject, 150), "\n".join(lines) + "\n"


def _footer():
    return ["", "Apex Forge Website Checkup",
            "You get this email because you bought a checkup with this address. We send only",
            "emails about your own purchase."]


def _compose_find(items):
    items = [i for i in (items or []) if isinstance(i, dict) and i.get("order_id")][:FIND_MAX]
    if not items:
        raise MailError("nothing to send")
    lines = ["Hello,", "", "Someone (we hope you) asked us to resend the links for your website checkup."
             " Here they are:", ""]
    for i in items:
        report, dash = links(i["order_id"])
        when = ""
        if isinstance(i.get("created"), (int, float)):
            when = " (bought " + datetime.fromtimestamp(i["created"], timezone.utc).strftime("%Y-%m-%d") + ")"
        lines += [_site(i.get("site")) + when, "  Report: " + report, "  Dashboard (plan, history, cancel): " + dash, ""]
    lines += ["If you didn't ask for this, you can ignore this email: the links were sent only to you."]
    lines += _footer()
    return "Your Apex Forge checkup links", "\n".join(lines) + "\n"


def _headline(changes, grade, score):
    if not changes:
        return "your updated report"
    new, fixed = len(changes.get("new") or []), len(changes.get("fixed") or [])
    parts = []
    if new:
        parts.append(f"{new} new problem" + ("s" if new != 1 else ""))
    if fixed:
        parts.append(f"{fixed} fixed")
    return ", ".join(parts) if parts else "no changes"


def _change_lines(changes):
    if not changes:
        return ["This is the first monitoring check we have on file for this plan, so there is",
                "nothing to compare with yet. Next month's email will show what changed."]
    out = []
    b, a = changes.get("score_before"), changes.get("score_after")
    if b is not None and a is not None:
        d = int(a) - int(b)
        out.append(f"Score: {int(b)} -> {int(a)} ({'+' if d > 0 else ''}{d}).")
    new, fixed = changes.get("new") or [], changes.get("fixed") or []
    if new:
        out.append(f"New problems ({len(new)}):")
        out += ["  - " + _safe_line(p.get("title") or p.get("id"), 160) for p in new[:10]]
        if len(new) > 10:
            out.append(f"  ...and {len(new) - 10} more in the report.")
    if fixed:
        out.append(f"Fixed since last time ({len(fixed)}):")
        out += ["  - " + _safe_line(p.get("title") or p.get("id"), 160) for p in fixed[:10]]
        if len(fixed) > 10:
            out.append(f"  ...and {len(fixed) - 10} more.")
    if not new and not fixed:
        out.append("No new problems and nothing newly fixed since the last check.")
    return out


def build_message(kind, to, **ctx):
    sender = os.environ.get("MAIL_FROM", "").strip()
    reply_to = os.environ.get("MAIL_REPLY_TO", "").strip()
    for a in (to, sender) + ((reply_to,) if reply_to else ()):
        if not valid_address(a):
            raise MailError("invalid address")
    subject, body = compose(kind, to, **ctx)
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[1])
    msg["Auto-Submitted"] = "auto-generated"
    # plain 7-bit text when possible, so links stay readable and unbroken in every client
    msg.set_content(body, cte="7bit" if body.isascii() else "quoted-printable")
    return msg


def _tls_context():
    return ssl.create_default_context()


class _Session(smtplib.SMTP):
    """One conversation with the mail server, over TLS and signed in, with a hard end: `limit`
    seconds after it began the connection is cut, whatever the server is doing."""

    def __init__(self, limit):
        self.handed_over = False           # the email's text went out: from here on it may have been accepted
        super().__init__(timeout=min(STEP_S, limit))
        self._cut = threading.Timer(limit, self._hang_up)
        self._cut.daemon = True
        self._cut.start()
        try:
            self._sign_in()
        except BaseException:
            self.end()
            raise

    def _sign_in(self):
        try:
            port = int(os.environ.get("SMTP_PORT", "587"))
        except ValueError:
            port = 587
        self._host = os.environ.get("SMTP_HOST", "").strip()      # smtplib checks the certificate against this name,
        code, _ = self.connect(self._host, port)                  # and only its own constructor would have set it
        if code != 220:
            raise MailError("the mail server turned us away")
        self.ehlo()
        if not self.has_extn("starttls"):
            raise MailError("the mail server did not offer STARTTLS")
        self.starttls(context=_tls_context())
        self.ehlo()
        user, password = os.environ.get("SMTP_USER", ""), os.environ.get("SMTP_PASSWORD", "")
        if user:
            self.login(user, password)

    def _hang_up(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except (AttributeError, OSError, ValueError):
            pass

    def data(self, msg):
        self.handed_over = True
        if self.sock is not None:
            self.sock.settimeout(ACCEPT_S)
        return super().data(msg)

    def end(self):
        """Say goodbye. Whatever comes back, or doesn't, changes nothing about the email."""
        try:
            if self.sock is not None:
                self.sock.settimeout(2)
            self.quit()
        except (smtplib.SMTPException, OSError, ValueError):
            pass
        self._cut.cancel()
        self.close()


def _smtp_send(msg):
    """True when accepted, None when the server had the whole email but never answered."""
    s = _Session(SEND_LIMIT_S)
    try:
        s.send_message(msg)
        return True
    except (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused):
        raise                              # a clear no
    except OSError:                        # cut off or too slow (smtplib's own errors are OSErrors too)
        if s.handed_over:
            return None
        raise
    finally:
        s.end()


# ------------------------------------------------- do emails really go out?

_health = {"for": None, "ok": None, "until": 0.0, "why": "", "tested": float("-inf"), "testing": False}
_health_lock = threading.Lock()
_check_lock = threading.Lock()


def _settings():
    return tuple(os.environ.get(k, "") for k in ("MAIL_BACKEND", "SMTP_HOST", "SMTP_PORT", "SMTP_USER",
                                                 "SMTP_PASSWORD", "MAIL_FROM", "MAIL_REPLY_TO", "ALERT_EMAIL", "SITE_ORIGIN"))


def owner():
    a = os.environ.get("ALERT_EMAIL", "").strip()
    return a if valid_address(a) else ""


def _note(ok, why="", keep=None):
    with _health_lock:
        same = _health["for"] == _settings()
        was = _health["ok"] if same else None
        _health.update({"for": _settings(), "ok": ok, "why": why,
                        "until": time.monotonic() + (keep or (WORKS_S if ok else BROKEN_S))})
        if not same:
            _health.update(tested=float("-inf"))
    if ok is False and was is not False:
        sys.stderr.write(f"mail is not working ({why})\n")
    elif ok and was is False:
        sys.stderr.write("mail works again\n")


def _known():
    """(answer or None, still fresh, the server refused an email so only a test email counts)"""
    with _health_lock:
        if _health["for"] != _settings():
            return None, False, False
        return _health["ok"], time.monotonic() < _health["until"], _health["why"] in REFUSALS


REFUSALS = ("SMTPSenderRefused", "SMTPDataError", "SMTPRecipientsRefused")


def _write_one_of_each():
    """Every kind of email, made the way send() makes it: an email we can't write never goes out."""
    to = os.environ.get("MAIL_FROM", "").strip()
    item = {"order_id": "X" * 20, "site": "a.example", "created": 1700000000}
    for kind in KINDS:
        build_message(kind, to, plan="monitor", grade="A", score=100, terms={"cents": 2900}, items=[item],
                      order_id=item["order_id"], site=item["site"],
                      changes={"score_before": 1, "score_after": 2, "new": [{"title": "x"}], "fixed": []})


def _check():
    """Write one of each email, sign in and name our sender, send nothing, remember the answer."""
    try:
        _write_one_of_each()
        s = _Session(CHECK_LIMIT_S)
        try:
            code, _ = s.mail(os.environ.get("MAIL_FROM", "").strip())
        finally:
            s.end()
        if code != 250:
            raise MailError("the mail server refused our sender address")
        _note(True)
    except Exception as e:
        _note(False, type(e).__name__)


def _test_mail():
    """The server lets us in but refused an email. Was it that email, or all of them? Only an
    email that arrives can tell, so the owner gets one."""
    try:
        ok = _smtp_send(build_message("owner_test", owner()))
        return _note(True) if ok else _note(False, "no answer")
    except Exception as e:
        _note(False, type(e).__name__, keep=REFUSED_S)


_refused = {}                    # hash of an address -> how often in a row the mail server clearly said no to it


def _who(to):
    return hashlib.sha256(to.strip().lower().encode()).hexdigest()


def refused(to):
    """How often in a row the server gave a plain, final no (a 5xx answer) to an email for this address, since this
    process started. Whether it says that to everyone is another question: see works()."""
    with _health_lock:
        return _refused.get(_who(to), 0)


def _count_no(to, e):
    codes = [c for c, _ in e.recipients.values()] if isinstance(e, smtplib.SMTPRecipientsRefused) else \
            [e.smtp_code] if isinstance(e, smtplib.SMTPDataError) else []
    if codes and all(500 <= c < 600 for c in codes):          # 4xx means "later"
        with _health_lock:
            _refused[_who(to)] = _refused.get(_who(to), 0) + 1
            while len(_refused) > 1000:
                _refused.pop(next(iter(_refused)))


def _doubt(why):
    """An email was refused. Test at most once per DOUBT_S; nobody waits for it."""
    if not owner():              # practice mode only: with real money ALERT_EMAIL is required
        if why != "SMTPRecipientsRefused":
            _note(False, why, keep=REFUSED_S)
        return
    with _health_lock:
        if _health["testing"] or (_health["for"] == _settings() and time.monotonic() - _health["tested"] < DOUBT_S):
            return
        _health.update({"tested": time.monotonic(), "testing": True})

    def test():
        try:
            _test_mail()
        finally:
            with _health_lock:
                _health["testing"] = False
    _spawn(test, failed=lambda: _health.update(testing=False))


def _spawn(fn, failed):
    try:
        threading.Thread(target=fn, daemon=True).start()
    except RuntimeError:                       # no more threads just now
        failed()


def works(wait=False):
    """True when emails go out, as far as we know. Only the first callers wait for the mail server,
    and never longer than one check; later ones get the last answer while a stale one is checked
    again in the background (with wait=True: checked again first)."""
    if not enabled():
        return False
    if backend() == "capture":
        return True
    ok, fresh, refused = _known()
    if ok is None:
        if _check_lock.acquire(timeout=CHECK_LIMIT_S + 3):     # everyone who asks meanwhile waits for one check
            try:
                if _known()[0] is None:
                    _check()
            finally:
                _check_lock.release()
        return bool(_known()[0])
    if not fresh and wait and _check_lock.acquire(timeout=SEND_LIMIT_S):
        try:
            if not _known()[1]:
                _test_mail() if refused and owner() else _check()
        finally:
            _check_lock.release()
        return bool(_known()[0])
    if not fresh and _check_lock.acquire(blocking=False):
        def again():
            try:
                _test_mail() if refused and owner() else _check()
            finally:
                _check_lock.release()
        _spawn(again, failed=_check_lock.release)
    return ok


def why_not():
    """For the owner: the kind of failure ("SMTPAuthenticationError"), or "" when mail works."""
    ok = _known()[0]
    with _health_lock:
        return _health["why"] if ok is False else ""


def send(kind, to, **ctx):
    """True: accepted. None: sent, but no answer came. False: not sent. Never raises."""
    if not enabled():
        return False
    try:
        msg = build_message(kind, to, **ctx)
    except Exception as e:       # our own mistake or a bad address: says nothing about the server
        sys.stderr.write(f"mail {kind} not sent: {type(e).__name__}\n")
        return False
    if backend() == "capture":
        CAPTURED.append(msg)
        return True
    try:
        ok = _smtp_send(msg)
        if ok:
            _note(True)
            with _health_lock:
                _refused.pop(_who(to), None)
        else:
            sys.stderr.write(f"mail {kind}: no answer from the mail server\n")
        return ok
    except Exception as e:       # an email must never break a request or a run
        why = type(e).__name__
        sys.stderr.write(f"mail {kind} not sent: {why}\n")
        _count_no(to, e)
        if why in REFUSALS:      # maybe only this email or this address, maybe everything
            _doubt(why)
        else:
            _note(False, why)
        return False


_alerted = {}                    # what -> when: the owner hears about one thing once a day (this process)


def alert(what, *lines, about="", once=False):
    """Tell the owner that something needs a person: `what` in the subject and the log, `about`
    (which sale) and the lines only in the email. The same thing is mailed at most once a day; with once=True
    once and never again, also after a restart (that is noted in the storage, for as long as a report is kept).
    True when they have it, from now or from earlier; False when it's worth another try.
    Never raises."""
    key = what + "|" + about
    with _health_lock:
        t = _alerted.get(key)
        if t is not None and (once or time.monotonic() - t < 86400):
            return True
        _alerted[key] = time.monotonic()
        while len(_alerted) > 1000:
            _alerted.pop(next(iter(_alerted)))
    if once:
        try:
            if vault.noted("told|" + what, about):
                return True
        except vault.VaultDown:                  # can't tell: twice is better than never
            pass
    sys.stderr.write("ALERT " + _safe_line(what, 80) + "\n")
    ok = bool(owner()) and send("owner_alert", owner(), items=[what[0].upper() + what[1:] + "."] + list(lines)) is not False
    if not ok:
        with _health_lock:
            _alerted.pop(key, None)
    elif once:
        try:
            vault.note("told|" + what, about)
        except vault.VaultDown:
            pass
    return ok
