"""清大校內餐廳資料同步。直接執行只預覽，--apply 自動決定並寫入，--check-write 測試權限。"""

import argparse
import ast
import csv
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata
import zipfile
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
from itertools import count
from pathlib import Path

import openpyxl
import requests
from defusedxml.minidom import parseString
from openpyxl.utils import column_index_from_string, get_column_letter
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# 專案根目錄
ROOT = Path(__file__).resolve().parent.parent

# 檔案位置
EXCEL_PATH = ROOT / "data" / "food.xlsx"
REPORT_DIR = ROOT / "reports"

# 清大官方餐廳資訊
URL = "https://ddfm.site.nthu.edu.tw/p/404-1494-256455.php?Lang=zh-tw"


# 官方地點名稱 -> Excel 地點名稱
LOCATION_MAPPING = {
    "小吃部": "小吃部",
    "水木生活中心1樓": "水木",
    "水木生活中心2樓": "水木",
    "風雲1樓": "風雲樓",
    "風雲2樓": "風雲樓",
    "風雲3樓": "風雲樓",
    "風雲4樓": "風雲樓",
}

# 不屬於餐飲店家的官方項目
NON_FOOD_NAMES = {
    "眼鏡部",
    "洗衣部",
    "理髮部",
    "利捷打字行",
    "水木書苑",
    "Straight A",
}

EXCLUDED_OFFICIAL_NAMES = {
    "Straight A",
    "Touch Cafe",
}

# 官方店名 -> Excel 店名
NAME_MAPPING = {
    "鼎盛蔬食(自助餐)": "鼎盛蔬食",
    "碳烤小姐": "炭烤小姐",
}

WEEKDAY_MAP = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "日": 6,
    "天": 6,
}


def normalize_name(name):
    """統一 Unicode 格式並移除空白。"""
    name = unicodedata.normalize("NFKC", str(name or ""))
    return "".join(name.split())


def normalize_note(note):
    """標準化公告文字，避免空白及結尾標點造成誤判。"""
    note = unicodedata.normalize("NFKC", str(note or ""))
    # 移除所有空白
    note = re.sub(r"\s+", "", note)
    # 移除結尾標點
    note = note.rstrip("。！!？?；;，,")
    return note


def parse_hours(value):
    """
    將營業時間轉換成時間區間。
    例如：
    11:00~14:00,17:00~20:00
    -> ((660, 840), (1020, 1200))

    無法解析時回傳 None。
    """
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = re.sub(r"\s+", "", value)

    if not value:
        return None

    if value == "24小時":
        return ((0, 1440),)

    parts = re.split(r"[,，;；]", value)

    ranges = []

    for part in parts:
        match = re.fullmatch(
            r"(\d{1,2}):(\d{2})[~\-](\d{1,2}):(\d{2})",
            part,
        )

        if not match:
            return None

        h1, m1, h2, m2 = map(int, match.groups())

        # 檢查時間是否合法
        if h1 >= 24 or m1 >= 60:
            return None

        if h2 > 24 or m2 >= 60:
            return None

        if h2 == 24 and m2 != 0:
            return None

        start = h1 * 60 + m1
        end = h2 * 60 + m2

        # 結束時間早於開始時間，代表跨午夜
        if end == start:
            return None
        if end < start:
            end += 1440

        ranges.append((start, end))

    ranges.sort()
    if any(a[1] > b[0] for a, b in zip(ranges, ranges[1:])):
        return None
    return tuple(ranges)


def parse_official_schedule(value):
    """
    解析官方網站中包含星期描述的營業時間。

    支援：
    - 週一至週五7:30-19:30,假日8:30-14:30
    - 平日11:00-20:00、週日12:00-18:00

    回傳：
    - parsed：weekday、saturday、sunday 的時間區間
    - invalid：無法解析的日別
    - None：不是包含星期描述的格式
    """

    value = unicodedata.normalize("NFKC", str(value or ""))
    value = re.sub(r"\s+", "", value)

    labels = r"週一至週五|平日|假日|週[一二三四五六日天]"

    value = value.replace("周", "週").replace("週末", "假日")
    matches = list(re.finditer(labels, value))

    if not matches or matches[0].start() != 0:
        return None

    parsed = {
        "weekday": None,
        "saturday": None,
        "sunday": None,
    }

    invalid = set()

    for index, match in enumerate(matches):
        start = match.end()

        end = matches[index + 1].start() if index + 1 < len(matches) else len(value)

        raw_hours = value[start:end].strip("、,，;；。")

        label = match.group()

        if label in ("週一至週五", "平日"):
            days = ("weekday",)

        elif label == "假日":
            days = ("saturday", "sunday")

        else:
            day = label[-1]

            day_mapping = {
                "一": "weekday",
                "二": "weekday",
                "三": "weekday",
                "四": "weekday",
                "五": "weekday",
                "六": "saturday",
                "日": "sunday",
                "天": "sunday",
            }

            # 單一週一至週五的時段不等同整週的平日時段。
            if day_mapping[day] == "weekday":
                return parsed, {"weekday"}
            days = (day_mapping[day],)

        hours = parse_hours(raw_hours)

        for day in days:
            if hours is None:
                invalid.add(day)

            elif parsed[day] is None:
                parsed[day] = hours

            elif parsed[day] != hours:
                invalid.add(day)

    return parsed, invalid


def parse_excel_schedule(value):
    """
    將 Excel 的一般營業時間轉換成：
    weekday、saturday、sunday。

    無法辨識的格式回傳 None。
    """
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = re.sub(r"\s+", "", value)

    if not value:
        return None

    # 情況一：一般營業時間，三種日別相同
    hours = parse_hours(value)

    if hours is not None:
        return {
            "weekday": hours,
            "saturday": hours,
            "sunday": hours,
        }

    # 統一分隔符號
    value = value.replace("；", ";").replace("，", ",")

    # 用來擷取一組或多組時間區間
    time_pattern = (
        r"\d{1,2}:\d{2}[~-]\d{1,2}:\d{2}"
        r"(?:,\d{1,2}:\d{2}[~-]\d{1,2}:\d{2})*"
    )

    # 情況二：平日與假日不同
    match = re.fullmatch(
        rf"平日({time_pattern}),?假日({time_pattern})",
        value,
    )

    if match:
        weekday = parse_hours(match.group(1))
        holiday = parse_hours(match.group(2))

        if weekday is None or holiday is None:
            return None

        return {
            "weekday": weekday,
            "saturday": holiday,
            "sunday": holiday,
        }

    # 情況三：週一至週五與週六不同
    match = re.fullmatch(
        rf"週一至週五({time_pattern});週六({time_pattern})",
        value,
    )

    if match:
        weekday = parse_hours(match.group(1))
        saturday = parse_hours(match.group(2))

        if weekday is None or saturday is None:
            return None

        return {
            "weekday": weekday,
            "saturday": saturday,
            "sunday": None,
        }

    # 其他尚未支援的格式
    return None


AREAS = frozenset(LOCATION_MAPPING.values())
TIMES = ("weekday", "saturday", "sunday")
# 限定可以變更的四欄。檔案中原本的大小寫、底線及順序一律不動。
COLUMNS = {
    "opening_hours": "Available time",
    "special_hours": "special available time",
    "official_note": "Official note",
    "seasonal_hours": "Seasonal hours",
}
MAX_HTML = 3_000_000


def now_tw():
    return datetime.now().astimezone(timezone(timedelta(hours=8)))


def get_official_restaurants():
    """只讀取清大官網，暫時性錯誤最多再試兩次。"""
    retry = Retry(
        total=2,
        backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods={"GET"},
        respect_retry_after_header=False,
    )
    with requests.Session() as client:
        client.mount("https://", HTTPAdapter(max_retries=retry))
        with client.get(
            URL,
            headers={"User-Agent": "NTHU-food-catalog/1.0"},
            timeout=(8, 20),
            stream=True,
            allow_redirects=False,
        ) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError("官方網頁回應異常，保留整份原檔")
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > MAX_HTML:
                    raise ValueError("網頁異常過大")
    return parse_official_page(data.decode("utf-8-sig"))


