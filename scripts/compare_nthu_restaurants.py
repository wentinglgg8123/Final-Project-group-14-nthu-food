import ast
import csv
import re
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import openpyxl
import requests
import unicodedata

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
        if end <= start:
            end += 1440

        ranges.append((start, end))

    return tuple(sorted(ranges))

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

    labels = (
        r"週一至週五|平日|假日|週[一二三四五六日天]"
    )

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

        end = (
            matches[index + 1].start()
            if index + 1 < len(matches)
            else len(value)
        )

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

            days = (day_mapping[day],)

        hours = parse_hours(raw_hours)

        for day in days:
            if hours is None:
                invalid.add(day)
            else:
                parsed[day] = hours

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


def get_official_restaurants():
    """從清大官方網站取得餐廳資料。"""
    response = requests.get(
        URL,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=20,
    )
    response.raise_for_status()

    html = response.text

    start = html.find("const restaurantsData = [")

    if start == -1:
        raise ValueError("找不到 restaurantsData")

    start = html.find("[", start)

    # 找出 JavaScript 陣列的完整範圍
    depth = 0
    in_string = False
    quote = None
    escape = False
    end = -1

    for i in range(start, len(html)):
        char = html[i]

        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == quote:
                in_string = False
            continue

        if char in ("'", '"', "`"):
            in_string = True
            quote = char

        elif char == "[":
            depth += 1

        elif char == "]":
            depth -= 1

            if depth == 0:
                end = i + 1
                break

    if end == -1:
        raise ValueError("找不到 restaurantsData 的結尾")

    data_text = html[start:end]
    data = ast.literal_eval(data_text)

    restaurants = []

    for building in data:
        building_name = building.get("building", "")

        for restaurant in building.get("restaurants", []):
            restaurants.append({
                "building": building_name,
                **restaurant,
            })

    return restaurants



def get_excel_restaurants():
    """讀取 Excel 原有餐廳資料，不修改檔案。"""
    workbook = openpyxl.load_workbook(
        EXCEL_PATH,
        read_only=True,
        data_only=True,
    )

    try:
        worksheet = workbook[workbook.sheetnames[0]]

        headers = [
            cell.value
            for cell in worksheet[1]
        ]

        restaurants = []

        for row in worksheet.iter_rows(
            min_row=2,
            values_only=True,
        ):
            record = dict(zip(headers, row))

            name = record.get("Restaurant")

            if not name:
                continue

            restaurants.append({
                "name": str(name).strip(),
                "location": str(record.get("Location") or "").strip(),
                "opening_hours": record.get("Available time") or "",
                "special_hours": record.get("special available time") or "",
                "official_note": record.get("Official note") or "",
                "seasonal_hours": record.get("Seasonal hours") or "",
                "restaurant_id": record.get("RestaurantID") or "",
            })

        return restaurants

    finally:
        workbook.close()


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
            start_month, start_day, end_month, end_day = (
                range_match.groups()
            )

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

        # 有任何一段無法辨識，就交給人工確認
        return None

    return special_dates, date_ranges

def parse_weekdays(text):
    weekday_map = {
        "一": 0,
        "二": 1,
        "三": 2,
        "四": 3,
        "五": 4,
        "六": 5,
        "日": 6,
        "天": 6,
    }

    # 避免把「國定假日」中的「日」誤認成星期日
    text = text.replace("國定假日", "")

    # 統一「週」和「周」的寫法
    text = re.sub(r"[週周]", "", text)

    days = set()

    # 先處理星期範圍，例如六至日、一至五
    ranges = re.findall(
        r"([一二三四五六日天])至([一二三四五六日天])",
        text
    )

    for start, end in ranges:
        start_day = weekday_map[start]
        end_day = weekday_map[end]

        # 將範圍展開成星期編號
        days.update(
            (start_day + i) % 7
            for i in range((end_day - start_day) % 7 + 1)
        )

    # 移除已處理的範圍，避免重複解析
    remaining = re.sub(
        r"[一二三四五六日天]至[一二三四五六日天]",
        "",
        text
    )

    # 再處理獨立星期，例如一、三、五
    for day in re.findall(r"[一二三四五六日天]", remaining):
        days.add(weekday_map[day])

    return days

