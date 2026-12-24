# Launch steps: Apex Forge (Checkup $29, Pro $79, Monthly Monitoring $29 a month, all on Square)

Everything is built and tested against a stand-in Square. Nothing is deployed, published or connected. These are the steps
only you (Brandon) can do, in order. The practice round comes first, so no real money moves until step 7.

- Card details are only ever typed on Square's own checkout page. Our site and server never see them.
- Your Square token, webhook key, owner password, mail key and storage key go **only** into Render's settings (and the two
  secrets of step 6 into GitHub's). Never into a chat, an email, a file or a commit.
- One page tells you at any time whether all is well: `https://<your API>/health?deep=1`. `ok` must be `true`. When it isn't,
  the sentences behind `why` say what to do, and `notes` holds things worth knowing. It never shows a secret.

## 1. Merge the pull requests, then protect the branch (20 min)

**Merge.** On `forge-f1-audit-demo`, merge pull requests **#9 to #18, in that order, all together**: each one builds on the one
before it, so stop only after the last. If there are newer ones with higher numbers for the same work, they follow in order too.
For each one, from the lowest number up:
1. Open it and press **Ready for review** (they are drafts, and a draft can't be merged).
2. Look at the line under the title: it must say that it wants to merge **into `main`**. If it names another branch, press **Edit** next to the title
   and choose `main` as the base. Otherwise the change goes into the branch before it and never reaches `main`.
3. Wait until its checks are green, press **Merge pull request** (the kind called *Create a merge commit*), and confirm.

**Protect.** From then on, nothing should reach `main` with a failing test: Render puts what is on `main` live.
1. GitHub → the repository → **Settings → Branches** → **Add classic branch protection rule** (on older pages: *Add rule*).
2. **Branch name pattern**: `main`
3. Tick **Require a pull request before merging**. Under it, **untick "Require approvals"**. You work alone, and GitHub doesn't let
   anybody approve their own pull request: with one required approval you could never merge again.
4. Tick **Require status checks to pass before merging** and **Require branches to be up to date before merging**. In the search
   box below, find and add these three. (The box only knows checks that ran in the last week. If one is missing, open any pull
   request, wait for its checks, and come back.)
   - `test (3.11)`
   - `test (3.12)`
   - `checkup tests`

   Leave out `public smoke (not required)`: it asks real public websites, and their bad day must not stop you.
5. Tick **Do not allow bypassing the above settings**. That is what you have in place of a second person: the checks count for
   everybody, you and your agents included.
6. Leave **Allow force pushes** and **Allow deletions** unticked. That blocks both. Press **Create**.

The same rule as one command, if you prefer it (it replaces a rule that `main` already has):
`gh api -X PUT repos/brandonduda8/forge-f1-audit-demo/branches/main/protection --input selfserve/branch-protection.json`
To undo it: `gh api -X DELETE repos/brandonduda8/forge-f1-audit-demo/branches/main/protection` (or **Delete** next to the rule).

**Try it: a red change must be refused.** On GitHub, open `selfserve/api/store.py`, press the pencil, type `oops(` on a line of its own,
and commit it to a **new branch** with a pull request. After a few minutes the checks turn red and the merge button is blocked. (If you
can still merge, a name in point 4 is spelled differently from the checks at the bottom of the pull request.) Then press
**Close pull request** and **Delete branch**.

## 2. Render, and the one list of settings (about 60 min)

**First get the values that take a visit somewhere.** You need them to fill in the list.
- **Square** (`SQUARE-KIT.md`, step 1): the access token and the location id. For the practice round take them from **Sandbox**, for real
  sales from **Production**. They are different, and so are the webhook key and the monitoring plan's id.
- **Emails.** Render's free servers can't use the usual mail ports (25, 465, 587), so Gmail doesn't work from there. Take a provider
  that also accepts mail on port **2525**. Brevo does, and its free plan was 300 emails a day when this was written: sign up at
  brevo.com, verify the address you want to send from, and make an **SMTP key** in its SMTP settings (not an API key).
- **Storage for finished reports.** Render wipes a free server's disk. Any S3-compatible storage works. Backblaze B2 gave the
  first 10 GB free when this was written, and a report is far smaller than 1 MB: sign up at backblaze.com, choose B2, make a **private**
  bucket used for nothing else, and an **application key** that can only read and write that bucket.

**Then make the two services.**
1. Sign up at render.com with your GitHub account. The free plan costs $0.
2. Dashboard → **New → Blueprint** → pick `brandonduda8/forge-f1-audit-demo`. Check that both services say **Free**.
3. Render asks for the values below. Four of them contain an address that you only know once the services exist: `SITE_ORIGIN`,
   `SQUARE_WEBHOOK_URL`, `APEX_API_BASE`, `APEX_SITE_ORIGIN`. Leave these, and what you don't have yet, empty. (If Render wants something
   there, type `-` and replace it in point 5.) Press **Apply**. The website's first build then fails, because it doesn't know the
   API's address yet. That's expected.
