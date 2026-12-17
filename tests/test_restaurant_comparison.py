from scripts.compare_nthu_restaurants import (
    compare_hours,
    same_special_closure,
    parse_special_hours,
    compare_restaurants
)


def test_same_special_closure():
    """測試特殊公休的語意比較。"""

    # 每月公休：文字不同，但規則相同
    assert same_special_closure(
        "12月每週日暫停營業",
        "12月每周日公休",
    )

    # 每月公休：星期不同
    assert not same_special_closure(
        "12月每週日暫停營業",
        "12月每週六公休",
    )

    # 指定日期：文字不同，但日期相同
    assert same_special_closure(
        "12/25暫停營業",
        "12/25公休",
    )

    # 指定日期：日期不同
    assert not same_special_closure(
        "12/25暫停營業",
        "12/26公休",
    )

    # 日期區間：文字不同，但區間相同
    assert same_special_closure(
        "12/2-12/31暫停營業",
        "12/2-12/31公休",
    )

    # 日期區間：結束日期不同
    assert not same_special_closure(
        "12/2-12/31暫停營業",
        "12/2-12/30公休",
    )

    # 固定星期公休
    assert same_special_closure(
        "每週六暫停營業",
        "每周六公休",
    )

    # 國定假日公休
    assert same_special_closure(
        "每週六、日、國定假日暫停營業",
        "每周六、日、國定假日公休",
    )

    # 無法解析的公告，即使文字相同也不能自動判定相同
    assert not same_special_closure(
        "不定時公休，依店家公告",
        "不定時公休，依店家公告",
    )

def test_compare_hours_weekday_closure():
    """測試平日固定公休。"""

    excel = {
        "opening_hours": "08:00-17:00",
        "special_hours": "",
        "seasonal_hours": "",
    }

    official = {
        "schedule": {
            "weekday": "08:00-17:00",
            "saturday": "08:00-17:00",
            "sunday": "08:00-17:00",
        },
        "note": "每週一公休",
    }

    result = compare_hours(excel, official)

    assert result == ["weekday_hours"]


def test_compare_hours_national_holiday_closure():
    """測試國定假日公休。"""

    excel = {
        "opening_hours": "08:00-17:00",
        "special_hours": "",
        "seasonal_hours": "",
    }

    official = {
        "schedule": {
            "weekday": "08:00-17:00",
            "saturday": "08:00-17:00",
            "sunday": "08:00-17:00",
        },
        "note": "國定假日暫停營業",
    }

    result = compare_hours(excel, official)

    assert result == ["holiday_closure"]


def test_compare_hours_same_schedule():
    """測試雙方營業時間完全相同。"""

    excel = {
        "opening_hours": "08:00-17:00",
        "special_hours": "",
        "seasonal_hours": "",
    }

    official = {
        "schedule": {
            "weekday": "08:00-17:00",
            "saturday": "08:00-17:00",
            "sunday": "08:00-17:00",
        },
        "note": "",
    }

    result = compare_hours(excel, official)

    assert result == []

def test_parse_national_holiday_closure():
    """測試單獨的國定假日公休解析。"""

    result = parse_special_hours("國定假日暫停營業")

    assert result["holiday_closed"] is True
    assert result["unknown"] is False

def test_duplicate_official_restaurants_need_review():
    official = [
        {
            "name": "測試餐廳",
            "area": "小吃部",
            "building": "",
            "schedule": {
                "weekday": "08:00-17:00",
                "saturday": "",
                "sunday": "",
            },
            "note": "",
            "phone": "",
        },
        {
            "name": "測試餐廳",
            "area": "小吃部",
            "building": "",
            "schedule": {
                "weekday": "08:00-17:00",
                "saturday": "",
                "sunday": "",
            },
            "note": "",
            "phone": "",
        },
    ]

    existing = [
        {
            "name": "測試餐廳",
            "location": "小吃部",
            "opening_hours": "08:00-17:00",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "",
        },
    ]

    results = compare_restaurants(official, existing)

    assert len(results) == 2
    assert all(
        result["status"] == "needs_review"
        for result in results
    )

def test_same_name_different_location_not_matched():
    official = [
        {
            "name": "測試餐廳",
            "area": "小吃部",
            "building": "",
            "schedule": {
                "weekday": "08:00-17:00",
                "saturday": "",
                "sunday": "",
            },
            "note": "",
            "phone": "",
        },
    ]

    existing = [
        {
            "name": "測試餐廳",
            "location": "水木",
            "opening_hours": "08:00-17:00",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "",
        },
    ]

    results = compare_restaurants(official, existing)

    assert len(results) == 2

    official_result = next(
        result for result in results
        if result["source"] == "official"
    )

    excel_result = next(
        result for result in results
        if result["source"] == "excel"
    )

    assert official_result["status"] == "new_official_candidate"
    assert excel_result["status"] == "not_found_candidate"