def parse_special_hours(value):
    """
    解析 Excel 或官方公告中的特殊營業時間。

    回傳：
    {
        "closed_days": set(),  # 固定公休日
        "day_hours": {},       # 特定星期的營業時間
        "holiday_closed": False,
        "unknown": False
    }

    星期編號：
    0=週一、1=週二、...、5=週六、6=週日
    """
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = re.sub(r"\s+", "", value)

    value = value.rstrip("。．.!！")

    weekday_map = {
        "一": 0,
        "二": 1,
        "三": 2,
        "四": 3,
        "五": 4,
        "六": 5,
        "日": 6,
        "天": 6,
    }

    result = {
        "closed_days": set(),
        "day_hours": {},
        "holiday_closed": False,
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
        seasonal_match = re.search(
            r"(寒暑假|暑假|寒假)"
            r"(.*?)"
            r"(?:營業時間|營業時段)?"
            r"(?:為|：|:)?"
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
            else:
                weekdays = None

            result["seasonal_hours"].append({
                "season": season,
                "weekdays": weekdays,
                "hours": (
                    seasonal_match.group(3),
                    seasonal_match.group(4),
                ),
            })

            continue

        # 指定日期或日期區間公休
        # 同時支援部分時段公休，例如 12/22午餐
        closure_match = re.fullmatch(
            r"(.+?)(暫停營業|公休)",
            part,
        )

        # 只有以日期開頭的公告才交給日期解析器
        if (
            closure_match
            and re.match(r"\d{1,2}/", closure_match.group(1))
        ):

            date_text = closure_match.group(1)
            suffix = closure_match.group(2)

            items = re.split(r"[、,，]", date_text)

            remaining_items = []

            for item in items:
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

                    result["partial_closures"].add(
                        (month, day, period)
                    )

                else:
                    remaining_items.append(item)

            if result["unknown"]:
                continue

            if remaining_items:
                remaining_part = (
                    "、".join(remaining_items) + suffix
                )

                date_result = parse_date_closures(
                    remaining_part
                )

                if date_result is None:
                    result["unknown"] = True
                else:
                    special_dates, date_ranges = date_result

                    result["special_dates"].update(
                        special_dates
                    )

                    result["date_ranges"].extend(
                        date_ranges
                    )

            continue

        # 情況零：假日營業時間
        match = re.fullmatch(
            r"假日(.+)",
            part,
        )

        if match:
            hours = parse_hours(match.group(1))

            if hours is not None:
                result["holiday_hours"] = hours
                continue

        # 單獨的國定假日公休
        if re.fullmatch(
            r"國定假日(?:公休|暫停營業)",
            part,
        ):
            result["holiday_closed"] = True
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

            days = parse_weekdays(days_text)
            result["closed_days"].update(days)

            if "國定假日" in part:
                result["holiday_closed"] = True

            continue

        # 情況二：特定星期有自己的營業時間
        match = re.fullmatch(
            r"(?:每)?週([一二三四五六日天])(.+)",
            part,
        )

        if match:
            day = weekday_map[match.group(1)]
            hours = parse_hours(match.group(2))

            if hours is not None:
                result["day_hours"][day] = hours
                continue

        # 每月固定星期公休
        monthly_match = re.fullmatch(
            r"(\d{1,2})月每[週周]([一二三四五六日天、,，]+)"
            r"(?:暫停營業|公休)",
            part,
        )

        if monthly_match:
            month = int(monthly_match.group(1))
            weekday_text = monthly_match.group(2)

            weekday_map = {
                "一": 0,
                "二": 1,
                "三": 2,
                "四": 3,
                "五": 4,
                "六": 5,
                "日": 6,
                "天": 6,
            }

            if not 1 <= month <= 12:
                result["unknown"] = True
                continue

            weekdays = {
                weekday_map[day]
                for day in re.findall(r"[一二三四五六日天]", weekday_text)
            }

            if not weekdays:
                result["unknown"] = True
                continue

            result["monthly_closed_days"].setdefault(
                month, set()
            ).update(weekdays)

            continue

        # 寒暑假期間正常營業，不屬於特殊公休或特殊營業時間
        if re.fullmatch(
            r"(?:寒暑假|寒假|暑假)(?:期間)?(?:正常|照常)營業",
            part,
        ):
            continue

        # 其他無法辨識的公告
        result["unknown"] = True

    return result

def same_weekly_closure(excel_special, official_note):
    """
    判斷 Excel 特殊營業時間與官方公告
    是否記載相同的固定星期公休。
    """

    excel_result = parse_special_hours(excel_special)
    official_result = parse_special_hours(official_note)

    # 只比較可以明確解析的固定公休
    if excel_result["unknown"] or official_result["unknown"]:
        return False

    # 必須至少有一個固定公休日
    if not excel_result["closed_days"]:
        return False

    return (
        excel_result["closed_days"]
        == official_result["closed_days"]
    )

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
                or any(type(day) is not int or day not in range(7)
                       for day in weekdays)
                or len(set(weekdays)) != len(weekdays)
            ):
                return None

            weekdays = tuple(sorted(weekdays))

        if not isinstance(hours, (list, tuple)) or len(hours) != 2:
            return None

        if any(not isinstance(time, str) for time in hours):
            return None

        result.append((
            season,
            weekdays,
            tuple(hours),
        ))

    # 排序後比較，避免公告或 Excel 的排列順序不同
    return tuple(sorted(
        result,
        key=lambda item: (
            item[0],
            item[1] if item[1] is not None else (),
            item[2],
        )
    ))

def compare_hours(excel, official):
    """
    比較 Excel 和官方網站的營業時間。

    比較項目：
    1. 星期一至星期日的營業時間
    2. 固定星期公休
    3. 特定星期營業時間
    4. 假日營業時間
    5. 國定假日公休
    6. 季節性營業時間

    回傳：
    - list：可以完成比對，回傳差異欄位
    - None：資料無法判斷，需要人工確認
    """

    # 解析 Excel 一般營業時間
    excel_hours = parse_excel_schedule(
        excel["opening_hours"]
    )

    if excel_hours is None:
        return None

    # 解析官方一般營業時間
    official_hours = {
        "weekday": None,
        "saturday": None,
        "sunday": None,
    }

    invalid_official_days = set()

    for day in ("weekday", "saturday", "sunday"):

        raw_hours = official["schedule"].get(day, "")

        if not str(raw_hours or "").strip():
            continue

        # 優先解析包含星期描述的官方格式
        result = parse_official_schedule(raw_hours)

        if result is not None:

            parsed_schedule, invalid_days = result

            invalid_official_days.update(invalid_days)

            for parsed_day, parsed_hours in parsed_schedule.items():

                if parsed_hours is None:
                    continue

                # 重複欄位若出現互相矛盾的資料，交由人工確認
                if (
                    official_hours[parsed_day] is not None
                    and official_hours[parsed_day] != parsed_hours
                ):
                    return None

                official_hours[parsed_day] = parsed_hours

            continue

        # 一般純時間格式
        parsed_hours = parse_hours(raw_hours)

        if parsed_hours is None:
            invalid_official_days.add(day)
            continue

        if (
            official_hours[day] is not None
            and official_hours[day] != parsed_hours
        ):
            return None

        official_hours[day] = parsed_hours

    # 解析雙方特殊營業時間
    excel_special = parse_special_hours(
        excel.get("special_hours", "")
    )

    official_special = parse_special_hours(
        official.get("note", "")
    )

    if excel_special["unknown"] or official_special["unknown"]:
        return None

    # 解析季節性營業時間
    excel_seasonal = normalize_seasonal_hours(
        excel.get("seasonal_hours", "")
    )

    official_seasonal = normalize_seasonal_hours(
        official_special["seasonal_hours"]
    )

    if excel_seasonal is None or official_seasonal is None:
        return None

    # 將星期一至星期日對應到一般營業時間欄位
    day_names = {
        0: "weekday",
        1: "weekday",
        2: "weekday",
        3: "weekday",
        4: "weekday",
        5: "saturday",
        6: "sunday",
    }

    def get_day_hours(schedule, special, day):
        """
        取得指定星期實際適用的營業時間。

        優先順序：
        1. 固定公休
        2. 特定星期營業時間
        3. 假日營業時間（週六、週日）
        4. 一般營業時間
        """

        if day in special["closed_days"]:
            return ()

        if day in special["day_hours"]:
            return special["day_hours"][day]

        if day in (5, 6) and special["holiday_hours"] is not None:
            return special["holiday_hours"]

        return schedule[day_names[day]]

    changed_fields = []

    # 比較星期一至星期日
    for day in range(7):

        excel_time = get_day_hours(
            excel_hours,
            excel_special,
            day,
        )

        official_time = get_day_hours(
            official_hours,
            official_special,
            day,
        )

        # 官方時間無法解析時，只有在該日已有明確特殊規則
        # 可以取代一般時間時，才允許繼續比對。
        official_day = day_names[day]

        has_special_override = (
            day in official_special["closed_days"]
            or day in official_special["day_hours"]
            or (
                day in (5, 6)
                and official_special["holiday_hours"] is not None
            )
        )

        if (
            official_day in invalid_official_days
            and not has_special_override
        ):
            return None

        # 雙方都沒有資料，跳過這一天
        if excel_time is None and official_time is None:
            continue

        # 只有一方有資料，代表另一方沒有提供這一天的營業時間
        # 不直接判定為差異，也不要求人工確認
        if excel_time is None or official_time is None:
            continue

        if excel_time != official_time:

            if day <= 4:
                field = "weekday_hours"
            elif day == 5:
                field = "saturday_hours"
            else:
                field = "sunday_hours"

            if field not in changed_fields:
                changed_fields.append(field)

    # 比較國定假日公休
    if (
        excel_special["holiday_closed"]
        != official_special["holiday_closed"]
    ):
        changed_fields.append("holiday_closure")

    # 比較季節性營業時間
    if excel_seasonal != official_seasonal:
        changed_fields.append("seasonal_hours")

    return changed_fields

def same_special_closure(excel_special, official_note):
    """
    比較 Excel 與官方公告中的特殊公休規則。

    只有雙方都包含可辨識的公休規則時，
    才比較兩者是否描述相同的公休。
    """

    excel_result = parse_special_hours(excel_special)
    official_result = parse_special_hours(official_note)

    # 有任何一方無法解析，就交給人工確認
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
        excel_result["closed_days"]
        == official_result["closed_days"]

        and excel_result["holiday_closed"]
        == official_result["holiday_closed"]

        and normalize_monthly_closed_days(
            excel_result["monthly_closed_days"]
        )
        == normalize_monthly_closed_days(
            official_result["monthly_closed_days"]
        )

        and excel_result["special_dates"]
        == official_result["special_dates"]

        and normalize_date_ranges(
            excel_result["date_ranges"]
        )
        == normalize_date_ranges(
            official_result["date_ranges"]
        )
        and excel_result["partial_closures"]
        == official_result["partial_closures"]
    )

