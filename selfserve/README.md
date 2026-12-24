# Apex Forge Website Checkup ($29, self-serve)

A business owner types their website, sees a free grade, pays $29 on Square's checkout (card, Cash App Pay,
Apple Pay or Google Pay, as the Square account allows), and gets the full report on screen and as a PDF.
Nobody talks to anybody.

```
landing page (static) --POST /api/check--> API --runner.py light--> 3 requests to their site --> grade + top 3
                                                                    (+ SPF/DMARC DNS lookups) --> top accessibility and security issue
      | Buy: POST /api/checkout {url}
      v
API --Square: create payment link (the order holds the website)--> checkout URL
      (the page saves the order id in the browser, then goes to Square)
Square hosted checkout (card data stays with Square) --redirect--> report.html?orderId=...
Square --signed webhook, payment COMPLETED--> API starts building the report before the buyer lands
report.html --GET /api/report?order_id=--> API --Square: paid order, our location and marker?--> runner.py full --> report
                                   \--GET /api/report.pdf--> render_pdf.py --> PDF
                                   \--POST /api/refund (only if the site could not be reached)--> Square Refunds API
```

| Part | Where | Needs a server? |
|---|---|---|
| Landing, free check form, report page, legal pages | `site/` (static, no frameworks, CSP self-only) | No: Render static site, free, never sleeps |
| Checker, checkout, payment check, PDF, refunds, webhook | `api/server.py`, `api/square_api.py` (stdlib only) | Yes: browsers can't fetch other people's sites or hold the Square token. Render free web service. |
| Measurement and scoring | `f1-audit-product/tools/f1_measure.py` (+ `f1_trust.py`, `dnstxt.py` for rows 7.x and 8.x), `audit-demo/audit_pipeline.py` | runs inside the API |

## Honesty rules the code enforces
- Every finding comes from a live measurement of the site, through the pinned rubric in `audit_pipeline.py`.
- Anything the run could not finish (time or request cap, an address we refused to visit) becomes "not measured",
  never a failure. A category with nothing measured gets no score instead of a 0.
- Checks that need a real browser render (Core Web Vitals, tap targets) are listed as not measured.
- Accessibility (7.x) and security and email trust (8.x) are scored on their own and shown next to the grade,
  not inside it, so grades stay comparable. The free check shows the top finding from each; the paid report and
  PDF list them all. Contrast is only measured where text and background colours are both set inline (otherwise
  it needs a browser render). DKIM is only looked for under common selector names, so not finding it is
  "not measured", never a fail. A DNS lookup that fails is "not measured", never "no record".

## Safety
- Card data never touches our pages or server: buyers pay on Square's hosted checkout. The site only follows a
  checkout URL whose host is Square's (`square.link`, `checkout.square.site`, `squareup.com`, `squareupsandbox.com`).
