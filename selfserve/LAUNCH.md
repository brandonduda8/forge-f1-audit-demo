# Launch taps: Apex Forge (Checkup $29, Pro $79, Monthly Monitoring $29/month, all on Square)

Everything is built and tested against a stand-in Square. Nothing is deployed, published or connected.
These are the steps only Brandon can do, in order. Sandbox first, so no real money moves until step 6.

Card details are only ever typed on Square's own checkout page. Our site and server never see them.
Your Square token, webhook key, owner password and mail password go **only** into Render's environment
settings. Never into a chat, an email, a file or a commit.

## 1. Merge the draft PRs (5 min)
On `forge-f1-audit-demo`, merge in this order: PR 4 (Square checkup), PR 5 (accessibility and security
checks), the payments kit PR, then the v2 PR. Close the old Stripe PR 3 without merging.

## 2. Render (about 15 min)
1. Sign up at render.com with your GitHub account. The free plan costs $0.
2. Dashboard → **New → Blueprint** → pick `brandonduda8/forge-f1-audit-demo`. Check both services say **Free**.
3. Fill the blank values (each one is explained next to it in `render.yaml`):
   - API: `SITE_ORIGIN`, `SQUARE_ACCESS_TOKEN`, `SQUARE_LOCATION_ID` (sandbox values, see step 3),
     `ADMIN_TOKEN` (make up 24+ random characters; this is your owner page password).
   - Site: `APEX_API_BASE`, `APEX_SUPPORT_EMAIL`, and `APEX_SITE_ORIGIN` (the site's own address, for search engines).
   - Leave the webhook, monitoring plan and mail values blank for now.
   If you don't know the addresses yet, apply first, copy them from each service's page, set them, and press
   **Manual Deploy** on both.

## 3. Square sandbox keys, plan and webhook (about 20 min)
Follow `selfserve/SQUARE-KIT.md`. In short:
1. Developer Console → your app → **Sandbox** → copy the access token and a location id into Render.
2. On your own computer, run `square_cli.py doctor`, then `square_cli.py create-monitor-plan`, and paste the
   variation id it prints into Render as `SQUARE_MONITOR_PLAN_VARIATION_ID`. The plan charges
   `MONITOR_PRICE_CENTS` ($29) every month, and `doctor` checks it matches Render. Square's subscription checkout
   documents one price per plan, so keep `MONITOR_FIRST_CENTS` equal to it unless a sandbox test shows an
   intro price works. The monitoring plan appears on the site only after this and after step 5's emails work.
3. Add the webhook subscription (five events) and put its signature key and URL into Render.

## 4. Test it yourself in the sandbox (about 15 min)
1. Open the site. Run the free check on any public site.
2. Buy a **Checkup**, then a **Pro**, with Square's sandbox test card. Each lands on the report page; download the PDF.
3. Open **Your dashboard** from the report page. Open `admin.html`, paste your `ADMIN_TOKEN`, and check the sale shows.
4. Buy once with website `nosuchsite.invalid` and press **Refund me automatically**.
5. Monthly Monitoring only partly works in Square's sandbox (Square's own staff say so). If it won't complete,
   test it in step 6 with real money and refund yourself. Don't sell it until that real test has passed.

## 5. Buyer emails, saved reports (both needed before any real sale) and the monthly re-check
With real Square money, checkout stays off until buyer emails really work, finished reports can be saved **and** the
webhook from step 3 is set up: that is what brings the report to a buyer who closes the tab. The server signs in to your mail provider to check, and
if mail breaks later, buying switches itself off until it's back. When the provider refuses an email, the server sends
a short test email to `ALERT_EMAIL` to find out whether it was that one email or all of them. A report link is as private as the report, so a lost
one is only ever sent to the inbox that paid. In the sandbox you can buy without emails, except Monthly Monitoring.
- **Emails** (report ready, "we couldn't check your site", monthly check, and "find my report" links). Render's free
  servers can't use the usual mail ports (25, 465, 587), so Gmail doesn't work from there. Pick a provider that also
  takes mail on port **2525**. Brevo does, and its free plan was 300 emails a day when this was written:
  1. Sign up at brevo.com and verify the address you want to send from.
  2. In its SMTP settings, make an **SMTP key** (not an API key).
  3. In Render, on the API: `MAIL_BACKEND=smtp`, `SMTP_HOST=smtp-relay.brevo.com`, `SMTP_PORT=2525`, `SMTP_USER` (the
     login shown there), `SMTP_PASSWORD` (the key), `MAIL_FROM` (the address you verified), `MAIL_REPLY_TO` (an
     inbox you read: buyers are told they can reply), and `ALERT_EMAIL` (your own inbox, for trouble). Each is one bare
     address like `you@example.com`, with no name in front. With one that can't be used, no email goes out and nothing
     is sold; `doctor` and the log name it.
  4. Look at the API's log in Render. If it says "mail is not working", the word in brackets says why
     (`SMTPAuthenticationError` is a wrong login or key, `TimeoutError` a blocked port).
  Only buyers get these emails, and each one is about their own purchase.