def parse_official_page(html):
    """解析原網站的靜態資料陣列，不執行網頁程式。"""
    marker = re.search(r"\b(?:const|let|var)\s+restaurantsData\s*=\s*(?=\[)", html)
    if not marker:
        raise ValueError("找不到 restaurantsData，保留原檔")
    start = marker.end()
    depth, quote, escape = 0, "", False
    for offset, ch in enumerate(html[start:], start):
        if quote:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                quote = ""
        elif ch in ("'", '"', chr(96)):
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                block = html[start : offset + 1]
                break
    else:
        raise ValueError("官方餐廳陣列不完整")
    try:
        raw = json.loads(block)
    except json.JSONDecodeError:
        raw = ast.literal_eval(block)
    if not isinstance(raw, list) or not raw:
        raise ValueError("官方餐廳陣列為空或格式改變")
    stores = []
    for group in raw:
        if not isinstance(group, dict) or not isinstance(group.get("restaurants"), list):
            raise ValueError("官方區域格式改變")
        for row in group["restaurants"]:
            if not isinstance(row, dict):
                raise ValueError("官方餐廳列格式改變")
            stores.append({"building": group.get("building", ""), **row})
    if not stores:
        raise ValueError("官方未提供任何餐廳")
    return stores


def _headers(row):
    indexes = {}
    for n, title in enumerate(row):
        if title is None or not str(title).strip():
            continue
        title = str(title).strip()
        if title.casefold().replace("_", " ") == "seasonal hours":
            title = "Seasonal hours"
        if title in indexes:
            raise ValueError("Excel 欄位名稱重複：" + title)
        indexes[title] = n
    missing = {"Restaurant", "RestaurantID", *COLUMNS.values()} - indexes.keys()
    if missing:
        raise ValueError(f"Excel 缺少必要欄位：{sorted(missing)}")
    return indexes


def _read_book(content):
    """含公式讀取供回存前核對。不載入公式的快取結果。"""
    if len(content) > 5 * 1024 * 1024:
        raise ValueError("Excel 超出網站支援的 5 MiB")
    with zipfile.ZipFile(BytesIO(content)) as archive:
        info = archive.infolist()
        if len(info) > 256 or sum(i.file_size for i in info) > 32 * 1024 * 1024:
            raise ValueError("Excel 壓縮包超過網站支援範圍")
        if len({i.filename for i in info}) != len(info) or any(i.flag_bits & 1 for i in info):
            raise ValueError("Excel 含重複項目或加密內容")
    book = openpyxl.load_workbook(BytesIO(content), read_only=True, data_only=False)
    try:
        sheet = book.worksheets[0]
        if (sheet.max_row or 0) > 10000 or (sheet.max_column or 0) > 32:
            raise ValueError("工作表超出網站支援的 10000 列或 32 欄")
        rows = list(sheet.values)
        if not rows:
            raise ValueError("第一張工作表空白")
        indexes = _headers(rows[0])
        return sheet._worksheet_path, indexes, rows
    finally:
        book.close()


def _records(indexes, rows):
    records = []
    for number, row in enumerate(rows[1:], 2):

        def read(title, row=row):
            if title not in indexes:
                return ""
            value = row[indexes[title]]
            return "" if value is None else str(value).strip()

        name = read("Restaurant")
        if not name:
            continue
        records.append(
            {
                "row": number,
                "name": name,
                "location": read("Location"),
                "restaurant_id": read("RestaurantID"),
                **{field: read(header) for field, header in COLUMNS.items()},
            }
        )
    if not records:
        raise ValueError("Excel 沒有可用店家")
    return records


def _check_ids(records, *, require_id=False):
    """只有 ID 是唯一識別依據時，空白編號一律不能使用。"""
    ids = set()
    for row in records:
        rid = row["restaurant_id"]
        if rid:
            if rid in ids:
                raise ValueError(f"RestaurantID 重複：{rid}")
            ids.add(rid)
        elif require_id or not row["location"]:
            raise ValueError(f"第 {row['row']} 列缺少 RestaurantID")
    return ids


class ExcelCatalog(list):
    """在不重複讀檔的前提下，保留比對當刻的檔案內容。"""

    def __init__(self, data):
        self.data = data
        _, self.headers, self.rows = _read_book(data)
        super().__init__(_records(self.headers, self.rows))
        _check_ids(self)


def get_excel_restaurants(excel_path=None):
    return ExcelCatalog(Path(excel_path or EXCEL_PATH).read_bytes())


def parse_date_closures(part):
    """
    解析指定日期與日期區間的公休公告。

    支援：
    12/20暫停營業
    12/20公休
    12/18、12/25暫停營業
    12/2-12/31暫停營業
    1/1-1/2、1/18-2/17暫停營業

    回傳：
    (special_dates, date_ranges)
    無法辨識時回傳 None。
    """

    match = re.fullmatch(
        r"(.+?)(?:暫停營業|公休)",
        part,
    )

    if not match:
        return None

    date_text = match.group(1)
    items = re.split(r"[、,，]", date_text)

    special_dates = []
    date_ranges = []

    for item in items:
        # 日期區間，例如 12/2-12/31 或 1/18-2/17
        range_match = re.fullmatch(
            r"(\d{1,2})/(\d{1,2})"
            r"[-\~～至]"
            r"(?:(\d{1,2})/)?(\d{1,2})",
            item,
        )

        if range_match:
            start_month, start_day, end_month, end_day = range_match.groups()

            start_month = int(start_month)
            start_day = int(start_day)
            end_month = int(end_month) if end_month else start_month
            end_day = int(end_day)

            try:
                datetime(2000, start_month, start_day)
                datetime(2000, end_month, end_day)
            except ValueError:
                return None

            date_ranges.append(
                (
                    (start_month, start_day),
                    (end_month, end_day),
                )
            )

            continue

        # 單一日期，例如 12/20
        date_match = re.fullmatch(
            r"(\d{1,2})/(\d{1,2})",
            item,
        )

        if date_match:
            month, day = map(int, date_match.groups())

            try:
                datetime(2000, month, day)
            except ValueError:
                return None

            special_dates.append((month, day))
            continue

        # 有任何一段無法辨識，就自動保留原值
        return None

    return special_dates, date_ranges


def parse_weekdays(text):
    # 避免把「國定假日」中的「日」誤認成星期日
    text = text.replace("國定假日", "")

    # 統一「週」和「周」的寫法
    text = re.sub(r"[週周]", "", text)

    days = set()

    # 先處理星期範圍，例如六至日、一至五
    ranges = re.findall(r"([一二三四五六日天])至([一二三四五六日天])", text)

    for start, end in ranges:
        start_day = WEEKDAY_MAP[start]
        end_day = WEEKDAY_MAP[end]

        # 將範圍展開成星期編號
        days.update((start_day + i) % 7 for i in range((end_day - start_day) % 7 + 1))

    # 移除已處理的範圍，避免重複解析
    remaining = re.sub(r"[一二三四五六日天]至[一二三四五六日天]", "", text)

    # 再處理獨立星期，例如一、三、五
    for day in re.findall(r"[一二三四五六日天]", remaining):
        days.add(WEEKDAY_MAP[day])

    return days


