# When something goes wrong

Plain steps for the owner. Nothing here needs code. Your sales, refunds and subscriptions live at Square, so a broken or
deleted server never loses them.

## How you find out
- **An email called "Checkup alert"** (to `ALERT_EMAIL`): the server noticed trouble and says what to do. It looks at itself every 30 minutes
  while it is awake, and writes after two bad looks a minute apart. When the trouble is over you get one more email that says so. A part that
  keeps going up and down is told three times a day at most.
  Some emails are about one sale and need you: a buyer no email reaches who never opened their report, an order you closed in Square before the
  buyer was served, someone who got nothing for a month, money that is less or more than the price. You hear about each of those once.
- **An email from GitHub, "apex-watch: run failed"**: something outside looked at the site five times in ten minutes and it
  wasn't working. This one also comes when the whole server is gone. Open the run: the last lines name the part that says
  `false`. If you never set up the secret for it (`LAUNCH.md`, step 6), nobody looks from outside: the server tells you that once.
- **Your owner page** (`admin.html`) shows sales and the last monthly run.

To see the state yourself, open `https://<your API service>/health?deep=1`. Every part should say `true`. For each one that doesn't, `why` has a
sentence. `notes` holds what isn't broken but good to know, like "Practice mode" (nobody can pay with real money then).

| Part that says false | What it means | What to do |
|---|---|---|
| `payments` | Square doesn't answer our server with your token | Look at Square's status page. If Square is fine, the token or location id in Render is wrong or was replaced: copy them again (`SQUARE-KIT.md`, step 2) |
| `notices` | Someone bought something, and Square's payment notice about it never came or was signed with another key than the one in Render. Reports then start late | In Square's Developer Console, look at the webhook subscription: is it there, and switched on? Copy its signature key and its exact address into Render again (`SQUARE-KIT.md`, step 5). It turns `true` with the next notice that is right. (False notices from strangers don't cause this: only a real sale does) |
| `emails` | Your mail provider doesn't take our emails. Buying is switched off until it does | Sign in at the provider: is the plan's daily limit used up, the key deleted, the sender still verified? Then check the `SMTP_` settings in Render |
| `storage` | Finished reports can't be saved. Buying is switched off until they can. While it lasts you may get this email each time the server wakes up: it keeps its notes in the same storage | Sign in at the storage provider: is the bucket still there, the key still valid, the account in good standing? Then check the `S3_` settings in Render |
| `checker` | A test check of your own website failed | Open your website. If it loads, press **Manual Deploy** on the API in Render, then look again |
| `pdf` | The PDF can't be made; the report page still works | Manual Deploy on the API. If it stays, the last change broke it: go back one version (below) |
| `owed` | Someone paid more than two hours ago and has neither a report, an email nor a refund | The server keeps trying. Look at the other parts first: one of them is usually the cause. If all others are `true`, find the payment in Square and refund it there. If you gave the money back some other way, mark the order as completed in Square: the server then leaves it alone |
| `settings` | A setting that real sales need is missing or can't be right. Nothing is sold until it is | `why` names it. What to type: the list in `LAUNCH.md`, step 2 (and step 3 for `TRUSTED_PROXY_HOPS`) |
| nothing answers at all | The API is down or was deleted | Render → the API service → **Logs**, then Manual Deploy. If the service is gone: "Build it again" below |

## Stop selling right now
In Render, on the API, set `SELLING` to `off` and save. (Anything but `on` stops it.) Render restarts the server, and from then on nothing can be bought.
People who already paid still get their reports, emails and refunds. To start again, set it back to `on`.

## Go back to the last version that worked
Render → the service → **Events** (or **Deploys**) → pick the last good one → **Rollback**. Then tell whoever changed the
code. A rollback is always safe for sales: they aren't stored on the server.

## Build it again from nothing (about 45 minutes)
You need your GitHub, Render, Square, mail and storage sign-ins. Nothing else.
1. If the old services are still there but broken beyond repair, delete them first: Render can then give the new ones the same addresses, and the links in
   your buyers' emails go on working.
2. Follow `LAUNCH.md`, **step 2**, from "Then make the two services" to its end. It has the one list of all settings. For a shop that was open:
   - `SQUARE_ENV` is `production`, and all Square values are the **production** ones.
   - Make a **new** SMTP key at your mail provider and a new application key at your storage provider, but keep the **same bucket**: the finished reports are in it.
   - Make up a new `ADMIN_TOKEN`.
   - `SQUARE_MONITOR_PLAN_VARIATION_ID`: only if you sold Monthly Monitoring. If you don't have the id any more, make the plan again (`SQUARE-KIT.md`, step 4, with
     `--production`). Existing subscribers keep the plan they have.
   - `TRUSTED_PROXY_HOPS`: measure it again (`LAUNCH.md`, step 3). Nothing is sold until it is set.