- **Saved reports**: Render wipes the free server's disk, so finished reports are saved elsewhere. Any S3-compatible
  storage works. Backblaze B2 gave the first 10 GB free when this was written, and a report is far smaller than 1 MB:
  1. Sign up at backblaze.com, choose B2, and make a **private** bucket for the reports only.
  2. Make an **application key** that can only read and write that bucket.
  3. In Render, on the API: `REPORT_STORE=s3`, `S3_ENDPOINT` (https:// plus the endpoint shown on the bucket),
     `S3_REGION` (the part after `s3.`), `S3_BUCKET`, `S3_KEY_ID` and `S3_SECRET`.
  4. Open `/health?deep=1` on the API: `storage` should say `true`. The server writes, reads and deletes a test file.
     If the log says that an `S3_` setting "is set but can't be used", it also says what that one must look like.
  If you ever move to a paid server with a disk that survives restarts, you can use that instead: `REPORT_STORE=disk`,
  `APEX_DATA_DIR` (a folder on that disk) and `REPORT_DISK_IS_PERMANENT=1`. Never set the last one on the free plan.
- **If a buyer writes in about a lost link**, look the sale up in your Square Dashboard and send the link only to the
  email address on that payment, never to the address that wrote in if it's a different one.
- **Monthly re-check**: in GitHub → repo **Settings → Secrets and variables → Actions**, add `APEX_API_BASE` and
  `APEX_ADMIN_TOKEN` (the same owner password). The daily `apex-monitor` workflow then wakes the server and
  re-checks each monitored site once its last check is 25+ days old. Without the secrets it does nothing.
  You can also press **Run monitoring now** on the owner page.
- **Watching**: the same `APEX_API_BASE` secret switches on `apex-watch`. Every 30 minutes it asks the server whether
  payments, emails, the checker and the PDF work and whether anyone who paid is still waiting. If not, GitHub emails you.
  Add `APEX_SITE_ORIGIN` (the website's address) as a secret too, so it also looks at the site itself. What to do when it
  mails you is in `RUNBOOK.md`.
- GitHub pauses scheduled workflows on a public repo after 60 days with no commits. If that happens, open
  **Actions**, pick `apex-monitor` and `apex-watch`, and press **Enable workflow**, or press **Run monitoring now** on the owner page.

## 6. Go live — this is the publish moment
Before you start, measure `TRUSTED_PROXY_HOPS`. Without it, one computer can pretend to be thousands of visitors, and the
watcher reports `settings` as missing.
- In a terminal, with your API's address and your `ADMIN_TOKEN`:
  `curl -H "Authorization: Bearer YOUR_ADMIN_TOKEN" "https://YOUR-API/api/admin/summary?proxies=1"`
- The answer says `"entries": N`. Set `TRUSTED_PROXY_HOPS` to that N in Render. Your computer sent none itself, so all N
  were added on the way.
- Check it: run it again with `-H "X-Forwarded-For: 203.0.113.9"` added. If `entries` goes up by one, the number is right.
  If it stays the same, the host throws made-up addresses away, and the number is still right.
- Measure it again if you ever put another service, such as Cloudflare, in front of the API.

1. Developer Console → **Production**: copy the production token and location id into Render, set
   `SQUARE_ENV=production`, run `create-monitor-plan --production`, paste the new variation id, and add the
   production webhook with its new signature key. Manual Deploy both services.
   Then look at `/health?deep=1` after the first payment: `notices` says `false` when the signature key is the wrong one.
2. Do one real purchase on your own site (set `CHECKUP_PRICE_CENTS=100` first for a $1 test), check the report
   loads, then press **Refund me automatically** or refund in the Square Dashboard. Set the price back to `2900`.
3. Before selling Monthly Monitoring, do the same once with it: make a $1 test plan (`MONITOR_FIRST_CENTS=100`,
   `MONITOR_PRICE_CENTS=100`, `CHECKUP_PRICE_CENTS=100`, then `create-monitor-plan --production`), buy it, check the report and dashboard
   load and the "report ready" email arrives, press **Cancel monitoring**, and refund yourself. Then put the
   prices back, make the real plan again and paste its variation id.

## 7. Read the legal pages (10 min)
`privacy.html` and `terms.html` are drafts marked "not legal advice". They now cover the monthly plan
(renews monthly, cancel online any time, ends at the end of the paid month). Change anything that isn't true for you.

## Good to know
- Render's free disk is wiped when the service redeploys, so a buyer's scan history on the dashboard can reset. The
  reports themselves are saved in your storage: a report never changes and opens even when the buyer's site is down.
  Money, orders, subscriptions and each site's monthly marker are kept on Square, so sales, refunds,
  cancellations and "one email a month" are never lost.
- Refunding a monitoring order stops its renewal first. If Square won't stop it, the refund waits.
- Square takes its processing fee from each payment. Check the first real payment's fee in your Square Dashboard.
