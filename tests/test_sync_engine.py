"""Unit tests for SyncEngine, GarminClient duplicate detection, and SyncStore."""

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

from src.config import Config
from src.csv_importer import CsvImporter
from src.garmin_client import GarminClient
from src.models import WeightMeasurement
from src.sync_engine import SyncEngine
from src.sync_store import SyncStore


def test_garmin_duplicate_detection():
    client = GarminClient()
    m = WeightMeasurement(
        timestamp=datetime(2026, 12, 30, 7, 15, 0, tzinfo=timezone.utc),
        weight_kg=80.2,
    )
    existing = [
        {
            "timestampGMT": int(datetime(2026, 12, 30, 7, 18, 0, tzinfo=timezone.utc).timestamp() * 1000),
            "weight": 80200.0,  # grams
        }
    ]
    assert client.is_duplicate(m, existing, threshold_minutes=10) is True
    assert client.is_duplicate(m, existing, threshold_minutes=1) is False


def test_sync_engine_uploads_and_deduplicates(tmp_path: Path):
    import_dir = tmp_path / "imports"
    import_dir.mkdir()
    (import_dir / "weight.csv").write_text(
        "Date,Weight (kg),Fat mass (kg)\n"
        "2026-12-29 07:00:00+00:00,80.0,16.0\n"
        "2026-12-30 07:00:00+00:00,79.5,15.9\n",
        encoding="utf-8",
    )

    config = Config(
        source_mode="csv",
        data_dir=tmp_path,
        import_dir=import_dir,
        garmin_token_dir=tmp_path / "tokens",
        sync_lookback_days=0,
        archive_imported_files=False,
    )

    garmin = MagicMock(spec=GarminClient)
    garmin.get_existing_weigh_ins.return_value = []
    garmin.is_duplicate.return_value = False

    engine = SyncEngine(
        config=config,
        csv_importer=CsvImporter(import_dir=import_dir, archive_processed=False),
        garmin_client=garmin,
        store=SyncStore(db_path=tmp_path / "sync_state.db"),
    )

    # First run uploads both measurements
    first = engine.run_sync()
    assert first.fetched == 2
    assert first.uploaded == 2
    assert first.skipped_synced == 0
    assert garmin.upload_measurement.call_count == 2

    # Second run skips both because they are recorded in SyncStore
    second = engine.run_sync()
    assert second.fetched == 2
    assert second.uploaded == 0
    assert second.skipped_synced == 2
    assert garmin.upload_measurement.call_count == 2