4. Open each service and copy its address from the top of the page (`https://….onrender.com`).
5. On each service, open **Environment**, fill in everything that is still missing, and save. Render starts it again.

**On `apex-checkup-api`:**

| Setting | What to type | Where it comes from |
|---|---|---|
| `SQUARE_ENV` | `sandbox` for the practice round, `production` for real sales | You decide. With `sandbox` nobody can pay with real money, however right the rest is |
| `SQUARE_ACCESS_TOKEN` | the access token | Square Developer Console → your app → Credentials, with **Sandbox** or **Production** chosen at the top to match `SQUARE_ENV` |
| `SQUARE_LOCATION_ID` | the location id | Same place → Locations |
| `SQUARE_WEBHOOK_URL` | the API's address and `/api/square/webhook`, e.g. `https://apex-checkup-api.onrender.com/api/square/webhook` | Point 4. Type exactly the same address into Square's webhook subscription (`SQUARE-KIT.md`, step 5) |
| `SQUARE_WEBHOOK_SIGNATURE_KEY` | the signature key | Square shows it on that webhook subscription |
| `SQUARE_MONITOR_PLAN_VARIATION_ID` | the plan's variation id, or empty: Monthly Monitoring then stays hidden | `create-monitor-plan` prints it (`SQUARE-KIT.md`, step 4). You can add it later |
| `SITE_ORIGIN` | the website's address, e.g. `https://apex-checkup.onrender.com`, with nothing after it | Point 4, from the service `apex-checkup` |
| `TRUSTED_PROXY_HOPS` | a small whole number | You measure it in step 3. Empty until then |
| `SELLING` | `on` | You decide. Anything else stops all sales |
| `ADMIN_TOKEN` | 24 or more random characters | You make it up. It is the password of your owner page (`admin.html`) |
| `S3_ENDPOINT` | `https://` and the endpoint, e.g. `https://s3.us-east-005.backblazeb2.com` | Your storage provider shows it on the bucket |
| `S3_REGION` | the part after `s3.`, e.g. `us-east-005` | The same endpoint |
| `S3_BUCKET` | the bucket's name | Your storage provider |
| `S3_KEY_ID` | the application key's id | Your storage provider shows it when you make the key |
| `S3_SECRET` | the application key itself | Shown once, at the same moment |
| `SMTP_HOST` | e.g. `smtp-relay.brevo.com` | Your mail provider's SMTP settings |
| `SMTP_USER` | the login shown there | Your mail provider's SMTP settings |
| `SMTP_PASSWORD` | the SMTP key | Your mail provider's SMTP settings |
| `MAIL_FROM` | the address buyers get mail from, bare: `you@example.com` | The one you verified at the mail provider |
| `MAIL_REPLY_TO` | an inbox you read, bare | Yours. Buyers are told they can reply |
| `ALERT_EMAIL` | your own inbox, bare | Yours. You hear there when something needs you |