def test_name_mapping_matches_excel_restaurant():
    official = [
        {
            "name": "碳烤小姐",
            "area": "風雲1樓",
            "building": "",
            "schedule": {
                "weekday": "08:00-17:00",
                "saturday": "",
                "sunday": "",
            },
            "note": "",
            "phone": "",
        },
    ]

    existing = [
        {
            "name": "炭烤小姐",
            "location": "風雲樓",
            "opening_hours": "08:00-17:00",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "",
        },
    ]

    results = compare_restaurants(official, existing)

    assert len(results) == 1
    assert results[0]["status"] == "matched"

def test_new_official_restaurant():
    official = [
        {
            "name": "全新餐廳",
            "area": "小吃部",
            "building": "",
            "schedule": {
                "weekday": "08:00-17:00",
                "saturday": "",
                "sunday": "",
            },
            "note": "",
            "phone": "",
        },
    ]

    existing = []

    results = compare_restaurants(official, existing)

    assert len(results) == 1
    assert results[0]["status"] == "new_official_candidate"
    assert results[0]["source"] == "official"

def test_excel_restaurant_not_found_official():
    official = []

    existing = [
        {
            "name": "舊餐廳",
            "location": "小吃部",
            "opening_hours": "08:00-17:00",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "",
        },
    ]

    results = compare_restaurants(official, existing)

    assert len(results) == 1
    assert results[0]["status"] == "not_found_candidate"
    assert results[0]["source"] == "excel"

def test_changed_opening_hours():
    official = [
        {
            "name": "測試餐廳",
            "area": "小吃部",
            "building": "",
            "schedule": {
                "weekday": "09:00-18:00",
                "saturday": "",
                "sunday": "",
            },
            "note": "",
            "phone": "",
        },
    ]

    existing = [
        {
            "name": "測試餐廳",
            "location": "小吃部",
            "opening_hours": "08:00-17:00",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "",
        },
    ]

    results = compare_restaurants(official, existing)

    assert len(results) == 1
    assert results[0]["status"] == "changed_candidate"
    assert "weekday_hours" in results[0]["changed_fields"]

def test_changed_official_note():
    official = [
        {
            "name": "測試餐廳",
            "area": "小吃部",
            "building": "",
            "schedule": {
                "weekday": "08:00-17:00",
                "saturday": "",
                "sunday": "",
            },
            "note": "寒假期間正常營業",
            "phone": "",
        },
    ]

    existing = [
        {
            "name": "測試餐廳",
            "location": "小吃部",
            "opening_hours": "08:00-17:00",
            "special_hours": "",
            "official_note": "寒假期間暫停營業",
            "seasonal_hours": "",
        },
    ]

    results = compare_restaurants(official, existing)

    assert len(results) == 1
    assert results[0]["status"] == "changed_candidate"
    assert "official_note" in results[0]["changed_fields"]

def test_parse_mixed_date_closures():
    result = parse_special_hours(
        "12月每周六暫停營業。"
        "12/22午餐、12/25、12/29暫停營業。"
    )

    assert result["unknown"] is False

    assert result["monthly_closed_days"] == {
        12: {5}
    }

    assert result["partial_closures"] == {
        (12, 22, "午餐")
    }

    assert result["special_dates"] == {
        (12, 25),
        (12, 29)
    }

def test_compare_hours_weekday_and_holiday_schedule():
    """測試官方欄位包含平日與假日營業時間。"""

    excel = {
        "opening_hours": "7:30~19:30",
        "special_hours": "假日8:30~14:30",
        "seasonal_hours": "",
    }

    schedule = "週一至週五7:30-19:30,假日8:30-14:30"

    official = {
        "schedule": {
            "weekday": schedule,
            "saturday": schedule,
            "sunday": schedule,
        },
        "note": "12月每周日暫停營業。",
    }

    result = compare_hours(excel, official)

    assert result == []


def test_compare_hours_with_seasonal_difference():
    """測試一般時間相同，但官方新增季節性營業時間。"""

    excel = {
        "opening_hours": "6:30~13:30",
        "special_hours": "假日08:00~13:30",
        "seasonal_hours": "",
    }

    schedule = "週一至週五6:30-13:30,假日8:00-13:30"

    official = {
        "schedule": {
            "weekday": schedule,
            "saturday": schedule,
            "sunday": schedule,
        },
        "note": "12月每周日暫停營業。寒暑假營業時間為7:00-13:30。",
    }

    result = compare_hours(excel, official)

    assert result == ["seasonal_hours"]


def test_compare_hours_specific_weekday_schedule():
    """測試官方分別提供平日與星期日營業時間。"""

    excel = {
        "opening_hours": "11:00~20:00",
        "special_hours": "週日12:00~18:00。每週六暫停營業。",
        "seasonal_hours": "",
    }

    schedule = "週一至週五11:00-20:00、週日12:00-18:00"

    official = {
        "schedule": {
            "weekday": schedule,
            "saturday": schedule,
            "sunday": schedule,
        },
        "note": "每週六暫停營業。",
    }

    result = compare_hours(excel, official)

    assert result == []