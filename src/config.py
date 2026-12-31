"""Configuration loader for Withings2Garmin."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv


def _parse_bool(val: Optional[str], default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    """Application configuration populated from environment variables."""

    # Source mode: "both", "browser", or "csv"
    source_mode: str = "both"

    # Withings Web Dashboard / Playwright settings
    withings_url: str = "https://healthmate.withings.com/"
    withings_profile_dir: Path = Path("data/withings_profile")
    browser_headless: bool = True
    browser_timeout_ms: int = 45000
    withings_user_id: Optional[str] = None

    # CSV / ZIP import settings
    import_dir: Path = Path("data/imports")
    csv_unit: str = "auto"  # "auto", "kg", or "lb"
    archive_imported_files: bool = True

    # Garmin Connect credentials & token cache
    garmin_username: Optional[str] = None
    garmin_password: Optional[str] = None
    garmin_token_dir: Path = Path("data/garmin_tokens")

    # Storage & sync scheduling
    data_dir: Path = Path("data")
    # Standard 5-field cron expression in local TZ (e.g. "0 8,20 * * *").
    # When set, takes precedence over sync_interval_minutes.
    sync_cron: Optional[str] = "0 8,20 * * *"
    sync_interval_minutes: int = 60
    sync_on_startup: bool = True
    sync_lookback_days: int = 30
    check_duplicates: bool = True
    duplicate_threshold_minutes: int = 10

    # Logging
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, env_file: Optional[Path] = None) -> "Config":
        """Load configuration from .env file and environment variables."""
        if env_file and env_file.exists():
            load_dotenv(env_file)
        else:
            load_dotenv()

        data_dir = Path(os.getenv("DATA_DIR", "data"))
        source_mode = os.getenv("WITHINGS_SOURCE_MODE", "both").strip().lower()
        if source_mode not in ("both", "browser", "csv"):
            source_mode = "both"

        csv_unit = os.getenv("WITHINGS_CSV_UNIT", "auto").strip().lower()
        if csv_unit not in ("auto", "kg", "lb"):
            csv_unit = "auto"

        raw_cron = os.getenv("SYNC_CRON")
        if raw_cron is None:
            sync_cron: Optional[str] = "0 8,20 * * *"
        else:
            sync_cron = raw_cron.strip() or None

        return cls(
            source_mode=source_mode,
            withings_url=os.getenv("WITHINGS_URL", "https://healthmate.withings.com/").strip(),
            withings_profile_dir=Path(
                os.getenv("WITHINGS_PROFILE_DIR", str(data_dir / "withings_profile"))
            ),
            browser_headless=_parse_bool(os.getenv("BROWSER_HEADLESS"), default=True),
            browser_timeout_ms=int(os.getenv("BROWSER_TIMEOUT_MS", "45000")),
            withings_user_id=os.getenv("WITHINGS_USER_ID", "").strip() or None,
            import_dir=Path(os.getenv("IMPORT_DIR", str(data_dir / "imports"))),
            csv_unit=csv_unit,
            archive_imported_files=_parse_bool(
                os.getenv("ARCHIVE_IMPORTED_FILES"), default=True
            ),
            garmin_username=os.getenv("GARMIN_USERNAME", "").strip() or None,
            garmin_password=os.getenv("GARMIN_PASSWORD", "").strip() or None,
            garmin_token_dir=Path(
                os.getenv("GARMIN_TOKEN_DIR", str(data_dir / "garmin_tokens"))
            ),
            data_dir=data_dir,
            sync_cron=sync_cron,
            sync_interval_minutes=int(os.getenv("SYNC_INTERVAL_MINUTES", "60")),
            sync_on_startup=_parse_bool(os.getenv("SYNC_ON_STARTUP"), default=True),
            sync_lookback_days=int(os.getenv("SYNC_LOOKBACK_DAYS", "30")),
            check_duplicates=_parse_bool(os.getenv("CHECK_DUPLICATES"), default=True),
            duplicate_threshold_minutes=int(
                os.getenv("DUPLICATE_THRESHOLD_MINUTES", "10")
            ),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        )
