"""Meal plan helpers shared by the calendar, the service and the voice sentences."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
import re
from typing import Any
from zoneinfo import ZoneInfo

from .const import SLOT_DURATION, SLOT_START_HOUR, SLOTS

SLOT_LABELS_DE = {"breakfast": "Frühstück", "lunch": "Mittagessen", "dinner": "Abendessen"}
SLOT_LABELS_EN = {"breakfast": "Breakfast", "lunch": "Lunch", "dinner": "Dinner"}

_WEEKDAYS = {
    # German
    "montag": 0,
    "dienstag": 1,
    "mittwoch": 2,
    "donnerstag": 3,
    "freitag": 4,
    "samstag": 5,
    "sonnabend": 5,
    "sonntag": 6,
    # English
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}
_RELATIVE = {"heute": 0, "today": 0, "morgen": 1, "tomorrow": 1, "übermorgen": 2, "uebermorgen": 2}
_SLOT_WORDS = {
    "frühstück": "breakfast",
    "fruehstueck": "breakfast",
    "breakfast": "breakfast",
    "früh": "breakfast",
    "mittag": "lunch",
    "mittags": "lunch",
    "mittagessen": "lunch",
    "lunch": "lunch",
    "noon": "lunch",
    "abend": "dinner",
    "abends": "dinner",
    "abendessen": "dinner",
    "abendbrot": "dinner",
    "dinner": "dinner",
    "tonight": "dinner",
}
# Filler words around the day/slot ("am Montag zum Abendessen", "on friday for dinner").
_FILLER = {
    "am",
    "zum",
    "zu",
    "für",
    "fuer",
    "den",
    "die",
    "das",
    "on",
    "for",
    "at",
    "the",
    "this",
    "nächsten",
    "naechsten",
    "next",
    "kommenden",
    "diesen",
}


def parse_when(text: str, today: date) -> tuple[date | None, str | None]:
    """Day and slot from spoken words like "morgen Abend", "am Freitag zum Mittagessen", "tonight".

    "morgen früh" means tomorrow's breakfast, not tomorrow morning's day offset. Returns (None, None) parts
    that are not mentioned; a weekday means its next occurrence (today counts).
    """
    words = []
    for raw in re.split(r"[\s,!?]+", text.lower().strip()):
        # Keep dots of dates ("24.12."), drop a sentence's final dot ("morgen.").
        word = raw if re.fullmatch(r"\d{1,2}\.\d{1,2}\.(\d{4})?", raw) else raw.strip(".")
        if word:
            words.append(word)
    day: date | None = None
    slot: str | None = None
    for word in words:
        if word in _FILLER:
            continue
        if word == "tonight":
            day, slot = today, "dinner"
        elif word in _RELATIVE and not (word == "morgen" and day is not None):
            day = today + timedelta(days=_RELATIVE[word])
        elif word in _WEEKDAYS:
            day = today + timedelta(days=(_WEEKDAYS[word] - today.weekday()) % 7)
        elif word in _SLOT_WORDS:
            slot = _SLOT_WORDS[word]
        elif word == "morgen":  # "heute morgen" -> this morning
            slot = "breakfast"
        else:
            parsed = _parse_date(word, today)
            if parsed:
                day = parsed
    return day, slot


def _normalize(raw: str) -> str:
    """Lower-case a spoken word; keep the dots of a date ("24.12."), drop a sentence's final dot."""
    raw = raw.lower().strip(",!?")
    return raw if re.fullmatch(r"\d{1,2}\.\d{1,2}\.(\d{4})?", raw) else raw.strip(".")


def _is_when_word(word: str, today: date) -> bool:
    return (
        word in _FILLER
        or word in _RELATIVE
        or word in _WEEKDAYS
        or word in _SLOT_WORDS
        or word in ("morgen", "tonight")
        or _parse_date(word, today) is not None
    )


def split_meal(text: str, today: date) -> tuple[str, date | None, str | None]:
    """Split "Lasagne für morgen Abend" into the meal and the day/slot words at its end.

    The meal keeps its own words even when they look like time words in the middle ("Pizza am Stiel").
    """
    words = text.strip().rstrip("!?").split()
    cut = len(words)
    while cut > 1 and _is_when_word(_normalize(words[cut - 1]), today):
        cut -= 1
    # Filler before the time phrase ("für", "am") was cut with it.
    meal = " ".join(words[:cut]).strip(" ,.")
    day, slot = parse_when(" ".join(words[cut:]), today)
    if meal and meal[0].islower():
        meal = meal[0].upper() + meal[1:]
    return meal, day, slot


def _parse_date(word: str, today: date) -> date | None:
    """ISO dates and German "13.12." / "13.12.2026"."""
    try:
        return date.fromisoformat(word)
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})?", word)
    if not m:
        return None
    day_, month = int(m.group(1)), int(m.group(2))
    year = int(m.group(3)) if m.group(3) else today.year
    try:
        parsed = date(year, month, day_)
    except ValueError:
        return None
    if not m.group(3) and parsed < today:
        parsed = parsed.replace(year=year + 1)
    return parsed


def slot_for_time(value: time) -> str:
    """The meal slot a calendar event's start time falls into."""
    if value.hour < 11:
        return "breakfast"
    if value.hour < 16:
        return "lunch"
    return "dinner"


def meal_window(entry: dict[str, Any], tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Start and end of a meal plan entry in the household's time zone."""
    day = date.fromisoformat(entry["date"])
    slot = entry.get("slot") if entry.get("slot") in SLOTS else "dinner"
    start = datetime.combine(day, time(SLOT_START_HOUR[slot]), tzinfo=tz)
    return start, start + SLOT_DURATION


def describe_day(day: date, today: date) -> str:
    """German day phrase for spoken answers."""
    delta = (day - today).days
    if delta == 0:
        return "heute"
    if delta == 1:
        return "morgen"
    if delta == 2:
        return "übermorgen"
    names = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
    if 0 < delta < 7:
        return f"am {names[day.weekday()]}"
    return f"am {day.day}.{day.month}."
