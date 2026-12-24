# When something goes wrong

Plain steps for the owner. Nothing here needs code. Your sales, refunds and subscriptions live at Square, so a broken or
deleted server never loses them.

## How you find out
- **An email called "Checkup alert"** (to `ALERT_EMAIL`): the server noticed trouble and says what to do.
- **An email from GitHub, "apex-watch: run failed"**: something outside looked at the site five times in ten minutes and it
  wasn't working. This one also comes when the whole server is gone. Open the run: the last lines name the part that says
  `false`.
- **Your owner page** (`admin.html`) shows sales and the last monthly run.

To see the state yourself, open `https://<your API service>/health?deep=1`. Every part should say `true`.

| Part that says false | What it means | What to do |
|---|---|---|
| `payments` | Square doesn't answer our server with your token | Look at Square's status page. If Square is fine, the token or location id in Render is wrong or was replaced: copy them again (`SQUARE-KIT.md`, step 2) |
| `emails` | Your mail provider doesn't take our emails. Buying is switched off until it does | Sign in at the provider: is the plan's daily limit used up, the key deleted, the sender still verified? Then check the `SMTP_` settings in Render |
| `storage` | Finished reports can't be saved. Buying is switched off until they can | Sign in at the storage provider: is the bucket still there, the key still valid, the account in good standing? Then check the `S3_` settings in Render |
| `checker` | A test check of your own website failed | Open your website. If it loads, press **Manual Deploy** on the API in Render, then look again |
| `pdf` | The PDF can't be made; the report page still works | Manual Deploy on the API. If it stays, the last change broke it: go back one version (below) |
| `owed` | Someone paid more than two hours ago and has neither a report, an email nor a refund | The server keeps trying. Look at the other parts first: one of them is usually the cause. If all others are `true`, find the payment in Square and refund it there |
| `settings` | A setting that real sales need is missing | `LAUNCH.md`, steps 3 and 5 |
| nothing answers at all | The API is down or was deleted | Render → the API service → **Logs**, then Manual Deploy. If the service is gone: "Build it again" below |

## Stop selling right now
In Render, on the API, set `SELLING` to `off` and save. Render restarts the server, and from then on nothing can be bought.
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
5. Within a minute the server asks Square who paid in the last 35 days and is still owed something, and takes care of them
   by itself. You don't need a list.

What you get back: every sale, every finished report exactly as it was, every refund, every subscription and its monthly rhythm.
What you lose: the check history on buyers' dashboards.

## If a key leaked
Replace it where it came from first (Square Developer Console → Credentials; your mail provider → SMTP keys; your storage
provider → application keys; make up a new
`ADMIN_TOKEN`), then paste the new one into Render. The old one stops working at once.

## If a buyer writes to you
- **"Where's my report?"** Send them to *Find my report* on the site. If that doesn't help, find the payment in Square and
  answer only to the address on that payment.
- **"I want my money back"** and they have the report: that's your decision. Refund it in the Square Dashboard; the report
  link then stops working by itself.