- `api/netguard.py` refuses private, loopback, link-local and metadata addresses and every port but 80/443,
  checked on the exact address dialled (so redirects and DNS rebinding can't get around it).
- Private-file check (paid run only): one HEAD each to `/.env` and `/.git/HEAD`, redirects not followed, counted in
  the 90-request cap. Nothing is downloaded, so file contents never reach our server; only "answered as a file"
  (200 and not a web page) is reported.
- Email-trust checks are DNS TXT lookups to the system resolver (stdlib only, `f1-audit-product/tools/dnstxt.py`):
  SPF and DMARC on the free check, plus up to 8 common DKIM names on the paid run, within an 8-second budget.
  They never contact the website.
- Body cap 2 MB; free check = 3 addresses (redirects on the way are counted and capped at 5 more); paid report <= 90 requests and 75 seconds, enforced by a
  timer too, so a site that drips bytes slowly can't hold a worker. Each run is capped at 240 MB of memory.
- A homepage that answers with an HTTP error or a bot-check page is never graded; the paid run becomes refundable.
- Each run is a separate process with no secrets in its environment and no proxy settings.
- Payment check: the order must be at our Square location and carry our marker (`apex-checkup-v1`), have a
  COMPLETED payments that add up to at least the price in USD, and be under 30 days old. The website is the
  one normalized and stored on the order before checkout, so one payment can't audit other sites.
- Webhook: `x-square-hmacsha256-signature` is checked (HMAC-SHA256 of notification URL + raw body, constant-time
  compare) before anything is read. A good event only starts building the report early; the report itself still
  re-checks the payment with Square.
- Refunds: only when the paid run could not check the site. Report or refund, never both: the first of the two is
  written on the Square order (`apex_report_delivered`) before anything goes out, so neither a restart nor a second
  server can give the other. A refunded link stops working. Each refund has its own idempotency key, kept for retries.
- Free checks and paid reports have separate one-at-a-time worker pools; parallel loads of one report share one run.
- `POST /api/find` (email + website) emails a lost report link to the address that paid. A link opens the report and
  can cancel a subscription, so it is never shown on the page, and the answer never says whether anything was found.
- With production Square, checkout stays off until buyer emails work (the server signs in to the mail provider to check), finished reports can be saved, the webhook
  is set, the owner's address is set and `TRUSTED_PROXY_HOPS` is measured: without them a buyer who closes the tab has no way back to the report, or one
  computer could use up everyone's checkouts. `/health?deep=1` says what is missing. Sandbox sells without all that.
- A web address over 255 characters is refused before anyone pays: Square keeps no more than that on an order, and cut short it would be another address.
- Payment notices with a wrong signature change nothing and alarm nobody. The health page calls `notices` bad only after a real sale (one Square itself showed us as
  paid) that no good notice followed within 15 minutes, or when a notice about such a sale is signed with another key. A stranger would have to buy something to cause that.
- The server looks at itself every 30 minutes and mails the owner after two bad looks at least a minute apart, and once more when it's over. What it told, it notes in the
  storage, so a restart (a free server is restarted every time it wakes up) neither repeats nor forgets it.
  Only while the storage itself is down can't it keep that note: then every start of the server may tell the owner again.
- One buyer, one email, also when two servers run at once: the server that is about to send writes its name on the
  Square order first (`apex_mailing`). If it dies before the email is out, the next one takes over five minutes later.
- Rate limits: free check 5 per visitor and 3 per website per hour, 20 in all per ten minutes; checkouts 10 per visitor per
  hour and 30 in all per minute (the owner gets an email when that is used up). Mistyped addresses don't count.

- The front door (`gate.py`): at most 150 connections; when they're all taken the oldest one still sending its request
  makes room. A request must arrive within 10 seconds and 100 KB, an answer must be taken within a minute.
- People who paid never wait behind people who didn't. An order the server knows to be paid (from Square's notice, or from the
  sweep it starts with) goes straight on. An order whose checkout was opened here but isn't known to be paid is looked up
  at most 20 at a time, and one we have never heard of waits for one of three turns; a made-up id keeps its turn for a
  second, so guessing costs Square three requests a second at most. All of these together hold about half of the
  150 connections, and no order gets more than 5 requests at a time or 120 an hour.
- **Set `TRUSTED_PROXY_HOPS` before launch.** It says how many proxies in front of the server to believe in `X-Forwarded-For`;
  `LAUNCH.md` step 3 says how to measure it, and nothing real is sold before. Without it anyone can invent a new address for every request, so the limits "per visitor" stop
  nobody, and only the limits per order, per website and in all hold.
- An address is only ever a real IP address (an IPv6 one counts by its /64); anything else a header says is ignored.

## Run the tests
```
pip install -r requirements.txt pytest cryptography
python -m pytest -q selfserve/api/tests selfserve/site/tests
node selfserve/site/tests/test_render.mjs
```
The end-to-end tests run the real server against a fake Square API and local fixture websites.

## Run it locally (Square sandbox)
```
SQUARE_ENV=sandbox SQUARE_ACCESS_TOKEN=... SQUARE_LOCATION_ID=... SITE_ORIGIN=http://localhost:8000 \
  python selfserve/api/server.py
cd selfserve/site && APEX_API_BASE=https://... APEX_SUPPORT_EMAIL=you@example.com python3 build_config.py
```

Launch steps for Brandon: `LAUNCH.md`.
