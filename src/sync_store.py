"""Persistent SQLite storage for tracking synchronized Withings weigh-ins."""

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from src.models import WeightMeasurement

logger = logging.getLogger(__name__)


class SyncStore:
    """Manages SQLite database of processed Withings weight measurements."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS synced_measurements (
                    measurement_id TEXT PRIMARY KEY,
                    measured_at TEXT NOT NULL,
                    weight_kg REAL NOT NULL,
                    percent_fat REAL,
                    muscle_mass_kg REAL,
                    bone_mass_kg REAL,
                    percent_hydration REAL,
                    source TEXT,
                    synced_at TEXT NOT NULL,
                    garmin_status TEXT NOT NULL,
                    notes TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_measured_at
                ON synced_measurements(measured_at)
                """
            )
            conn.commit()
        logger.debug("Initialized sync store at %s", self.db_path)

    def is_synced(self, measurement_id: str) -> bool:
        """Check if a measurement ID has already been processed."""
        if not measurement_id:
            return False
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT 1 FROM synced_measurements WHERE measurement_id = ?",
                (measurement_id,),
            )
            return cursor.fetchone() is not None

    def get_synced_ids(self) -> Set[str]:
        """Return all previously recorded measurement IDs."""
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT measurement_id FROM synced_measurements")
            return {row["measurement_id"] for row in cursor.fetchall()}

    def record_measurement(
        self,
        measurement: WeightMeasurement,
        status: str,
        notes: Optional[str] = None,
    ) -> None:
        """Record or update the sync status of a weigh-in."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO synced_measurements (
                    measurement_id, measured_at, weight_kg, percent_fat,
                    muscle_mass_kg, bone_mass_kg, percent_hydration,
                    source, synced_at, garmin_status, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(measurement_id) DO UPDATE SET
                    measured_at = excluded.measured_at,
                    weight_kg = excluded.weight_kg,
                    percent_fat = excluded.percent_fat,
                    muscle_mass_kg = excluded.muscle_mass_kg,
                    bone_mass_kg = excluded.bone_mass_kg,
                    percent_hydration = excluded.percent_hydration,
                    source = excluded.source,
                    synced_at = excluded.synced_at,
                    garmin_status = excluded.garmin_status,
                    notes = excluded.notes
                """,
                (
                    measurement.measurement_id,
                    measurement.iso_timestamp,
                    measurement.weight_kg,
                    measurement.percent_fat,
                    measurement.muscle_mass_kg,
                    measurement.bone_mass_kg,
                    measurement.percent_hydration,
                    measurement.source,
                    now_iso,
                    status,
                    notes,
                ),
            )
            conn.commit()
        logger.debug("Recorded measurement %s as '%s'.", measurement.measurement_id, status)

    def get_recent_synced(self, limit: int = 15) -> List[Dict[str, Any]]:
        """Return the most recently measured weigh-ins in the sync database."""
        with self._get_connection() as conn:
            cursor = conn.execute(
                """
                SELECT measurement_id, measured_at, weight_kg, percent_fat,
                       muscle_mass_kg, bone_mass_kg, percent_hydration,
                       source, synced_at, garmin_status, notes
                FROM synced_measurements
                ORDER BY measured_at DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def count(self) -> int:
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT COUNT(*) FROM synced_measurements")
            return int(cursor.fetchone()[0])

    def clear_all(self) -> int:
        with self._get_connection() as conn:
            cursor = conn.execute("DELETE FROM synced_measurements")
            count = cursor.rowcount
            conn.commit()
        logger.info("Cleared %d measurements from sync database.", count)
        return count
