"""Unit tests for Withings Playwright payload parser."""

from datetime import datetime, timezone

from src.withings_browser import parse_measuregrps_payload


def test_parse_measuregrps_payload_full_body_comp():
    payload = {
        "status": 0,
        "body": {
            "measuregrps": [
                {
                    "grpid": 123456789,
                    "category": 1,
                    "date": 1767078900,  # 2025-12-30 07:15:00 UTC
                    "measures": [
                        {"value": 8025, "type": 1, "unit": -2},   # 80.25 kg
                        {"value": 1850, "type": 6, "unit": -2},   # 18.50 % fat
                        {"value": 6210, "type": 76, "unit": -2},  # 62.10 kg muscle
                        {"value": 4414, "type": 77, "unit": -2},  # 44.14 kg hydration -> ~55.0%
                        {"value": 330, "type": 88, "unit": -2},   # 3.30 kg bone
                        {"value": 7, "type": 170, "unit": 0},     # visceral fat rating 7
                    ],
                },
                {
                    # User goal (category=2) should be ignored
                    "grpid": 999999999,
                    "category": 2,
                    "date": 1767078900,
                    "measures": [{"value": 7500, "type": 1, "unit": -2}],
                },
            ]
        },
    }

    items = parse_measuregrps_payload(payload)
    assert len(items) == 1
    m = items[0]
    assert m.weight_kg == 80.25
    assert m.percent_fat == 18.5
    assert m.muscle_mass_kg == 62.1
    assert m.bone_mass_kg == 3.3
    assert abs(m.percent_hydration - 55.0) < 0.05
    assert m.visceral_fat_rating == 7.0
    assert m.external_id == "123456789"
    assert m.source == "browser"


def test_parse_measuregrps_fallback_fat_mass_and_since_filter():
    payload = {
        "body": {
            "measuregrps": [
                {
                    "grpid": 1,
                    "category": 1,
                    "date": int(datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc).timestamp()),
                    "measures": [{"value": 8000, "type": 1, "unit": -2}],
                },
                {
                    "grpid": 2,
                    "category": 1,
                    "date": int(datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc).timestamp()),
                    "measures": [
                        {"value": 8000, "type": 1, "unit": -2},  # 80 kg
                        {"value": 1600, "type": 8, "unit": -2},  # 16 kg fat mass -> 20%
                    ],
                },
            ]
        }
    }

    since = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    items = parse_measuregrps_payload(payload, since=since)
    assert len(items) == 1
    assert items[0].external_id == "2"
    assert items[0].percent_fat == 20.0