3. In GitHub, set the secret `APEX_ADMIN_TOKEN` again: it has to be the new `ADMIN_TOKEN`. Compare the two addresses with the old ones. If the API's changed, change it in
   Square's webhook subscription and in the secret `APEX_API_BASE` too; if the website's changed, in the secret `APEX_SITE_ORIGIN`. In any case `SQUARE_WEBHOOK_URL` and
   `SQUARE_WEBHOOK_SIGNATURE_KEY` in Render must be what Square shows for that subscription now.
4. Open `/health?deep=1`: `"ok": true`, and **no** note "Practice mode". Then open the website, type an address above the plans and press **Buy the Website Checkup**: Square's page
   should open and say $29.00. Close it without paying.
5. The server asks Square at once who paid in the last 35 days and is still owed something (180 days for refunds), and
   takes care of them by itself. You don't need a list. How long that takes:

   | What was left undone | Done after |
   |---|---|
   | Paid, no report yet | a minute or two (one check at a time, new buyers first) |
   | Paid seconds before the old server died | about 3 minutes after the payment |
   | A refund that had begun | 3 to 6 minutes |
   | A website we can't check | the buyer gets the email with the refund link after about 15 minutes and three tries |
   | An email the old server was just sending | about 5 minutes |

What you get back: every sale, every finished report exactly as it was, every refund, every subscription and its monthly rhythm.
What you lose: the check history on buyers' dashboards. If the website got another address, the links in old emails no longer work: those buyers get a new
one with *Find my report* on the new site.

## A flood
Someone sends thousands of requests, to annoy you or to look for a hole. Paying buyers are kept apart from that, and it can't
use up the server's memory. What you may notice: an email "someone may be flooding your checkout", or visitors who are asked
to try again in a minute.
- Check that `TRUSTED_PROXY_HOPS` is still right (`LAUNCH.md`, step 3). With a wrong one the limits per visitor stop nobody, or everybody.
- It ends by itself: a minute after the flood stops, everything is open again. The unpaid checkouts it left in Square cost
  nothing and need no cleaning up.
- If it goes on for hours, set `SELLING` to `off` and ask Render's support to block the addresses.

## If a key leaked
Replace it where it came from first (Square Developer Console → Credentials; your mail provider → SMTP keys; your storage
provider → application keys; make up a new
`ADMIN_TOKEN`), then paste the new one into Render. The old one stops working at once.

## If a buyer writes to you
- **"Where's my report?"** Send them to *Find my report* on the site. If that doesn't help, find the payment in Square and
  answer only to the address on that payment.
- **"It says my report was handed over, but I never saw it."** That can happen when the storage, Square and the server all had
  trouble in the same minute. You also get an email about it ("A buyer can't open the report they paid for"). Ask them to
  open the link again: if their website is up, a new report is made. Otherwise refund them.
- **"I want my money back"**, asked within **7 days of the payment**: refund it in full, whatever the reason and also when they have the report. Your terms promise that, "no
  questions asked", for every payment, a monthly renewal included. In the Square Dashboard: open the payment, **Issue refund**, full amount. The report link then stops
  working by itself within ten minutes. If it's Monthly Monitoring and they want to stop, cancel the subscription in Square as well (or they press **Cancel monitoring** on their dashboard).
  - Asked **later than 7 days**: that's your decision.
  - Their website couldn't be checked: they don't need you. Their report page has a button that refunds them at once.
- **"I paid, but it says you received less than the price"**: you got an email about it. The payment isn't the full price in US dollars, so there is no report. Refund what they paid,
  and ask them to buy again.

## A fix that doesn't go live
Render waits for all checks on the newest commit (`LAUNCH.md`, step 2, point 7). While the shop is broken, `apex-watch` fails, and that counts as a red check too. Press
**Manual Deploy → Deploy latest commit** once the checks of the fix itself are green.
