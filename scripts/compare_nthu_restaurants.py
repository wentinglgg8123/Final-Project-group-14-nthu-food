import ast
import csv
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
        })

    workbook.close()

    return restaurants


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

    # 先比對官方資料
    for restaurant in official:
        name = restaurant.get("name", "").strip()
        if name in NON_FOOD_NAMES:
            continue
        official_location = restaurant.get("area", "").strip()

        # 將官方店名轉換成 Excel 使用的店名
        match_name = NAME_MAPPING.get(name, name)

        mapped_location = LOCATION_MAPPING.get(official_location)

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

        if not mapped_location:
            result["status"] = "needs_review"

        else:
            key = (
                normalize_name(match_name),
                mapped_location,
            )
            official_by_key[key].append(result)
            matches = existing_by_key.get(key, [])

            if len(matches) > 1:
                result["status"] = "needs_review"

            elif len(matches) == 1:
                result["status"] = "matched"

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
                })
    # 檢查官方與 Excel 的烤字相關店名
    print("\n===== Excel 相關資料 =====")

    for restaurant in existing:
        name = restaurant["name"]

        if "烤" in name:
            print(
                "Excel:",
                repr(name),
                repr(restaurant["location"]),
            )

    print("\n===== 官方相關資料 =====")

    for restaurant in official:
        name = restaurant.get("name", "")

        if "烤" in name:
            print(
                "官方:",
                repr(name),
                repr(restaurant.get("area")),
            )

    print("\n===== 比對結果 =====")

    for result in results:
        if "烤" in result["name"]:
            print(
                result["status"],
                repr(result["name"]),
                repr(result["excel_location"]),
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
    print("正在取得清大官方餐廳資料……")
    official = get_official_restaurants()

    print(f"官方資料：{len(official)} 筆")

    print("正在讀取 food.xlsx……")
    existing = get_excel_restaurants()

    print(f"Excel 資料：{len(existing)} 筆")

    print("正在比對……")
    results = compare_restaurants(official, existing)

    report_path = save_report(results)

    print("\n比對完成！")

    for status in [
        "matched",
        "new_official_candidate",
        "not_found_candidate",
        "needs_review",
    ]:
        count = sum(
            result["status"] == status
            for result in results
        )
        print(f"{status}: {count}")

    print(f"\n報告位置：{report_path}")


if __name__ == "__main__":
    main()