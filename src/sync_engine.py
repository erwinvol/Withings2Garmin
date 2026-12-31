"""Core synchronization engine coordinating Withings sources and Garmin Connect."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from src.config import Config
from src.csv_importer import CsvImporter
from src.garmin_client import GarminClient
from src.models import WeightMeasurement
from src.sync_store import SyncStore
from src.withings_browser import WithingsAuthRequiredError, WithingsBrowserClient

logger = logging.getLogger(__name__)


@dataclass
class SyncSummary:
    """Result counts for a sync run."""

    fetched: int = 0
    uploaded: int = 0
    skipped_synced: int = 0
    skipped_duplicate: int = 0
    failed: int = 0


class SyncEngine:
    """Orchestrates pulling Withings measurements and uploading to Garmin Connect."""

    def __init__(
        self,
        config: Config,
        browser_client: Optional[WithingsBrowserClient] = None,
        csv_importer: Optional[CsvImporter] = None,
        garmin_client: Optional[GarminClient] = None,
        store: Optional[SyncStore] = None,
    ):
        self.config = config
        self.config.data_dir.mkdir(parents=True, exist_ok=True)
        self.config.import_dir.mkdir(parents=True, exist_ok=True)

        self.store = store or SyncStore(db_path=self.config.data_dir / "sync_state.db")
        self.browser_client = browser_client or WithingsBrowserClient(
            profile_dir=self.config.withings_profile_dir,
            dashboard_url=self.config.withings_url,
            headless=self.config.browser_headless,
            timeout_ms=self.config.browser_timeout_ms,
        )
        self.csv_importer = csv_importer or CsvImporter(
            import_dir=self.config.import_dir,
            default_unit=self.config.csv_unit,
            archive_processed=self.config.archive_imported_files,
        )
        self.garmin_client = garmin_client or GarminClient(
            username=self.config.garmin_username,
            password=self.config.garmin_password,
            token_dir=self.config.garmin_token_dir,
        )

    def _collect_measurements(
        self,
        source_override: Optional[str] = None,
        import_file: Optional[Path] = None,
        since: Optional[datetime] = None,
    ) -> tuple[List[WeightMeasurement], List[Path]]:
        """Gather and deduplicate measurements from configured sources."""
        deduped: Dict[str, WeightMeasurement] = {}
        parsed_csv_files: List[Path] = []

        if import_file is not None:
            items, parsed_csv_files = self.csv_importer.fetch_measurements(
                specific_file=import_file, since=since
            )
            for m in items:
                deduped[m.measurement_id] = m
            return sorted(deduped.values(), key=lambda x: x.timestamp, reverse=True), parsed_csv_files

        mode = (source_override or self.config.source_mode).lower()

        if mode in ("both", "browser"):
            try:
                browser_items = self.browser_client.fetch_measurements(since=since)
                for m in browser_items:
                    deduped[m.measurement_id] = m
            except WithingsAuthRequiredError as exc:
                if mode == "browser":
                    raise
                logger.warning("Browser source skipped: %s", exc)
            except Exception as exc:
                if mode == "browser":
                    raise
                logger.error("Browser pull failed (falling back to CSV if available): %s", exc)

        if mode in ("both", "csv"):
            csv_items, parsed_csv_files = self.csv_importer.fetch_measurements(since=since)
            for m in csv_items:
                # Prefer browser measurement if both exist (higher precision than CSV)
                deduped.setdefault(m.measurement_id, m)

        measurements = sorted(deduped.values(), key=lambda x: x.timestamp, reverse=True)
        return measurements, parsed_csv_files

    def run_sync(
        self,
        sync_latest: bool = False,
        limit: Optional[int] = None,
        dry_run: bool = False,
        source_override: Optional[str] = None,
        import_file: Optional[Path] = None,
        all_history: bool = False,
    ) -> SyncSummary:
        """Execute a full sync cycle."""
        summary = SyncSummary()

        since: Optional[datetime] = None
        if not all_history and import_file is None and self.config.sync_lookback_days > 0:
            since = datetime.now(timezone.utc) - timedelta(days=self.config.sync_lookback_days)

        measurements, parsed_csv_files = self._collect_measurements(
            source_override=source_override,
            import_file=import_file,
            since=since,
        )
        summary.fetched = len(measurements)

        if not measurements:
            logger.info("No Withings measurements found to process.")
            return summary

        if sync_latest:
            measurements = measurements[:1]
        elif limit is not None and limit > 0:
            measurements = measurements[:limit]

        # Filter out measurements already tracked locally
        pending: List[WeightMeasurement] = []
        for m in measurements:
            if self.store.is_synced(m.measurement_id):
                summary.skipped_synced += 1
            else:
                pending.append(m)

        if not pending:
            logger.info(
                "All %d fetched measurements are already synced.",
                summary.skipped_synced,
            )
            if not dry_run and parsed_csv_files:
                self.csv_importer.archive_files(parsed_csv_files)
            return summary

        # Check existing Garmin weigh-ins in bulk for duplicate detection
        existing_garmin: List[Dict] = []
        if not dry_run:
            self.garmin_client.ensure_authenticated()
            if self.config.check_duplicates:
                oldest = min(m.timestamp for m in pending)
                newest = max(m.timestamp for m in pending)
                existing_garmin = self.garmin_client.get_existing_weigh_ins(oldest, newest)

        # Upload oldest-first so Garmin timelines stay chronological
        for m in reversed(pending):
            if (
                not dry_run
                and self.config.check_duplicates
                and self.garmin_client.is_duplicate(
                    m,
                    existing_garmin,
                    threshold_minutes=self.config.duplicate_threshold_minutes,
                )
            ):
                logger.info(
                    "Skipping duplicate weigh-in already on Garmin: %.2f kg @ %s",
                    m.weight_kg,
                    m.iso_timestamp,
                )
                self.store.record_measurement(
                    m, status="SKIPPED_DUPLICATE", notes="Already present on Garmin Connect"
                )
                summary.skipped_duplicate += 1
                continue

            if dry_run:
                logger.info(
                    "[DRY-RUN] Would upload: %.2f kg (fat=%s%%, muscle=%s kg, bone=%s kg, hyd=%s%%) @ %s [%s]",
                    m.weight_kg,
                    m.percent_fat,
                    m.muscle_mass_kg,
                    m.bone_mass_kg,
                    m.percent_hydration,
                    m.iso_timestamp,
                    m.source,
                )
                summary.uploaded += 1
                continue

            try:
                self.garmin_client.upload_measurement(m)
                self.store.record_measurement(m, status="UPLOADED")
                summary.uploaded += 1
            except Exception as exc:
                logger.error(
                    "Failed to upload weigh-in %.2f kg @ %s: %s",
                    m.weight_kg,
                    m.iso_timestamp,
                    exc,
                )
                summary.failed += 1

        if not dry_run and summary.failed == 0 and parsed_csv_files:
            self.csv_importer.archive_files(parsed_csv_files)

        logger.info(
            "Sync complete — fetched=%d uploaded=%d skipped_synced=%d skipped_duplicate=%d failed=%d",
            summary.fetched,
            summary.uploaded,
            summary.skipped_synced,
            summary.skipped_duplicate,
            summary.failed,
        )
        return summary