**On `apex-checkup` (the website):**

| Setting | What to type | Where it comes from |
|---|---|---|
| `APEX_API_BASE` | the API's address, e.g. `https://apex-checkup-api.onrender.com` | Point 4, from the service `apex-checkup-api` |
| `APEX_SUPPORT_EMAIL` | an inbox you read | Yours. It is shown to visitors, for refunds and privacy questions |
| `APEX_SITE_ORIGIN` | the website's address, the same as `SITE_ORIGIN` | Point 4 |

Everything else Render fills in from `render.yaml`. Leave it as it is: `MAIL_BACKEND` is `smtp`, `SMTP_PORT` is `2525`, `REPORT_STORE` is `s3`,
`TRUST_PROXY` is `1`, and the prices are $29 and $79. If you change one of those in the dashboard, Render puts it back the next time
`render.yaml` changes.

6. Press **Manual Deploy** on both services. Open the API's **Logs**: a line that starts with `warning:` names a setting that is missing or
   can't be used, and what it must look like. `mail is not working` has a word in brackets: `SMTPAuthenticationError` is a wrong login or
   key, `TimeoutError` a blocked port.
7. Look at one more thing on each service: **Settings → Build & Deploy → Auto-Deploy** should say *After CI Checks Pass*. `render.yaml`
   asks for that (`autoDeployTrigger: checksPass`). If the page says something else, choose it there yourself.

*A paid server with a disk of its own instead of S3:* `REPORT_STORE=disk`, `APEX_DATA_DIR` (a folder on that disk, never one for temporary
files) and `REPORT_DISK_IS_PERMANENT=1`. Never set the last one on the free plan.

## 3. Measure `TRUSTED_PROXY_HOPS` (5 min)
Render's own machines stand between visitors and your server. This number says how many of them to believe about who the visitor is.
Without it, one computer can pretend to be thousands of visitors, and nothing real is sold. You can measure it while nothing is on sale.
1. Look up your own address: search the web for "what is my IP" and open one of the pages that show it. Use the same computer and the same
   network as for the next point, with no VPN.
2. In a terminal, with your API's address and your `ADMIN_TOKEN` (put a space before `curl`, so that most terminals don't keep the line):
   `curl -H "Authorization: Bearer YOUR_ADMIN_TOKEN" "https://YOUR-API/api/admin/summary?proxies=1"`
3. The answer has `"entries": N` and an `"address"`. Set `TRUSTED_PROXY_HOPS` to that N in Render, save, and wait until the server is back.
4. Run it again. **`address` must now be your own address** from point 1. (Is yours a long one with colons? Then compare the first
   four groups; the rest is left off on purpose.)
5. Run it once more with a made-up entry: add `-H "X-Forwarded-For: 203.0.113.9"`. `address` must still be yours, never `203.0.113.9`.

| What you see | What it means | What to do |
|---|---|---|
| `address` is yours, both times | The number is right | Done |
| `address` is somebody else's in point 4 | The number is wrong, and all visitors would count as one person | Try one less and one more; take the one that passes points 4 and 5 |
| No number passes both | A second service in between throws your visitors' addresses away and puts its own there | Look in that service's help for the header it writes the visitor's address into, and set `CLIENT_IP_HEADER` to that name. Then repeat points 4 and 5 with that header's name in place of `X-Forwarded-For`. No such header? Take that service out again |
| `"entries": 0` | Nobody in between writes down who the visitor is | If `address` is yours, there is nothing in between: have `TRUST_PROXY` set to `0` in `render.yaml` and leave the number empty. If it isn't, use `CLIENT_IP_HEADER` as above |

Measure again whenever something new comes to stand in front of the API, such as Cloudflare. If requests later carry fewer entries than the
number says, `settings` in the health page turns `false`. A number that has become too *small* only this comparison finds.

