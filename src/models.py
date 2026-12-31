"""Domain models for Withings weight and body composition measurements."""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

LB_TO_KG = 0.45359237


@dataclass
class WeightMeasurement:
    """Normalized body composition measurement in Garmin-compatible units.

    Units:
        weight_kg: kilograms (required, > 0)
        percent_fat: percentage 0-100
        percent_hydration: percentage 0-100
        bone_mass_kg: kilograms
        muscle_mass_kg: kilograms
        visceral_fat_rating: index/rating (e.g. 1-59)
        basal_met: kcal/day
        metabolic_age: years
        bmi: kg/m^2
    """

    timestamp: datetime
    weight_kg: float
    percent_fat: Optional[float] = None
    percent_hydration: Optional[float] = None
    bone_mass_kg: Optional[float] = None
    muscle_mass_kg: Optional[float] = None
    visceral_fat_rating: Optional[float] = None
    basal_met: Optional[float] = None
    metabolic_age: Optional[float] = None
    bmi: Optional[float] = None
    source: str = "unknown"
    external_id: Optional[str] = None
    comment: Optional[str] = None

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None:
            self.timestamp = self.timestamp.replace(tzinfo=timezone.utc)
        else:
            self.timestamp = self.timestamp.astimezone(timezone.utc)

        self.weight_kg = round(float(self.weight_kg), 2)
        if self.percent_fat is not None:
            self.percent_fat = round(float(self.percent_fat), 2)
        if self.percent_hydration is not None:
            self.percent_hydration = round(float(self.percent_hydration), 2)
        if self.bone_mass_kg is not None:
            self.bone_mass_kg = round(float(self.bone_mass_kg), 2)
        if self.muscle_mass_kg is not None:
            self.muscle_mass_kg = round(float(self.muscle_mass_kg), 2)
        if self.visceral_fat_rating is not None:
            self.visceral_fat_rating = round(float(self.visceral_fat_rating), 1)
        if self.basal_met is not None:
            self.basal_met = round(float(self.basal_met), 1)
        if self.metabolic_age is not None:
            self.metabolic_age = round(float(self.metabolic_age), 1)
        if self.bmi is not None:
            self.bmi = round(float(self.bmi), 2)

    @property
    def measurement_id(self) -> str:
        """Stable deterministic ID for deduplication across browser and CSV sources.

        Uses UTC timestamp rounded to the nearest minute + weight in 10g increments
        so the same weigh-in imported via browser and CSV maps to the same ID.
        """
        minute_bucket = int(self.timestamp.timestamp() // 60)
        weight_decagrams = int(round(self.weight_kg * 100))
        raw = f"{minute_bucket}:{weight_decagrams}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    @property
    def iso_timestamp(self) -> str:
        """ISO-8601 UTC timestamp string."""
        return self.timestamp.isoformat()
