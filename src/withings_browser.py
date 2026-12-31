"""Playwright-based Withings web dashboard client using a persistent browser profile.

Because Withings paywalls its official cloud API behind Withings+ for accounts
created on or after Oct 13, 2026, this client opens your own authenticated
Withings web dashboard session in Chromium and captures the internal `measure` /
`getmeas` JSON responses rendered by the dashboard.
"""

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.models import WeightMeasurement

logger = logging.getLogger(__name__)

# Official Withings measure type IDs
MEAS_WEIGHT = 1
MEAS_FAT_FREE_MASS = 5
MEAS_FAT_RATIO = 6
MEAS_FAT_MASS = 8
MEAS_MUSCLE_MASS = 76
MEAS_HYDRATION = 77
MEAS_BONE_MASS = 88
MEAS_VISCERAL_FAT = 170
MEAS_BASAL_MET = 226
MEAS_METABOLIC_AGE = 227


class WithingsAuthRequiredError(RuntimeError):
    """Raised when the persistent Playwright session is not logged into Withings."""


def _scale_withings_value(value: Any, unit: Any) -> Optional[float]:
    """Decode Withings integer measure encoding: real_value = value * (10 ** unit)."""
    try:
        return float(value) * (10.0 ** int(unit))
    except (TypeError, ValueError):
        return None