## 4. The practice round, with Square's play money (about 30 min)
`SQUARE_ENV` is `sandbox`, and `/health?deep=1` says `"ok": true` with the note "Practice mode". Use an inbox of your own as the buyer's. Square's list of test cards is on its
developer site under "Sandbox payments"; the sandbox page may show a test panel with a button instead of a card form. The practice sales are in
the Developer Console → **Sandbox test accounts** → *Open* → Transactions.

**Purchase A: you keep this one.**

| Do | You should see | If not |
|---|---|---|
| Open the website and check your own site for free | A grade within a minute (the first visit may take a minute longer: the server wakes up) | API → Logs. "Isn't switched on yet": `APEX_API_BASE` on the website is wrong |
| Type the same address above the plans and press **Buy the Website Checkup** | Square's page, for $29.00 | "Checkout isn't switched on yet": `/health?deep=1`, then `SITE_ORIGIN` and `SELLING` |
| Pay with a test card and your email address | Square sends you back to the report page. After a minute or two: the report | Reload. The link keeps working, and says what is wrong |
| Press **Download PDF** | A PDF with the same grade | `pdf` in the health page |
| Look at your inbox | *Your website checkup for … is ready*, within a few minutes, and only once | Spam folder. Then `emails` in the health page |
| Look in Square | One payment of $29.00, completed, with the note "Website Checkup: …" | Wrong account or location: `SQUARE_LOCATION_ID` |
| Open `admin.html`, paste your `ADMIN_TOKEN` | The sale, and your site's name | The page says what is wrong with the token |

There is no refund button on a report that has loaded. That is on purpose: a buyer gets the report or the automatic refund, never both. So practice
the refund with a website that can't be checked:

**Purchase B: this one refunds itself.**

| Do | You should see | If not |
|---|---|---|
| Buy a Website Checkup for the address `nosuchsite.invalid` | Square's page, as before | |
| Pay | The report page says that it couldn't check nosuchsite.invalid, and shows **Refund me automatically** | Reload after a minute |
| Press **Refund me automatically**, without waiting | "Refund issued." | Press it once more. Then look at the API's Logs |
| Look in Square | The payment is refunded in full (it may say *pending* for a while) | |
| Reload the report page | "This payment was refunded, so this report link no longer works." | |
| Look at your inbox | No email from us about this one. (Had you waited about 15 minutes, you would have got *We couldn't finish the check of nosuchsite.invalid yet*, with the same link) | |

**Purchase A again: a refund by your own hand.** In Square, open the payment and press **Issue refund** for the full amount. Within ten minutes the
report link of purchase A says that it was refunded. This is how you give money back to someone who has their report (`RUNBOOK.md`, "If a buyer
writes to you").

At the end, open `/health?deep=1` once more. All `true`, `notices` included: Square's notices about these payments came in, signed with the key in Render.

**Monthly Monitoring** only partly works in Square's sandbox (Square's own staff say so). If it won't complete, step 7 tests it with one real dollar.
Don't sell it until that has passed.

## 5. Who may see a lost link
A report link is as private as the report. *Find my report* on the site only ever sends it to the inbox that paid. If a buyer writes to you about it, look the
sale up in Square and answer only to the email address on that payment, never to another one that wrote in.

## 6. Somebody who watches from outside (5 min)
Your server looks after itself while it runs: every 30 minutes it checks that everything works, and it emails you when something doesn't (after two bad
looks a minute apart) and when it works again. But a server that is gone can't write. So let GitHub look.
1. GitHub → the repository → **Settings → Secrets and variables → Actions** → **New repository secret**. Make three:

   | Secret | What to type |
   |---|---|
   | `APEX_API_BASE` | the API's address, as on the website |
   | `APEX_SITE_ORIGIN` | the website's address |
   | `APEX_ADMIN_TOKEN` | the same as `ADMIN_TOKEN` on Render |
2. **Actions → apex-watch → Run workflow.** The run must end green with "Everything works." A yellow warning "Nobody is watching the checkup" means that
   `APEX_API_BASE` is missing or misspelled.

