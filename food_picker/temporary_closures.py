
"""Check whether an official temporary-closure note applies today."""

from datetime import datetime
import re
import unicodedata
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")

WEEKDAY_INDEX = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "日": 6,
    "天": 6,
}

# 例如：12月每週六、日暫停營業
# 也支援：12月每週六、週日暫停營業
MONTHLY_WEEKDAY = re.compile(
    r"(?P<month>\d{1,2})月\s*每週"
    r"(?P<weekdays>(?:週?[一二三四五六日天])"
    r"(?:\s*[、,，及和與]\s*週?[一二三四五六日天])*)"
)

# 例如：12/2-12/31、1/18-2/17
DATE_RANGE = re.compile(
    r"(?P<m1>\d{1,2})/(?P<d1>\d{1,2})"
    r"\s*[-~～至到]\s*"
    r"(?P<m2>\d{1,2})/(?P<d2>\d{1,2})"
)

# 例如：12/5、12月5日、2026/12/5
SPECIFIC_DATE = re.compile(
    r"(?:(?P<year>\d{4})[年/-])?"
    r"(?P<month>\d{1,2})[月/-]"
    r"(?P<day>\d{1,2})日?"
)

CLOSURE_WORDS = (
    "暫停營業",
    "停止營業",
    "公休",
    "店休",
    "不營業",
)

# 排除有明確餐期的停業公告，不將它視為全天公休
MEAL_CLOSURE = re.compile(
    r"(?:(?:\d{4}[年/-])?\d{1,2}[月/-]\d{1,2}日?\s*)?"
    r"(?:午餐|晚餐)\s*"
    r"(?:暫停營業|停止營業|公休|店休|不營業)"
)


def _valid_month_day(month: int, day: int) -> bool:
    """Check whether a month/day combination is valid."""
    try:
        datetime(2000, month, day)
        return True
    except ValueError:
        return False


def _date_in_range(
    today: tuple[int, int],
    start: tuple[int, int],
    end: tuple[int, int],
) -> bool:
    """Check a month/day range, including ranges crossing New Year."""
    if start <= end:
        return start <= today <= end

    return today >= start or today <= end


def is_closed_today(
    official_note: str | None,
    now: datetime | None = None,
) -> bool:
    """Return True if the official note indicates a full-day closure today."""

    if not official_note:
        return False

    if now is None:
        now = datetime.now(TAIPEI)
    elif now.tzinfo is not None:
        now = now.astimezone(TAIPEI)

    # 統一全形、半形文字，並統一「周」與「週」
    note = unicodedata.normalize("NFKC", official_note)
    note = note.replace("周", "週")

    # 排除午餐、晚餐等部分餐期公告
    note = MEAL_CLOSURE.sub(" ", note)

    # 沒有停業相關文字，就不視為公休公告
    if not any(word in note for word in CLOSURE_WORDS):
        return False

    # 1. 判斷每月固定一個或多個星期幾公休
    for match in MONTHLY_WEEKDAY.finditer(note):
        month = int(match.group("month"))
        weekdays = match.group("weekdays")

        weekday_indices = {
            WEEKDAY_INDEX[char]
            for char in weekdays
            if char in WEEKDAY_INDEX
        }

        if month == now.month and now.weekday() in weekday_indices:
            return True

    # 2. 判斷日期區間公休
    for match in DATE_RANGE.finditer(note):
        start = (int(match.group("m1")), int(match.group("d1")))
        end = (int(match.group("m2")), int(match.group("d2")))
        today = (now.month, now.day)

        if (
            _valid_month_day(*start)
            and _valid_month_day(*end)
            and _date_in_range(today, start, end)
        ):
            return True

    # 移除日期區間，避免把起始日、結束日當成單獨公休日
    note_without_ranges = DATE_RANGE.sub(" ", note)

    # 3. 判斷單一日期或多個特定日期公休
    for match in SPECIFIC_DATE.finditer(note_without_ranges):
        year = match.group("year")
        month = int(match.group("month"))
        day = int(match.group("day"))

        if not _valid_month_day(month, day):
            continue

        if month != now.month or day != now.day:
            continue

        # 有指定年份時，必須連年份也相符
        if year is not None and int(year) != now.year:
            continue

        return True

    return False