def parse_measuregrps_payload(
    payload: Dict[str, Any],
    since: Optional[datetime] = None,
) -> List[WeightMeasurement]:
    """Parse a Withings `getmeas` JSON payload into WeightMeasurement objects.

    Supports both top-level `{"body": {"measuregrps": [...]}}` and direct
    `{"measuregrps": [...]}` structures.
    """
    if not isinstance(payload, dict):
        return []

    body = payload.get("body", payload)
    if not isinstance(body, dict):
        return []

    groups = body.get("measuregrps")
    if not isinstance(groups, list):
        return []

    since_utc: Optional[datetime] = None
    if since is not None:
        since_utc = (
            since.replace(tzinfo=timezone.utc)
            if since.tzinfo is None
            else since.astimezone(timezone.utc)
        )

    results: List[WeightMeasurement] = []
    for grp in groups:
        if not isinstance(grp, dict):
            continue

        # Category 1 = real measurement, 2 = user objective/goal (skip goals)
        if grp.get("category") not in (None, 1):
            continue

        raw_date = grp.get("date")
        if raw_date is None:
            continue
        try:
            ts = datetime.fromtimestamp(float(raw_date), tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            continue

        if since_utc is not None and ts < since_utc:
            continue

        measures = grp.get("measures") or []
        by_type: Dict[int, float] = {}
        for m in measures:
            if not isinstance(m, dict):
                continue
            m_type = m.get("type")
            val = _scale_withings_value(m.get("value"), m.get("unit"))
            if m_type is not None and val is not None:
                by_type[int(m_type)] = val

        weight_kg = by_type.get(MEAS_WEIGHT)
        if weight_kg is None or weight_kg <= 0:
            continue

        # Fat percentage: prefer direct type 6, fallback to fat mass (type 8) / weight
        percent_fat = by_type.get(MEAS_FAT_RATIO)
        if percent_fat is None and MEAS_FAT_MASS in by_type:
            fat_kg = by_type[MEAS_FAT_MASS]
            if 0 < fat_kg < weight_kg:
                percent_fat = (fat_kg / weight_kg) * 100.0

        # Hydration: Withings type 77 is water mass in kg; convert to % for Garmin
        percent_hydration: Optional[float] = None
        if MEAS_HYDRATION in by_type:
            hyd_val = by_type[MEAS_HYDRATION]
            if 0 < hyd_val < weight_kg:
                percent_hydration = (hyd_val / weight_kg) * 100.0

        muscle_mass_kg = by_type.get(MEAS_MUSCLE_MASS)
        bone_mass_kg = by_type.get(MEAS_BONE_MASS)
        visceral_fat = by_type.get(MEAS_VISCERAL_FAT)
        basal_met = by_type.get(MEAS_BASAL_MET)
        metabolic_age = by_type.get(MEAS_METABOLIC_AGE)

        grpid = grp.get("grpid")
        comment = grp.get("comment") or None

        results.append(
            WeightMeasurement(
                timestamp=ts,
                weight_kg=weight_kg,
                percent_fat=percent_fat,
                percent_hydration=percent_hydration,
                bone_mass_kg=bone_mass_kg,
                muscle_mass_kg=muscle_mass_kg,
                visceral_fat_rating=visceral_fat,
                basal_met=basal_met,
                metabolic_age=metabolic_age,
                source="browser",
                external_id=str(grpid) if grpid is not None else None,
                comment=comment,
            )
        )

    results.sort(key=lambda m: m.timestamp, reverse=True)
    return results


class WithingsBrowserClient:
    """Fetches Withings weigh-ins via a persistent Playwright Chromium profile."""

    def __init__(
        self,
        profile_dir: Path = Path("data/withings_profile"),
        dashboard_url: str = "https://healthmate.withings.com/",
        headless: bool = True,
        timeout_ms: int = 45000,
    ):
        self.profile_dir = Path(profile_dir)
        self.dashboard_url = dashboard_url
        self.headless = headless
        self.timeout_ms = timeout_ms

    def _import_playwright(self):
        try:
            from playwright.sync_api import sync_playwright

            return sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright is not installed. Run: pip install playwright && playwright install chromium"
            ) from exc

    def interactive_login(self) -> None:
        """Open a visible Chromium window so the user can sign in to Withings.

        The session cookies and storage are persisted in `profile_dir` for future
        headless sync runs.
        """
        sync_playwright = self._import_playwright()
        self.profile_dir.mkdir(parents=True, exist_ok=True)

        logger.info("Opening Withings dashboard for interactive login...")
        print(
            "\nA Chromium browser window will open to Withings.\n"
            "1. Sign in to your Withings account (including any 2FA or verification).\n"
            "2. Wait until your Health Mate / Withings dashboard finishes loading.\n"
            "3. Return to this terminal and press Enter to save your session.\n"
        )

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=False,
            )
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(self.dashboard_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            try:
                input("Press Enter once you are logged in and your dashboard is visible... ")
            finally:
                context.close()

        logger.info("Saved Withings browser session to %s", self.profile_dir)

    def fetch_measurements(
        self, since: Optional[datetime] = None
    ) -> List[WeightMeasurement]:
        """Load the Withings web dashboard and capture weigh-in API payloads."""
        if not self.profile_dir.exists() or not any(self.profile_dir.iterdir()):
            raise WithingsAuthRequiredError(
                f"No Withings browser session found in {self.profile_dir}. "
                "Run `python -m src.main --login` first to sign in."
            )

        sync_playwright = self._import_playwright()
        captured_payloads: List[Dict[str, Any]] = []

        def _handle_response(response: Any) -> None:
            try:
                url = response.url.lower()
                if "measure" not in url and "getmeas" not in url:
                    return
                if response.status != 200:
                    return
                content_type = (response.headers.get("content-type") or "").lower()
                if "json" not in content_type and "text/plain" not in content_type:
                    return
                data = response.json()
                if isinstance(data, dict):
                    body = data.get("body", data)
                    if isinstance(body, dict) and isinstance(body.get("measuregrps"), list):
                        captured_payloads.append(data)
                        logger.debug(
                            "Captured %d measure groups from %s",
                            len(body["measuregrps"]),
                            response.url,
                        )
            except Exception as exc:
                logger.debug("Ignoring non-JSON or unreadable response: %s", exc)

        logger.info(
            "Launching Chromium (headless=%s) to pull Withings weigh-ins...",
            self.headless,
        )

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=self.headless,
                args=["--disable-dev-shm-usage"],
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.on("response", _handle_response)

                page.goto(
                    self.dashboard_url,
                    wait_until="domcontentloaded",
                    timeout=self.timeout_ms,
                )

                # Wait for network activity to settle so dashboard XHR calls complete
                try:
                    page.wait_for_load_state("networkidle", timeout=min(self.timeout_ms, 20000))
                except Exception:
                    pass

                current_url = page.url.lower()
                if any(tok in current_url for tok in ("login", "signin", "auth", "account.withings.com/connection")):
                    raise WithingsAuthRequiredError(
                        "Withings session expired (redirected to login page). "
                        "Run `python -m src.main --login` to re-authenticate."
                    )

                # Give background dashboard API calls a brief moment if none captured yet
                if not captured_payloads:
                    page.wait_for_timeout(5000)

            finally:
                context.close()

        if not captured_payloads:
            logger.warning(
                "No Withings measure payloads were intercepted. "
                "Your session may need re-authentication (`--login`) or the dashboard "
                "may not have loaded weight measurements yet."
            )
            return []

        deduped: Dict[str, WeightMeasurement] = {}
        for payload in captured_payloads:
            for item in parse_measuregrps_payload(payload, since=since):
                deduped[item.measurement_id] = item

        measurements = sorted(deduped.values(), key=lambda m: m.timestamp, reverse=True)
        logger.info(
            "Captured %d unique weigh-ins from Withings web dashboard.",
            len(measurements),
        )
        return measurements
