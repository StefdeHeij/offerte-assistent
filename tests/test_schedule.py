from datetime import date

from offerte_assistent.schedule import WEEKDAYS, free_slots

FRIDAY = date(2026, 11, 27)


def test_returns_requested_number_of_slots():
    assert len(free_slots(FRIDAY)) == 7
    assert len(free_slots(FRIDAY, count=3)) == 3


def test_skips_weekend_and_today():
    slots = free_slots(FRIDAY)
    assert not any(s.startswith(("zaterdag", "zondag")) for s in slots)
    assert not any(s.startswith("vrijdag 27 ") for s in slots)
    assert slots[0].split()[0] in WEEKDAYS[:5]


def test_is_deterministic_per_date():
    assert free_slots(FRIDAY) == free_slots(FRIDAY)
