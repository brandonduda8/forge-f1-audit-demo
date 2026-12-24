# When something goes wrong

Plain steps for the owner. Nothing here needs code. Your sales, refunds and subscriptions live at Square, so a broken or
deleted server never loses them.

## How you find out
- **An email called "Checkup alert"** (to `ALERT_EMAIL`): the server noticed trouble and says what to do.
  Some need you: a buyer who left no email address and never opened their report, an order you closed in Square before the
  buyer was served, someone who got nothing for a month. You hear about each of those once.
- **An email from GitHub, "apex-watch: run failed"**: something outside looked at the site five times in ten minutes and it
  wasn't working. This one also comes when the whole server is gone. Open the run: the last lines name the part that says
  `false`.
- **Your owner page** (`admin.html`) shows sales and the last monthly run.

To see the state yourself, open `https://<your API service>/health?deep=1`. Every part should say `true`.

| Part that says false | What it means | What to do |
|---|---|---|
| `payments` | Square doesn't answer our server with your token | Look at Square's status page. If Square is fine, the token or location id in Render is wrong or was replaced: copy them again (`SQUARE-KIT.md`, step 2) |
| `notices` | Square's payment notices arrive, but they are signed with another key than the one in Render. Reports then start late | Copy the signature key and the exact address from Square's webhook page into Render again (`SQUARE-KIT.md`, step 5). Look again after the next sale. (A stranger can cause this too, by sending us a false notice. If the key is right, it goes away with the next real one) |
| `emails` | Your mail provider doesn't take our emails. Buying is switched off until it does | Sign in at the provider: is the plan's daily limit used up, the key deleted, the sender still verified? Then check the `SMTP_` settings in Render |
| `storage` | Finished reports can't be saved. Buying is switched off until they can | Sign in at the storage provider: is the bucket still there, the key still valid, the account in good standing? Then check the `S3_` settings in Render |
| `checker` | A test check of your own website failed | Open your website. If it loads, press **Manual Deploy** on the API in Render, then look again |
| `pdf` | The PDF can't be made; the report page still works | Manual Deploy on the API. If it stays, the last change broke it: go back one version (below) |
| `owed` | Someone paid more than two hours ago and has neither a report, an email nor a refund | The server keeps trying. Look at the other parts first: one of them is usually the cause. If all others are `true`, find the payment in Square and refund it there. If you gave the money back some other way, mark the order as completed in Square: the server then leaves it alone |
| `settings` | A setting that real sales need is missing | `LAUNCH.md`, steps 3, 5 and 6 |
| nothing answers at all | The API is down or was deleted | Render → the API service → **Logs**, then Manual Deploy. If the service is gone: "Build it again" below |

## Stop selling right now
In Render, on the API, set `SELLING` to `off` and save. (Anything but `on` stops it.) Render restarts the server, and from then on nothing can be bought.
People who already paid still get their reports, emails and refunds. To start again, set it back to `on`.

## Go back to the last version that worked
Render → the service → **Events** (or **Deploys**) → pick the last good one → **Rollback**. Then tell whoever changed the
code. A rollback is always safe for sales: they aren't stored on the server.

## Build it again from nothing (about 30 minutes)
You need your GitHub, Render, Square, mail and storage sign-ins. Nothing else.
1. Render → **New → Blueprint** → pick this repository. It makes both services.
2. Fill in the settings: `LAUNCH.md` step 2 lists them. Get the Square values from the Developer Console, make a **new**
   SMTP key at your mail provider and a new application key at your storage provider (keep the same bucket: the
   finished reports are in it), and make up a new `ADMIN_TOKEN`.
3. If the API's address changed: put the new one into the site's `APEX_API_BASE`, into Square's webhook subscription
   (and `SQUARE_WEBHOOK_URL`, with the new signature key), and into GitHub's `APEX_API_BASE` secret.
4. Manual Deploy both. Open `/health?deep=1`: every part should say `true`.
5. The server asks Square at once who paid in the last 35 days and is still owed something (180 days for refunds), and
   takes care of them by itself. You don't need a list. How long that takes:

   | What was left undone | Done after |
   |---|---|
   | Paid, no report yet | a minute or two (one check at a time, new buyers first) |
   | Paid seconds before the old server died | about 3 minutes after the payment |
   | A refund that had begun | 3 to 6 minutes |
   | A website we can't check | the buyer gets the email with the refund link after about 12 minutes and three tries |
   | An email the old server was just sending | about 5 minutes |

What you get back: every sale, every finished report exactly as it was, every refund, every subscription and its monthly rhythm.
What you lose: the check history on buyers' dashboards.

## A flood
Someone sends thousands of requests, to annoy you or to look for a hole. Paying buyers are kept apart from that, and it can't
use up the server's memory. What you may notice: an email "someone may be flooding your checkout", or visitors who are asked
to try again in a minute.
- Check that `TRUSTED_PROXY_HOPS` is set (`README.md`, "Safety"). Without it the limits per visitor stop nobody.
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
- **"I want my money back"** and they have the report: that's your decision. Refund it in the Square Dashboard; the report
  link then stops working by itself.
