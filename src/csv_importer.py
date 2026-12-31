"""Parser for Withings exported weight.csv files and full data export ZIP archives."""

import csv
import io
import logging
import os
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from src.models import LB_TO_KG, WeightMeasurement

logger = logging.getLogger(__name__)


def _get_host_timezone():
    """Resolve local timezone from TZ env var or host system."""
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


def _parse_timestamp(raw: str) -> Optional[datetime]:
    """Parse Withings CSV date string into a timezone-aware UTC datetime."""
    if not raw or not raw.strip():
        return None

    clean = raw.strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"

    host_tz = _get_host_timezone()

    for fmt in (
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%m/%d/%Y %H:%M:%S",
        "%m/%d/%Y %H:%M",
    ):
        try:
            dt = datetime.strptime(clean, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=host_tz)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue

    try:
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=host_tz)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_float(raw: Optional[str]) -> Optional[float]:
    """Parse a float value from CSV cell, handling empty strings and commas."""
    if raw is None:
        return None
    val = raw.strip()
    if not val:
        return None
    try:
        return float(val)
    except ValueError:
        # Handle European decimal comma if no dot is present
        if "," in val and "." not in val:
            try:
                return float(val.replace(",", "."))
            except ValueError:
                return None
        return None


def _detect_column_unit(header: str, default_unit: str) -> str:
    """Detect whether a column header specifies 'lb', 'kg', or '%'."""
    lower = header.lower()
    if "%" in lower or re.search(r"\b(percent|percentage|ratio)\b", lower):
        return "%"
    if re.search(r"\b(lbs?|pounds?)\b", lower):
        return "lb"
    if re.search(r"\b(kg|kilograms?)\b", lower):
        return "kg"
    return "lb" if default_unit == "lb" else "kg"


def _to_kg(value: float, unit: str) -> float:
    return value * LB_TO_KG if unit == "lb" else value


def _match_columns(
    fieldnames: List[str], default_unit: str
) -> Dict[str, Tuple[str, str]]:
    """Map canonical field keys to (actual_header_name, detected_unit)."""
    mapping: Dict[str, Tuple[str, str]] = {}
    for col in fieldnames:
        norm = col.strip().lower()
        unit = _detect_column_unit(col, default_unit)

        if "date" in norm or "time" in norm:
            mapping.setdefault("date", (col, ""))
        elif norm.startswith("weight") or norm == "weight":
            mapping["weight"] = (col, unit)
        elif "fat" in norm and ("ratio" in norm or "%" in norm or "percent" in norm):
            mapping["fat_percent"] = (col, "%")
        elif "fat" in norm and "mass" in norm and "free" not in norm:
            mapping["fat_mass"] = (col, unit)
        elif "bone" in norm:
            mapping["bone_mass"] = (col, unit)
        elif "muscle" in norm:
            mapping["muscle_mass"] = (col, unit)
        elif "hydration" in norm or "water" in norm:
            mapping["hydration"] = (col, unit)
        elif "visceral" in norm:
            mapping["visceral_fat"] = (col, "")
        elif "bmi" in norm:
            mapping["bmi"] = (col, "")
        elif "comment" in norm or "note" in norm:
            mapping["comment"] = (col, "")
    return mapping


def parse_weight_csv_text(
    csv_text: str,
    default_unit: str = "auto",
    source_name: str = "csv",
) -> List[WeightMeasurement]:
    """Parse Withings weight.csv content into WeightMeasurement objects."""
    # Strip UTF-8 BOM if present
    cleaned_text = csv_text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(cleaned_text))
    if not reader.fieldnames:
        return []

    cols = _match_columns(list(reader.fieldnames), default_unit)
    if "date" not in cols or "weight" not in cols:
        logger.warning(
            "CSV %s missing required Date/Weight columns (found: %s)",
            source_name,
            reader.fieldnames,
        )
        return []

    measurements: List[WeightMeasurement] = []
    for row_idx, row in enumerate(reader, start=2):
        ts = _parse_timestamp(row.get(cols["date"][0], ""))
        if ts is None:
            logger.debug("Skipping row %d in %s: invalid timestamp", row_idx, source_name)
            continue

        raw_weight = _parse_float(row.get(cols["weight"][0]))
        if raw_weight is None or raw_weight <= 0:
            logger.debug("Skipping row %d in %s: invalid weight", row_idx, source_name)
            continue

        weight_kg = _to_kg(raw_weight, cols["weight"][1])

        # Fat percentage (prefer direct % column, else compute from fat mass)
        percent_fat: Optional[float] = None
        if "fat_percent" in cols:
            percent_fat = _parse_float(row.get(cols["fat_percent"][0]))
        if percent_fat is None and "fat_mass" in cols:
            raw_fat = _parse_float(row.get(cols["fat_mass"][0]))
            if raw_fat is not None and raw_fat > 0:
                if cols["fat_mass"][1] == "%":
                    percent_fat = raw_fat
                else:
                    fat_kg = _to_kg(raw_fat, cols["fat_mass"][1])
                    if 0 < fat_kg < weight_kg:
                        percent_fat = (fat_kg / weight_kg) * 100.0

        # Bone mass (kg)
        bone_mass_kg: Optional[float] = None
        if "bone_mass" in cols:
            raw_bone = _parse_float(row.get(cols["bone_mass"][0]))
            if raw_bone is not None and raw_bone > 0:
                bone_mass_kg = _to_kg(raw_bone, cols["bone_mass"][1])

        # Muscle mass (kg)
        muscle_mass_kg: Optional[float] = None
        if "muscle_mass" in cols:
            raw_muscle = _parse_float(row.get(cols["muscle_mass"][0]))
            if raw_muscle is not None and raw_muscle > 0:
                muscle_mass_kg = _to_kg(raw_muscle, cols["muscle_mass"][1])

        # Hydration (%)
        percent_hydration: Optional[float] = None
        if "hydration" in cols:
            raw_hyd = _parse_float(row.get(cols["hydration"][0]))
            if raw_hyd is not None and raw_hyd > 0:
                if cols["hydration"][1] == "%":
                    percent_hydration = raw_hyd
                else:
                    hyd_kg = _to_kg(raw_hyd, cols["hydration"][1])
                    if 0 < hyd_kg < weight_kg:
                        percent_hydration = (hyd_kg / weight_kg) * 100.0

        visceral_fat = (
            _parse_float(row.get(cols["visceral_fat"][0]))
            if "visceral_fat" in cols
            else None
        )
        bmi = _parse_float(row.get(cols["bmi"][0])) if "bmi" in cols else None
        comment = (
            (row.get(cols["comment"][0]) or "").strip() or None
            if "comment" in cols
            else None
        )

        measurements.append(
            WeightMeasurement(
                timestamp=ts,
                weight_kg=weight_kg,
                percent_fat=percent_fat,
                percent_hydration=percent_hydration,
                bone_mass_kg=bone_mass_kg,
                muscle_mass_kg=muscle_mass_kg,
                visceral_fat_rating=visceral_fat,
                bmi=bmi,
                source=f"csv:{source_name}",
                comment=comment,
            )
        )

    measurements.sort(key=lambda m: m.timestamp, reverse=True)
    return measurements


