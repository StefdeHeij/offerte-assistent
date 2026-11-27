"""Fake calendar: free visit slots in the coming working days."""

from datetime import date, timedelta

WEEKDAYS = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]
MONTHS = [
    "januari",
    "februari",
    "maart",
    "april",
    "mei",
    "juni",
    "juli",
    "augustus",
    "september",
    "oktober",
    "november",
    "december",
]
BLOCKS = ["08:00-10:00", "13:00-15:00"]


def free_slots(today: date | None = None, count: int = 7) -> list[str]:
    """Two blocks per working day, starting tomorrow; some are 'taken' (deterministic per date)."""
    day = today or date.today()
    slots: list[str] = []
    while len(slots) < count:
        day += timedelta(days=1)
        if day.weekday() >= 5:
            continue
        for i, block in enumerate(BLOCKS):
            if (day.toordinal() + i) % 3 == 0:  # taken
                continue
            if len(slots) < count:
                slots.append(f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}, {block}")
    return slots
