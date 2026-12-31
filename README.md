# Withings2Garmin

Local sync service for **Withings Body Fit / Body Smart** scales to **Garmin Connect** — no Withings+ subscription or official Withings API required.

## Overview

Withings restricts official API access and third-party sync behind a paid Withings+ subscription for newer accounts. **Withings2Garmin** works around this locally by supporting two ingestion methods (which can run together or independently):

1. **Playwright Web Dashboard Pull (`browser`)** — Opens your own authenticated Withings web dashboard (`https://healthmate.withings.com/`) using a persistent Chromium profile (`data/withings_profile/`) and intercepts the internal `getmeas` JSON payloads rendered by the dashboard. You sign in once interactively (`--login`), and all scheduled syncs run headlessly.
2. **CSV / ZIP Export Importer (`csv`)** — Reads Withings `weight.csv` files or full Withings data export `.zip` archives dropped into `data/imports/` (or passed via `--import-file`), auto-detects `kg` vs `lb`, converts fat/hydration mass into percentages for Garmin, and archives processed files to `data/imports/processed/`.

### Synced Body Composition Metrics
When reported by your scale, the following metrics are uploaded to Garmin Connect as native FIT weight-scale records:
* Weight (`kg`)
* Body Fat (`%`)
* Muscle Mass (`kg`)
* Bone Mass (`kg`)
* Body Water / Hydration (`%`)
* Visceral Fat Rating, Basal Metabolic Rate (`kcal`), Metabolic Age, and BMI (when present)

All measurements are deduplicated locally in SQLite (`data/sync_state.db`) and checked against existing Garmin Connect weigh-ins before uploading.

---

## Initial Setup (Host Machine)

Because the initial Withings login requires a visible browser window (for 2FA, passkeys, or email verification), run `--login` once on your host machine to create `data/withings_profile/`:

```bash
cd /home/erwinvol/Health/Withings2Garmin

# 1. Create virtual environment and install dependencies
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
./venv/bin/playwright install chromium

# 2. Configure environment variables
cp .env.example .env
# Edit .env with GARMIN_USERNAME, GARMIN_PASSWORD, and your desired SYNC_CRON schedule

# 3. Sign in to Withings once in Chromium
./venv/bin/python -m src.main --login

# 4. Verify with a dry run (pulls weigh-ins without uploading)
./venv/bin/python -m src.main --dry-run

# 5. Run your first live sync (also caches data/garmin_tokens/garmin_tokens.json)
./venv/bin/python -m src.main
```

---

## Running with Docker & Built-in Cron Scheduler

Once `data/withings_profile/` (and `data/garmin_tokens/garmin_tokens.json`) are populated, start the container with Docker Compose:

```bash
cd /home/erwinvol/Health/Withings2Garmin
docker compose up -d --build
```

The container mounts `./data:/data` and `/etc/localtime` so your saved Withings session, Garmin tokens, SQLite database, and local timezone carry straight into the container.

### Scheduling with `SYNC_CRON`

Withings2Garmin includes a built-in 5-field cron scheduler (powered by `croniter`) that runs in your local timezone (`TZ` or `/etc/localtime`).

| Example `SYNC_CRON` | Schedule |
| :--- | :--- |
| `0 8,20 * * *` | **Default** — 8:00 AM and 8:00 PM every day |
| `0 7 * * *` | Once daily at 7:00 AM |
| `30 6,12,18 * * *` | 6:30 AM, 12:30 PM, and 6:30 PM daily |
| `0 */4 * * *` | Every 4 hours |
| *(empty: `SYNC_CRON=`)* | Falls back to fixed-interval polling using `SYNC_INTERVAL_MINUTES` |

* Set `SYNC_ON_STARTUP=true` (default) to run one sync immediately when the container starts, or `false` to wait until the next scheduled cron tick.
* You can also override the schedule from the CLI: `python -m src.main --daemon --cron "0 7 * * *"`.

### Useful Docker Commands

```bash
# Follow scheduler and sync logs
docker compose logs -f

# Check local sync history inside the container
docker compose exec withings2garmin python -m src.main --status

# Trigger an immediate one-off sync inside the container
docker compose exec withings2garmin python -m src.main

# Rebuild and restart after code or .env changes
docker compose up -d --build
```

---

## Re-Authenticating When the Withings Session Expires

Withings web sessions are long-lived, but will eventually expire (or invalidate if you change your password or revoke sessions).

### How to Tell It Expired
Check `docker compose logs -f`. You will see one of:
* `Withings session expired (redirected to login page). Run python -m src.main --login to re-authenticate.`
* `No Withings measure payloads were intercepted. Your session may need re-authentication (--login)...`

### Option A: Re-Authenticating on the Same Machine (With a Desktop/GUI)
1. Stop the container briefly so Chromium doesn't hit a profile lock on `data/withings_profile/`:
   ```bash
   cd /home/erwinvol/Health/Withings2Garmin
   docker compose stop
   ```
2. Re-run the interactive login on the host:
   ```bash
   ./venv/bin/python -m src.main --login
   ```
3. Sign in to your Withings account inside the Chromium window (including any 2FA/verification), wait until your dashboard loads, then press **Enter** in the terminal.
4. Start the container back up and verify:
   ```bash
   docker compose start
   docker compose logs -f
   ```

