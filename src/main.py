"""CLI entrypoint and built-in cron scheduler daemon for Withings2Garmin."""

import argparse
import logging
import signal
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from src import __version__
from src.config import Config
from src.garmin_client import format_local_datetime, get_host_timezone
from src.scheduler import get_next_run_time, validate_cron_expression
from src.sync_engine import SyncEngine
from src.sync_store import SyncStore

logger = logging.getLogger(__name__)
_running = True


def _signal_handler(sig: int, frame: Any = None) -> None:
    global _running
    logger.info("Received termination signal (%d). Shutting down Withings2Garmin...", sig)
    _running = False


def print_status(config: Config) -> None:
    """Display local sync database statistics and recent weigh-ins."""
    db_path = config.data_dir / "sync_state.db"
    if not db_path.exists():
        print("No sync database found. No weigh-ins have been processed yet.")
        return

    store = SyncStore(db_path=db_path)
    total = store.count()
    recent = store.get_recent_synced(limit=15)

    print("=" * 94)
    print(f" Withings2Garmin Status — Total Processed: {total}")
    print("=" * 94)

    if not recent:
        print("Database is initialized, but no weigh-ins recorded yet.")
        return

    print(
        f"{'Measured At':<18} | {'Weight':<9} | {'Fat %':<7} | {'Muscle':<9} | {'Source':<16} | {'Status':<18}"
    )
    print("-" * 94)
    for row in recent:
        dt_str = format_local_datetime(row.get("measured_at"))
        weight = f"{row['weight_kg']:.2f} kg"
        fat = f"{row['percent_fat']:.1f}%" if row.get("percent_fat") is not None else "-"
        muscle = (
            f"{row['muscle_mass_kg']:.1f} kg"
            if row.get("muscle_mass_kg") is not None
            else "-"
        )
        source = (row.get("source") or "unknown")[:16]
        status = row.get("garmin_status") or "UNKNOWN"
        print(
            f"{dt_str:<18} | {weight:<9} | {fat:<7} | {muscle:<9} | {source:<16} | {status:<18}"
        )
    print("=" * 94)


def run_daemon(engine: SyncEngine, config: Config) -> None:
    """Run synchronization continuously on a cron schedule (or interval fallback)."""
    tz = get_host_timezone()

    if config.sync_cron:
        validate_cron_expression(config.sync_cron)
        logger.info(
            "Starting Withings2Garmin scheduler (cron='%s', timezone=%s, sync_on_startup=%s)...",
            config.sync_cron,
            tz,
            config.sync_on_startup,
        )
    else:
        logger.info(
            "Starting Withings2Garmin scheduler (interval=%d min, timezone=%s, sync_on_startup=%s)...",
            config.sync_interval_minutes,
            tz,
            config.sync_on_startup,
        )

    if config.sync_on_startup and _running:
        try:
            logger.info("Running initial startup sync...")
            engine.run_sync()
        except Exception as exc:
            logger.exception("Unexpected error during startup sync: %s", exc)

    while _running:
        next_run = get_next_run_time(
            cron_expr=config.sync_cron,
            interval_minutes=config.sync_interval_minutes,
        )
        logger.info(
            "Next scheduled sync at %s",
            next_run.strftime("%Y-%m-%d %H:%M:%S %Z"),
        )

        while _running and datetime.now(tz) < next_run:
            remaining = (next_run - datetime.now(tz)).total_seconds()
            time.sleep(min(max(remaining, 0.1), 1.0))

        if not _running:
            break

        try:
            logger.info("Starting scheduled sync cycle...")
            engine.run_sync()
        except Exception as exc:
            logger.exception("Unexpected error during scheduled sync cycle: %s", exc)

    logger.info("Withings2Garmin scheduler terminated cleanly.")


def main() -> None:
    """Main CLI entrypoint."""
    parser = argparse.ArgumentParser(
        prog="withings2garmin",
        description="Local Withings Body Fit/Smart to Garmin Connect sync (Playwright web pull + CSV/ZIP import, no Withings+ API required).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--login",
        action="store_true",
        help="Open a visible Chromium window to log in to Withings and save the persistent session.",
    )
    parser.add_argument(
        "--import-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="Import measurements from a specific Withings weight.csv or export .zip file.",
    )
    parser.add_argument(
        "--source",
        choices=["both", "browser", "csv"],
        default=None,
        help="Override WITHINGS_SOURCE_MODE for this run.",
    )
    parser.add_argument(
        "--sync-latest",
        action="store_true",
        help="Sync only the single most recent weigh-in and exit.",
    )
    parser.add_argument(
        "--batch",
        type=int,
        default=None,
        metavar="N",
        help="Sync up to N recent weigh-ins and exit.",
    )
    parser.add_argument(
        "--all-history",
        action="store_true",
        help="Ignore SYNC_LOOKBACK_DAYS and sync all available measurements.",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Display local sync database history and exit.",
    )
    parser.add_argument(
        "--re-sync",
        action="store_true",
        help="Clear local sync database history and trigger a fresh sync run.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate sync without uploading to Garmin Connect or persisting state.",
    )
    parser.add_argument(
        "--cron",
        type=str,
        default=None,
        metavar="EXPR",
        help="Override SYNC_CRON schedule when running in --daemon mode (e.g. '0 8,20 * * *').",
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="Run continuously using the built-in cron scheduler (SYNC_CRON / SYNC_INTERVAL_MINUTES).",
    )

    args = parser.parse_args()
    config = Config.from_env()
    if args.cron is not None:
        config.sync_cron = args.cron.strip() or None

    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if args.status:
        print_status(config)
        return

    engine = SyncEngine(config=config)

    if args.login:
        engine.browser_client.interactive_login()
        return

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    if args.re_sync:
        cleared = engine.store.clear_all()
        logger.info("Cleared %d measurements from sync database.", cleared)

    if not args.daemon:
        engine.run_sync(
            sync_latest=args.sync_latest,
            limit=args.batch,
            dry_run=args.dry_run,
            source_override=args.source,
            import_file=args.import_file,
            all_history=args.all_history,
        )
        return

    run_daemon(engine, config=config)


if __name__ == "__main__":
    main()
