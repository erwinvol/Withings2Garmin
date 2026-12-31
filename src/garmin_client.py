"""Garmin Connect client for authentication, weigh-in duplicate checks, and body composition uploads."""

import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.models import WeightMeasurement

logger = logging.getLogger(__name__)


def get_host_timezone():
    """Resolve timezone from TZ/TIMEZONE env var or host system timezone."""
    for env_var in ("TZ", "TIMEZONE"):
        tz_str = os.getenv(env_var, "").strip()
        if tz_str:
            try:
                import zoneinfo

                return zoneinfo.ZoneInfo(tz_str)
            except Exception:
                pass
    try:
        local_tz = datetime.now().astimezone().tzinfo
        if local_tz is not None:
            return local_tz
    except Exception:
        pass
    return timezone.utc


def format_local_datetime(date_val: Any) -> str:
    """Format an ISO timestamp or datetime in local host time."""
    if not date_val:
        return ""
    if isinstance(date_val, str):
        try:
            dt = datetime.fromisoformat(date_val.replace("Z", "+00:00"))
        except ValueError:
            return date_val
    elif isinstance(date_val, datetime):
        dt = date_val
    else:
        return str(date_val)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(get_host_timezone()).strftime("%Y-%m-%d %H:%M")


class GarminClient:
    """Handles Garmin Connect authentication and body composition uploads."""

    def __init__(
        self,
        username: Optional[str] = None,
        password: Optional[str] = None,
        token_dir: Path = Path("data/garmin_tokens"),
    ):
        self.username = username
        self.password = password
        self.token_dir = Path(token_dir)
        self.token_dir.mkdir(parents=True, exist_ok=True)
        self._client: Optional[Any] = None
        self._authenticated = False

    def authenticate(self) -> bool:
        """Authenticate with Garmin Connect using cached tokens or credentials."""
        try:
            from garminconnect import Garmin

            token_file = self.token_dir / "garmin_tokens.json"

            # 1. Try loading cached tokens first
            if token_file.exists():
                try:
                    logger.info("Logging into Garmin Connect using cached token: %s", token_file)
                    client = Garmin()
                    client.login(str(token_file))
                    self._client = client
                    self._authenticated = True
                    logger.info("Garmin Connect authentication successful (cached token).")
                    return True
                except Exception as exc:
                    logger.warning("Cached Garmin tokens invalid or expired (%s). Re-authenticating...", exc)

            # 2. Authenticate with credentials
            if not self.username or not self.password:
                logger.error("No valid Garmin tokens found and GARMIN_USERNAME/GARMIN_PASSWORD not set.")
                return False

            logger.info("Authenticating with Garmin Connect as %s...", self.username)
            client = Garmin(self.username, self.password)
            client.login()

            # Persist tokens (supports both modern native garminconnect and legacy garth)
            if hasattr(client, "client") and hasattr(client.client, "dump"):
                client.client.dump(str(token_file))
            elif hasattr(client, "garth") and hasattr(client.garth, "dump"):
                client.garth.dump(str(token_file))

            self._client = client
            self._authenticated = True
            logger.info("Garmin Connect authentication successful. Saved tokens to %s", token_file)
            return True

        except Exception as exc:
            logger.error("Garmin Connect authentication failed: %s", exc)
            self._authenticated = False
            return False

    def ensure_authenticated(self) -> None:
        """Ensure the client is authenticated, raising RuntimeError if not."""
        if not self._authenticated:
            if not self.authenticate():
                raise RuntimeError("Garmin Connect authentication required but failed.")

    def get_existing_weigh_ins(
        self, start_date: datetime, end_date: datetime
    ) -> List[Dict[str, Any]]:
        """Fetch existing weigh-in entries from Garmin Connect within a date range."""
        self.ensure_authenticated()

        start_str = (start_date - timedelta(days=1)).strftime("%Y-%m-%d")
        end_str = (end_date + timedelta(days=1)).strftime("%Y-%m-%d")

        try:
            raw = self._client.get_weigh_ins(start_str, end_str)
        except Exception as exc:
            logger.warning("Could not fetch existing Garmin weigh-ins: %s", exc)
            return []

        entries: List[Dict[str, Any]] = []
        if not isinstance(raw, dict):
            return entries

        # Format A: dailyWeightSummaries[].allWeightMetrics[]
        for summary in raw.get("dailyWeightSummaries") or []:
            if not isinstance(summary, dict):
                continue
            metrics = summary.get("allWeightMetrics") or []
            if metrics:
                entries.extend(m for m in metrics if isinstance(m, dict))
            elif summary.get("latestWeight"):
                entries.append(summary["latestWeight"])

        # Format B: dateWeightList[]
        for item in raw.get("dateWeightList") or []:
            if isinstance(item, dict):
                entries.append(item)

        return entries

    def is_duplicate(
        self,
        measurement: WeightMeasurement,
        existing_entries: List[Dict[str, Any]],
        threshold_minutes: int = 10,
        weight_tolerance_kg: float = 0.05,
    ) -> bool:
        """Return True if an existing Garmin weigh-in matches within time & weight tolerance."""
        target_ts = measurement.timestamp.timestamp()
        threshold_sec = max(threshold_minutes, 1) * 60

        for entry in existing_entries:
            raw_ts = (
                entry.get("timestampGMT")
                or entry.get("date")
                or entry.get("calendarDate")
            )
            if raw_ts is None:
                continue

            entry_ts: Optional[float] = None
            try:
                val = float(raw_ts)
                if val > 100_000_000_000:  # milliseconds
                    val = val / 1000.0
                entry_ts = val
            except (TypeError, ValueError):
                continue

            if abs(entry_ts - target_ts) > threshold_sec:
                continue

            raw_weight = entry.get("weight")
            if raw_weight is not None:
                try:
                    w = float(raw_weight)
                    # Garmin returns weight in grams (e.g. 75200.0)
                    w_kg = w / 1000.0 if w > 500 else w
                    if abs(w_kg - measurement.weight_kg) <= weight_tolerance_kg:
                        return True
                except (TypeError, ValueError):
                    pass
            else:
                return True

        return False

    def upload_measurement(self, measurement: WeightMeasurement) -> Dict[str, Any]:
        """Upload a WeightMeasurement to Garmin Connect via add_body_composition."""
        self.ensure_authenticated()

        # Garmin FitEncoderWeight expects local or ISO datetime string
        local_dt = measurement.timestamp.astimezone(get_host_timezone())
        ts_str = local_dt.isoformat()

        logger.info(
            "Uploading weigh-in to Garmin Connect: %.2f kg (fat=%s%%, muscle=%s kg, bone=%s kg, hyd=%s%%) @ %s",
            measurement.weight_kg,
            measurement.percent_fat,
            measurement.muscle_mass_kg,
            measurement.bone_mass_kg,
            measurement.percent_hydration,
            ts_str,
        )

        return self._client.add_body_composition(
            timestamp=ts_str,
            weight=measurement.weight_kg,
            percent_fat=measurement.percent_fat,
            percent_hydration=measurement.percent_hydration,
            bone_mass=measurement.bone_mass_kg,
            muscle_mass=measurement.muscle_mass_kg,
            basal_met=measurement.basal_met,
            metabolic_age=measurement.metabolic_age,
            visceral_fat_rating=measurement.visceral_fat_rating,
            bmi=measurement.bmi,
        )