### Option B: Container Runs on a Headless Server / NAS (No GUI)
1. On any laptop/desktop with Python + Playwright installed, run:
   ```bash
   ./venv/bin/python -m src.main --login
   ```
2. Stop the container on the server (`docker compose stop`).
3. Copy the refreshed `data/withings_profile/` directory to the server, replacing the old one (e.g., via `rsync` or `scp`):
   ```bash
   rsync -avz --delete ./data/withings_profile/ user@server:/path/to/Withings2Garmin/data/withings_profile/
   ```
4. Start the container on the server (`docker compose start`) and check `docker compose logs -f`.

### Re-Authenticating Garmin Connect
Garmin tokens are cached in `data/garmin_tokens/garmin_tokens.json` and refresh automatically. If Garmin ever rejects the cached token:
* If `GARMIN_USERNAME` and `GARMIN_PASSWORD` are set in `.env`, the service will re-authenticate automatically on the next run.
* Otherwise, delete `data/garmin_tokens/garmin_tokens.json`, set credentials in `.env`, and run `docker compose exec withings2garmin python -m src.main` (or run locally on the host) to generate a fresh token file.

---

## CSV / ZIP Export Fallback

If you ever prefer not to use Playwright (or want to backfill full historical data):

1. Log in to [account.withings.com](https://account.withings.com) → click your **profile icon** → **Settings** → select your user → **Download my data**.
2. Drop the downloaded `.zip` archive (or extracted `weight.csv`) into `data/imports/`, or import it directly:
   ```bash
   ./venv/bin/python -m src.main --import-file ~/Downloads/data_withings_export.zip --all-history
   ```
3. Successfully imported files from `data/imports/` are automatically moved to `data/imports/processed/` (controlled by `ARCHIVE_IMPORTED_FILES`).

---

## CLI Reference

```bash
python -m src.main [OPTIONS]
```

| Flag | Description |
| :--- | :--- |
| `--login` | Open a visible Chromium window to sign in to Withings and persist `data/withings_profile/` |
| `--dry-run` | Fetch and log weigh-ins without uploading to Garmin Connect or updating SQLite |
| `--sync-latest` | Sync only the single most recent weigh-in and exit |
| `--batch N` | Sync up to `N` most recent weigh-ins and exit |
| `--all-history` | Ignore `SYNC_LOOKBACK_DAYS` and sync all available measurements |
| `--import-file PATH` | Import weigh-ins from a specific `weight.csv` or Withings export `.zip` |
| `--source {both,browser,csv}` | Override `WITHINGS_SOURCE_MODE` for a single run |
| `--status` | Print local SQLite sync history table and exit |
| `--re-sync` | Clear local SQLite sync history and trigger a fresh sync |
| `--daemon` | Run continuously using the built-in cron scheduler (`SYNC_CRON` / `SYNC_INTERVAL_MINUTES`) |
| `--cron EXPR` | Override `SYNC_CRON` when running with `--daemon` |

---

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `WITHINGS_SOURCE_MODE` | `both` | `both`, `browser` (Playwright only), or `csv` (CSV/ZIP folder only) |
| `WITHINGS_URL` | `https://healthmate.withings.com/` | Withings web dashboard URL |
| `WITHINGS_PROFILE_DIR` | `data/withings_profile` | Persistent Chromium user data directory |
| `BROWSER_HEADLESS` | `true` | Run Chromium headlessly during syncs |
| `BROWSER_TIMEOUT_MS` | `45000` | Playwright page/navigation timeout in milliseconds |
| `IMPORT_DIR` | `data/imports` | Watch folder for Withings `.csv` / `.zip` exports |
| `WITHINGS_CSV_UNIT` | `auto` | Fallback CSV unit (`auto`, `kg`, or `lb`) if headers omit units |
| `ARCHIVE_IMPORTED_FILES` | `true` | Move processed CSV/ZIP files to `data/imports/processed/` |
| `GARMIN_USERNAME` | *(empty)* | Garmin Connect email (optional once tokens are cached) |
| `GARMIN_PASSWORD` | *(empty)* | Garmin Connect password (optional once tokens are cached) |
| `GARMIN_TOKEN_DIR` | `data/garmin_tokens` | Directory storing `garmin_tokens.json` |
| `DATA_DIR` | `data` | Directory storing `sync_state.db` |
| `SYNC_CRON` | `0 8,20 * * *` | 5-field cron schedule in local timezone (empty = interval fallback) |
| `SYNC_ON_STARTUP` | `true` | Run an immediate sync when `--daemon` starts |
| `SYNC_INTERVAL_MINUTES` | `60` | Fallback polling interval when `SYNC_CRON` is empty |
| `SYNC_LOOKBACK_DAYS` | `30` | Only sync weigh-ins from the last N days (`0` = all history) |
| `CHECK_DUPLICATES` | `true` | Check existing Garmin Connect weigh-ins before uploading |
| `DUPLICATE_THRESHOLD_MINUTES` | `10` | Time window (minutes) for Garmin duplicate matching |
| `TZ` | *(host timezone)* | Optional IANA timezone (e.g. `America/New_York`) |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, or `ERROR` |

---

## Running Tests

```bash
cd /home/erwinvol/Health/Withings2Garmin
./venv/bin/pytest -v
```