def compare_restaurants(official, existing):
    """比對官方資料與 Excel 資料。"""
    existing_by_key = defaultdict(list)
    official_by_key = defaultdict(list)

    for restaurant in existing:
        key = (
            normalize_name(restaurant["name"]),
            restaurant["location"],
        )
        existing_by_key[key].append(restaurant)

    results = []

    # 記錄被排除的官方資料，方便檢查
    excluded_non_food = []
    excluded_location = []

    # 先統計官方資料中各店名與地點的出現次數
    official_counts = defaultdict(int)

    for restaurant in official:
        name = restaurant.get("name", "").strip()

        if name in NON_FOOD_NAMES:
            continue

        match_name = NAME_MAPPING.get(name, name)
        official_location = restaurant.get("area", "").strip()
        mapped_location = LOCATION_MAPPING.get(official_location)

        if mapped_location not in {"小吃部", "風雲樓", "水木"}:
            continue

        key = (
            normalize_name(match_name),
            mapped_location,
        )

        official_counts[key] += 1

    # 先比對官方資料
    for restaurant in official:
        name = restaurant.get("name", "").strip()

        if name in NON_FOOD_NAMES:
            excluded_non_food.append(name)
            continue

        if name in EXCLUDED_OFFICIAL_NAMES:
            continue

        official_location = restaurant.get("area", "").strip()

        # 將官方店名轉換成 Excel 使用的店名
        match_name = NAME_MAPPING.get(name, name)

        mapped_location = LOCATION_MAPPING.get(official_location)

        # 只比對小吃部、風雲樓、水木
        if mapped_location not in {"小吃部", "風雲樓", "水木"}:
            excluded_location.append({
                "name": name,
                "area": official_location,
            })
            continue

        result = {
            "status": "",
            "source": "official",
            "name": name,
            "official_location": official_location,
            "excel_location": mapped_location or "",
            "building": restaurant.get("building", ""),
            "weekday": restaurant.get("schedule", {}).get("weekday", ""),
            "saturday": restaurant.get("schedule", {}).get("saturday", ""),
            "sunday": restaurant.get("schedule", {}).get("sunday", ""),
            "official_note": restaurant.get("note", ""),
            "phone": restaurant.get("phone", ""),
        }

        key = (
            normalize_name(match_name),
            mapped_location,
        )
        official_by_key[key].append(result)
        matches = existing_by_key.get(key, [])

        if official_counts[key] > 1:
            result["status"] = "needs_review"

        elif len(matches) > 1:
            result["status"] = "needs_review"

        elif len(matches) == 1:
            excel_restaurant = matches[0]

            changed_fields = []

            # 比較公告
            excel_note = normalize_note(
                excel_restaurant.get("official_note")
            )

            official_note = normalize_note(
                result.get("official_note")
            )

            # 檢查 Excel special_hours 和官方公告
            # 是否只是用不同文字描述相同的固定公休
            same_closure = same_special_closure(
                excel_restaurant.get("special_hours", ""),
                result.get("official_note", ""),
            )

            if excel_note != official_note and not same_closure:
                changed_fields.append("official_note")

            # 比較營業時間
            hour_changes = compare_hours(
                excel_restaurant,
                restaurant,
            )

            if hour_changes is None:
                result["status"] = "needs_review"

            else:
                changed_fields.extend(hour_changes)

                if changed_fields:
                    result["status"] = "changed_candidate"
                else:
                    result["status"] = "matched"

            result["changed_fields"] = ", ".join(changed_fields)

        else:
            result["status"] = "new_official_candidate"

        results.append(result)

    # 找出 Excel 有，但官方名單沒有的店家
    for key, restaurants in existing_by_key.items():
        name, location = key

        # 只檢查目前已建立對應規則的校內地點
        if location not in {"小吃部", "水木", "風雲樓"}:
            continue

        official_matches = official_by_key.get(key, [])

        if not official_matches:
            for restaurant in restaurants:
                results.append({
                    "status": "not_found_candidate",
                    "source": "excel",
                    "name": restaurant["name"],
                    "official_location": "",
                    "excel_location": location,
                    "building": "",
                    "weekday": "",
                    "saturday": "",
                    "sunday": "",
                    "official_note": "",
                    "phone": "",
                    "changed_fields": "",
                })
            
    print("\n【官方資料排除統計】")
    print(f"非餐飲店家：{len(excluded_non_food)} 筆")
    print(f"未納入地點：{len(excluded_location)} 筆")

    print(f"\n實際比對：{len(official_by_key)} 個店名與地點組合")
    print(
        "官方比對結果："
        f"{sum(len(items) for items in official_by_key.values())} 筆"
    )

    return results


