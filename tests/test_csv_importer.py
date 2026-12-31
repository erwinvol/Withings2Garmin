"""Unit tests for Withings CSV and ZIP export parsing."""

import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.csv_importer import CsvImporter, parse_weight_csv_text, parse_withings_file


def test_parse_csv_kg_with_body_composition():
    csv_data = (
        "Date,Weight (kg),Fat mass (kg),Bone mass (kg),Muscle mass (kg),Hydration (kg),Comments\n"
        "2026-12-30 07:15:00+00:00,80.0,16.0,3.2,60.8,44.0,Morning weigh-in\n"
    )
    items = parse_weight_csv_text(csv_data)
    assert len(items) == 1
    m = items[0]
    assert m.weight_kg == 80.0
    assert m.percent_fat == 20.0
    assert m.bone_mass_kg == 3.2
    assert m.muscle_mass_kg == 60.8
    assert m.percent_hydration == 55.0
    assert m.comment == "Morning weigh-in"
    assert m.timestamp == datetime(2026, 12, 30, 7, 15, 0, tzinfo=timezone.utc)


def test_parse_csv_lb_converts_to_kg():
    csv_data = (
        "Date,Weight (lb),Fat mass (lb),Bone mass (lb),Muscle mass (lb),Hydration (lb)\n"
        "2026-12-29 08:00:00+00:00,200.0,40.0,7.0,153.0,110.0\n"
    )
    items = parse_weight_csv_text(csv_data)
    assert len(items) == 1
    m = items[0]
    assert abs(m.weight_kg - 90.72) < 0.02
    assert abs(m.percent_fat - 20.0) < 0.1
    assert abs(m.percent_hydration - 55.0) < 0.1
    assert abs(m.bone_mass_kg - 3.18) < 0.02
    assert abs(m.muscle_mass_kg - 69.40) < 0.05


def test_parse_zip_archive(tmp_path: Path):
    zip_path = tmp_path / "withings_export.zip"
    csv_content = (
        "Date,Weight (kg),Fat mass (kg)\n"
        "2026-12-28 06:30:00+00:00,75.0,15.0\n"
        "2026-12-29 06:30:00+00:00,74.5,14.9\n"
    )
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("export/weight.csv", csv_content)

    items = parse_withings_file(zip_path)
    assert len(items) == 2
    # Sorted newest-first
    assert items[0].weight_kg == 74.5
    assert items[1].weight_kg == 75.0


def test_csv_importer_archives_files(tmp_path: Path):
    import_dir = tmp_path / "imports"
    import_dir.mkdir()
    csv_file = import_dir / "weight.csv"
    csv_file.write_text(
        "Date,Weight (kg)\n2026-12-30 07:00:00+00:00,78.4\n",
        encoding="utf-8",
    )

    importer = CsvImporter(import_dir=import_dir, archive_processed=True)
    items, parsed = importer.fetch_measurements()
    assert len(items) == 1
    assert parsed == [csv_file]

    importer.archive_files(parsed)
    assert not csv_file.exists()
    assert (import_dir / "processed" / "weight.csv").exists()