def parse_special_hours(value):
    """
    解析 Excel 或官方公告中的特殊營業時間。

    回傳：
    {
        "closed_days": set(),  # 固定公休日
        "day_hours": {},       # 特定星期的營業時間
        "weekend_closed": False,
        "holiday_closed": False,
        "national_holiday_closed": False,
        "unknown": False
    }

    星期編號：
    0=週一、1=週二、...、5=週六、6=週日
    """
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = re.sub(r"\s+", "", value)

    value = value.rstrip("。．.!！")

    value = value.replace("周", "週")
    result = {
        "closed_days": set(),
        "day_hours": {},
        "weekend_closed": False,
        "holiday_closed": False,
        "national_holiday_closed": False,
        "holiday_hours": None,
        "special_dates": set(),
        "date_ranges": [],
        "partial_closures": set(),
        "monthly_closed_days": {},
        "seasonal_hours": [],
        "unknown": False,
    }

    if not value:
        return result

    # 依照句號或分號拆分公告
    parts = re.split(r"[。；;]", value)
    parts = [part for part in parts if part]

    for part in parts:
        # 情況：季節性營業時間
        seasonal_match = re.fullmatch(
            r"(寒暑假|暑假|寒假)"
            r"((?:期間)?(?:[週周][一二三四五六日天週周至、,]+)?)"
            r"(?:營業時間|營業時段)?"
            r"(?:調整為|改為|為|：|:)?"
            r"(\d{1,2}:\d{2})"
            r"\s*[-~～至]\s*"
            r"(\d{1,2}:\d{2})",
            part,
        )

        if seasonal_match:
            season = seasonal_match.group(1)
            weekday_text = seasonal_match.group(2)

            # 有指定星期才解析星期
            if re.search(r"[週周][一二三四五六日天]", weekday_text):
                weekdays = parse_weekdays(weekday_text)

                if weekdays is None or not weekdays:
                    result["unknown"] = True
                    continue
            else:
                weekdays = None

            result["seasonal_hours"].append(
                {
                    "season": season,
                    "weekdays": weekdays,
                    "hours": (
                        seasonal_match.group(3),
                        seasonal_match.group(4),
                    ),
                }
            )

            continue

        # 指定日期或日期區間公休
        # 同時支援部分時段公休，例如 12/22午餐
        closure_match = re.fullmatch(
            r"(.+?)(暫停營業|公休)",
            part,
        )

        # 只有以日期開頭的公告才交給日期解析器
        if closure_match and re.match(r"\d{1,2}/", closure_match.group(1)):
            date_text = closure_match.group(1)
            suffix = closure_match.group(2)

            items = re.split(r"[、,，]", date_text)

            remaining_items = []

            for item in items:
                # 12/24晚餐~12/27 是第一日晚餐及後續整日，不能算成四個全天。
                span = re.fullmatch(
                    r"(\d{1,2})/(\d{1,2})(午餐|晚餐)[~至到-](?:(\d{1,2})/)?(\d{1,2})", item
                )
                if span:
                    m, d, meal, last_m, last_d = span.groups()
                    try:
                        start = datetime(2000, int(m), int(d))
                        end = datetime(2000, int(last_m or m), int(last_d))
                        if end < start:
                            if int(m) != 12 or end.month != 1:
                                raise ValueError("日期倒置")
                            end = end.replace(year=2001)
                        if end <= start or meal != "晚餐":
                            raise ValueError("餐期不明")
                    except ValueError:
                        result["unknown"] = True
                        break
                    result["partial_closures"].add((start.month, start.day, meal))
                    nxt = start + timedelta(days=1)
                    result["date_ranges"].append(((nxt.month, nxt.day), (end.month, end.day)))
                    continue
                partial_match = re.fullmatch(
                    r"(\d{1,2})/(\d{1,2})(午餐|晚餐)",
                    item,
                )

                if partial_match:
                    month, day = map(
                        int,
                        partial_match.groups()[:2],
                    )

                    period = partial_match.group(3)

                    try:
                        datetime(2000, month, day)
                    except ValueError:
                        result["unknown"] = True
                        break

                    result["partial_closures"].add((month, day, period))

                else:
                    remaining_items.append(item)

            if result["unknown"]:
                continue

            if remaining_items:
                remaining_part = "、".join(remaining_items) + suffix

                date_result = parse_date_closures(remaining_part)

                if date_result is None:
                    result["unknown"] = True
                else:
                    special_dates, date_ranges = date_result

                    result["special_dates"].update(special_dates)

                    result["date_ranges"].extend(date_ranges)

            continue

        # 一般假日公休
        if re.fullmatch(r"假日(?:公休|暫停營業)", part):
            result["weekend_closed"] = True
            result["holiday_closed"] = True
            continue

        # 假日營業時間
        match = re.fullmatch(
            r"假日(.+)",
            part,
        )

        if match:
            hours = parse_hours(match.group(1))

            if hours is not None:
                if result["holiday_hours"] not in (None, hours):
                    result["unknown"] = True
                    continue
                result["holiday_hours"] = hours
                continue

        # 單獨的國定假日公休
        if re.fullmatch(
            r"國定假日(?:公休|暫停營業)",
            part,
        ):
            result["national_holiday_closed"] = True
            continue

        # 每月固定星期公休
        monthly_match = re.fullmatch(
            r"(\d{1,2})月每[週周]"
            r"([一二三四五六日天、,，]+)"
            r"(?:暫停營業|公休)",
            part,
        )

        if monthly_match:
            month = int(monthly_match.group(1))
            weekday_text = monthly_match.group(2)

            if not 1 <= month <= 12:
                result["unknown"] = True
                continue

            weekdays = {
                WEEKDAY_MAP[day]
                for day in re.findall(
                    r"[一二三四五六日天]",
                    weekday_text,
                )
            }

            if not weekdays:
                result["unknown"] = True
                continue

            result["monthly_closed_days"].setdefault(month, set()).update(weekdays)

            continue

        # 情況一：每週固定公休
        match = re.fullmatch(
            r"(?:每)?[週周]"
            r"(.+?)"
            r"(?:、國定假日)?"
            r"(?:公休|暫停營業)",
            part,
        )

        if match:
            days_text = match.group(1)

            day_part = re.sub(r"(?:、|,|及)?國定假日$", "", days_text)
            if not re.fullmatch(
                r"[一二三四五六日天](?:(?:至|、|,|及|和)週?[一二三四五六日天])*", day_part
            ):
                result["unknown"] = True
                continue
            days = parse_weekdays(day_part)
            if days is None or not days:
                result["unknown"] = True
                continue
            result["closed_days"].update(days)

            if "國定假日" in part:
                result["national_holiday_closed"] = True

            continue

        # 情況二：特定星期有自己的營業時間
        match = re.fullmatch(
            r"(?:每)?週([一二三四五六日天])(.+)",
            part,
        )

        if match:
            day = WEEKDAY_MAP[match.group(1)]
            hours = parse_hours(match.group(2))

            if hours is not None:
                if day in result["day_hours"] and result["day_hours"][day] != hours:
                    result["unknown"] = True
                    continue
                result["day_hours"][day] = hours
                continue

        # 寒暑假期間正常營業，不屬於特殊公休或特殊營業時間
        if re.fullmatch(
            r"(?:寒暑假|寒假|暑假)(?:期間)?(?:正常|照常)營業",
            part,
        ):
            continue

        # 其他無法辨識的公告
        result["unknown"] = True

    # 一般假日指週末，國定假日另記，不能把兩者混在一起。
    result["holiday_closed"] = result["weekend_closed"]
    return result


def normalize_seasonal_hours(value):
    """
    將 Excel JSON 或官方解析結果統一成可比較的格式。

    回傳：
    - tuple：成功解析
    - None：格式錯誤

    統一格式：
    (
        ("暑假", (0, 1, 2, 3, 4), ("11:00", "13:00")),
        ("寒暑假", None, ("7:00", "13:30")),
    )
    """

    if value is None or value == "":
        return ()

    # Excel 欄位是 JSON 文字
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None

    if not isinstance(value, (list, tuple)):
        return None

    result = []

    for entry in value:
        if not isinstance(entry, dict):
            return None

        season = entry.get("season")
        weekdays = entry.get("weekdays")
        hours = entry.get("hours")

        if season not in {"寒暑假", "暑假", "寒假"}:
            return None

        # 官方解析結果使用 set，Excel JSON 使用 list
        if weekdays is not None:
            if not isinstance(weekdays, (list, tuple, set)):
                return None

            if (
                not weekdays
                or any(type(day) is not int or day not in range(7) for day in weekdays)
                or len(set(weekdays)) != len(weekdays)
            ):
                return None

            weekdays = tuple(sorted(weekdays))

        if not isinstance(hours, (list, tuple)) or len(hours) != 2:
            return None

        if any(not isinstance(time, str) for time in hours):
            return None

        parsed_hours = []

        for time in hours:
            try:
                parsed = datetime.strptime(time, "%H:%M")
            except ValueError:
                return None

            parsed_hours.append(parsed.strftime("%H:%M"))

        hours = tuple(parsed_hours)

        if hours[0] >= hours[1]:
            return None

        result.append(
            (
                season,
                weekdays,
                tuple(hours),
            )
        )

    # 排序後比較，避免公告或 Excel 的排列順序不同
    return tuple(
        sorted(
            result,
            key=lambda item: (
                item[0],
                item[1] if item[1] is not None else (),
                item[2],
            ),
        )
    )


def format_hours(hours):
    if hours is None:
        return None
    if hours == ((0, 1440),):
        return "24小時"

    def clock(m):
        if m > 1440:
            m %= 1440
        return f"{m // 60:02d}:{m % 60:02d}"

    return ",".join(f"{clock(a)}~{clock(b)}" for a, b in hours)


