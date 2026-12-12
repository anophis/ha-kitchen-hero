"""Spoken day/slot parsing."""

from datetime import date, time

import pytest

from custom_components.kitchen_hero.meals import describe_day, parse_when, slot_for_time

SAT = date(2026, 12, 12)  # a Saturday


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("morgen", (date(2026, 12, 13), None)),
        ("morgen Abend", (date(2026, 12, 13), "dinner")),
        ("morgen früh", (date(2026, 12, 13), "breakfast")),
        ("heute morgen", (SAT, "breakfast")),
        ("übermorgen zum Mittagessen", (date(2026, 12, 14), "lunch")),
        ("am Montag", (date(2026, 12, 14), None)),
        ("Samstag", (SAT, None)),
        ("Freitag Mittag", (date(2026, 12, 18), "lunch")),
        ("tonight", (SAT, "dinner")),
        ("tomorrow for lunch", (date(2026, 12, 13), "lunch")),
        ("24.12.", (date(2026, 12, 24), None)),
        ("1.1.", (date(2027, 1, 1), None)),
        ("2027-02-03", (date(2027, 2, 3), None)),
        ("Abendessen", (None, "dinner")),
        ("irgendwann", (None, None)),
    ],
)
def test_parse_when(text: str, expected: tuple) -> None:
    assert parse_when(text, SAT) == expected


def test_slot_for_time() -> None:
    assert slot_for_time(time(7)) == "breakfast"
    assert slot_for_time(time(12, 30)) == "lunch"
    assert slot_for_time(time(19)) == "dinner"


def test_describe_day() -> None:
    assert describe_day(SAT, SAT) == "heute"
    assert describe_day(date(2026, 12, 13), SAT) == "morgen"
    assert describe_day(date(2026, 12, 14), SAT) == "übermorgen"
    assert describe_day(date(2026, 12, 16), SAT) == "am Mittwoch"
    assert describe_day(date(2026, 12, 24), SAT) == "am 24.12."
