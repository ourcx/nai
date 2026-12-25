from __future__ import annotations

from datetime import date, datetime

from nailong_classifier.domain.holiday_greetings import (
    due_holiday_greetings,
    holidays_for_year,
    upcoming_holiday_greetings,
)
from nailong_classifier.persistence.storage import BotStore


def test_holiday_calendar_includes_solar_and_lunar_dates():
    items_2026 = {h.slug: h for h in holidays_for_year(2026)}
    assert items_2026["winter-solstice"].holiday_date == date(2026, 12, 22)
    assert items_2026["christmas-eve"].holiday_date == date(2026, 12, 24)
    assert items_2026["christmas"].holiday_date == date(2026, 12, 25)
    assert "差不多冬至" in items_2026["winter-solstice"].text

    items_2027 = {h.slug: h for h in holidays_for_year(2027)}
    assert items_2027["spring-festival"].holiday_date == date(2027, 2, 6)
    assert items_2027["mid-autumn"].holiday_date == date(2027, 9, 15)


def test_due_holiday_greetings_respects_send_window():
    # 平安夜 scheduled at 17:00, window is [17:00, 19:00]
    assert due_holiday_greetings(datetime(2026, 12, 24, 16, 59)) == []
    due = due_holiday_greetings(datetime(2026, 12, 24, 17, 5))
    assert len(due) == 1
    assert due[0].key == "2026-christmas-eve"
    assert due_holiday_greetings(datetime(2026, 12, 24, 19, 1)) == []


def test_upcoming_holiday_greetings_rolls_over_year():
    upcoming = upcoming_holiday_greetings(date(2026, 12, 23), limit=4)
    assert [h.key for h in upcoming] == [
        "2026-christmas-eve",
        "2026-christmas",
        "2026-new-years-eve",
        "2027-new-year",
    ]


def test_sqlite_holiday_greeting_idempotency_and_mute(tmp_path):
    store = BotStore(tmp_path / "holiday.sqlite3")
    g1 = "oc_group_active"
    g2 = "oc_group_muted"
    store.record_chat(g1, "group")
    store.record_chat(g2, "group")
    store.set_proactive_enabled(g2, False)

    targets = store.pending_holiday_greeting_targets("2026-christmas-eve")
    assert g1 in targets
    assert g2 not in targets

    store.mark_holiday_greeting_sent(g1, "2026-christmas-eve")
    assert store.pending_holiday_greeting_targets("2026-christmas-eve") == []
