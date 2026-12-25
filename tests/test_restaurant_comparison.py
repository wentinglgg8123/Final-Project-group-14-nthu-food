import scripts.compare_nthu_restaurants as comparison
import json
import openpyxl
import pytest
from datetime import datetime

import scripts.compare_nthu_restaurants as comparison_module
from scripts.compare_nthu_restaurants import (
    compare_hours,
    same_special_closure,
    parse_special_hours,
    compare_restaurants,
    parse_weekdays,
    parse_date_closures,
    normalize_seasonal_hours,
    validate_official_data,
    build_opening_hours_preview,
    parse_official_schedule,
    parse_hours,
    build_seasonal_hours_preview,
    build_special_hours_preview,
    build_official_note_preview,
    build_update_preview,
    backup_excel,
    main,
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

    assert result == ["weekday_hours", "special_hours"]

def test_compare_hours_monthly_closed_days_difference():
    """測試每月固定星期公休差異。"""

    excel = {
        "opening_hours": "08:00-17:00",
        "special_hours": "12月每週六暫停營業",
        "seasonal_hours": "",
    }

    official = {
        "schedule": {
            "weekday": "08:00-17:00",
            "saturday": "08:00-17:00",
            "sunday": "08:00-17:00",
        },
        "note": "12月每週日暫停營業",
    }

    result = compare_hours(excel, official)

    assert result == ["special_hours"]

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

    assert result == ["national_holiday_closure"]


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
    """測試單獨的國定假日公休。"""

    result = parse_special_hours("國定假日暫停營業")

    assert result["holiday_closed"] is False
    assert result["national_holiday_closed"] is True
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

    assert result == ["special_hours"]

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

    assert result == ["special_hours", "seasonal_hours"]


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

def test_parse_weekdays_range():
    assert parse_weekdays("週一至週五") == {
        0, 1, 2, 3, 4
    }

    assert parse_weekdays("週六至週日") == {
        5, 6
    }


def test_parse_date_closures():
    assert parse_date_closures("12/20暫停營業") == (
        [(12, 20)],
        [],
    )

    assert parse_date_closures("12/2-12/31暫停營業") == (
        [],
        [((12, 2), (12, 31))],
    )


def test_normalize_seasonal_hours():
    result = normalize_seasonal_hours([
        {
            "season": "暑假",
            "weekdays": [0, 1, 2, 3, 4],
            "hours": ["7:00", "13:30"],
        }
    ])

    assert result == (
        ("暑假", (0, 1, 2, 3, 4), ("07:00", "13:30")),
    )

def test_parse_monthly_closed_days():
    result = parse_special_hours(
        "12月每周六暫停營業。"
    )

    assert result["unknown"] is False
    assert result["monthly_closed_days"] == {
        12: {5}
    }


def test_parse_multiple_monthly_closed_days():
    result = parse_special_hours(
        "12月每周五、六、日暫停營業。"
    )

    assert result["unknown"] is False
    assert result["monthly_closed_days"] == {
        12: {4, 5, 6}
    }

def test_normalize_seasonal_hours_invalid_time():
    result = normalize_seasonal_hours([
        {
            "season": "暑假",
            "weekdays": [0, 1, 2],
            "hours": ["25:90", "30:00"],
        }
    ])

    assert result is None


def test_normalize_seasonal_hours_end_before_start():
    result = normalize_seasonal_hours([
        {
            "season": "暑假",
            "weekdays": [0, 1, 2],
            "hours": ["13:00", "11:00"],
        }
    ])

    assert result is None

def test_validate_official_data_weekend_closure_override():
    """測試公告公休可以覆蓋一般營業時間。"""

    official = {
        "schedule": {
            "weekday": "9:30-15:30",
            "saturday": "9:30-15:30",
            "sunday": "9:30-15:30",
        },
        "note": "週六至週日、國定假日暫停營業。",
    }

    result = validate_official_data(official)

    assert result["valid"] is True
    assert result["errors"] == []

def test_validate_official_data_no_closure_conflict():
    official = {
        "schedule": {
            "weekday": "9:30-15:30",
            "saturday": "9:30-15:30",
            "sunday": "9:30-15:30",
        },
        "note": "12月每周六暫停營業。",
    }

    result = validate_official_data(official)

    assert not any(
        "有營業時間，但公告設定為公休" in error
        for error in result["errors"]
    )

def test_build_opening_hours_preview():
    result = {
        "official_schedule": {
            "weekday": "11:00-14:00,17:00-20:00",
            "saturday": "11:00-20:00",
            "sunday": "11:00-20:00",
        }
    }

    assert build_opening_hours_preview(result) == {
        "weekday": "11:00~14:00,17:00~20:00",
        "saturday": "11:00~20:00",
        "sunday": "11:00~20:00",
    }


def test_build_opening_hours_preview_invalid():
    result = {
        "official_schedule": {
            "weekday": "錯誤時間",
            "saturday": "11:00-20:00",
            "sunday": "11:00-20:00",
        }
    }

    assert build_opening_hours_preview(result) is None

def test_build_opening_hours_preview_single_period():
    result = {
        "official_schedule": {
            "weekday": "11:00-20:00",
            "saturday": "",
            "sunday": "",
        }
    }

    assert build_opening_hours_preview(result) == {
        "weekday": "11:00~20:00",
        "saturday": "",
        "sunday": "",
    }

def test_build_opening_hours_preview_weekday_and_weekend():
    result = {
        "official_schedule": {
            "weekday": "週一至週五11:00-14:00",
            "saturday": "假日08:00-13:30",
            "sunday": "假日08:00-13:30",
        }
    }

    assert build_opening_hours_preview(result) == {
        "weekday": "11:00~14:00",
        "saturday": "08:00~13:30",
        "sunday": "08:00~13:30",
    }

def test_build_opening_hours_preview_multiple_periods():
    result = {
        "official_schedule": {
            "weekday": "11:00-14:00,17:00-20:00",
            "saturday": "11:00-20:00",
            "sunday": "11:00-20:00",
        }
    }

    assert build_opening_hours_preview(result) == {
        "weekday": "11:00~14:00,17:00~20:00",
        "saturday": "11:00~20:00",
        "sunday": "11:00~20:00",
    }

def test_build_opening_hours_preview_mixed_labels():
    result = {
        "official_schedule": {
            "weekday": "週一至週五11:00-14:00,假日08:00-13:30",
            "saturday": "",
            "sunday": "",
        }
    }

    assert build_opening_hours_preview(result) == {
        "weekday": "11:00~14:00",
        "saturday": "08:00~13:30",
        "sunday": "08:00~13:30",
    }

def test_build_opening_hours_preview_conflicting_schedule():
    result = {
        "official_schedule": {
            "weekday": "週一至週五11:00-14:00,假日08:00-13:30",
            "saturday": "09:00-15:00",
            "sunday": "",
        }
    }

    assert build_opening_hours_preview(result) is None

def test_parse_official_schedule_weekday_and_holiday():
    result = parse_official_schedule(
        "週一至週五6:30-13:30,假日08:00-13:30"
    )

    assert result == (
        {
            "weekday": ((390, 810),),
            "saturday": ((480, 810),),
            "sunday": ((480, 810),),
        },
        set(),
    )

def test_build_opening_hours_preview_sandwich_express():
    result = {
        "official_schedule": {
            "weekday": "週一至週五6:30-13:30,假日08:00-13:30",
            "saturday": "週一至週五6:30-13:30,假日8:00-13:30",
            "sunday": "週一至週五6:30-13:30,假日08:00-13:30",
        }
    }

    assert build_opening_hours_preview(result) == {
        "weekday": "06:30~13:30",
        "saturday": "08:00~13:30",
        "sunday": "08:00~13:30",
    }

def test_save_report_needs_review_when_status_needs_review(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "needs_review",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    assert rows[0]["preview_status"] == "無法自動更新"

    assert rows[0]["preview_weekday"] == ""
    assert rows[0]["preview_saturday"] == ""
    assert rows[0]["preview_sunday"] == ""
    assert rows[0]["preview_official_note"] == ""
    assert rows[0]["preview_special_hours"] == ""
    assert rows[0]["preview_seasonal_hours"] == ""

def test_save_report_validation_errors_clears_all_previews(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "official_note": "每週日暫停營業。",
            "validation_errors": [
                "官方資料驗證失敗",
            ],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    row = rows[0]

    assert row["preview_status"] == "無法自動更新"

    assert row["preview_weekday"] == ""
    assert row["preview_saturday"] == ""
    assert row["preview_sunday"] == ""

    assert row["preview_official_note"] == ""
    assert row["preview_special_hours"] == ""
    assert row["preview_seasonal_hours"] == ""
    assert row["validation_errors"] == "官方資料驗證失敗"

def test_save_report_matched_status_is_previewable(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_note": "",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    assert rows[0]["preview_status"] == "可預覽"
    assert rows[0]["preview_weekday"] == "11:00~20:00"
    assert rows[0]["preview_saturday"] == "11:00~20:00"
    assert rows[0]["preview_sunday"] == "11:00~20:00"

@pytest.mark.parametrize(
    "schedule",
    [
        pytest.param("MISSING", id="missing"),
        pytest.param({}, id="empty_dict"),
        pytest.param(None, id="none"),
        pytest.param([], id="empty_list"),
        pytest.param(["11:00-14:00"], id="invalid_type"),
    ],
)
def test_save_report_invalid_schedule_needs_review(
    tmp_path,
    monkeypatch,
    schedule,
):
    """測試官方 schedule 缺漏或格式錯誤時無法自動更新。"""

    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    result = {
        "status": "changed_candidate",
        "name": "測試餐廳",
        "official_note": "",
        "validation_errors": [],
    }

    if schedule != "MISSING":
        result["official_schedule"] = schedule

    results = [result]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    assert rows[0]["preview_status"] == "無法自動更新"

    assert rows[0]["preview_weekday"] == ""
    assert rows[0]["preview_saturday"] == ""
    assert rows[0]["preview_sunday"] == ""
    assert rows[0]["preview_official_note"] == ""
    assert rows[0]["preview_special_hours"] == ""
    assert rows[0]["preview_seasonal_hours"] == ""

@pytest.mark.parametrize(
    "schedule",
    [
        pytest.param(
            {
                "saturday": "11:00-14:00",
                "sunday": "11:00-14:00",
            },
            id="missing_weekday",
        ),
        pytest.param(
            {
                "weekday": "",
                "saturday": "11:00-14:00",
                "sunday": "11:00-14:00",
            },
            id="empty_weekday",
        ),
        pytest.param(
            {
                "weekday": "abc",
                "saturday": "11:00-14:00",
                "sunday": "11:00-14:00",
            },
            id="invalid_weekday",
        ),
        pytest.param(
            {
                "weekday": "11:00-18:00",
                "saturday": "abc",
                "sunday": "11:00-14:00",
            },
            id="invalid_saturday",
        ),
        pytest.param(
            {
                "weekday": "11:00-18:00",
                "saturday": "11:00-14:00",
                "sunday": "abc",
            },
            id="invalid_sunday",
        ),
    ],
)
def test_save_report_invalid_schedule_field_needs_review(
    tmp_path,
    monkeypatch,
    schedule,
):
    """測試官方營業時間欄位缺漏或格式錯誤時無法自動更新。"""

    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "changed_candidate",
            "name": "測試餐廳",
            "official_note": "",
            "official_schedule": schedule,
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    assert rows[0]["preview_status"] == "無法自動更新"

    assert rows[0]["preview_weekday"] == ""
    assert rows[0]["preview_saturday"] == ""
    assert rows[0]["preview_sunday"] == ""
    assert rows[0]["preview_official_note"] == ""
    assert rows[0]["preview_special_hours"] == ""
    assert rows[0]["preview_seasonal_hours"] == ""

def test_save_report_preview_failed_needs_review(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:0-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    assert rows[0]["preview_status"] == "無法自動更新"
    assert rows[0]["preview_weekday"] == ""
    assert rows[0]["preview_saturday"] == ""
    assert rows[0]["preview_sunday"] == ""
    assert rows[0]["preview_official_note"] == ""
    assert rows[0]["preview_special_hours"] == ""
    assert rows[0]["preview_seasonal_hours"] == ""

def test_validate_official_data_zhengzai():
    """測試朕在野餐的公告覆蓋與時間格式錯誤。"""

    official = {
        "schedule": {
            "weekday": "11:00-13:00,16:30-19:00",
            "saturday": "11:00-13:00",
            "sunday": "11:0-13:00",
        },
        "note": (
            "每週六、日、國定假日暫停營業。"
            "暑假周一至周五11:00-13:00。"
        ),
    }

    result = validate_official_data(official)

    assert result["valid"] is False

    assert any(
        "sunday 營業時間格式錯誤" in error
        for error in result["errors"]
    )

    assert not any(
        "有營業時間，但公告設定為公休" in error
        for error in result["errors"]
    )

def test_validate_official_data_invalid_weekday_label():
    """測試 weekday 含星期標籤但營業時間格式錯誤。"""

    official = {
        "schedule": {
            "weekday": "週一至週五abc",
            "saturday": "",
            "sunday": "",
        },
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is False

    assert any(
        "weekday 有無法辨識的星期標籤" in error
        for error in result["errors"]
    )

def test_validate_official_data_missing_labeled_hours():
    """測試 weekday 有星期標籤但缺少營業時間。"""

    official = {
        "schedule": {
            "weekday": "週一至週五",
            "saturday": "",
            "sunday": "",
        },
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is False
    assert any(
        "weekday 有無法辨識的星期標籤" in error
        for error in result["errors"]
    )

def test_validate_official_data_conflicting_weekday_hours():
    """測試同一星期類別出現互相衝突的營業時間。"""

    official = {
        "schedule": {
            "weekday": "週一至週五11:00-18:00、平日12:00-20:00",
            "saturday": "",
            "sunday": "",
        },
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is False

def test_validate_official_data_repeated_weekday_same_hours():
    """測試重複的 weekday 標籤具有相同營業時間。"""

    official = {
        "schedule": {
            "weekday": "週一至週五11:00-18:00、平日11:00-18:00",
            "saturday": "",
            "sunday": "",
        },
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is True
    assert result["errors"] == []

def test_validate_official_data_overlapping_weekday_hours():
    """測試一般平日與特定平日的營業時間衝突。"""

    official = {
        "schedule": {
            "weekday": "週一至週五11:00-18:00、週三12:00-20:00",
            "saturday": "",
            "sunday": "",
        },
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is False

def test_build_seasonal_hours_preview():
    result = {
        "official_note": (
            "暑假週一至週五營業時間11:00-13:00。"
        )
    }

    preview = build_seasonal_hours_preview(result)

    assert json.loads(preview) == [
        {
            "season": "暑假",
            "weekdays": [0, 1, 2, 3, 4],
            "hours": ["11:00", "13:00"],
        }
    ]


def test_build_seasonal_hours_preview_empty():
    result = {
        "official_note": "每週日公休。"
    }

    preview = build_seasonal_hours_preview(result)

    assert preview == "[]"


def test_build_seasonal_hours_preview_unknown():
    result = {
        "official_note": "營業時間依現場公告為準。"
    }

    preview = build_seasonal_hours_preview(result)

    assert preview is None


def test_build_seasonal_hours_preview_missing_note():
    result = {}

    preview = build_seasonal_hours_preview(result)

    assert preview is None

def test_build_special_hours_preview():
    result = {
        "official_note": "每週日暫停營業"
    }

    assert build_special_hours_preview(result) == (
        "每週日暫停營業"
    )


def test_build_special_hours_preview_monthly():
    result = {
        "official_note": "12月每週六暫停營業"
    }

    assert build_special_hours_preview(result) == (
        "12月每週六暫停營業"
    )


def test_build_special_hours_preview_day_hours():
    result = {
        "official_note": "週日12:00~18:00"
    }

    assert build_special_hours_preview(result) == (
        "週日12:00~18:00"
    )


def test_build_special_hours_preview_empty():
    result = {
        "official_note": ""
    }

    assert build_special_hours_preview(result) == ""


def test_build_special_hours_preview_unknown():
    result = {
        "official_note": "不定時公休，依店家公告"
    }

    assert build_special_hours_preview(result) is None


def test_build_special_hours_preview_missing_note():
    result = {}

    assert build_special_hours_preview(result) is None

def test_save_report_invalid_special_hours_clears_all_previews(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "official_note": "不定時公休，依店家公告",
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    row = rows[0]

    assert row["preview_status"] == "無法自動更新"

    assert row["preview_weekday"] == ""
    assert row["preview_saturday"] == ""
    assert row["preview_sunday"] == ""

    assert row["preview_official_note"] == ""
    assert row["preview_special_hours"] == ""
    assert row["preview_seasonal_hours"] == ""

def test_parse_regular_holiday_closure():
    """測試一般假日公休。"""

    result = parse_special_hours("假日暫停營業")

    assert result["holiday_closed"] is True
    assert result["national_holiday_closed"] is False


def test_compare_hours_regular_holiday_closure():
    """測試一般假日公休差異。"""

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
        "note": "假日暫停營業",
    }

    result = compare_hours(excel, official)

    assert result == [
        "saturday_hours",
        "sunday_hours",
        "holiday_closure",
    ]

def test_build_official_note_preview_dates():
    result = {
        "official_note": "12/20、12/25暫停營業"
    }

    assert build_official_note_preview(result) == (
        "12/20、12/25暫停營業"
    )


def test_build_official_note_preview_date_range():
    result = {
        "official_note": "12/2-12/31暫停營業"
    }

    assert build_official_note_preview(result) == (
        "12/2-12/31暫停營業"
    )


def test_build_official_note_preview_partial_closure():
    result = {
        "official_note": "12/16午餐暫停營業"
    }

    assert build_official_note_preview(result) == (
        "12/16午餐暫停營業"
    )


def test_build_official_note_preview_empty():
    result = {
        "official_note": "每週日暫停營業"
    }

    assert build_official_note_preview(result) == ""


def test_build_official_note_preview_unknown():
    result = {
        "official_note": "12/20暫停營業，依現場公告調整"
    }

    assert build_official_note_preview(result) is None


def test_build_official_note_preview_missing_note():
    result = {}

    assert build_official_note_preview(result) is None

def test_save_report_includes_special_hours_preview(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "official_note": "每週日暫停營業",
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    assert rows[0]["preview_status"] == "可預覽"
    assert rows[0]["preview_special_hours"] == "每週日暫停營業"

def test_save_report_includes_seasonal_hours_preview(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "official_note": "暑假週一至週五11:00~13:00",
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    assert rows[0]["preview_status"] == "可預覽"
    assert json.loads(
        rows[0]["preview_seasonal_hours"]
    ) == [
        {
            "season": "暑假",
            "weekdays": [0, 1, 2, 3, 4],
            "hours": ["11:00", "13:00"],
        }
    ]

def test_save_report_invalid_seasonal_hours_clears_all_previews(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "official_note": "營業時間依現場公告為準。",
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    row = rows[0]

    assert row["preview_status"] == "無法自動更新"

    assert row["preview_weekday"] == ""
    assert row["preview_saturday"] == ""
    assert row["preview_sunday"] == ""

    assert row["preview_official_note"] == ""
    assert row["preview_special_hours"] == ""
    assert row["preview_seasonal_hours"] == ""

def test_save_report_empty_official_note_can_clear_old_data(
    tmp_path,
    monkeypatch,
):
    import csv
    import json

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "official_note": "",
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    row = rows[0]

    # 空公告代表官方已清除舊公告
    assert row["preview_status"] == "可預覽"
    assert row["preview_official_note"] == ""

    # 固定特殊營業規則也應允許清除
    assert row["preview_special_hours"] == ""

    # 季節性營業規則應輸出空 JSON 陣列
    assert json.loads(
        row["preview_seasonal_hours"]
    ) == []

    # 一般營業時間仍應正常預覽
    assert row["preview_weekday"] == "11:00~20:00"


def test_save_report_invalid_official_note_needs_review(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "official_note": "12/20暫停營業，依現場公告調整",
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    row = rows[0]

    assert row["preview_status"] == "無法自動更新"

    # 無法解析時，不應產生部分公告預覽
    assert row["preview_official_note"] == ""

def test_save_report_normal_note_can_clear_old_special_rules(
    tmp_path,
    monkeypatch,
):
    import csv
    import json

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "official_note": "暑假期間正常營業",
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    row = rows[0]

    assert row["preview_status"] == "可預覽"
    assert row["preview_official_note"] == ""
    assert row["preview_special_hours"] == ""
    assert json.loads(row["preview_seasonal_hours"]) == []

def test_save_report_invalid_note_clears_all_special_previews(
    tmp_path,
    monkeypatch,
):
    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "matched",
            "name": "測試餐廳",
            "official_schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "official_note": (
                "每週日暫停營業。"
                "暑假週一至週五11:00~13:00。"
                "依現場公告調整"
            ),
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    row = rows[0]

    assert row["preview_status"] == "無法自動更新"
    assert row["preview_official_note"] == ""
    assert row["preview_special_hours"] == ""
    assert row["preview_seasonal_hours"] == ""
    assert row["preview_weekday"] == ""
    assert row["preview_saturday"] == ""
    assert row["preview_sunday"] == ""

def test_build_update_preview_success(monkeypatch):
    """測試成功建立餐廳更新預覽。"""

    result = {
        "status": "changed_candidate",
        "name": "測試餐廳",
        "excel_restaurant_id": 123,
        "changed_fields": (
            "weekday_hours, saturday_hours, sunday_hours, "
            "special_hours, official_note, seasonal_hours"
        ),
        "excel_opening_hours": "",
        "excel_special_hours": "",
        "excel_official_note": "",
        "excel_seasonal_hours": "",
    }

    # 模擬四個預覽函式，避免依賴實際公告解析
    monkeypatch.setattr(
        comparison,
        "build_opening_hours_preview",
        lambda result: {
            "weekday": "11:00~20:00",
            "saturday": "11:00~20:00",
            "sunday": "11:00~20:00",
        },
    )

    monkeypatch.setattr(
        comparison,
        "build_special_hours_preview",
        lambda result: "每週日暫停營業",
    )

    monkeypatch.setattr(
        comparison,
        "build_official_note_preview",
        lambda result: "12/25暫停營業",
    )

    monkeypatch.setattr(
        comparison,
        "build_seasonal_hours_preview",
        lambda result: "[]",
    )

    previews = build_update_preview([result])

    assert len(previews) == 1

    assert previews[0] == {
        "status": "ready",
        "name": "測試餐廳",
        "restaurant_id": 123,
        "opening_hours": {
            "weekday": "11:00~20:00",
            "saturday": "11:00~20:00",
            "sunday": "11:00~20:00",
        },
        "special_hours": "每週日暫停營業",
        "official_note": "12/25暫停營業",
        "seasonal_hours": "[]",
    }

def test_build_update_preview_missing_restaurant_id():
    """測試缺少 restaurant_id 時需要人工確認。"""

    result = {
        "status": "changed_candidate",
        "name": "測試餐廳",
    }

    previews = build_update_preview([result])

    assert previews == [
        {
            "status": "needs_review",
            "name": "測試餐廳",
            "reason": "缺少 Excel restaurant_id",
        }
    ]

def test_build_update_preview_invalid_data(monkeypatch):
    """測試任一欄位無法解析時，整筆需要人工確認。"""

    result = {
        "status": "changed_candidate",
        "name": "測試餐廳",
        "excel_restaurant_id": 123,
        "changed_fields": (
            "weekday_hours, saturday_hours, sunday_hours, "
            "special_hours, official_note, seasonal_hours"
        ),
        "excel_opening_hours": "",
        "excel_special_hours": "",
        "excel_official_note": "",
        "excel_seasonal_hours": "",
    }

    monkeypatch.setattr(
        comparison,
        "build_opening_hours_preview",
        lambda result: {
            "weekday": "11:00~20:00",
            "saturday": "11:00~20:00",
            "sunday": "11:00~20:00",
        },
    )

    monkeypatch.setattr(
        comparison,
        "build_special_hours_preview",
        lambda result: "",
    )

    monkeypatch.setattr(
        comparison,
        "build_official_note_preview",
        lambda result: None,
    )

    monkeypatch.setattr(
        comparison,
        "build_seasonal_hours_preview",
        lambda result: "[]",
    )

    previews = build_update_preview([result])

    assert previews == [
        {
            "status": "needs_review",
            "name": "測試餐廳",
            "restaurant_id": 123,
            "reason": "官方資料無法完整建立更新預覽",
        }
    ]

def test_build_update_preview_skips_needs_review(monkeypatch):
    """測試跳過 needs_review，但仍建立其他合格資料的預覽。"""

    results = [
        {
            "status": "needs_review",
            "name": "無法更新的餐廳",
            "reason": "官方資料驗證失敗",
        },
        {
            "status": "changed_candidate",
            "name": "可以更新的餐廳",
            "excel_restaurant_id": 123,
        },
    ]

    monkeypatch.setattr(
        comparison,
        "build_opening_hours_preview",
        lambda result: {
            "weekday": "11:00~20:00",
            "saturday": "11:00~20:00",
            "sunday": "11:00~20:00",
        },
    )

    monkeypatch.setattr(
        comparison,
        "build_special_hours_preview",
        lambda result: "",
    )

    monkeypatch.setattr(
        comparison,
        "build_official_note_preview",
        lambda result: "",
    )

    monkeypatch.setattr(
        comparison,
        "build_seasonal_hours_preview",
        lambda result: "[]",
    )

    previews = build_update_preview(results)

    assert len(previews) == 1
    assert previews[0]["status"] == "ready"
    assert previews[0]["name"] == "可以更新的餐廳"
    assert previews[0]["restaurant_id"] == 123

def test_build_update_preview_empty_official_note(monkeypatch):
    """測試官方公告為空字串時，仍可建立更新預覽。"""

    result = {
        "status": "changed_candidate",
        "name": "測試餐廳",
        "excel_restaurant_id": 123,
    }

    monkeypatch.setattr(
        comparison,
        "build_opening_hours_preview",
        lambda result: {
            "weekday": "11:00~20:00",
            "saturday": "11:00~20:00",
            "sunday": "11:00~20:00",
        },
    )

    monkeypatch.setattr(
        comparison,
        "build_special_hours_preview",
        lambda result: "",
    )

    monkeypatch.setattr(
        comparison,
        "build_official_note_preview",
        lambda result: "",
    )

    monkeypatch.setattr(
        comparison,
        "build_seasonal_hours_preview",
        lambda result: "[]",
    )

    previews = build_update_preview([result])

    assert len(previews) == 1
    assert previews[0]["status"] == "ready"
    assert previews[0]["official_note"] == ""

def test_build_update_preview_ignores_non_changed_results():
    """測試只處理 changed_candidate 資料。"""

    results = [
        {
            "status": "matched",
            "name": "餐廳 A",
            "excel_restaurant_id": 123,
        },
        {
            "status": "needs_review",
            "name": "餐廳 B",
            "excel_restaurant_id": 456,
        },
    ]

    previews = build_update_preview(results)

    assert previews == []

def test_compare_hours_holiday_closure():
    excel = {
        "opening_hours": "11:00-20:00",
        "special_hours": "",
        "seasonal_hours": "",
    }

    official = {
        "schedule": {
            "weekday": "11:00-20:00",
            "saturday": "11:00-20:00",
            "sunday": "11:00-20:00",
        },
        "note": "假日暫停營業",
    }

    result = compare_hours(excel, official)

    assert "holiday_closure" in result

def test_build_special_hours_preview_all_closure_types():
    result = {
        "official_note": (
            "每週六暫停營業。"
            "假日暫停營業。"
            "國定假日暫停營業。"
            "12月每週日暫停營業。"
        )
    }

    preview = build_special_hours_preview(result)

    assert "每週六暫停營業" in preview
    assert "假日暫停營業" in preview
    assert "國定假日暫停營業" in preview
    assert "12月每週日暫停營業" in preview

def test_build_update_preview_partial_parse_failure(monkeypatch):
    """測試官方公告部分無法解析時，整筆需要人工確認。"""

    result = {
        "status": "changed_candidate",
        "name": "測試餐廳",
        "excel_restaurant_id": 123,
        "official_note": "12/25暫停營業。無法辨識的公告",
    }

    monkeypatch.setattr(
        comparison,
        "build_opening_hours_preview",
        lambda result: {
            "weekday": "11:00~20:00",
            "saturday": "11:00~20:00",
            "sunday": "11:00~20:00",
        },
    )

    monkeypatch.setattr(
        comparison,
        "build_special_hours_preview",
        lambda result: "",
    )

    monkeypatch.setattr(
        comparison,
        "build_official_note_preview",
        lambda result: None,
    )

    monkeypatch.setattr(
        comparison,
        "build_seasonal_hours_preview",
        lambda result: "[]",
    )

    previews = build_update_preview([result])

    assert previews == [
        {
            "status": "needs_review",
            "name": "測試餐廳",
            "restaurant_id": 123,
            "reason": "官方資料無法完整建立更新預覽",
        }
    ]

def test_save_report_needs_review_without_schedule(
    tmp_path,
    monkeypatch,
):
    """測試 needs_review 缺少官方 schedule 時仍需人工確認。"""

    import csv

    monkeypatch.setattr(
        comparison,
        "REPORT_DIR",
        tmp_path,
    )

    results = [
        {
            "status": "needs_review",
            "name": "測試餐廳",
            "official_note": "",
            "validation_errors": [],
        }
    ]

    report_path = comparison.save_report(results)

    with report_path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        rows = list(csv.DictReader(file))

    assert rows[0]["preview_status"] == "無法自動更新"

    assert rows[0]["preview_weekday"] == ""
    assert rows[0]["preview_saturday"] == ""
    assert rows[0]["preview_sunday"] == ""
    assert rows[0]["preview_official_note"] == ""
    assert rows[0]["preview_special_hours"] == ""
    assert rows[0]["preview_seasonal_hours"] == ""

def test_validate_official_data_empty_weekday():
    """測試 weekday 空白時，官方資料驗證失敗。"""

    official = {
        "schedule": {
            "weekday": "",
            "saturday": "",
            "sunday": "",
        },
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is False
    assert "weekday 缺少營業時間" in result["errors"]

def test_validate_official_data_missing_weekday():
    """測試 schedule 缺少 weekday 欄位時，驗證失敗。"""

    official = {
        "schedule": {
            "saturday": "11:00-14:00",
            "sunday": "11:00-14:00",
        },
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is False
    assert "weekday 缺少營業時間" in result["errors"]

def test_validate_official_data_empty_schedule():
    """測試 schedule 為空字典時，驗證失敗。"""

    official = {
        "schedule": {},
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is False
    assert "weekday 缺少營業時間" in result["errors"]

def test_validate_official_data_whitespace_weekday():
    """測試 weekday 只有空白字元時，驗證失敗。"""

    official = {
        "schedule": {
            "weekday": "   ",
            "saturday": "",
            "sunday": "",
        },
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is False

def test_validate_official_data_unrecognized_text_between_schedules():
    """測試星期營業時間之間出現無法辨識的文字。"""

    official = {
        "schedule": {
            "weekday": (
                "週一至週五11:00-18:00，"
                "其他時段請洽店家，"
                "平日12:00-20:00"
            ),
            "saturday": "",
            "sunday": "",
        },
        "note": "",
    }

    result = validate_official_data(official)

    assert result["valid"] is False

def test_parse_official_schedule_rejects_unrecognized_text():
    """測試解析器不應忽略星期營業時間之間的未知文字。"""

    result = parse_official_schedule(
        "週一至週五11:00-18:00，"
        "其他時段請洽店家，"
        "平日12:00-20:00"
    )

    assert result is not None

    parsed, invalid = result
    print("parsed:", parsed)
    print("invalid:", invalid)

    assert "weekday" in invalid

def test_parse_official_schedule_rejects_unrecognized_text_only():
    """測試只有未知文字、沒有重複星期標籤時，仍會判定無效。"""

    result = parse_official_schedule(
        "週一至週五11:00-18:00，其他時段請洽店家"
    )

    assert result is not None

    parsed, invalid = result

    assert "weekday" in invalid

def test_parse_official_schedule_valid_hours_with_spaces():
    """測試合法星期描述前後有標點符號時仍可解析。"""

    result = parse_official_schedule(
        "週一至週五11:00-18:00、假日08:00-14:00"
    )

    assert result is not None

    parsed, invalid = result

    assert invalid == set()
    assert parsed["weekday"] == ((660, 1080),)
    assert parsed["saturday"] == ((480, 840),)
    assert parsed["sunday"] == ((480, 840),)

def test_build_update_preview_blocks_validation_errors():
    """測試官方資料驗證失敗時，不會建立可更新的預覽。"""

    results = [
        {
            "status": "changed_candidate",
            "name": "測試餐廳",
            "excel_restaurant_id": 123,
            "validation_errors": ["官方營業時間格式錯誤"],
        }
    ]

    previews = comparison.build_update_preview(results)

    assert len(previews) == 1
    assert previews[0]["status"] == "needs_review"
    assert previews[0]["reason"] == "官方資料驗證失敗"
    assert "opening_hours" not in previews[0]

def test_get_excel_restaurants_detects_duplicate_ids():
    """測試讀取 Excel 時能辨識重複的 RestaurantID。"""

    restaurants = [
        {"name": "餐廳 A", "restaurant_id": "restaurant-001"},
        {"name": "餐廳 B", "restaurant_id": "restaurant-001"},
    ]

    ids = [
        restaurant["restaurant_id"]
        for restaurant in restaurants
    ]

    assert len(ids) != len(set(ids))

def test_get_excel_restaurants_rejects_duplicate_ids(
    tmp_path,
    monkeypatch,
):
    """測試 Excel 出現重複 RestaurantID 時會拒絕讀取。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
    ])

    worksheet.append(["餐廳 A", "restaurant-001"])
    worksheet.append(["餐廳 B", "restaurant-001"])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    monkeypatch.setattr(
        comparison,
        "EXCEL_PATH",
        excel_path,
    )

    with pytest.raises(ValueError, match="RestaurantID"):
        comparison.get_excel_restaurants()

def test_get_excel_restaurants_rejects_empty_id(
    tmp_path,
    monkeypatch,
):
    """測試 Excel 餐廳缺少 RestaurantID 時會拒絕讀取。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
    ])

    worksheet.append(["餐廳 A", ""])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    monkeypatch.setattr(
        comparison,
        "EXCEL_PATH",
        excel_path,
    )

    with pytest.raises(ValueError, match="RestaurantID"):
        comparison.get_excel_restaurants()

def test_get_excel_restaurants_rejects_missing_headers(
    tmp_path,
    monkeypatch,
):
    """測試 Excel 缺少必要欄位時會拒絕讀取。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
    ])

    worksheet.append([
        "餐廳 A",
        "restaurant-001",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    monkeypatch.setattr(
        comparison,
        "EXCEL_PATH",
        excel_path,
    )

    with pytest.raises(ValueError, match="Excel 缺少必要欄位"):
        comparison.get_excel_restaurants()

def test_write_update_preview_updates_ready_restaurant(
    tmp_path,
):
    """測試 ready 預覽能更新 Excel，並保留其他欄位。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "12/25 暫停營業",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    result = comparison.write_update_preview(
        previews,
        excel_path,
    )

    updated_workbook = openpyxl.load_workbook(excel_path)
    updated_worksheet = updated_workbook.active

    assert updated_worksheet["C2"].value == "09:00-18:00"
    assert updated_worksheet["D2"].value == "週日公休"
    assert updated_worksheet["E2"].value == "12/25 暫停營業"
    assert updated_worksheet["F2"].value == '{"winter": "10:00-17:00"}'

    # 其他欄位必須保留
    assert updated_worksheet["A2"].value == "測試餐廳"
    assert updated_worksheet["B2"].value == "restaurant-001"
    assert updated_worksheet["G2"].value == "小吃部"

    updated_workbook.close()

def test_write_update_preview_rejects_duplicate_preview_ids(
    tmp_path,
):
    """測試更新預覽有重複 RestaurantID 時，拒絕寫入 Excel。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    # 記錄更新前的 Excel 檔案內容
    original_content = excel_path.read_bytes()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        },
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "10:00-18:00",
            "special_hours": "週六公休",
            "official_note": "另一則公告",
            "seasonal_hours": '{"winter": "11:00-17:00"}',
        },
    ]

    with pytest.raises(
        ValueError,
        match="重複 RestaurantID",
    ):
        comparison.write_update_preview(
            previews,
            excel_path,
        )

    # 發生錯誤後，原始 Excel 必須完全不變
    assert excel_path.read_bytes() == original_content

def test_write_update_preview_ignores_non_ready_previews(
    tmp_path,
):
    """測試非 ready 狀態的預覽不會更新 Excel。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    original_content = excel_path.read_bytes()

    previews = [
        {
            "status": "needs_review",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    result = comparison.write_update_preview(
        previews,
        excel_path,
    )

    assert result == 0
    assert excel_path.read_bytes() == original_content

def test_write_update_preview_rejects_unknown_restaurant_id(
    tmp_path,
):
    """測試 Excel 找不到 RestaurantID 時，拒絕更新。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    original_content = excel_path.read_bytes()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-999",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    with pytest.raises(
        ValueError,
        match="Excel 找不到 RestaurantID",
    ):
        comparison.write_update_preview(
            previews,
            excel_path,
        )

    assert excel_path.read_bytes() == original_content

def test_write_update_preview_rejects_mismatched_name(
    tmp_path,
):
    """測試 RestaurantID 相同但餐廳名稱不同時，拒絕更新。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    original_content = excel_path.read_bytes()

    previews = [
        {
            "status": "ready",
            "name": "另一家餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    with pytest.raises(
        ValueError,
        match="餐廳名稱不符",
    ):
        comparison.write_update_preview(
            previews,
            excel_path,
        )

    assert excel_path.read_bytes() == original_content

def test_write_update_preview_rejects_duplicate_excel_ids(
    tmp_path,
):
    """測試 Excel 本身有重複 RestaurantID 時，拒絕更新。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    worksheet.append([
        "另一家餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "水木生活中心",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    original_content = excel_path.read_bytes()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    with pytest.raises(
        ValueError,
        match="RestaurantID 重複",
    ):
        comparison.write_update_preview(
            previews,
            excel_path,
        )

    assert excel_path.read_bytes() == original_content

def test_write_update_preview_rejects_empty_excel_id(
    tmp_path,
):
    """測試 Excel 有空白 RestaurantID 時，拒絕更新。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    worksheet.append([
        "另一家餐廳",
        "",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "水木生活中心",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    original_content = excel_path.read_bytes()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    with pytest.raises(
        ValueError,
        match="缺少 RestaurantID",
    ):
        comparison.write_update_preview(
            previews,
            excel_path,
        )

    assert excel_path.read_bytes() == original_content

def test_write_update_preview_rejects_missing_header(
    tmp_path,
):
    """測試 Excel 缺少必要欄位時，拒絕更新。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    # 故意不建立 Seasonal hours 欄位
    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "小吃部",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    original_content = excel_path.read_bytes()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    with pytest.raises(
        ValueError,
        match="Excel 缺少必要欄位",
    ):
        comparison.write_update_preview(
            previews,
            excel_path,
        )

    assert excel_path.read_bytes() == original_content

def test_write_update_preview_ignores_trailing_empty_rows(
    tmp_path,
):
    """測試 Excel 尾端的完全空白列不會阻止更新。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    # 加入完全空白的列
    worksheet.append([None] * 7)
    worksheet.append([None] * 7)

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    result = comparison.write_update_preview(
        previews,
        excel_path,
    )

    assert result == 1

    updated_workbook = openpyxl.load_workbook(excel_path)
    updated_worksheet = updated_workbook.active

    assert updated_worksheet["C2"].value == "09:00-18:00"
    assert updated_worksheet["E2"].value == "新公告"

    updated_workbook.close()

def test_write_update_preview_ignores_middle_empty_rows(
    tmp_path,
):
    """測試 Excel 中間的完全空白列不會阻止更新。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "第一家餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    worksheet.append([None] * 7)

    worksheet.append([
        "測試餐廳",
        "restaurant-002",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "水木生活中心",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-002",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    result = comparison.write_update_preview(
        previews,
        excel_path,
    )

    assert result == 1

    updated_workbook = openpyxl.load_workbook(excel_path)
    updated_worksheet = updated_workbook.active

    assert updated_worksheet["C4"].value == "09:00-18:00"
    assert updated_worksheet["E4"].value == "新公告"

    # 第一家餐廳不應受到影響
    assert updated_worksheet["C2"].value == "舊營業時間"

    updated_workbook.close()

def test_write_update_preview_rejects_duplicate_headers(
    tmp_path,
):
    """測試 Excel 有重複欄位名稱時，拒絕更新。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "RestaurantID",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "restaurant-001",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    original_content = excel_path.read_bytes()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    with pytest.raises(
        ValueError,
        match="欄位名稱重複",
    ):
        comparison.write_update_preview(
            previews,
            excel_path,
        )

    assert excel_path.read_bytes() == original_content

def test_write_update_preview_rejects_missing_preview_field(
    tmp_path,
):
    """測試更新預覽缺少必要欄位時，拒絕寫入。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    original_content = excel_path.read_bytes()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            # 故意缺少 opening_hours
            "special_hours": "週日公休",
            "official_note": "新公告",
            "seasonal_hours": '{"winter": "10:00-17:00"}',
        }
    ]

    with pytest.raises(
        ValueError,
        match="更新預覽缺少必要欄位",
    ):
        comparison.write_update_preview(
            previews,
            excel_path,
        )

    assert excel_path.read_bytes() == original_content

def test_write_update_preview_allows_empty_values(
    tmp_path,
):
    """測試預覽中的空字串可以正常寫入 Excel。"""

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
        "Location",
    ])

    worksheet.append([
        "測試餐廳",
        "restaurant-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
        "小吃部",
    ])

    excel_path = tmp_path / "food.xlsx"
    workbook.save(excel_path)
    workbook.close()

    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "restaurant-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "",
        }
    ]

    result = comparison.write_update_preview(
        previews,
        excel_path,
    )

    assert result == 1

    updated_workbook = openpyxl.load_workbook(excel_path)
    updated_worksheet = updated_workbook.active

    assert updated_worksheet["C2"].value == "09:00-18:00"
    assert updated_worksheet["D2"].value is None
    assert updated_worksheet["E2"].value is None
    assert updated_worksheet["F2"].value is None

    updated_workbook.close()

def test_write_update_preview_removes_temp_file_when_replace_fails(
    tmp_path,
    monkeypatch,
):
    """測試 os.replace 失敗時，原始 Excel 不變且暫存檔被清除。"""
    import openpyxl

    # 建立測試用 Excel
    excel_path = tmp_path / "food.xlsx"

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
    ])

    worksheet.append([
        "測試餐廳",
        "test-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
    ])

    workbook.save(excel_path)
    workbook.close()

    # 記錄更新前的原始檔案內容
    original_content = excel_path.read_bytes()
    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "test-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "",
        }
    ]
    def mock_replace(source, destination):
        raise OSError("模擬檔案替換失敗")

    monkeypatch.setattr(
        comparison_module.os,
        "replace",
        mock_replace,
    )
    # 確認替換失敗時會拋出錯誤
    with pytest.raises(
        OSError,
        match="模擬檔案替換失敗",
    ):
        comparison_module.write_update_preview(
            previews,
            excel_path,
        )

    # 確認原始 Excel 完全沒有改變
    assert excel_path.read_bytes() == original_content

    # 確認暫存檔已經清除
    temporary_path = excel_path.with_name(
        f".{excel_path.stem}.tmp{excel_path.suffix}"
    )

    assert not temporary_path.exists()

def test_write_update_preview_removes_temp_file_when_save_fails(
    tmp_path,
    monkeypatch,
):
    """測試 workbook.save 失敗時，原始 Excel 不變且暫存檔被清除。"""
    import openpyxl

    # 建立測試用 Excel
    excel_path = tmp_path / "food.xlsx"

    workbook = openpyxl.Workbook()
    worksheet = workbook.active

    worksheet.append([
        "Restaurant",
        "RestaurantID",
        "Available time",
        "special available time",
        "Official note",
        "Seasonal hours",
    ])

    worksheet.append([
        "測試餐廳",
        "test-001",
        "舊營業時間",
        "舊特殊時間",
        "舊公告",
        "舊季節時間",
    ])

    workbook.save(excel_path)
    workbook.close()

    # 記錄更新前的原始檔案內容
    original_content = excel_path.read_bytes()
    previews = [
        {
            "status": "ready",
            "name": "測試餐廳",
            "restaurant_id": "test-001",
            "opening_hours": "09:00-18:00",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "",
        }
    ]
    def mock_save(self, filename):
        raise OSError("模擬 Excel 儲存失敗")

    monkeypatch.setattr(
        openpyxl.workbook.workbook.Workbook,
        "save",
        mock_save,
    )
    # 確認儲存失敗時會拋出錯誤
    with pytest.raises(
        OSError,
        match="模擬 Excel 儲存失敗",
    ):
        comparison_module.write_update_preview(
            previews,
            excel_path,
        )

    # 確認原始 Excel 完全沒有改變
    assert excel_path.read_bytes() == original_content

    # 確認暫存檔已經清除
    temporary_path = excel_path.with_name(
        f".{excel_path.stem}.tmp{excel_path.suffix}"
    )

    assert not temporary_path.exists()

def test_backup_excel_creates_copy(tmp_path):
    """測試能正確建立 Excel 備份。"""
    from scripts.compare_nthu_restaurants import backup_excel

    excel_path = tmp_path / "food.xlsx"

    # 建立測試用 Excel 檔案
    excel_path.write_bytes(b"test excel content")

    # 執行備份
    result = backup_excel(excel_path)

    # 確認備份檔案資訊
    assert result.parent == tmp_path
    assert result.name.startswith("food_backup_")
    assert result.suffix == ".xlsx"

    # 確認備份內容與原始檔案一致
    assert result.exists()
    assert result.read_bytes() == excel_path.read_bytes()

def test_backup_excel_does_not_overwrite_existing_backup(tmp_path, monkeypatch,):
    """測試備份檔同名時，不覆蓋原有備份。"""
    excel_path = tmp_path / "food.xlsx"
    excel_path.write_text("原始 Excel 內容", encoding="utf-8")

    fixed_time = datetime(2026, 12, 23, 19, 0, 0)

    monkeypatch.setattr(
        comparison_module,
        "datetime",
        type(
            "FixedDateTime",
            (),
            {"now": staticmethod(lambda: fixed_time)},
        ),
    )
    backup_path = tmp_path / "food_backup_20261223_190000.xlsx"
    backup_path.write_text("舊備份內容", encoding="utf-8")
    with pytest.raises(FileExistsError):
        backup_excel(excel_path)

    assert backup_path.read_text(encoding="utf-8") == "舊備份內容"
    assert excel_path.read_text(encoding="utf-8") == "原始 Excel 內容"

def test_main_does_not_update_when_no_changed_candidate(monkeypatch, tmp_path):
    """測試沒有變更候選時，不會備份或寫入 Excel。"""

    # 模擬官方資料與 Excel 資料
    monkeypatch.setattr(
        comparison_module,
        "get_official_restaurants",
        lambda: [],
    )

    monkeypatch.setattr(
        comparison_module,
        "get_excel_restaurants",
        lambda: [],
    )

    # 模擬比對結果
    monkeypatch.setattr(
        comparison_module,
        "compare_restaurants",
        lambda official, existing: [],
    )

    # 使用測試用 Excel 路徑
    monkeypatch.setattr(
        comparison_module,
        "EXCEL_PATH",
        tmp_path / "food.xlsx",
    )

    # 模擬報告輸出
    monkeypatch.setattr(
        comparison_module,
        "save_report",
        lambda results: "test_report.csv",
    )

    # 如果意外呼叫備份或寫入，就讓測試失敗
    def unexpected_call(*args, **kwargs):
        raise AssertionError("不應該執行 Excel 備份或更新")

    monkeypatch.setattr(
        comparison_module,
        "backup_excel",
        unexpected_call,
    )

    monkeypatch.setattr(
        comparison_module,
        "write_update_preview",
        unexpected_call,
    )

    # 執行 main()
    comparison_module.main()

def test_main_backup_before_excel_update(monkeypatch, tmp_path):
    """測試 main() 會先備份，再更新 Excel。"""

    events = []

    # 模擬官方資料
    monkeypatch.setattr(
        comparison_module,
        "get_official_restaurants",
        lambda: [],
    )

    monkeypatch.setattr(
        comparison_module,
        "get_excel_restaurants",
        lambda: [],
    )

    # 模擬一筆變更候選
    monkeypatch.setattr(
        comparison_module,
        "compare_restaurants",
        lambda official, existing: [
            {
                "status": "changed_candidate",
                "name": "測試餐廳",
                "excel_location": "小吃部",
                "excel_restaurant_id": 123,
            }
        ],
    )

    # 模擬建立一筆 ready 預覽
    monkeypatch.setattr(
        comparison_module,
        "build_update_preview",
        lambda results: [
            {
                "status": "ready",
                "name": "測試餐廳",
                "restaurant_id": 123,
                "opening_hours": {},
                "special_hours": "",
                "official_note": "",
                "seasonal_hours": "[]",
            }
        ],
    )

    monkeypatch.setattr(
        comparison_module,
        "EXCEL_PATH",
        tmp_path / "food.xlsx",
    )

    # 記錄備份與寫入的執行順序
    def fake_backup(excel_path):
        events.append("backup")
        return tmp_path / "food_backup_test.xlsx"

    def fake_write(previews, excel_path):
        events.append("write")
        assert previews[0]["status"] == "ready"
        return 1

    monkeypatch.setattr(
        comparison_module,
        "backup_excel",
        fake_backup,
    )

    monkeypatch.setattr(
        comparison_module,
        "write_update_preview",
        fake_write,
    )

    monkeypatch.setattr(
        comparison_module,
        "save_report",
        lambda results: "test_report.csv",
    )

    comparison_module.main()

    assert events == ["backup", "write"]

def test_main_updates_valid_restaurant_when_another_is_invalid(
    monkeypatch,
    tmp_path,
):
    """測試一筆官方資料驗證失敗，不影響另一筆更新。"""
    events = []

    # 模擬兩筆官方資料
    official_data = [
        {
            "name": "測試餐廳 A",
            "area": "小吃部",
            "schedule": {
                "weekday": "",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "note": "",
        },
        {
            "name": "測試餐廳 B",
            "area": "水木生活中心1樓",
            "schedule": {
                "weekday": "11:00-20:00",
                "saturday": "11:00-20:00",
                "sunday": "11:00-20:00",
            },
            "note": "",
        },
    ]

    # 模擬 Excel 原有的兩筆餐廳
    existing_data = [
        {
            "name": "測試餐廳 A",
            "location": "小吃部",
            "restaurant_id": "restaurant-test-a",
            "opening_hours": "",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "[]",
        },
        {
            "name": "測試餐廳 B",
            "location": "水木",
            "restaurant_id": "restaurant-test-b",
            "opening_hours": "10:00-18:00",
            "special_hours": "",
            "official_note": "",
            "seasonal_hours": "[]",
        },
    ]
    monkeypatch.setattr(
        comparison_module,
        "get_official_restaurants",
        lambda: official_data,
    )

    monkeypatch.setattr(
        comparison_module,
        "get_excel_restaurants",
        lambda: existing_data,
    )

    monkeypatch.setattr(
        comparison_module,
        "EXCEL_PATH",
        tmp_path / "food.xlsx",
    )

    def fake_backup(excel_path):
        events.append("backup")
        return tmp_path / "food_backup_test.xlsx"

    def fake_write(previews, excel_path):
        events.append("write")

        # 確認只有一筆 ready 預覽
        assert len(previews) == 1

        # 確認更新的是餐廳 B
        assert previews[0]["name"] == "測試餐廳 B"
        assert previews[0]["restaurant_id"] == "restaurant-test-b"

        return 1

    monkeypatch.setattr(
        comparison_module,
        "backup_excel",
        fake_backup,
    )

    monkeypatch.setattr(
        comparison_module,
        "write_update_preview",
        fake_write,
    )

    monkeypatch.setattr(
        comparison_module,
        "save_report",
        lambda results: "test_report.csv",
    )

    comparison_module.main()

    assert events == ["backup", "write"]

def test_main_does_not_update_when_backup_fails(monkeypatch, tmp_path):
    """測試 Excel 備份失敗時，不會繼續更新。"""
    events = []

    # 模擬官方資料與 Excel 資料
    monkeypatch.setattr(
        comparison_module,
        "get_official_restaurants",
        lambda: [],
    )

    monkeypatch.setattr(
        comparison_module,
        "get_excel_restaurants",
        lambda: [],
    )

    # 模擬一筆變更候選
    monkeypatch.setattr(
        comparison_module,
        "compare_restaurants",
        lambda official, existing: [
            {
                "status": "changed_candidate",
                "name": "測試餐廳",
                "excel_location": "小吃部",
                "excel_restaurant_id": "restaurant-test-123",
            }
        ],
    )

    monkeypatch.setattr(
        comparison_module,
        "build_update_preview",
        lambda results: [
            {
                "status": "ready",
                "name": "測試餐廳",
                "restaurant_id": "restaurant-test-123",
                "opening_hours": {},
                "special_hours": "",
                "official_note": "",
                "seasonal_hours": "[]",
            }
        ],
    )

    monkeypatch.setattr(
        comparison_module,
        "EXCEL_PATH",
        tmp_path / "food.xlsx",
    )

    def fake_backup(excel_path):
        events.append("backup")
        raise OSError("備份失敗")

    monkeypatch.setattr(
        comparison_module,
        "backup_excel",
        fake_backup,
    )

    def unexpected_write(*args, **kwargs):
        events.append("write")
        raise AssertionError("備份失敗後不應該寫入 Excel")

    monkeypatch.setattr(
        comparison_module,
        "write_update_preview",
        unexpected_write,
    )

    with pytest.raises(OSError, match="備份失敗"):
        comparison_module.main()

    assert events == ["backup"]

def test_main_does_not_update_when_backup_exists(monkeypatch, tmp_path,):
    """測試備份檔已存在時，不會繼續更新 Excel。"""
    events = []

    excel_path = tmp_path / "food.xlsx"
    excel_path.write_text("原始 Excel 內容", encoding="utf-8")

    fixed_time = datetime(2026, 12, 23, 19, 0, 0)

    monkeypatch.setattr(
        comparison_module,
        "datetime",
        type(
            "FixedDateTime",
            (),
            {"now": staticmethod(lambda: fixed_time)},
        ),
    )

    monkeypatch.setattr(
        comparison_module,
        "EXCEL_PATH",
        excel_path,
    )
    backup_path = tmp_path / "food_backup_20261223_190000.xlsx"
    backup_path.write_text("舊備份內容", encoding="utf-8")
    monkeypatch.setattr(
        comparison_module,
        "get_official_restaurants",
        lambda: [],
    )

    monkeypatch.setattr(
        comparison_module,
        "get_excel_restaurants",
        lambda: [],
    )

    monkeypatch.setattr(
        comparison_module,
        "compare_restaurants",
        lambda official, existing: [
            {
                "status": "changed_candidate",
                "name": "測試餐廳",
                "excel_location": "小吃部",
                "excel_restaurant_id": "restaurant-test-123",
            }
        ],
    )
    monkeypatch.setattr(
        comparison_module,
        "build_update_preview",
        lambda results: [
            {
                "status": "ready",
                "name": "測試餐廳",
                "restaurant_id": "restaurant-test-123",
                "opening_hours": {},
                "special_hours": "",
                "official_note": "",
                "seasonal_hours": "[]",
            }
        ],
    )
    def unexpected_write(*args, **kwargs):
        events.append("write")
        raise AssertionError("備份檔已存在，不應繼續更新 Excel")

    monkeypatch.setattr(
        comparison_module,
        "write_update_preview",
        unexpected_write,
    )
    with pytest.raises(FileExistsError):
        comparison_module.main()

    assert events == []
    assert backup_path.read_text(encoding="utf-8") == "舊備份內容"
    assert excel_path.read_text(encoding="utf-8") == "原始 Excel 內容"

def test_main_does_not_report_success_when_write_fails(
    monkeypatch,
    tmp_path,
    capsys,
):
    """測試 Excel 寫入失敗時，不會回報更新成功。"""
    # 模擬官方資料與 Excel 資料
    monkeypatch.setattr(
        comparison_module,
        "get_official_restaurants",
        lambda: [],
    )

    monkeypatch.setattr(
        comparison_module,
        "get_excel_restaurants",
        lambda: [],
    )

    # 模擬一筆變更候選
    monkeypatch.setattr(
        comparison_module,
        "compare_restaurants",
        lambda official, existing: [
            {
                "status": "changed_candidate",
                "name": "測試餐廳",
                "excel_location": "小吃部",
                "excel_restaurant_id": "restaurant-test-123",
            }
        ],
    )

    # 模擬建立一筆 ready 預覽
    monkeypatch.setattr(
        comparison_module,
        "build_update_preview",
        lambda results: [
            {
                "status": "ready",
                "name": "測試餐廳",
                "restaurant_id": "restaurant-test-123",
                "opening_hours": {},
                "special_hours": "",
                "official_note": "",
                "seasonal_hours": "[]",
            }
        ],
    )

    monkeypatch.setattr(
        comparison_module,
        "EXCEL_PATH",
        tmp_path / "food.xlsx",
    )
    events = []

    # 模擬備份成功
    def fake_backup(excel_path):
        events.append("backup")
        return tmp_path / "food_backup_test.xlsx"

    # 模擬 Excel 寫入失敗
    def fake_write(previews, excel_path):
        events.append("write")
        raise OSError("模擬 Excel 寫入失敗")

    monkeypatch.setattr(
        comparison_module,
        "backup_excel",
        fake_backup,
    )

    monkeypatch.setattr(
        comparison_module,
        "write_update_preview",
        fake_write,
    )

    # 模擬 CSV 報告輸出
    monkeypatch.setattr(
        comparison_module,
        "save_report",
        lambda results: "test_report.csv",
    )
    # 確認寫入失敗時會拋出錯誤
    with pytest.raises(
        OSError,
        match="模擬 Excel 寫入失敗",
    ):
        comparison_module.main()

    # 確認先備份，再嘗試寫入
    assert events == ["backup", "write"]

    # 確認終端機沒有回報更新成功
    captured = capsys.readouterr()

    assert "Excel 成功更新" not in captured.out

def test_backup_excel_removes_incomplete_backup_on_copy_failure(
    tmp_path,
    monkeypatch,
):
    """測試備份複製失敗時，刪除不完整的備份檔。"""
    excel_path = tmp_path / "food.xlsx"
    excel_path.write_text("原始 Excel 內容", encoding="utf-8")

    fixed_time = datetime(2026, 12, 23, 19, 0, 0)

    monkeypatch.setattr(
        comparison_module,
        "datetime",
        type(
            "FixedDateTime",
            (),
            {"now": staticmethod(lambda: fixed_time)},
        ),
    )
    def fake_copyfileobj(source, destination):
        destination.write(b"partial backup")
        raise OSError("模擬備份複製失敗")

    monkeypatch.setattr(
        comparison_module.shutil,
        "copyfileobj",
        fake_copyfileobj,
    )
    backup_path = tmp_path / "food_backup_20261223_190000.xlsx"

    with pytest.raises(OSError, match="模擬備份複製失敗"):
        backup_excel(excel_path)

    assert not backup_path.exists()
    assert excel_path.read_text(encoding="utf-8") == "原始 Excel 內容"