def _resolve(official):
    """回傳平日時段、實際例行週表及可獨立保存的公告。"""
    schedule = official.get("schedule")
    note = official.get("note")
    if not isinstance(schedule, dict) or not isinstance(note, str) or len(note) > 2000:
        raise ValueError("未取得完整的時段或公告欄位")
    if any(k not in schedule or not isinstance(schedule[k], str) for k in TIMES):
        raise ValueError("缺少日別或日別型態異常")
    special = parse_special_hours(note)
    if special["unknown"] or normalize_seasonal_hours(special["seasonal_hours"]) is None:
        raise ValueError("無法完整判讀公告")
    if any(b < a and not (a[0] == 12 and b[0] == 1) for a, b in special["date_ranges"]):
        raise ValueError("日期區間順序異常")
    closed = set(special["closed_days"])
    if special["weekend_closed"]:
        closed.update({5, 6})
    if closed.intersection(special["day_hours"]) or (
        special["weekend_closed"] and special["holiday_hours"] is not None
    ):
        raise ValueError("同日同時註明固定公休及特別營業")
    seasonal_slots = {}
    for season, days, times in normalize_seasonal_hours(special["seasonal_hours"]):
        for term in ("寒假", "暑假") if season == "寒暑假" else (season,):
            for day in days or range(7):
                if seasonal_slots.setdefault((term, day), times) != times:
                    raise ValueError("同一季節的時段重疊，未指定適用順序")
    parsed = dict.fromkeys(TIMES)

    def put(day, hours):
        if hours is None or (parsed[day] is not None and parsed[day] != hours):
            raise ValueError(f"{day} 時段衝突或格式錯誤")
        parsed[day] = hours

    for n, day in enumerate(TIMES):
        raw = schedule[day].strip()
        if n in (1, 2) and n + 4 in closed:
            # 這裡只換算週表，寫入前仍會獨立檢查原始日別文字。
            continue
        if not raw:
            if day == "weekday":
                raise ValueError("缺少平日營業時間")
            continue
        labelled = parse_official_schedule(raw)
        if labelled is None:
            put(day, parse_hours(raw))
        else:
            values, bad = labelled
            if bad:
                raise ValueError("星期標籤或多段時數有誤")
            for key, val in values.items():
                if val is not None:
                    put(key, val)
    if parsed["weekday"] is None:
        raise ValueError("無平日時段")
    week = []
    for n in range(7):
        if n in closed:
            week.append(())
        elif n in special["day_hours"]:
            week.append(special["day_hours"][n])
        elif n >= 5 and special["holiday_hours"] is not None:
            week.append(special["holiday_hours"])
        else:
            week.append(parsed[TIMES[max(0, n - 4)]])
    return parsed, week, special


def validate_official_data(official):
    """驗證官方營業時間及公告是否可以安全更新。"""
    errors = []

    # 1. 檢查 schedule 結構
    schedule = official.get("schedule")

    if not isinstance(schedule, dict):
        errors.append("schedule 格式錯誤")

    else:
        for field in ("weekday", "saturday", "sunday"):
            value = schedule.get(field, "")

            if not str(value or "").strip():
                if field == "weekday":
                    errors.append("weekday 缺少營業時間")

                continue

            if not isinstance(value, str):
                errors.append(f"{field} 營業時間格式錯誤")
                continue
            schedule_result = parse_official_schedule(value)

            if schedule_result is not None:
                parsed, invalid_days = schedule_result

                if invalid_days:
                    errors.append(f"{field} 有無法辨識的星期標籤：{value}")

                elif not any(parsed.values()):
                    errors.append(f"{field} 無法解析出有效營業時間：{value}")

            elif parse_hours(value) is None:
                errors.append(f"{field} 營業時間格式錯誤：{value}")

    # 2. 檢查官方公告
    note = official.get("note", "")
    if not isinstance(note, str):
        errors.append("公告格式錯誤")
    special = parse_special_hours(note)

    if special["unknown"]:
        errors.append(f"公告有無法辨識的內容：{note}")

    # 3. 檢查季節性營業時間
    seasonal = normalize_seasonal_hours(special["seasonal_hours"])

    if seasonal is None:
        errors.append("季節性營業時間格式錯誤")

    else:
        for season, weekdays, hours in seasonal:
            start, end = hours

            if parse_hours(f"{start}-{end}") is None:
                errors.append(f"{season}營業時間格式錯誤：{start}-{end}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
    }


def _official(result):
    return {"schedule": result.get("official_schedule"), "note": result.get("official_note")}


def build_opening_hours_preview(result):
    """根據官方營業時間建立 Excel 更新預覽。"""
    schedule = result.get("official_schedule", {})

    if not isinstance(schedule, dict):
        return None

    parsed_schedule = {
        "weekday": None,
        "saturday": None,
        "sunday": None,
    }

    for field in ("weekday", "saturday", "sunday"):
        raw_hours = schedule.get(field, "")

        if not raw_hours:
            continue

        if not isinstance(raw_hours, str):
            return None
        schedule_result = parse_official_schedule(raw_hours)

        if schedule_result is not None:
            parsed, invalid_days = schedule_result

            if invalid_days:
                return None

            for day in parsed_schedule:
                if parsed[day] is not None:
                    if parsed_schedule[day] is not None:
                        if parsed_schedule[day] != parsed[day]:
                            return None

                    parsed_schedule[day] = parsed[day]

        else:
            hours = parse_hours(raw_hours)

            if hours is None:
                return None

            if parsed_schedule[field] is not None:
                if parsed_schedule[field] != hours:
                    return None

            parsed_schedule[field] = hours

    if parsed_schedule["weekday"] is None:
        return None

    return {
        field: format_hours(hours) if hours is not None else ""
        for field, hours in parsed_schedule.items()
    }


def _weekly_text(base, week, special):
    """K 欄只寫固定每週規則。月別與日期例外另存 P 欄。"""
    days = "一二三四五六日"
    closed = [days[i] for i, times in enumerate(week) if times == ()]
    parts = []
    if closed:
        labels = "、".join(closed)
        if special["national_holiday_closed"] and week[5] == week[6] == ():
            labels += "、國定假日"
        parts.append(f"每週{labels}暫停營業")
    for day in range(5):
        if week[day] and week[day] != base:
            parts.append(f"週{days[day]}{format_hours(week[day])}")
    if week[5] and week[5] == week[6] and week[5] != base:
        parts.append("假日" + format_hours(week[5]))
    else:
        for day in (5, 6):
            if week[day] and week[day] != base:
                parts.append(f"週{days[day]}{format_hours(week[day])}")
    return "；".join(parts)


def _note_text(special, week):
    parts = []
    for month, days in sorted(special["monthly_closed_days"].items()):
        text = "、".join("一二三四五六日"[d] for d in sorted(days))
        parts.append(f"{month}月每週{text}暫停營業")
    if special["national_holiday_closed"] and not (week[5] == week[6] == ()):
        # 避免現行網站把「國定假日」誤讀為每個週末。
        parts.append("國定假日暫停營業")
    if special["special_dates"]:
        parts.append(
            "、".join(f"{m}/{d}" for m, d in sorted(special["special_dates"])) + "暫停營業"
        )
    for (m, d), (mm, dd) in sorted(set(special["date_ranges"])):
        parts.append(f"{m}/{d}-{mm}/{dd}暫停營業")
    for m, d, meal in sorted(special["partial_closures"]):
        parts.append(f"{m}/{d}{meal}暫停營業")
    return "。".join(parts) + ("。" if parts else "")


def build_special_hours_preview(result):
    """根據官方公告建立 special available time 的公告分類預覽。"""
    official_note = result.get("official_note")

    if not isinstance(official_note, str):
        return None

    parsed = parse_special_hours(official_note)

    if parsed["unknown"]:
        return None

    parts = []

    # 1. 每週固定公休
    if parsed["closed_days"]:
        days = sorted(parsed["closed_days"])
        day_names = ["一", "二", "三", "四", "五", "六", "日"]

        day_text = "、".join(day_names[day] for day in days)

        parts.append(f"每週{day_text}暫停營業")

    # 2. 一般假日公休
    if parsed["holiday_closed"]:
        parts.append("假日暫停營業")

    # 3. 國定假日公休
    if parsed["national_holiday_closed"]:
        parts.append("國定假日暫停營業")

    # 4. 每月固定星期公休
    for month, days in sorted(parsed["monthly_closed_days"].items()):
        day_names = ["一", "二", "三", "四", "五", "六", "日"]

        day_text = "、".join(day_names[day] for day in sorted(days))

        parts.append(f"{month}月每週{day_text}暫停營業")

    # 5. 特定星期營業時間
    for day, hours in sorted(parsed["day_hours"].items()):
        day_names = ["一", "二", "三", "四", "五", "六", "日"]

        parts.append(f"週{day_names[day]}{format_hours(hours)}")

    # 6. 假日營業時間
    if parsed["holiday_hours"] is not None:
        parts.append(f"假日{format_hours(parsed['holiday_hours'])}")

    return "。".join(parts)


