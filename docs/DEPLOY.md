# PAW — Production Deploy Runbook (AWS Lightsail)

Deploys the Flask + Dash app to a single always-on Linux VM (AWS Lightsail) that
connects to the existing **AWS RDS MySQL** warehouse (`lmubaseball`, us-east-2).
nginx terminates HTTPS and serves static files; gunicorn runs the app on
loopback. Result: a private, login-gated URL players can open from any device.

> **Model recap.** One shared **coach** account (edits everything) + one shared
> **player** account (`role=player`, sees all data, read-only). Content is behind
> login; `/static/` assets (logos, fonts) are fetchable by URL. Google won't
> index it.

---

## 0. Prerequisites

- An AWS account with access to Lightsail + the RDS console (us-east-2).
- The `.env` values you already run locally (the `MYSQL_*` RDS creds). Keep them
  handy — they go on the server, never in git.
- (Optional but recommended) a domain/subdomain you can point at the server,
  e.g. `paw.lmulions.com`. HTTPS needs a hostname.

---

## 1. Create the Lightsail instance

1. Lightsail → **Create instance** → Region **us-east-2** (same as RDS).
2. Platform **Linux/Unix** → Blueprint **OS Only → Ubuntu 22.04 LTS**.
3. Plan: **$10/mo** (2 GB RAM) — the safe choice for a shared host: Chromium for
   the PDF reports wants headroom for back-to-back/concurrent builds. It is not a
   hard floor — a single report rendered fine on Render's 512 MB free instance
   (2026-08-20) — but concurrent rendering under load was never tested, so stay
   on 2 GB for the box coaches and players share.
4. Name it `paw-prod`, create.
5. Instance → **Networking** → attach a **Static IP** (free while attached). Note
   it — call it `LIGHTSAIL_IP` below.