def save_report(results):
    """輸出 CSV 報告，不修改 food.xlsx。"""
    REPORT_DIR.mkdir(exist_ok=True)

    filename = (
        f"nthu_comparison_"
        f"{datetime.now():%Y%m%d_%H%M%S}.csv"
    )

    report_path = REPORT_DIR / filename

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
        "changed_fields",
    ]

    with report_path.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=headers,
        )

        writer.writeheader()
        writer.writerows(results)

    return report_path



def main():
    print("=" * 45)
    print("清大餐廳官方資料比對")
    print("=" * 45)

    print("\n正在取得清大官方餐廳資料……")
    official = get_official_restaurants()

    print("正在讀取 food.xlsx……")
    existing = get_excel_restaurants()

    print("\n正在比對資料……")
    results = compare_restaurants(official, existing)

    report_path = save_report(results)

    # 統計各種比對結果
    statuses = [
        "matched",
        "changed_candidate",
        "new_official_candidate",
        "not_found_candidate",
        "needs_review",
    ]

    counts = {
        status: sum(
            result["status"] == status
            for result in results
        )
        for status in statuses
    }

    print("\n" + "=" * 45)
    print("比對結果")
    print("=" * 45)

    print(f"官方資料：{len(official)} 筆")
    print(f"Excel 資料：{len(existing)} 筆")
    print(f"比對結果：{len(results)} 筆")

    print("\n【比對狀態】")
    print(f"成功匹配：{counts['matched']} 筆")
    print(f"資料變更候選：{counts['changed_candidate']} 筆")
    print(f"新增候選：{counts['new_official_candidate']} 筆")
    print(f"未找到候選：{counts['not_found_candidate']} 筆")
    print(f"需要人工確認：{counts['needs_review']} 筆")

    # 列出需要人工確認的店家
    review_items = [
        result
        for result in results
        if result["status"] == "needs_review"
    ]

    if review_items:
        print("\n【需要人工確認的店家】")

        for result in review_items:
            print(
                f"- {result['name']} "
                f"（{result['excel_location']}）"
            )

    print("\n【報告】")
    print(f"CSV 位置：{report_path}")

    print("\n比對完成！")
    print("=" * 45)

    
if __name__ == "__main__":
    main()