def build_official_note_preview(result):
    """根據官方公告建立 Official note 的公告分類預覽。"""

    if "official_note" not in result:
        return None

    official_note = result["official_note"]

    if not isinstance(official_note, str):
        return None

    parsed = parse_special_hours(official_note)

    if parsed["unknown"]:
        return None

    parts = []

    # 1. 特定日期公休
    special_dates = sorted(parsed["special_dates"])

    if special_dates:
        date_text = "、".join(f"{month}/{day}" for month, day in special_dates)
        parts.append(f"{date_text}暫停營業")

    # 2. 日期區間公休
    date_ranges = sorted(set(parsed["date_ranges"]))

    for (start_month, start_day), (end_month, end_day) in date_ranges:
        parts.append(f"{start_month}/{start_day}-{end_month}/{end_day}暫停營業")

    # 3. 午餐、晚餐部分時段公休
    partial_closures = sorted(parsed["partial_closures"])

    for month, day, period in partial_closures:
        parts.append(f"{month}/{day}{period}暫停營業")

    return "。".join(parts)


def _current_week(excel):
    s = parse_excel_schedule(excel["opening_hours"])
    k = parse_special_hours(excel.get("special_hours") or "")
    if s is None or k["unknown"]:
        return None, k
    week = [s["weekday"]] * 5 + [s["saturday"], s["sunday"]]
    for i in range(7):
        if i in k["closed_days"] or (i >= 5 and k["weekend_closed"]):
            week[i] = ()
        elif i in k["day_hours"]:
            week[i] = k["day_hours"][i]
        elif i >= 5 and k["holiday_hours"]:
            week[i] = k["holiday_hours"]
    return week, k


def compare_hours(excel, official):
    """回報日別、每週與月別、一般假日、國定假日、季節性差異。"""
    try:
        _, week, spec = _resolve(official)
    except ValueError:
        return None
    old, k = _current_week(excel)
    seasonal = normalize_seasonal_hours(excel.get("seasonal_hours"))
    if old is None or seasonal is None:
        return None
    differences = []
    for i, (before, after) in enumerate(zip(old, week)):
        if before is not None and after is not None and before != after:
            label = TIMES[max(0, i - 4)] + "_hours"
            if label not in differences:
                differences.append(label)
    if k["closed_days"] != spec["closed_days"]:
        differences.append("special_hours")
    if k["holiday_closed"] != spec["holiday_closed"]:
        differences.append("holiday_closure")
    if k["national_holiday_closed"] != spec["national_holiday_closed"]:
        differences.append("national_holiday_closure")
    if (
        k["monthly_closed_days"] != spec["monthly_closed_days"]
        and "special_hours" not in differences
    ):
        differences.append("special_hours")
    if seasonal != normalize_seasonal_hours(spec["seasonal_hours"]):
        differences.append("seasonal_hours")
    return differences


def _project(official, old):
    """針對同一套預計寫入的值比較，避免每次執行都產生假異動。"""
    validation = validate_official_data(official)
    if not validation["valid"]:
        raise ValueError("；".join(validation["errors"]))
    parsed, week, spec = _resolve(official)
    before, current = _current_week(old)
    base = parsed["weekday"]
    if any(str(old.get(k, "")).lstrip().startswith("=") for k in COLUMNS):
        raise ValueError("更新欄有公式，保留原值")
    old_q = normalize_seasonal_hours(old["seasonal_hours"])
    if old_q is None:
        raise ValueError("原季節資料無法解析")
    if before is None:
        raise ValueError("原時段代碼無法辨識")
    # 網站若有完整三欄但未指定週末時段，沿用該日已有的規則。
    for i in (5, 6):
        if week[i] is None:
            week[i] = before[i]
        if week[i] is None:
            raise ValueError("週末時段資料不完整")
    j = format_hours(base)
    if parse_hours(old["opening_hours"]) == base:
        j = old["opening_hours"]
    k = _weekly_text(base, week, spec)
    prior = old["special_hours"]
    if (
        parse_special_hours(k) == current
        and not re.search(r"\d[。.]($|每?週)", prior)
        and not current["monthly_closed_days"]
    ):
        k = prior
    p = _note_text(spec, week)
    prior = old["official_note"]
    # 同一組日期順序不同則保留原句。混合餐期或簡寫的區間需展開，供現有網站讀取。
    if normalize_note(prior).replace("周", "週") == normalize_note(p).replace("周", "週") or (
        not spec["partial_closures"]
        and not spec["date_ranges"]
        and p
        and parse_special_hours(prior) == parse_special_hours(p)
    ):
        p = prior
    q = build_seasonal_hours_preview({"official_note": official["note"]})
    if old_q == normalize_seasonal_hours(q):
        q = old["seasonal_hours"]
    elif q == "[]":
        q = ""
    if q is None or max(len(j), len(k)) > 500 or len(p) > 2000 or len(q) > 2000:
        raise ValueError("超出網站欄位限制")
    return dict(opening_hours=j, special_hours=k, official_note=p, seasonal_hours=q)


def build_seasonal_hours_preview(result):
    """根據官方公告建立 Seasonal hours 的 Excel 更新預覽。"""

    official_note = result.get("official_note")

    # 官方公告缺少或不是文字，不能視為空公告
    if not isinstance(official_note, str):
        return None

    parsed = parse_special_hours(official_note)

    # 有無法辨識的公告，本次自動略過
    if parsed["unknown"]:
        return None

    seasonal_hours = parsed["seasonal_hours"]

    # 轉成 Excel 使用的 JSON 資料格式
    normalized = normalize_seasonal_hours(seasonal_hours)

    if normalized is None:
        return None

    excel_data = []

    for season, weekdays, hours in normalized:
        excel_data.append(
            {
                "season": season,
                "weekdays": (list(weekdays) if weekdays is not None else None),
                "hours": list(hours),
            }
        )

    return json.dumps(
        excel_data,
        ensure_ascii=False,
    )


def same_special_closure(excel_special, official_note):
    """
    比較 Excel 與官方公告中的特殊公休規則。

    只有雙方都包含可辨識的公休規則時，
    才比較兩者是否描述相同的公休。
    """

    excel_result = parse_special_hours(excel_special)
    official_result = parse_special_hours(official_note)

    # 有任何一方無法解析，就自動保留原值
    if excel_result["unknown"] or official_result["unknown"]:
        return False

    def has_closure(data):
        """判斷解析結果是否真的包含公休規則。"""
        return bool(
            data["closed_days"]
            or data["holiday_closed"]
            or data["special_dates"]
            or data["date_ranges"]
            or data["monthly_closed_days"]
            or data["partial_closures"]
        )

    # 至少有一方沒有公休規則，就不能視為公休語意相同
    if not has_closure(excel_result):
        return False

    if not has_closure(official_result):
        return False

    # 將每月公休轉成可比較的固定格式
    def normalize_monthly_closed_days(data):
        return tuple(
            sorted(
                (
                    month,
                    tuple(sorted(days)),
                )
                for month, days in data.items()
            )
        )

    # 日期區間排序，避免公告順序不同造成誤判
    def normalize_date_ranges(data):
        return tuple(sorted(data))

    return (
        all(
            excel_result[f] == official_result[f]
            for f in ("closed_days", "weekend_closed", "national_holiday_closed")
        )
        and excel_result["holiday_closed"] == official_result["holiday_closed"]
        and normalize_monthly_closed_days(excel_result["monthly_closed_days"])
        == normalize_monthly_closed_days(official_result["monthly_closed_days"])
        and excel_result["special_dates"] == official_result["special_dates"]
        and normalize_date_ranges(excel_result["date_ranges"])
        == normalize_date_ranges(official_result["date_ranges"])
        and excel_result["partial_closures"] == official_result["partial_closures"]
    )


def _key(name, location):
    return normalize_name(name), str(location or "").strip()


def _eligible(official):
    for item in official:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        area = str(item.get("area") or "").strip()
        if not name or area not in LOCATION_MAPPING:
            continue
        if name in NON_FOOD_NAMES or name in EXCLUDED_OFFICIAL_NAMES:
            continue
        yield _key(NAME_MAPPING.get(name, name), LOCATION_MAPPING[area]), item