6. Networking → **IPv4 Firewall**: keep 22 (SSH); add **443 (HTTPS)** and
   **80 (HTTP)** (80 is needed for the Let's Encrypt challenge). You do NOT need
   to open 8050 — gunicorn stays on loopback.

---

## 2. Let the server reach RDS

RDS is in its own VPC/security group; by default the Lightsail box can't connect.
Grant just this one host (least privilege — we are **not** rotating the DB
password yet, so keep the surface tiny):

1. RDS console → the `lmubaseball` instance → **Connectivity & security** → its
   **VPC security group**.
2. **Inbound rules → Edit → Add rule**: Type **MySQL/Aurora (3306)**, Source =
   `LIGHTSAIL_IP/32` (the static IP only — never `0.0.0.0/0`).
3. Save. (If Lightsail↔RDS refuses to connect even with this rule, it's because
   Lightsail is outside the RDS VPC — set up **Lightsail VPC peering** from the
   Lightsail account page, then use the RDS *private* endpoint. The public-IP
   allow-rule above is the simpler path and fine for launch.)

> ⚠️ **Deferred, on the record:** the RDS password was once exposed in the legacy
> R files and has not been rotated (your call, 2026-08-14). Until it is, the
> `/32` allow-rule above is doing the real access control. Rotate it when you can
> (RDS → Modify → new password → update `.env` → `sudo systemctl restart paw`).

---

## 3. Server setup

SSH in (Lightsail browser SSH, or your key):

```bash
sudo apt update && sudo apt -y upgrade

# Ubuntu 22.04's default repos only ship Python 3.10 -- this repo targets
# 3.12 (same version the local dev venv/requirements.txt were built
# against), so add the deadsnakes PPA first or `apt install python3.12`
# fails with "Unable to locate package."
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt update
sudo apt -y install python3.12 python3.12-venv python3-pip nginx git

# --- get the code (use your repo URL or scp the working tree up) ---
sudo mkdir -p /opt/paw && sudo chown $USER:$USER /opt/paw
git clone <YOUR_REPO_URL> /opt/paw        # or: rsync/scp your local tree to /opt/paw
cd /opt/paw

python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
pip install gunicorn                      # already in requirements, explicit for safety

# --- headless Chromium for the pitcher-report PDFs (Playwright) ---
python -m playwright install --with-deps chromium
```

> **Playwright: pin the package, and know where the browsers land.** Two traps
> took down PDF downloads on the Render interim host (2026-08-20); both apply
> here:
>
> - **Keep `playwright` pinned in `requirements.txt`** (currently
>   `playwright==1.61.0`). Playwright stamps its browser directory with a build
>   number tied to the package version — 1.61.0 installs
>   `chromium_headless_shell-1228`. An unpinned `playwright>=1.44` can resolve to
>   a newer package on some later rebuild that then looks for a build number the
>   cache never downloaded. **Bump the pin and re-run the
>   `playwright install --with-deps chromium` above together** — never one
>   without the other.
> - **Browsers install to `~/.cache/ms-playwright` by default.** On this
>   Lightsail box that is fine: the same `/home/ubuntu` exists when you install
>   and when gunicorn runs. On a host that builds in one container and runs the
>   app in another (managed platforms like Render, or a multi-stage image), that
>   cache does not survive the handoff — set **`PLAYWRIGHT_BROWSERS_PATH=0`**
>   in the environment used for **both** build and runtime. The special value `0`
>   installs the browsers into the `playwright` pip package directory inside
>   site-packages, which is part of the build output that ships to runtime, so
>   the install location and the lookup location always agree.
>
> **Symptom to recognize:** report downloads fail and the log shows
> `BrowserType.launch: Executable doesn't exist at …/chrome-headless-shell`
> followed by the boxed "Looks like Playwright was just installed or updated"
> banner. That is always a missing or mismatched browser install — not memory,
> not RDS. `/reports/*` returns **503 with the underlying cause in the response
> body** for exactly this reason, so read the body before guessing.

---

## 4. Secrets — the `.env` on the server

Create `/opt/paw/.env` (mode 600, never committed):

```bash
umask 077
cat > /opt/paw/.env <<'EOF'
# --- RDS analytics warehouse (same values you run locally) ---
MYSQL_USER=admin
MYSQL_PASSWORD=<the current RDS password>
MYSQL_HOST=lmubaseball.c36mi2uaumxg.us-east-2.rds.amazonaws.com
MYSQL_PORT=3306
MYSQL_DB=lmubaseball

# --- Flask session signing: MUST be a strong random value in production ---
SECRET_KEY=<paste the output of the openssl command below>

# --- Activates production security: Secure session cookies, HSTS, and a boot
#     guard that refuses to start if SECRET_KEY is unset. Leave this UNSET
#     until HTTPS is working (see section 8 below) -- a browser will not
#     return a Secure cookie over plain http://, so login will appear to do
#     nothing.
# PAW_ENV=production   # uncomment only AFTER section 8's certificate step

# APP_DATABASE_URL is optional; omit to use the local SQLite user-account DB
# at instance/paw_app.db (fine for this scale). Set it to a MySQL URL later if
# you want user accounts on RDS too.
EOF
chmod 600 /opt/paw/.env
```

Generate the `SECRET_KEY` (do NOT ship the `dev-only-change-me` default — it makes
session cookies forgeable):

```bash
openssl rand -hex 32
```

---

## 5. Create the fallback accounts

```bash
cd /opt/paw && source .venv/bin/activate
export FLASK_APP=wsgi:app
flask create-user --email coaches@lmu.edu --name "LMU Coaches" --role coach   --password '<coach-pw>'
flask create-user --email team@lmu.edu    --name "LMU Team"    --role player  --password '<player-pw>'
```

(The player account needs no `--trackman-id` — a shared team account has none.)
This also creates the SQLite user DB at `instance/paw_app.db` on first run.

**These two are a deliberate fallback, not the primary login path.** Real
individual accounts come from **self-registration** (`/register`, linked from
the login page) — any `@lmu.edu`/`@lion.lmu.edu` email can create its own
account; role is auto-assigned via the `PAW_COACH_EMAILS` allowlist in `.env`,
**or** via the separate `PAW_COACH_CODE` (either is enough on its own — see
`.env.example`): a coach-only code that self-registers straight into the
coach role, with no allowlist upkeep needed. Set `PAW_TEAM_CODE` in `.env`
before pointing players at it, or anyone with an LMU email (not just the
roster) can register and see the whole team's data — team-transparent view
applies to every account. Give the team code to the roster and the coach code
to coaches only, each season; leaving `PAW_TEAM_CODE` unset keeps player
registration domain-only (today's pre-code-gate behavior) while
`PAW_COACH_CODE` still works independently of that. A third code,
`PAW_RECRUIT_CODE`, signs committed recruits up from any email into a
Forge-only "recruit" account (their own channel, nothing else; coaches see
them under Forge > Recruits). While `PAW_TEAM_CODE` is set, players may also
register with a non-LMU email, since the code is the real gate. Keep
`coaches@lmu.edu`/`team@lmu.edu` around as a quick fallback for a forgotten
password or a first-time visitor, not as the account you hand out going
forward.

Admin commands for managing individual accounts after registration:
`flask set-trackman-id` (link a player to their own Trackman id — convenience
default only, not a view restriction), `flask set-role` (fix a mis-assigned
role), `flask set-active --inactive` (cut off a graduated player without
deleting their account).

Coaches listed in `PAW_ACCOUNT_ADMINS` (comma-separated emails in `.env`;
blank = nobody) can do most of this from the **Account management** page
(`/accounts`, in their header menu) without server access: turn an account off or
back on, switch player/coach, sign an account out of every device, and (once
email is set up, 5b) email someone a password-reset link. Turning an account
off ends its existing logins on the very next click.

### 5b. Account email (verify address + forgot password) via AWS SES

With `PAW_MAIL_BACKEND` unset, email is off and PAW behaves as before:
registration signs people straight in, and `/forgot-password` tells them to
ask a coach. Turning it on makes new accounts confirm their address before
they can sign in and lets anyone reset their own password from a link.
Accounts that existed before this shipped are grandfathered as confirmed.

One-time setup (AWS console, same account as RDS, region `us-east-2`):

1. **SES → Identities → Create identity → Domain → `lmubaseball.com`**, with
   Easy DKIM on. Add the 3 CNAME records SES shows you at the DNS host for
   `lmubaseball.com` (same place the `paw` A record lives). Wait for
   "Verified". No mailbox is needed; mail goes out as
   `noreply@lmubaseball.com`.
2. **SES → Account dashboard → Request production access.** New SES accounts
   are sandboxed and can only email addresses you have verified one by one.
   Describe it as "transactional account email (verification, password
   reset) for ~60 team members, no marketing." Approval usually takes about a day.
3. **SES → SMTP settings → Create SMTP credentials.** This makes an IAM user
   that can only send email. Copy the username/password it shows once.
4. Add to `/opt/paw/.env`, then `sudo systemctl restart paw`:

```bash
PAW_MAIL_BACKEND=smtp
PAW_SMTP_HOST=email-smtp.us-east-2.amazonaws.com
PAW_SMTP_PORT=587
PAW_SMTP_USER=<SMTP username from step 3>
PAW_SMTP_PASSWORD=<SMTP password from step 3>
PAW_MAIL_FROM=LMU Baseball PAW <noreply@lmubaseball.com>
PAW_MAIL_REPLY_TO=<a coach/program address, optional>
```

For local dev, `PAW_MAIL_BACKEND=console` skips sending and logs each email
(with its link) to the terminal so the flows can be clicked through.

**Monthly sign-in code (off by default).** Setting `PAW_REVERIFY_DAYS` to a
number of days makes every account prove it can still read its inbox that
often: the next sign-in emails a 6-digit code. Unset or `0` leaves it off,
which is how the coaches want it for now. If it's ever turned on, it's what
locks out a player who has left once LMU shuts off their email; until then,
cut someone off right away from the Accounts page.

**Deleted accounts free up after a year.** Delete account on the Accounts page
blocks that email from signing in or signing up. After `PAW_DELETE_BLOCK_DAYS`
(default 365; `0` = never) the email frees up for a new sign-up on its own --
same as clicking Allow new sign-up -- and drops off the Deleted accounts list.
No scheduled job: it's checked whenever someone signs in, signs up, uses
Forgot password, or opens the Accounts page.

The shared fallback accounts (`coaches@lmu.edu`/`team@lmu.edu`) have no inbox
anyone reads, so they'd fail the code check after 30 days. To keep them, list
them in `PAW_REVERIFY_EXEMPT_EMAILS` (comma-separated). They then skip the
check, so **change their passwords every season.** Anyone who has ever known
the shared password can otherwise still get in after they leave.

---

## 6. Run gunicorn under systemd

Create `/etc/systemd/system/paw.service`:

```ini
[Unit]
Description=PAW (LMU Baseball) gunicorn
After=network.target

[Service]
User=ubuntu
WorkingDirectory=/opt/paw
Environment=PAW_WARM_CACHE=1
ExecStart=/opt/paw/.venv/bin/gunicorn -c gunicorn.conf.py wsgi:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now paw
sudo systemctl status paw          # should be active (running)
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8050/   # expect 302 -> /login
journalctl -u paw -f               # live logs (Ctrl-C to stop)
```

---

## 7. nginx reverse proxy

Create `/etc/nginx/sites-available/paw`:

```nginx
server {
    listen 80;
    server_name paw.lmulions.com;      # or LIGHTSAIL_IP if no domain yet

    client_max_body_size 25m;          # PDF/zip downloads

    location / {
        proxy_pass http://127.0.0.1:8050;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 180s;       # match gunicorn timeout (report builds)
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/paw /etc/nginx/sites-enabled/paw
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

Visit `http://LIGHTSAIL_IP/` — you should get the login page.

---

## 8. HTTPS (needs a domain)

Point an A record for `paw.lmulions.com` → `LIGHTSAIL_IP`, then:

```bash
sudo apt -y install certbot python3-certbot-nginx
sudo certbot --nginx -d paw.lmulions.com      # auto-edits nginx, installs the cert, sets up renewal
```

certbot adds the `listen 443 ssl` block and an 80→443 redirect. Renewal is
automatic (systemd timer). Done — `https://paw.lmulions.com` is live.

> **No domain yet?** You can launch on `http://LIGHTSAIL_IP` for internal
> testing, but you MUST leave `PAW_ENV` unset until the certificate is
> installed. **This is observed behaviour, verified on a live host — not a
> caution:** with `PAW_ENV=production` set on a plain-HTTP server, login
> fails. A browser will not send back a `Secure` cookie over `http://`, so
> submitting the sign-in form comes back with a session/CSRF error on the
> re-rendered form — which is misleading. The error looks like a CSRF
> misconfiguration, but the real cause is not CSRF at all: the browser
> withheld the `Secure` session cookie, so the server never had a session to
> validate the token against. Don't go hunting for a CSRF fix here. Get the
> cert first (below), THEN set `PAW_ENV=production` and restart:
>
> ```bash
> sudo systemctl restart paw
> ```
>
> And **do HTTPS before sharing with players** either way — login passwords
> over plain HTTP are exposed. A subdomain + certbot is ~15 minutes.

---

## 8b. Security checklist (post-certificate)

Everything in `app/security.py` and `config.py` moves from Render to Lightsail
unchanged — headers, cookie flags, the CSRF-by-`SameSite` design, and the login
rate limit all work the same way regardless of host. What's host-specific to
Lightsail is below.

- [ ] `SECRET_KEY` is set to a strong random value (`openssl rand -hex 32`) —
      NOT whatever value Render used, and never the `dev-only-change-me`-style
      default. `config.py`'s boot guard raises `RuntimeError` at startup if
      `PAW_ENV=production` and `SECRET_KEY` is unset, so a missing key fails
      loudly rather than shipping forgeable sessions.
- [ ] `PAW_ENV=production` is set, and only after the certificate (section 8)
      is installed and confirmed working over HTTPS. See the warning in
      section 8 above — this was verified on a live host: setting it before
      HTTPS is up makes login fail silently.
- [ ] Verify HSTS took effect:
      ```bash
      curl -sI https://paw.lmulions.com/login | grep -i strict-transport
      ```
      should print a `Strict-Transport-Security` header. If it's missing,
      either `PAW_ENV` isn't set to `production` or the service wasn't
      restarted after setting it (`sudo systemctl restart paw`).
- [ ] Verify the session cookie flags:
      ```bash
      curl -sI https://paw.lmulions.com/login | grep -i set-cookie
      ```
      should show `Secure`, `HttpOnly`, and `SameSite=Lax` on the session
      cookie.
- [ ] Confirm nginx forwards the proto header. Section 7's
      `/etc/nginx/sites-available/paw` already includes
      `proxy_set_header X-Forwarded-Proto $scheme;` — `ProxyFix`
      (`app/__init__.py`) reads this to know the original request was HTTPS.
      Without it, `SESSION_COOKIE_SECURE` never sees a request it considers
      secure, and the `Secure` cookie / HSTS effectively never activate behind
      the proxy. If you changed the nginx config from what's in section 7,
      re-check that line is still present:
      ```bash
      grep -i x-forwarded-proto /etc/nginx/sites-available/paw
      ```
- [ ] **Rate limiting matters more here than on Render.** A bare Lightsail VM
      has none of Render's edge DDoS protection, so the app-level login limiter
      (`@limiter.limit("10 per hour", ...)` in `app/auth/routes.py`) is the only
      thing standing between the internet and repeated login attempts. It's
      also weaker in practice than "10 per hour" suggests: the limiter's
      storage is in-memory and scoped **per worker process**, and
      `gunicorn.conf.py` sets `workers = int(os.getenv("WEB_CONCURRENCY", "3"))`
      — 3 workers by default. So the real-world ceiling is roughly **3 x 10 =
      30 attempts/hour** spread across whichever worker each request happens to
      land on, not a clean global 10/hour. If brute force is a real concern on
      this box, either run `WEB_CONCURRENCY=1` (fewer workers, tighter limit,
      less report-build concurrency) or move the limiter to a shared backend
      (Redis) so all workers share one counter.
- [ ] **Lock down RDS.** `docs/deploy-aws.md:158` calls for restricting inbound
      `3306` to the app's security group and removing any `0.0.0.0/0` rule.
      This repo's Lightsail path (section 2 above) already narrows the RDS
      inbound rule to `LIGHTSAIL_IP/32` — confirm no wider rule (e.g. a
      leftover `0.0.0.0/0`) still exists alongside it. Either way, doing this
      **requires console access to the AWS account that owns the RDS
      instance** — the `MYSQL_*` credentials in `.env` do not grant that
      access. If you don't have console access, this is a request to whoever
      administers that account, not a step you can complete with what's in
      this runbook.
- [ ] Rotate the RDS master password (standing item — it is plaintext in the
      legacy `src/` R files).
- [ ] **Coordinate the RDS lockdown with the GitHub Actions cron.**
      `.github/workflows/pipeline-cron.yml` connects straight to RDS
      (`MYSQL_HOST`/`MYSQL_USER`/`MYSQL_PASSWORD`/`MYSQL_DB` as job-level env
      vars, across its `games`, `bullpen`, and `hittrax` jobs) from
      GitHub-hosted `ubuntu-latest` runners, which use rotating IPs with no
      fixed range to allow-list. If you lock the RDS security group down to a
      single server IP (Lightsail's `/32` rule, or the EC2 SG in
      `deploy-aws.md:158`), **that cron will start failing to connect.** Move
      it onto the Lightsail box itself (a systemd timer running the same
      `flask ingest` / `pipeline-load` commands) at the same time you lock the
      firewall down — not before, not after.

---

## 9. Verify

- `https://paw.lmulions.com` → login page, padlock shows valid cert.
- Log in as the coach account → velo board + Cauldron editable; all dashboards
  load; open one on your phone (viewport fix means no pinch-zoom).
- Log in as the player account → sees every player's data, **no** Edit/Save on
  the boards, coach notes render read-only.
- Download a pitcher report PDF (exercises the headless-Chromium path).

---

## 10. Day-2 operations

- **Deploy an update:** `cd /opt/paw && git pull && source .venv/bin/activate &&
  pip install -r requirements.txt && sudo systemctl restart paw`
- **Logs:** `journalctl -u paw -f` (app), `/var/log/nginx/` (proxy).
- **Back up the user DB:** `instance/paw_app.db` holds the accounts — copy it
  somewhere safe periodically (it's small).
- **(Optional) overnight report warm-cache:** once the fall-2026 Trackman ingest
  cadence is set, add a cron/systemd-timer that runs the report pre-build after
  ingest so next-morning downloads are instant (see Memory §SP5).
- **Running `scripts/load_lmu_roster.py` (or any one-off script that writes
  directly to the DB) does NOT update what the live app shows — you MUST
  `sudo systemctl restart paw` afterward.** `app/data/pitching_caps.lmu_pitchers`
  (and `pitcher_profile`, and friends) are `@cached` per gunicorn worker process,
  warmed once at boot (`PAW_WARM_CACHE=1`) and never re-read until the cache is
  cleared. `clear_all()` only fires from a `precalc.rebuild_*` version bump — a
  standalone script like the roster loader never triggers it. Verified live
  2026-09-20: reseeding a roster row changed the DB correctly but the already-
  running workers kept serving the old roster list until restarted. The fix is
  always the same: run the script, then restart the service, then check the
  app.

---

## Caveats / known trade-offs

- **User accounts are on SQLite** (`instance/paw_app.db`). Fine for ~30-50 users
  and infrequent logins; if you ever see write-lock contention, move accounts to
  RDS by setting `APP_DATABASE_URL` to a MySQL URL and re-running `create-user`.
- **Per-worker cache warm:** each of the 3 gunicorn workers warms independently
  at boot (a few seconds of DB reads ×3). Expected; keeps every worker fast.
- **RDS password not rotated** (deferred). The `/32` security-group rule is the
  active mitigation until you rotate.
- **Chromium footprint:** 2 GB is a headroom recommendation, not a hard floor —
  one report rendered on a 512 MB Render instance. Concurrent/sustained report
  builds were never load-tested, so keep the 2 GB plan on a shared host.
- **Playwright version ↔ browser build are coupled:** the `requirements.txt` pin
  and the installed browser must move together, and on hosts that don't preserve
  `~/.cache/ms-playwright` between build and runtime you need
  `PLAYWRIGHT_BROWSERS_PATH=0`. See §3.
