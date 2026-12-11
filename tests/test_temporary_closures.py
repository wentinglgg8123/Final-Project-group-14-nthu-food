from datetime import datetime
from zoneinfo import ZoneInfo

from food_picker.temporary_closures import is_closed_today

TZ = ZoneInfo("Asia/Taipei")


def test_monthly_weekday_closure():
    now = datetime(2026, 12, 12, 12, 0, tzinfo=TZ)
    assert is_closed_today("12月每週六暫停營業", now)


def test_non_closure_weekday():
    now = datetime(2026, 12, 13, 12, 0, tzinfo=TZ)
    assert not is_closed_today("12月每週六暫停營業", now)


def test_specific_date_closure():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=TZ)
    assert is_closed_today("12/5暫停營業", now)


def test_specific_date_not_matching():
    now = datetime(2026, 12, 6, 12, 0, tzinfo=TZ)
    assert not is_closed_today("12/5暫停營業", now)


def test_year_specific_closure():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=TZ)
    assert is_closed_today("2026/12/5暫停營業", now)


def test_different_year():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=TZ)
    assert not is_closed_today("2025/12/5暫停營業", now)


def test_normal_note():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=TZ)
    assert not is_closed_today("正常營業", now)

def test_multiple_weekdays():
    saturday = datetime(2026, 12, 12, 12, 0, tzinfo=TZ)
    sunday = datetime(2026, 12, 13, 12, 0, tzinfo=TZ)
    note = "12月每週六、日暫停營業"
    assert is_closed_today(note, saturday)
    assert is_closed_today(note, sunday)


def test_multiple_weekdays_with_repeated_week():
    now = datetime(2026, 12, 13, 12, 0, tzinfo=TZ)
    assert is_closed_today(
        "12月每週六、週日暫停營業",
        now,
    )


def test_multiple_specific_dates():
    now = datetime(2026, 12, 25, 12, 0, tzinfo=TZ)
    assert is_closed_today(
        "12/18、12/25暫停營業",
        now,
    )


def test_date_range():
    now = datetime(2026, 12, 11, 12, 0, tzinfo=TZ)
    assert is_closed_today(
        "12/2-12/31暫停營業",
        now,
    )


def test_date_outside_range():
    now = datetime(2027, 1, 1, 12, 0, tzinfo=TZ)
    assert not is_closed_today(
        "12/2-12/31暫停營業",
        now,
    )


def test_cross_month_date_range():
    now = datetime(2027, 2, 1, 12, 0, tzinfo=TZ)
    assert is_closed_today(
        "1/18-2/17暫停營業",
        now,
    )


def test_meal_closure_is_not_full_day_closure():
    now = datetime(2026, 12, 16, 12, 0, tzinfo=TZ)
    assert not is_closed_today(
        "12/16午餐暫停營業",
        now,
    )