def _scope_error(official, existing):
    """同區可辨識的店名不足原來七成，或公告大規模消失，這輪不發布。"""
    keys = list(_eligible(official))
    known = {(normalize_name(s["name"]), s["location"]) for s in existing if s["location"] in AREAS}
    received = {k for k, _ in keys}
    if not known or not received:
        return "比對範圍內沒有資料"
    for group in sorted(AREAS):
        ref = {k for k in known if k[1] == group}
        if ref and len(received & ref) * 10 < 7 * len(ref):
            return f"{group} 對應率不足 70%"
    prior = sum(
        bool(s.get("official_note") or s.get("special_hours") or s.get("seasonal_hours"))
        for s in existing
        if s["location"] in AREAS
    )
    notes = sum(bool(str(i.get("note") or "").strip()) for k, i in keys if k in known)
    if prior >= 8 and notes * 4 < prior:
        return "整批公告異常缺漏"
    return ""


def compare_restaurants(official, existing):
    """保留既有 status 介面。needs_review 是舊程式碼，處置為自動保留、下輪重試。"""
    index, ids, counts = defaultdict(list), defaultdict(int), defaultdict(int)
    for r in existing:
        index[_key(r["name"], r["location"])].append(r)
        if r.get("restaurant_id"):
            ids[str(r["restaurant_id"]).strip()] += 1
    candidates = list(_eligible(official))
    for key, item in candidates:
        counts[key] += 1
    results = []
    for key, store in candidates:
        sch = store.get("schedule")
        schedule = sch if isinstance(sch, dict) else {}
        result = {
            "source": "official",
            "name": str(store["name"]).strip(),
            "official_location": store["area"],
            "excel_location": key[1],
            "building": store.get("building", ""),
            "phone": store.get("phone", ""),
            "official_schedule": schedule,
            "official_note": store.get("note"),
            "changed_fields": "",
            "validation_errors": [],
            **{field: schedule.get(field, "") for field in TIMES},
        }
        matches = index.get(key, [])
        if counts[key] != 1 or len(matches) > 1:
            result.update(status="needs_review", validation_errors=["店名與地點無法唯一對應"])
        elif not matches:
            result.update(status="new_official_candidate", validation_errors=["新店不猜填其他欄位"])
        else:
            old = {k: "" for k in COLUMNS}
            old.update(matches[0])
            result.update({"excel_" + k: old[k] for k in COLUMNS})
            result.update(
                excel_name=old["name"],
                excel_restaurant_id=str(old.get("restaurant_id") or "").strip(),
            )
            try:
                rid = result["excel_restaurant_id"]
                if rid and ids[rid] != 1:
                    raise ValueError("重複 RestaurantID")
                target = _project(store, old)
                diff = [f for f in COLUMNS if old[f] != target[f]]
                labels = compare_hours(old, store) or []
                result["target"] = target
                result["changed_fields"] = ", ".join(dict.fromkeys(labels + diff)) if diff else ""
                result["status"] = "changed_candidate" if diff else "matched"
            except (ValueError, TypeError, OverflowError) as exc:
                result.update(status="needs_review", validation_errors=[str(exc)])
        results.append(result)
    for key, items in index.items():
        if key[1] not in AREAS or key in counts:
            continue
        for old in items:
            results.append(
                {
                    "source": "excel",
                    "name": old["name"],
                    "excel_location": key[1],
                    "status": "not_found_candidate",
                    "excel_restaurant_id": old.get("restaurant_id", ""),
                    "validation_errors": ["本次未列出，不據此認定歇業"],
                    **{"excel_" + k: old.get(k, "") for k in COLUMNS},
                }
            )
    return results


def should_auto_update(results):
    return any(r["status"] == "changed_candidate" for r in results)


def _preview_fields(result):
    """先驗證全部資料。無法完整產生四欄時不交付部分結果。"""
    if result.get("validation_errors") or result.get("status") not in {
        "matched",
        "changed_candidate",
    }:
        return None
    hours = build_opening_hours_preview(result)
    if hours is None:
        return None
    weekly = build_special_hours_preview(result)
    dates = build_official_note_preview(result)
    seasons = build_seasonal_hours_preview(result)
    if any(v is None for v in (weekly, dates, seasons)):
        return None
    return {
        "opening_hours": hours,
        "special_hours": weekly,
        "official_note": dates,
        "seasonal_hours": seasons,
    }


def build_update_preview(results):
    """保留原來的預覽介面。直接比對名單產生的結果附帶經核對的 Excel 值。"""
    previews = []
    for r in results:
        if r.get("status") != "changed_candidate":
            continue
        rid = r.get("excel_restaurant_id")
        name = r.get("excel_name") or r.get("name", "")
        location = str(r.get("excel_location") or "").strip()
        verified = r.get("target") is not None and bool(r.get("excel_name")) and location in AREAS
        item = {"status": "needs_review", "name": name}
        if not str(rid or "").strip() and not verified:
            item["reason"] = "缺少 Excel restaurant_id"
            previews.append(item)
            continue
        item["restaurant_id"] = rid
        if r.get("validation_errors"):
            item["reason"] = "官方資料驗證失敗"
        else:
            fields = _preview_fields(r)
            if fields is None:
                item["reason"] = "官方資料無法完整建立更新預覽"
            elif verified:
                # 寫回目標在比對階段已算出。月別規則留在 P，避免被前端當成全年公休。
                item.update(
                    status="ready",
                    location=location,
                    before={k: r.get("excel_" + k, "") for k in COLUMNS},
                    **r["target"],
                )
            else:
                item.update(status="ready", **fields)
        previews.append(item)
    return previews


def _csv_value(value):
    if isinstance(value, (list, tuple)):
        value = "；".join(map(str, value))
    s = "" if value is None else str(value)
    if s.lstrip().startswith(("=", "+", "-", "@")) or s.startswith(("\t", "\r", "\n")):
        return "'" + s
    return s


@contextmanager
def _new_report():
    """同一時間產生多份報表時依序編號，以獨占建立避免並行覆寫。"""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stem = f"nthu_comparison_{now_tw():%Y%m%d_%H%M%S_%f}"
    for serial in count():
        suffix = f"_{serial:03d}" if serial else ""
        path = REPORT_DIR / f"{stem}{suffix}.csv"
        try:
            stream = path.open("x", newline="", encoding="utf-8-sig")
        except FileExistsError:
            continue
        with stream:
            yield path, stream
        return


def save_report(results, *, dry_run=True, blocked=""):
    """CSV 保留原欄位，附上識別碼、實際寫入值與自動決策。"""
    headers = [
        "status",
        "source",
        "name",
        "official_location",
        "excel_location",
        "building",
        "weekday",
        "saturday",
        "sunday",
        "official_note",
        "phone",
        "excel_opening_hours",
        "excel_special_hours",
        "excel_official_note",
        "excel_seasonal_hours",
        "preview_status",
        "preview_weekday",
        "preview_saturday",
        "preview_sunday",
        "preview_official_note",
        "preview_special_hours",
        "preview_seasonal_hours",
        "changed_fields",
        "validation_errors",
        "excel_restaurant_id",
        "excel_name",
        "preview_opening_hours",
    ]
    headers += ["automatic_action"]
    with _new_report() as (path, fp):
        writer = csv.DictWriter(fp, fieldnames=headers)
        writer.writeheader()
        for result in results:
            row = {k: result.get(k, "") for k in headers if not k.startswith("preview_")}
            status = row["status"]
            row["preview_status"] = "無法自動更新"
            data = _preview_fields(result)
            reason = blocked or result.get("_block_reason")
            if reason:
                row["automatic_action"] = "整批保留，" + reason
            elif data is None:
                row["automatic_action"] = {
                    "new_official_candidate": "略過新店",
                    "not_found_candidate": "保留原店",
                }.get(status, "保留原值，下輪重試")
            else:
                hours = data["opening_hours"]
                target = result.get("target") or {**data, "opening_hours": hours["weekday"]}
                row.update({"preview_" + key: hours[key] for key in TIMES})
                row.update({"preview_" + key: target[key] for key in COLUMNS})
                row["preview_status"] = "可預覽"
                row["automatic_action"] = (
                    "相符"
                    if status == "matched"
                    else ("預覽變更" if result.get("_dry_run", dry_run) else "預定寫入")
                )
            writer.writerow({k: _csv_value(v) for k, v in row.items()})
    return path