What this gives you:
- `apex-watch` looks every 30 minutes, at the site and at the API. When it fails five times within ten minutes, GitHub emails you.
  (Another watching service does too, if it asks for `/health?deep=1&by=watch`: that is how the server knows that somebody looks.)
- A free Render server falls asleep 15 minutes after its last visitor, and does nothing while it sleeps. A visit, a sale or Square's payment notice wakes it (that
  takes about a minute), and the first thing it does is look for buyers who are still owed something. `apex-watch` doesn't keep it awake, but it wakes it
  about every half hour. So in the worst case somebody who was missed waits that long, and not until the next visitor comes.
- `apex-monitor` does the monthly re-checks for Monthly Monitoring, once a day. (You can also press **Run monitoring now** on the owner page.)
- When nobody outside has looked for a day, the server tells you once.
- GitHub pauses scheduled workflows in a public repository after 60 days without a commit. Then open **Actions**, pick `apex-watch` and `apex-monitor`, and press
  **Enable workflow**.

## 7. Go live: this is the moment it's public (about 45 min)
1. In the Developer Console choose **Production**. In Render, on the API, replace these, all at once: `SQUARE_ENV` = `production`, and the production values of
   `SQUARE_ACCESS_TOKEN` and `SQUARE_LOCATION_ID`. Add the webhook subscription again, for production (`SQUARE-KIT.md`, step 5), and replace
   `SQUARE_WEBHOOK_SIGNATURE_KEY`. Empty `SQUARE_MONITOR_PLAN_VARIATION_ID` for now. For a $1 test, set `CHECKUP_PRICE_CENTS` = `100`.
2. Manual Deploy both services. Open `/health?deep=1`: `"ok": true`, **without** the note "Practice mode". Until then the site sells nothing, and `why` says what is missing.
3. Buy a Website Checkup for your own site with your own card, for $1.00. Everything in the table of purchase A should happen again, now in your real Square
   Dashboard. Leave the report open.
4. Buy a second one for `nosuchsite.invalid` ($1.00) and press **Refund me automatically**, as with purchase B.
5. Refund the first one in your Square Dashboard, as before. Look there, too, at the fee Square took.
6. Wait 15 minutes and open `/health?deep=1`. If `notices` is `false`, the webhook isn't right yet: `why` says what to compare.
7. Set `CHECKUP_PRICE_CENTS` back to `2900`, and check that the site says $29. **You are open.**
8. Monthly Monitoring, before you sell it: set `CHECKUP_PRICE_CENTS`, `MONITOR_FIRST_CENTS` and `MONITOR_PRICE_CENTS` to `100`, run `create-monitor-plan --production`
   (`SQUARE-KIT.md`, step 7) and set the variation id it prints. Buy it. You should get the report and an email with the renewal terms, and **Your dashboard** should show the
   plan as active. Press **Cancel monitoring**: Square shows the subscription as ending. Refund yourself in Square. Then put the prices back, run
   `create-monitor-plan --production --force` for the real plan, and set the new variation id.

## 8. Read the legal pages (10 min)
`privacy.html` and `terms.html` are drafts marked "not legal advice". They promise things you have to keep, like a full refund for anybody who asks within 7 days. Change
anything that isn't true for you.

## Good to know
- Render's free disk is wiped when the service restarts, so a buyer's scan history on the dashboard can reset. The reports are saved in your storage: a
  report never changes and opens even when the buyer's site is down. Money, orders, subscriptions and each site's monthly marker are kept at Square, so
  sales, refunds, cancellations and "one email a month" are never lost.
- Refunding a monitoring order automatically stops its renewal first. If Square won't stop it, the refund waits.
- A fix that doesn't go live: with *After CI Checks Pass*, Render waits for every check on the newest commit, and a failing `apex-watch` run counts as one.
  Press **Manual Deploy → Deploy latest commit**.
- When something goes wrong: `RUNBOOK.md`.