def parse_withings_file(
    file_path: Path, default_unit: str = "auto"
) -> List[WeightMeasurement]:
    """Parse a Withings weight.csv file or a Withings data export .zip archive."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Import file not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(path, "r") as zf:
            weight_entries = [
                name
                for name in zf.namelist()
                if Path(name).name.lower() == "weight.csv" and not name.endswith("/")
            ]
            if not weight_entries:
                raise ValueError(f"No weight.csv found inside ZIP archive: {path}")
            target_entry = weight_entries[0]
            logger.info("Extracting %s from %s", target_entry, path.name)
            raw_bytes = zf.read(target_entry)
            text = raw_bytes.decode("utf-8", errors="replace")
            return parse_weight_csv_text(
                text, default_unit=default_unit, source_name=path.name
            )

    if suffix == ".csv":
        text = path.read_text(encoding="utf-8", errors="replace")
        return parse_weight_csv_text(
            text, default_unit=default_unit, source_name=path.name
        )

    raise ValueError(f"Unsupported import file type: {path.suffix} (expected .csv or .zip)")


class CsvImporter:
    """Scans a directory for Withings CSV/ZIP exports and parses measurements."""

    def __init__(
        self,
        import_dir: Path,
        default_unit: str = "auto",
        archive_processed: bool = True,
    ):
        self.import_dir = Path(import_dir)
        self.default_unit = default_unit
        self.archive_processed = archive_processed

    def discover_files(self) -> List[Path]:
        """Return all .csv and .zip files directly inside import_dir."""
        if not self.import_dir.exists():
            return []
        files = [
            p
            for p in sorted(self.import_dir.iterdir())
            if p.is_file() and p.suffix.lower() in (".csv", ".zip")
        ]
        return files

    def fetch_measurements(
        self,
        specific_file: Optional[Path] = None,
        since: Optional[datetime] = None,
    ) -> Tuple[List[WeightMeasurement], List[Path]]:
        """Load measurements from a specific file or all files in import_dir.

        Returns:
            (measurements, parsed_files)
        """
        targets = [Path(specific_file)] if specific_file else self.discover_files()
        all_measurements: List[WeightMeasurement] = []
        parsed_files: List[Path] = []

        for path in targets:
            try:
                items = parse_withings_file(path, default_unit=self.default_unit)
                if since is not None:
                    since_utc = (
                        since.replace(tzinfo=timezone.utc)
                        if since.tzinfo is None
                        else since.astimezone(timezone.utc)
                    )
                    items = [m for m in items if m.timestamp >= since_utc]
                all_measurements.extend(items)
                parsed_files.append(path)
                logger.info(
                    "Loaded %d weigh-ins from %s", len(items), path.name
                )
            except Exception as exc:
                logger.error("Failed to parse %s: %s", path, exc)

        all_measurements.sort(key=lambda m: m.timestamp, reverse=True)
        return all_measurements, parsed_files

    def archive_files(self, files: List[Path]) -> None:
        """Move processed import files into import_dir/processed/."""
        if not self.archive_processed or not files:
            return
        processed_dir = self.import_dir / "processed"
        processed_dir.mkdir(parents=True, exist_ok=True)
        for src in files:
            if src.exists() and src.parent == self.import_dir:
                dest = processed_dir / src.name
                if dest.exists():
                    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
                    dest = processed_dir / f"{src.stem}_{stamp}{src.suffix}"
                shutil.move(str(src), str(dest))
                logger.info("Archived processed file to %s", dest)