def backup_excel(excel_path):
    """更新 Excel 前建立帶有時間戳記的備份檔。"""
    excel_path = Path(excel_path)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    backup_path = excel_path.with_name(f"{excel_path.stem}_backup_{timestamp}{excel_path.suffix}")
    backup_created = False

    try:
        with open(excel_path, "rb") as source:
            with open(backup_path, "xb") as destination:
                backup_created = True
                shutil.copyfileobj(source, destination)

    except Exception:
        if backup_created:
            try:
                backup_path.unlink()
            except OSError:
                pass

        raise

    return backup_path


def _check_lock(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("找不到實體檔案 data/food.xlsx，請保留原目錄")
    if any(path.with_name(s).exists() for s in ("~$" + path.name, ".~lock." + path.name + "#")):
        raise PermissionError("Excel 或 LibreOffice 正在使用名單，這輪保留原檔")
    if not os.access(path, os.W_OK) or not path.stat().st_mode & 0o222:
        raise PermissionError("food.xlsx 為唯讀或沒有修改權限")
    with path.open("r+b"):
        pass


@contextmanager
def _temporary_file(path):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".food-", suffix=".xlsx", delete=False
    ) as f:
        temp = Path(f.name)
    try:
        yield temp
    finally:
        temp.unlink(missing_ok=True)


def _check_sheet(content, sheet_path):
    with zipfile.ZipFile(BytesIO(content)) as z:
        doc = parseString(z.read(sheet_path), forbid_dtd=True)
    if doc.getElementsByTagNameNS("*", "sheetProtection"):
        doc.unlink()
        raise PermissionError("來源工作表設有保護，未變更保護設定")
    return doc


def check_write_access(excel_path):
    path = Path(excel_path)
    _check_lock(path)
    content = path.read_bytes()
    sheet_path, _, _ = _read_book(content)
    _check_sheet(content, sheet_path).unlink()
    with _temporary_file(path) as a, _temporary_file(path) as b:
        a.write_bytes(b"write test")
        os.replace(a, b)
        if b.read_bytes() != b"write test":
            raise OSError("無法驗證同目錄暫存檔")
    if REPORT_DIR.exists():
        with tempfile.NamedTemporaryFile(dir=REPORT_DIR, suffix=".tmp") as sample:
            sample.write(b"test")
    else:
        with tempfile.TemporaryDirectory(dir=REPORT_DIR.parent) as directory:
            (Path(directory) / "check.tmp").write_bytes(b"test")
    print("權限測試通過。可在本機修改檔案、替換暫存檔及建立報表。名單沒有變動。")


def _write_values(preview, store):
    """將公開函式的日別預覽轉成純文字。名單同步時已用 _project 換算。"""
    fields = {k: preview[k] for k in COLUMNS}
    if isinstance(fields["opening_hours"], dict):
        times = fields["opening_hours"]
        raw = "。".join(x for x in (fields["special_hours"], fields["official_note"]) if x)
        if fields["seasonal_hours"]:
            seasons = normalize_seasonal_hours(fields["seasonal_hours"])
            if seasons is None:
                raise ValueError("季節時段資料格式錯誤")
        spec = parse_special_hours(raw)
        if spec["unknown"]:
            raise ValueError("預覽資料無法完整解析")
        parsed, week, spec = _resolve({"schedule": times, "note": raw})
        for d in (5, 6):
            if week[d] is None:
                week[d] = _current_week(store)[0][d]
        fields.update(
            opening_hours=format_hours(parsed["weekday"]),
            special_hours=_weekly_text(parsed["weekday"], week, spec),
            official_note=_note_text(spec, week),
        )
    return fields


def _legacy_season_map(text):
    """只供舊版依 ID 直接寫入的資料介面。網站同步一律要求既有的季節陣列。"""
    try:
        values = json.loads(text)
    except (ValueError, TypeError):
        return False
    return (
        isinstance(values, dict)
        and bool(values)
        and set(values) <= {"winter", "summer"}
        and all(isinstance(v, str) and parse_hours(v) is not None for v in values.values())
    )


def _plan(previews, indexes, rows):
    """允許以已驗證的 ID 比對。缺 ID 時只採用已核對且在校內唯一的店名與地點。"""
    ready = [p for p in previews if p.get("status") == "ready"]
    if not ready:
        return {}
    records = _records(indexes, rows)
    _check_ids(records, require_id=any("location" not in p for p in ready))
    by_id = {row["restaurant_id"]: row for row in records if row["restaurant_id"]}
    by_key = defaultdict(list)
    for row in records:
        by_key[_key(row["name"], row["location"])].append(row)
    changes, touched = {}, set()
    for p in ready:
        missing = {"restaurant_id", "name", *COLUMNS} - p.keys()
        if missing:
            raise ValueError(f"更新預覽缺少必要欄位：{sorted(missing)}")
        rid = str(p["restaurant_id"] or "").strip()
        name = str(p["name"] or "").strip()
        loc = str(p.get("location") or "").strip()
        key = _key(name, loc)
        if rid:
            if rid not in by_id:
                raise ValueError(f"Excel 找不到 RestaurantID 對應的餐廳：{rid}")
            row = by_id[rid]
        else:
            if loc not in AREAS or len(by_key[key]) != 1 or "before" not in p:
                raise ValueError("缺少 RestaurantID，更新預覽的名稱與地點無法唯一對應")
            row = by_key[key][0]
        if row["restaurant_id"] != rid:
            raise ValueError("更新預覽與 Excel 的 RestaurantID 不一致")
        if not name or normalize_name(row["name"]) != normalize_name(name):
            raise ValueError(f"RestaurantID {rid} 餐廳名稱不符")
        if loc and (row["location"] != loc or loc not in AREAS or len(by_key[key]) != 1):
            raise ValueError("餐廳地點不一致或店名無法唯一對應")
        rn = row["row"]
        if rn in touched:
            raise ValueError(f"更新預覽出現重複 RestaurantID：{rid}")
        touched.add(rn)
        fields = _write_values(p, row)
        for field, title in COLUMNS.items():
            before = row[field]
            if "before" in p and p["before"][field] != before:
                raise ValueError("比對後 Excel 原始資料已改變")
            after = fields[field]
            if not isinstance(after, str) or unicodedata.normalize(
                "NFKC", after
            ).lstrip().startswith(("=", "+", "-", "@")):
                raise ValueError("更新資料必須是安全的純文字")
            if len(after) > (500 if field in ("opening_hours", "special_hours") else 2000):
                raise ValueError("更新資料過長")
            if field == "opening_hours" and after and parse_excel_schedule(after) is None:
                raise ValueError("一般營業時間無法保存")
            if (
                field == "seasonal_hours"
                and normalize_seasonal_hours(after) is None
                and not (rid and not loc and "before" not in p and _legacy_season_map(after))
            ):
                raise ValueError("季節時段無法保存")
            if before != after:
                changes[(rn, indexes[title] + 1)] = after or None
    return changes


def _patch_sheet(doc, changes):
    """只替換目標儲存格的文字。不重建其餘工作表、註解、樣式、座標或識別碼。"""
    rows = {int(row.getAttribute("r")): row for row in doc.getElementsByTagNameNS("*", "row")}
    ns = doc.documentElement.namespaceURI
    for (rn, cn), value in changes.items():
        row = rows[rn]
        ref = f"{get_column_letter(cn)}{rn}"
        cells = [
            el for el in row.childNodes if el.nodeType == el.ELEMENT_NODE and el.localName == "c"
        ]
        c = next((el for el in cells if el.getAttribute("r") == ref), None)
        if c is None:
            c = doc.createElementNS(ns, "c")
            c.setAttribute("r", ref)
            following = next(
                (
                    el
                    for el in cells
                    if column_index_from_string(re.sub("[0-9]+$", "", el.getAttribute("r"))) > cn
                ),
                None,
            )
            row.insertBefore(c, following)
        for child in list(c.childNodes):
            if child.nodeType == child.ELEMENT_NODE:
                if child.localName not in {"is", "v"}:
                    raise ValueError(f"{ref} 有公式或特殊內容，停止寫入")
                c.removeChild(child)
        if value is None:
            c.setAttribute("t", "n")
        else:
            c.setAttribute("t", "inlineStr")
            inline = doc.createElementNS(ns, "is")
            text = doc.createElementNS(ns, "t")
            text.appendChild(doc.createTextNode(value))
            inline.appendChild(text)
            c.appendChild(inline)
    return doc.toxml(encoding="utf-8")


def _stage(content, path, sheet_path, rows, changes):
    doc = _check_sheet(content, sheet_path)
    try:
        xml = _patch_sheet(doc, changes)
    finally:
        doc.unlink()
    # 先用原有寫入程式庫試寫並驗證各目標值，最終只替換原壓縮檔的目標儲存格。
    # 因此其他工作表、樣式與 Excel 原有的擴充資料不會被重新產生。
    book = openpyxl.load_workbook(BytesIO(content))
    try:
        sheet = book.worksheets[0]
        for (r, c), value in changes.items():
            sheet.cell(r, c).value = value
        book.save(path)
    finally:
        book.close()
    _, _, trial = _read_book(path.read_bytes())
    if any(trial[r - 1][c - 1] != v for (r, c), v in changes.items()):
        raise ValueError("試寫結果與更新計畫不符")
    with zipfile.ZipFile(BytesIO(content)) as src, zipfile.ZipFile(path, "w") as dst:
        dst.comment = src.comment
        for info in src.infolist():
            dst.writestr(info, xml if info.filename == sheet_path else src.read(info))
    # 檢查封裝及每一個儲存格，連未參與更新的 80 筆也要一致。
    data = path.read_bytes()
    with zipfile.ZipFile(BytesIO(data)) as z:
        if z.testzip() is not None:
            raise ValueError("暫存檔驗證失敗")
    _, _, saved = _read_book(data)
    expected = list(rows)
    for (r, c), value in changes.items():
        row = list(expected[r - 1])
        row[c - 1] = value
        expected[r - 1] = tuple(row)
    if expected != saved:
        raise ValueError("回讀檢查失敗，原檔未動")
    if len(data) > 5 * 1024 * 1024:
        raise ValueError("輸出超過網站支援的 5 MiB")
    return data


class UpdateBatch(list):
    """同一次比對取得的預覽、官網快照及 Excel 備份，供寫入前後交叉檢查。"""

    def __init__(self, ready, catalog, official, backup):
        super().__init__(ready)
        self.original = getattr(catalog, "data", None)
        self.official = official
        self.backup = backup


def write_update_preview(previews, excel_path, *, original=None, official=None):
    """只寫 ready 項目。明確檢查檔案版本，避免覆蓋其他人剛寫入的資料。"""
    if not any(p.get("status") == "ready" for p in previews):
        return 0
    path = Path(excel_path)
    if isinstance(previews, UpdateBatch):
        original, official = previews.original, previews.official
    content = original if original is not None else path.read_bytes()
    sheet_path, indexes, rows = _read_book(content)
    changes = _plan(previews, indexes, rows)
    if not changes:
        return 0
    _check_lock(path)
    if path.read_bytes() != content:
        raise RuntimeError("其他程式已修改 Excel，取消本次更新")
    with _temporary_file(path) as temp:
        data = _stage(content, temp, sheet_path, rows, changes)
        if official is not None:
            _, ix, resaved = _read_book(data)
            second = compare_restaurants(official, _records(ix, resaved))
            if should_auto_update(second):
                raise ValueError("相同來源再次比對仍有差異，本輪不替換原檔")
            matched = {
                _key(s.get("excel_name", ""), s["excel_location"])
                for s in second
                if s["status"] == "matched"
            }
            if any(
                _key(p["name"], p["location"]) not in matched
                for p in previews
                if p.get("location") and p["status"] == "ready"
            ):
                raise ValueError("回讀後無法對應原餐廳，本輪不替換原檔")
        _check_lock(path)
        if path.read_bytes() != content:
            raise RuntimeError("其他程式已修改 Excel，取消本次更新")
        shutil.copymode(path, temp)
        backup = previews.backup if isinstance(previews, UpdateBatch) else backup_excel(path)
        if Path(backup).read_bytes() != content or path.read_bytes() != content:
            raise RuntimeError("備份與原檔不符，取消本次更新")
        os.replace(temp, path)
    return len({rn for rn, cn in changes})


def main(dry_run=False):
    """既有 Python 入口。命令列預設只預覽，必須明確加 --apply 才寫入。"""
    official = get_official_restaurants()
    existing = get_excel_restaurants()
    invalid = defaultdict(list)
    for key, store in _eligible(official):
        check = validate_official_data(store)
        if not check["valid"]:
            invalid[key].extend(check["errors"])
    results = compare_restaurants(official, existing)
    for item in results:
        name = item.get("excel_name") or NAME_MAPPING.get(item.get("name"), item.get("name"))
        key = _key(name, item.get("excel_location"))
        if key in invalid:
            item["status"] = "needs_review"
            item["validation_errors"] = list(dict.fromkeys(invalid[key]))
        if item.get("validation_errors") and item.get("status") == "changed_candidate":
            item["status"] = "needs_review"
    stats = defaultdict(int)
    for item in results:
        stats[item["status"]] += 1
    previews = build_update_preview(results) if should_auto_update(results) else []
    ready = [p for p in previews if p.get("status") == "ready"]
    count = len(ready)
    same = stats["matched"]
    skipped = stats["needs_review"] + len(previews) - count
    new = stats["new_official_candidate"]
    missing = stats["not_found_candidate"]
    blocked = ""
    changed_cells = None
    if isinstance(existing, ExcelCatalog):
        blocked = _scope_error(official, existing)
        if not blocked and skipped > same + count:
            blocked = "無法解析或唯一配對的店家超過半數"
        if not blocked:
            changed_cells = _plan(ready, existing.headers, existing.rows)
            if len({r for r, c in changed_cells}) != count:
                blocked = "可寫入筆數與預覽筆數不同"
    print(
        f"來源 {len(official)} 筆，名單 {len(existing)} 筆，納入校內比對 {sum(s.get('location') in AREAS for s in existing)} 筆。"
    )
    print(f"相符 {same}，可更新 {count}，自動保留 {skipped}，新店略過 {new}，本次未列 {missing}。")
    if changed_cells is not None:
        for title in COLUMNS.values():
            print(
                f"  {title}  {sum(c == existing.headers[title] + 1 for r, c in changed_cells)} 格"
            )
    for item in results:
        item["_dry_run"] = dry_run
        if blocked:
            item["_block_reason"] = blocked
    report = save_report(results)
    print("比對報表 " + str(report))
    if blocked:
        raise ValueError(blocked + "，本輪未發布")
    cell_count = f"、{len(changed_cells)} 格" if changed_cells is not None else ""
    if not ready:
        message = "目前沒有可更新的資料。"
    elif dry_run:
        message = f"預覽模式：不會修改 Excel。預計更新 {count} 家{cell_count}。"
    else:
        if isinstance(existing, ExcelCatalog):
            _check_lock(EXCEL_PATH)
            if EXCEL_PATH.read_bytes() != existing.data:
                raise RuntimeError("比對後原檔有變動，保留新版")
            sheet_path, _, _ = _read_book(existing.data)
            _check_sheet(existing.data, sheet_path).unlink()
        backup = backup_excel(EXCEL_PATH)
        print(f"Excel 備份完成：{backup}")
        written = write_update_preview(UpdateBatch(ready, existing, official, backup), EXCEL_PATH)
        message = f"Excel 成功更新：{written} 筆{cell_count}。"
    print(message)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fp:
            fp.write(
                f"### 清大餐廳資料比對\n\n{message}\n\n"
                f"相符 {same} 家，自動保留 {skipped} 筆，新店略過 {new} 筆，未列 {missing} 筆。\n\n"
                "是否已送回儲存庫請看最後的提交步驟。\n"
            )


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只輸出 CSV 預覽，預設模式")
    mode.add_argument("--apply", action="store_true", help="自動判斷及備份，通過驗證後寫入")
    mode.add_argument(
        "--check-write", action="store_true", help="只測試本機 Excel 及其資料夾的寫入權限"
    )
    args = parser.parse_args()
    try:
        if args.check_write:
            check_write_access(EXCEL_PATH)
        else:
            main(dry_run=not args.apply)
    except PermissionError as exc:
        print(
            f"存取失敗。請關閉 Excel 並檢查檔案、data 和 reports 的修改權限。{exc}", file=sys.stderr
        )
        return 2
    except (
        requests.RequestException,
        OSError,
        RuntimeError,
        ValueError,
        SyntaxError,
        zipfile.BadZipFile,
    ) as exc:
        print(
            "本輪失敗，排程將在下次執行時重新比對。", str(exc).replace("\n", " "), file=sys.stderr
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli())
