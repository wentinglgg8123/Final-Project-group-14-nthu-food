"""Real Chromium checks for shared restaurant data on desktop and mobile screens."""

from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.parse import parse_qs, urlparse
from urllib.request import urlopen

from openpyxl import Workbook, load_workbook
from playwright.sync_api import expect, sync_playwright
import pytest

from food_picker.defaults import load_default_catalog
from food_picker.excel import EXCEL_HEADERS, OFFICIAL_NOTE_HEADER, SCHEDULE_HEADERS, SEASONAL_HOURS_HEADER

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[1]
APP_URL = os.environ.get("FOOD_PICKER_TEST_URL", "http://127.0.0.1:8501")
MIME_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
RESULT = 'section[aria-label="餐廳推薦結果"]'


def _server_ready() -> bool:
    try:
        with urlopen(f"{APP_URL}/_stcore/health", timeout=1) as response:
            return response.status == 200 and response.read() == b"ok"
    except (OSError, URLError):
        return False


@pytest.fixture(scope="module")
def app_url(tmp_path_factory):
    """Reuse a running local app, or start and clean up this fixture's own server."""
    if _server_ready():
        yield APP_URL
        return
    log_path = tmp_path_factory.mktemp("streamlit") / "server.log"
    environment = os.environ.copy()
    environment["SUPABASE_URL"] = "https://example.supabase.co"
    environment["SUPABASE_ANON_KEY"] = "test-anon-key"
    with log_path.open("w+") as log:
        process = subprocess.Popen(
            [
                sys.executable, "-m", "streamlit", "run", "app.py",
                "--server.port", "8501", "--server.headless", "true",
                "--browser.gatherUsageStats", "false",
            ],
            cwd=ROOT,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 30
            while not _server_ready():
                if process.poll() is not None or time.monotonic() >= deadline:
                    log.seek(0)
                    pytest.fail(f"Streamlit did not become ready:\n{log.read()}")
                time.sleep(0.2)
            yield APP_URL
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        options = {"headless": True, "args": ["--no-sandbox"]}
        if executable := os.environ.get("CHROMIUM_PATH"):
            options["executable_path"] = executable
        instance = playwright.chromium.launch(**options)
        yield instance
        instance.close()


@pytest.fixture(params=[{"width": 1440, "height": 1000}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
def page(browser, app_url, request):
    context = browser.new_context(viewport=request.param, accept_downloads=True)
    context.add_init_script('localStorage.setItem("nthu-food:tutorial-hidden", "true")')
    page = context.new_page()
    page.set_default_timeout(15_000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(app_url)
    _wait_for_catalog_load(page)
    try:
        yield page
        assert errors == [], f"Uncaught browser errors: {errors}"
        widths = page.evaluate("""() => ({
            viewport: window.innerWidth,
            document: document.documentElement.scrollWidth,
            main: document.querySelector('[data-testid="stMain"]').scrollWidth,
            mainClient: document.querySelector('[data-testid="stMain"]').clientWidth
        })""")
        assert widths["document"] <= widths["viewport"] + 1, widths
        assert widths["main"] <= widths["mainClient"] + 1, widths
    finally:
        context.close()


def _workbook(rows, *, extra_sheet=False) -> bytes:
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    if extra_sheet:
        second = workbook.create_sheet("第二張不應載入")
        second.append(EXCEL_HEADERS)
        second.append(["第二張不應載入", "Gongguan", "Bento", 1])
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def _catalog_bytes() -> bytes:
    return _workbook([
        EXCEL_HEADERS,
        ["測試旗標完整店", "Gongguan", "Bento", 2, "O", "O", "O", "O", "O", "25.01826359388706, 121.5310917601049", "測試學生優惠"],
        ["測試缺少節奏店", "Gongguan", "Bento", 2, "O", "O", "O", "", "O", "25.04, 121.55", "第二間測試店家"],
        ["測試別區店", "Shida", "Steak", 4, "", "O", "O", "", "O", "25.05, 121.56", ""],
    ], extra_sheet=True)


def _upload(page, content: bytes, filename="測試餐廳.xlsx"):
    page.get_by_role("button", name="匯入 Excel 名單", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dialog.locator('input[type="file"]').set_input_files(
        {"name": filename, "mimeType": MIME_XLSX, "buffer": content}
    )
    confirm = dialog.get_by_role("button", name="確認匯入", exact=True)
    expect(confirm).to_be_enabled()
    confirm.click()
    return dialog


def _import_catalog(page):
    dialog = _upload(page, _catalog_bytes())
    expect(dialog).not_to_be_visible()
    expect(page.get_by_text("已匯入 3 間餐廳，開始你的美食探索。", exact=True)).to_be_visible()
    _expect_count(page, 3)


def _show_filter_group(page, label):
    if label in ("地點", "食物種類"):
        page.get_by_role("tab", name=label, exact=True).click()
    toolbar = page.get_by_role("toolbar", name=label, exact=True)
    expect(toolbar).to_be_visible()
    return toolbar


def _expect_cleared_filters(page):
    for label in ("地點", "食物種類", "價格等級", "用餐情境", "用餐節奏"):
        group = _show_filter_group(page, label)
        expect(group.get_by_role("button", pressed=True)).to_have_count(0)


def _select_pills(page, label, values):
    _show_filter_group(page, label)
    for value in values:
        _wait_idle(page)
        button = page.get_by_role("toolbar", name=label, exact=True).get_by_role(
            "button", name=value, exact=True
        )
        expect(button).to_have_attribute("aria-pressed", "false")
        button.click()
        expect(button).to_have_attribute("aria-pressed", "true")
        _wait_idle(page)


def _toggle_pill_off(page, label, value):
    _show_filter_group(page, label)
    _wait_idle(page)
    button = page.get_by_role("toolbar", name=label, exact=True).get_by_role(
        "button", name=value, exact=True
    )
    expect(button).to_have_attribute("aria-pressed", "true")
    button.click()
    expect(button).to_have_attribute("aria-pressed", "false")
    _wait_idle(page)


def _wait_idle(page):
    expect(page.get_by_test_id("stApp")).to_have_attribute("data-test-script-state", "notRunning")


def _wait_for_catalog_load(page):
    # The browser's tutorial preference triggers a second render on every fresh page.
    expect(page.get_by_role("button", name="幫我決定這一餐", exact=True)).to_be_visible(timeout=15_000)
    expect(page.locator(".st-key-tutorial_read")).to_have_count(0)
    _wait_idle(page)


def _open_expander(page, title):
    _wait_idle(page)
    label = page.get_by_text(title, exact=True)
    label.click()
    # Wait for the expanding panel to settle before clicking a control inside it.
    label.evaluate("""async label => {
        const panel = label.closest('[data-testid="stExpander"]');
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        await Promise.allSettled(panel.getAnimations({subtree: true})
            .filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished));
    }""")


def _query(page, value):
    query = page.get_by_role("textbox", name="搜尋店家", exact=True)
    query.fill(value)
    query.press("Enter")
    return query


def _expect_count(page, count, available=None):
    available = count if available is None else available
    _wait_idle(page)
    counter = page.get_by_text(f"{count} 間符合條件 · {available} 間可推薦", exact=True)
    expect(counter).to_have_count(1)
    expect(counter).to_be_visible()


def _download_rows(page, button_name, destination):
    with page.expect_download() as event:
        page.get_by_role("button", name=button_name, exact=True).click()
    event.value.save_as(destination)
    workbook = load_workbook(destination, read_only=True)
    rows = list(workbook.active.values)
    workbook.close()
    return rows


def test_random_draw_wheel_uses_full_pool_and_allows_repeats(page):
    expect(page.get_by_text("FOODFLIX", exact=True)).to_have_count(0)
    expect(page.get_by_role("combobox")).to_have_count(0)
    toolbar = page.get_by_role("toolbar", name="食物種類", exact=True)
    expect(toolbar).not_to_be_visible()
    _show_filter_group(page, "食物種類")
    expect(toolbar.get_by_role("button")).to_have_count(33)
    _show_filter_group(page, "地點")
    expect(toolbar).not_to_be_visible()
    page.locator(".stMain").evaluate("e => e.scrollTo({top: 0, behavior: 'instant'})")
    search_bounds = page.get_by_role("textbox", name="搜尋店家", exact=True).bounding_box()
    filter_bounds = page.locator(".st-key-filters_panel").bounding_box()
    assert search_bounds is not None and filter_bounds is not None
    assert 0 <= search_bounds["y"] < filter_bounds["y"] < page.viewport_size["height"]
    for label in ("地點", "食物種類"):
        expect(page.get_by_role("tab", name=label, exact=True)).to_be_visible()
    _expect_count(page, 119)
    page.get_by_role("switch", name="加權推薦", exact=True).uncheck()
    _wait_idle(page)
    pool = page.locator(".wheel-entries li").all_text_contents()
    expected = [restaurant.name for restaurant in load_default_catalog().restaurants if not restaurant.is_closed]
    assert len(pool) == 119
    assert sorted(pool) == sorted(expected)
    assert pool != expected
    expect(page.locator(".wheel-label")).to_have_text(pool)
    assert page.locator(".wheel-label").evaluate_all(
        """async labels => {
            await document.fonts.ready;
            const context = document.createElement('canvas').getContext('2d');
            const probe = document.createElement('span');
            const text = document.createTextNode('');
            const baseline = document.createElement('span');
            baseline.style.cssText = 'display:inline-block;width:0;height:0;vertical-align:baseline';
            probe.style.cssText = 'position:fixed;top:0;left:0;visibility:hidden;white-space:nowrap';
            probe.append(text, baseline);
            document.body.append(probe);
            try {
                return labels.filter(label => /[\\u3400-\\u9fff]/.test(label.textContent)).every(label => {
                    const style = getComputedStyle(label);
                    for (const property of ['fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'paddingTop', 'paddingBottom']) {
                        probe.style[property] = style[property];
                    }
                    text.textContent = label.textContent;
                    const box = probe.getBoundingClientRect();
                    const y = baseline.getBoundingClientRect().top;
                    context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
                    const ink = context.measureText(text.textContent);
                    return y - ink.actualBoundingBoxAscent >= box.top &&
                        y + ink.actualBoundingBoxDescent <= box.bottom;
                });
            } finally {
                probe.remove();
            }
        }"""
    )
    expect(page.locator(".wheel-spoke").first).to_have_css("clip-path", re.compile(r"^polygon\("))
    expect(page.get_by_role("button", name="下載完整名單", exact=True)).to_be_visible()
    wheel = page.locator(".restaurant-wheel")
    button = page.get_by_role("button", name="幫我決定這一餐", exact=True)
    button_box, wheel_box = button.bounding_box(), wheel.bounding_box()
    assert button_box and wheel_box
    assert button_box["y"] + button_box["height"] <= wheel_box["y"]
    assert button_box["height"] >= 52 and button_box["width"] >= wheel_box["width"]
    assert button_box["x"] + button_box["width"] / 2 == pytest.approx(
        wheel_box["x"] + wheel_box["width"] / 2, abs=1
    )
    button.click()
    result = page.locator(f"{RESULT} h2")
    rotor = wheel.locator(".wheel-rotor")
    face = wheel.locator(".wheel-face")
    result.wait_for(state="attached")
    expect(result).to_be_hidden()
    expect(page.locator(".st-key-pick_meal button")).to_be_hidden()
    expect(face).to_have_css("transform", "none")
    expect(page.locator(".st-key-recent_recommendations")).to_be_hidden()
    early, late = rotor.evaluate(
        """async element => {
            const spin = element.getAnimations()[0];
            spin.pause();
            await spin.ready;
            const time = spin.currentTime;
            const duration = spin.effect.getTiming().duration;
            const progress = fraction => {
                spin.currentTime = duration * fraction;
                return spin.effect.getComputedTiming().progress;
            };
            const early = progress(0.25) - progress(0.15);
            const late = progress(0.95) - progress(0.85);
            spin.currentTime = time;
            return [early, late];
        }"""
    )
    assert early > late > 0
    page.get_by_role("button", name="下一頁", exact=True).click()
    _wait_idle(page)
    expect(result).to_be_hidden()
    expect(wheel.locator(".wheel-label")).to_have_text(pool)
    rotor.evaluate("element => element.getAnimations()[0].play()")
    expect(wheel).to_have_attribute("data-wheel-stopped", "")
    expect(page.get_by_role("button", name="再抽一次", exact=True)).to_be_visible()
    expect(result).to_be_visible()
    previous = result.inner_text()
    winner_label = wheel.locator(".wheel-winner .wheel-label")
    expect(winner_label).to_have_text(previous)
    expect(winner_label).to_be_visible()
    expect(rotor).to_have_css("background-image", re.compile(r"rgb\(243, 207, 131\)"))
    expect(face).to_have_css("transform", "matrix(3.6, 0, 0, 3.6, 0, 0)")
    expect(wheel.locator(".wheel-focus-name")).to_have_count(0)
    visible_labels = wheel.locator(".wheel-label:visible")
    assert 1 < visible_labels.count() < len(pool)
    winner_index = pool.index(previous)
    for offset in (-1, 1):
        neighbor = wheel.locator(f'.wheel-label[data-wheel-index="{(winner_index + offset) % len(pool)}"]')
        expect(neighbor).to_be_visible()
        expect(neighbor).to_have_css("font-weight", "650")
    expect(winner_label).to_have_css("font-weight", "650")
    assert visible_labels.evaluate_all(
        """labels => labels.some(label => {
            const end = parseFloat(label.style.getPropertyValue('--wheel-zoom-label-end'));
            const frame = label.closest('.wheel-viewport').getBoundingClientRect();
            return end < frame.width * 0.455;
        })"""
    )
    assert visible_labels.evaluate_all(
        """labels => labels.every(label => {
            const box = label.getBoundingClientRect();
            const frame = label.closest('.wheel-viewport').getBoundingClientRect();
            const scale = Number(label.style.getPropertyValue('--wheel-zoom-label-scale'));
            const end = parseFloat(label.style.getPropertyValue('--wheel-zoom-label-end'));
            const style = getComputedStyle(label);
            const innerRadius = end - parseFloat(style.width) * scale;
            const halfHeight = parseFloat(style.height) * scale / 2;
            const sectorSlope = Math.tan(Math.PI / 119);
            return box.left >= frame.left && box.right <= frame.right &&
                box.top >= frame.top && box.bottom <= frame.bottom &&
                halfHeight < innerRadius * sectorSlope &&
                label.scrollWidth <= label.clientWidth && label.scrollHeight <= label.clientHeight;
        })"""
    )
    assert face.evaluate(
        """element => {
            const wheel = element.closest('.restaurant-wheel').getBoundingClientRect();
            const face = element.getBoundingClientRect();
            return Math.abs(face.top - wheel.top) < 1 &&
                Math.abs((face.left + face.width / 2) - (wheel.left + wheel.width / 2)) < 1;
        }"""
    )
    angle = rotor.evaluate(
        """element => {
            const rotation = new DOMMatrix(getComputedStyle(element).transform);
            return Math.atan2(rotation.b, rotation.a) * 180 / Math.PI;
        }"""
    )
    assert previous in pool
    assert (angle + 360) % 360 == pytest.approx(
        (-pool.index(previous) * 360 / len(pool)) % 360, abs=1e-4
    )
    for _ in range(3):
        page.get_by_role("button", name="再抽一次", exact=True).click()
        expect(result).to_be_visible()
        expect(wheel.locator(".wheel-label")).to_have_text(pool)
        previous = result.inner_text()
        expect(winner_label).to_have_text(previous)
        assert previous in pool
    page.get_by_text("輪盤動畫", exact=True).click()
    expect(page.locator(".restaurant-wheel")).to_have_count(0)
    _wait_idle(page)
    page.get_by_role("button", name="再抽一次", exact=True).click()
    _wait_idle(page)
    expect(result).to_be_visible()
    page.locator("summary").filter(has_text="最近推薦").click()
    expect(page.get_by_role("heading", name="最近推薦", exact=True)).to_be_visible()


def test_actual_location_genre_price_and_occasion_filters_then_reset(page):
    _select_pills(page, "地點", ["小吃部"])
    _expect_count(page, 9)
    _select_pills(page, "食物種類", ["速食"])
    _expect_count(page, 1)
    _select_pills(page, "價格等級", ["🪙🪙"])
    _select_pills(page, "用餐情境", ["一個人吃", "聚餐"])
    _expect_count(page, 1)
    page.get_by_role("button", name="幫我決定這一餐", exact=True).click()
    expect(page.locator(f"{RESULT} h2")).to_have_text("麥當勞")
    expect(page.locator(RESULT)).to_contain_text("🪙🪙 · NT$100–200")
    expect(page.locator(RESULT)).to_contain_text("7:00~24:00")
    query = _query(page, "不存在的餐廳")
    _expect_count(page, 0)
    expect(page.get_by_role("button", name="幫我決定這一餐", exact=True)).to_be_disabled()
    page.get_by_role("button", name="清除全部條件", exact=True).click()
    _expect_count(page, 119)
    expect(query).to_have_value("")
    _expect_cleared_filters(page)


def test_rich_import_matches_any_selected_context_and_pace_and_restores_defaults(page):
    _import_catalog(page)
    _select_pills(page, "地點", ["公館"])
    _select_pills(page, "食物種類", ["便當"])
    _select_pills(page, "價格等級", ["🪙🪙"])
    _select_pills(page, "用餐情境", ["一個人吃", "約會", "聚餐"])
    _select_pills(page, "用餐節奏", ["快速上菜", "慢慢享用"])
    _expect_count(page, 2)
    page.get_by_role("button", name="幫我決定這一餐", exact=True).click()
    expect(page.locator(f"{RESULT} h2")).to_contain_text(re.compile("測試(旗標完整店|缺少節奏店)"))
    expect(page.locator(RESULT)).to_contain_text("測試學生優惠")
    link = page.get_by_role("link", name="在 Google 地圖查看", exact=True)
    expect(link).to_be_visible()
    query = parse_qs(urlparse(link.get_attribute("href")).query)["query"][0]
    assert "測試" in query and "公館" in query
    page.get_by_role("button", name="重算加權推薦", exact=True).click()
    expect(page.locator(f"{RESULT} h2")).to_contain_text(re.compile("測試(旗標完整店|缺少節奏店)"))
    page.get_by_role("button", name="恢復內建名單", exact=True).click()
    _expect_count(page, 119)
    expect(page.get_by_role("button", name="恢復內建名單", exact=True)).not_to_be_visible()
    expect(page.locator(RESULT)).not_to_be_visible()
    expect(page.get_by_role("tab", name="食物種類", exact=True)).to_be_visible()


def test_invalid_import_preserves_the_current_custom_catalog(page):
    _import_catalog(page)
    dialog = _upload(page, _workbook([["錯誤欄位"], ["沒有必要表頭"]]), "錯誤欄位.xlsx")
    expect(dialog.get_by_text(re.compile("缺少必要欄位"))).to_be_visible()
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    _expect_count(page, 3)
    expect(page.get_by_text(re.compile(r"目前名單：.*測試餐廳\.xlsx"))).to_be_visible()


def test_page_reload_returns_to_original_bundled_catalog(page):
    _import_catalog(page)
    page.reload()
    _wait_for_catalog_load(page)
    _expect_count(page, 119)
    expect(page.get_by_role("button", name="恢復內建名單", exact=True)).not_to_be_visible()
    expect(page.get_by_role("button", name="下載完整名單", exact=True)).to_be_visible()


def test_full_source_template_and_filtered_downloads_are_real_workbooks(page, tmp_path):
    original_path = tmp_path / "food.xlsx"
    _download_rows(page, "下載完整名單", original_path)
    assert original_path.read_bytes() == (ROOT / "data" / "food.xlsx").read_bytes()
    workbook = load_workbook(original_path, read_only=True)
    source_rows = [row for row in workbook.active.values if row[0]]
    workbook.close()
    assert source_rows[0][:11] == ("Restaurant", "Location", "Gener", "Price", "OnePerson", "Dating", "Gathering", "FastServe", "SlowEat", "Available time", "special available time")
    assert len(source_rows) == 120

    page.get_by_role("button", name="匯入 Excel 名單", exact=True).click()
    expect(page.get_by_role("dialog")).to_be_visible()
    template = _download_rows(page, "下載 Excel 範本", tmp_path / "template.xlsx")
    assert template[0] == EXCEL_HEADERS + SCHEDULE_HEADERS + OFFICIAL_NOTE_HEADER + SEASONAL_HOURS_HEADER
    assert len(template) == 3
    assert all(row[0].startswith("示範・") for row in template[1:])
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).not_to_be_visible()

    _select_pills(page, "地點", ["小吃部"])
    _expect_count(page, 9)
    _open_expander(page, "查看全部符合條件的餐廳（9 間）")
    rows = _download_rows(page, "匯出篩選名單", tmp_path / "filtered.xlsx")
    assert rows[0] == EXCEL_HEADERS + SCHEDULE_HEADERS + OFFICIAL_NOTE_HEADER + SEASONAL_HOURS_HEADER + ("RestaurantID",)
    assert all(row[-1].startswith("restaurant-") for row in rows[1:])
    assert len(rows) == 10
    assert all(row[1] == "小吃部" for row in rows[1:])
    assert {row[0] for row in rows[1:]} == {"包子商行", "麥當勞", "比司多早午餐", "7-ELEVEN", "漢城異國美食", "蘇記牛肉麵", "一番快餐", "好富熟成黑咖哩.台式蓋飯", "珈名鮮茶"}
    assert sum(row[3] == 1.5 for row in rows[1:]) == 5
    assert "Available time" in rows[0] and "special available time" in rows[0]
    assert rows[1][rows[0].index("Available time")] == "7:30~19:30"
    assert rows[1][rows[0].index("special available time")] == "假日8:30~14:30"
    assert all(row[3] is None or 1 <= row[3] <= 5 for row in rows[1:])


def test_closed_restaurant_is_visible_only_on_request_and_never_recommended(page):
    content = _workbook([
        EXCEL_HEADERS,
        ["測試歇業店", "小吃部", "便當", 1, "O", "", "", "O", "", "", "關門了"],
        ["測試營業店", "清夜", "麵食", 2],
    ])
    dialog = _upload(page, content, "歇業測試名單.xlsx")
    expect(dialog).not_to_be_visible()
    _query(page, "測試歇業店")
    _expect_count(page, 0)
    _open_expander(page, "更多選項")
    checkbox = page.get_by_role("checkbox", name="包含已註記歇業店家", exact=True)
    page.get_by_text("包含已註記歇業店家", exact=True).click()
    expect(checkbox).to_be_checked()
    _expect_count(page, 1, available=0)
    expect(page.get_by_role("button", name="幫我決定這一餐", exact=True)).to_be_disabled()
    expect(page.get_by_text(re.compile("關門了")).first).to_be_visible()
    expect(page.locator(RESULT)).not_to_be_visible()
    page.get_by_role("button", name="清除全部條件", exact=True).click()
    _expect_count(page, 1)
    if not checkbox.is_visible():
        _open_expander(page, "更多選項")
    expect(checkbox).not_to_be_checked()


def test_multiple_pills_union_within_groups_and_toggle_off_without_dropdowns(page):
    content = _workbook([
        EXCEL_HEADERS,
        ["甲店", "Gongguan", "Bento", 1],
        ["乙店", "Shida", "Steak", 3],
        ["丙店", "Gongguan", "Steak", 2],
        ["丁店", "Liuzhangli", "Bento", 3],
        ["戊店", "Shida", "Cafe", 1],
        ["己店", "Gongguan", "Steak", 3],
    ])
    dialog = _upload(page, content, "多選名單.xlsx")
    expect(dialog).not_to_be_visible()
    _expect_count(page, 6)
    expect(page.get_by_role("combobox")).to_have_count(0)
    _select_pills(page, "地點", ["公館", "師大"])
    _expect_count(page, 5)
    _select_pills(page, "食物種類", ["便當", "牛排"])
    _expect_count(page, 4)
    _select_pills(page, "價格等級", ["🪙", "🪙🪙🪙"])
    _expect_count(page, 3)
    catalog = page.locator(".st-key-catalog_grid")
    for name in ("甲店", "乙店", "己店"):
        expect(catalog.get_by_role("heading", name=name, exact=True)).to_be_visible()
    for name in ("丙店", "丁店", "戊店"):
        expect(catalog.get_by_role("heading", name=name, exact=True)).to_have_count(0)

    _toggle_pill_off(page, "價格等級", "🪙")
    _expect_count(page, 2)
    _toggle_pill_off(page, "價格等級", "🪙🪙🪙")
    _expect_count(page, 4)
    page.get_by_role("button", name="清除全部條件", exact=True).click()
    _expect_count(page, 6)
    _expect_cleared_filters(page)


def test_each_filter_group_has_select_all_and_cancel_buttons(page):
    groups = {
        "location_choices": ("地點", 17),
        "category_choices": ("食物種類", 33),
        "price_choices": ("價格等級", 5),
        "occasion_choice": ("用餐情境", 3),
        "pace_choice": ("用餐節奏", 2),
    }
    for key, (label, option_count) in groups.items():
        _show_filter_group(page, label)
        group = page.locator(f".st-key-group_{key}")
        group.get_by_role("button", name="全選", exact=True).click()
        selected = page.get_by_role("toolbar", name=label, exact=True).get_by_role("button", pressed=True)
        expect(selected).to_have_count(option_count)
        _wait_idle(page)
        group.get_by_role("button", name="取消", exact=True).click()
        expect(selected).to_have_count(0)
        _expect_count(page, 119)
    legend = page.get_by_role("list", name="金幣價格範圍說明", exact=True)
    for price_range in ("NT$0–100", "NT$100–200", "NT$200–300", "NT$300–500", "NT$500以上"):
        expect(legend).to_contain_text(price_range)
    price_buttons = page.get_by_role("toolbar", name="價格等級", exact=True)
    expect(price_buttons.get_by_role("button")).to_have_count(5)
    expect(price_buttons).not_to_contain_text("1.5")
    _select_pills(page, "價格等級", ["🪙"])
    _expect_count(page, 77)
    expect(page.locator(".wheel-entries li").filter(has_text=re.compile(r"^7-ELEVEN$"))).to_have_count(1)
    _toggle_pill_off(page, "價格等級", "🪙")
    _select_pills(page, "價格等級", ["🪙🪙"])
    _expect_count(page, 90)
    expect(page.locator(".wheel-entries li").filter(has_text=re.compile(r"^7-ELEVEN$"))).to_have_count(1)
    _select_pills(page, "價格等級", ["🪙"])
    _expect_count(page, 117)
    _toggle_pill_off(page, "價格等級", "🪙")
    _query(page, "7-ELEVEN")
    _expect_count(page, 1)
    page.get_by_role("button", name="幫我決定這一餐", exact=True).click()
    expect(page.locator(f"{RESULT} h2")).to_have_text("7-ELEVEN")
    expect(page.locator(RESULT).get_by_role("img", name="1.5 枚金幣", exact=True)).to_be_visible()
    expect(page.locator(RESULT)).to_contain_text("NT$100–150")


def test_half_coin_range_on_search_and_catalog_cards(page):
    for name, level, amount in (
        ("蔣好的味道", 1.5, "NT$100–150"),
        ("重慶酸辣粉", 1.5, "NT$100–150"),
        ("腰果花砧板原食料理", 2.5, "NT$200–250"),
        ("石頭日式燒肉", 3.5, "NT$300–400"),
        ("清華湖漾餐廳", 4.5, "NT$400–500"),
    ):
        _query(page, name)
        cards = page.locator(".food-card").filter(has_text=name)
        expect(cards).to_have_count(2)
        for card in cards.all():
            price = card.locator(".card-price")
            expect(price.get_by_role("img", name=f"{level} 枚金幣", exact=True)).to_be_visible()
            expect(price).to_contain_text(amount)


def test_all_catalog_pages_have_per_restaurant_comment_forms(page):
    previous = page.get_by_role("button", name="上一頁", exact=True)
    next_page = page.get_by_role("button", name="下一頁", exact=True)
    headings = page.locator(".st-key-catalog_grid .food-card h3")
    expect(previous).to_be_disabled()
    expect(headings).to_have_count(6)
    first_page = headings.all_text_contents()
    original_order = [restaurant.name for restaurant in load_default_catalog().restaurants]
    assert first_page != original_order[:6]
    expect(page.get_by_test_id("stForm")).to_have_count(6)
    expect(page.get_by_role("textbox", name="評論內容", exact=True)).to_have_count(6)
    publish = page.get_by_role("button", name="發布評論", exact=True)
    expect(publish).to_have_count(6)
    for button in publish.all():
        expect(button).to_be_disabled()

    next_page.click()
    expect(page.get_by_text("第 2 / 20 頁", exact=True)).to_be_visible()
    expect(headings).to_have_count(6)
    assert set(first_page).isdisjoint(headings.all_text_contents())
    expect(page.get_by_test_id("stForm")).to_have_count(6)
    expect(page.get_by_role("textbox", name="評論內容", exact=True)).to_have_count(6)
    expect(previous).to_be_enabled()
    previous.click()
    expect(headings).to_have_text(first_page)
    expect(previous).to_be_disabled()
    _select_pills(page, "地點", ["小吃部"])
    _expect_count(page, 9)
    _toggle_pill_off(page, "地點", "小吃部")
    expect(headings).to_have_text(first_page)


def test_top_search_finds_names_outside_filters_and_closed_stores_before_the_catalog(page):
    _select_pills(page, "地點", ["清夜"])
    _expect_count(page, 9)
    _query(page, "麥當勞")
    results = page.locator(".st-key-search_results")
    expect(results.get_by_role("heading", name="麥當勞", exact=True)).to_be_visible()
    expect(results.get_by_role("textbox", name="您的暱稱", exact=True)).to_be_visible()
    expect(results.get_by_role("textbox", name="評論內容", exact=True)).to_be_visible()
    expect(results.get_by_role("button", name="發布評論", exact=True)).to_be_disabled()
    _expect_count(page, 0)
    results_bounds = results.bounding_box()
    filter_bounds = page.locator(".st-key-filters_panel").bounding_box()
    assert results_bounds is not None and filter_bounds is not None
    assert results_bounds["y"] < filter_bounds["y"]

    _query(page, "")
    content = _workbook([
        EXCEL_HEADERS,
        ["測試歇業店", "小吃部", "便當", 1, "O", "", "", "O", "", "", "關門了"],
        ["測試營業店", "清夜", "麵食", 2],
    ])
    dialog = _upload(page, content, "歇業測試名單.xlsx")
    expect(dialog).not_to_be_visible()
    _query(page, "測試歇業店")
    expect(results.get_by_role("heading", name="測試歇業店", exact=True)).to_be_visible()
    expect(results).to_contain_text("關門了")
    expect(results.get_by_role("textbox", name="評論內容", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="幫我決定這一餐", exact=True)).to_be_disabled()
    _query(page, "")
    expect(results).to_have_count(0)
    _expect_count(page, 1)
    page.get_by_role("button", name="恢復內建名單", exact=True).click()
    _expect_count(page, 119)


def test_one_business_can_have_independent_search_recommendation_and_catalog_half_star_forms(page):
    _query(page, "麥當勞")
    _expect_count(page, 1)
    results = page.locator(".st-key-search_results")
    expect(results.get_by_role("heading", name="麥當勞", exact=True)).to_be_visible()
    page.get_by_role("button", name="幫我決定這一餐", exact=True).click()
    recommendation = page.locator(".st-key-pick_panel")
    expect(page.locator(f"{RESULT} h2")).to_have_text("麥當勞")
    expect(page.get_by_test_id("stForm")).to_have_count(3)
    for context in (results, recommendation, page.locator(".st-key-catalog_grid")):
        expect(context.get_by_role("textbox", name="您的暱稱", exact=True)).to_be_visible()
        expect(context.get_by_role("textbox", name="評論內容", exact=True)).to_be_visible()
        expect(context.get_by_role("button", name="發布評論", exact=True)).to_be_disabled()
    rating = recommendation.get_by_role("slider")
    expect(rating).to_have_value("3")
    expect(rating).to_have_attribute("step", "0.5")
    rating.press("Home")
    rating.press("ArrowRight")
    expect(rating).to_have_value("1.5")
    expect(results.get_by_role("slider")).to_have_value("3")
    recommendation.get_by_role("textbox", name="評論內容", exact=True).fill("測試草稿，不會發布")
    expect(results.get_by_role("textbox", name="評論內容", exact=True)).to_have_value("")


def test_top_search_pages_expose_comment_forms_for_every_matching_store(page):
    content = _workbook([EXCEL_HEADERS, *[
        [f"搜尋測試{index}店", "小吃部", "便當", 1] for index in range(6)
    ]])
    dialog = _upload(page, content, "搜尋分頁名單.xlsx")
    expect(dialog).not_to_be_visible()
    _wait_idle(page)
    _query(page, "搜尋測試")
    results = page.locator(".st-key-search_results")
    expect(results.get_by_test_id("stForm")).to_have_count(3)
    expect(results.get_by_role("heading", name="搜尋測試0店", exact=True)).to_be_visible()
    previous = results.get_by_role("button", name="上一頁搜尋結果", exact=True)
    next_page = results.get_by_role("button", name="下一頁搜尋結果", exact=True)
    expect(previous).to_be_disabled()
    _wait_idle(page)
    next_page.click()
    expect(results.get_by_role("heading", name="搜尋測試3店", exact=True)).to_be_visible()
    expect(results.get_by_role("heading", name="搜尋測試0店", exact=True)).to_have_count(0)
    expect(results.get_by_test_id("stForm")).to_have_count(3)
    expect(previous).to_be_enabled()
    previous.click()
    expect(results.get_by_role("heading", name="搜尋測試0店", exact=True)).to_be_visible()
    _query(page, "搜尋測試0店")
    expect(results.get_by_test_id("stForm")).to_have_count(1)


def test_search_clear_icon_is_inside_the_field_and_clears_unsent_text_preserving_filters(page):
    query = page.get_by_role("textbox", name="搜尋店家", exact=True)
    clear = page.get_by_role("button", name="清除搜尋", exact=True)
    expect(clear).to_be_visible()
    field_bounds = query.bounding_box()
    button_bounds = clear.bounding_box()
    assert field_bounds is not None and button_bounds is not None
    assert field_bounds["x"] + field_bounds["width"] * .7 <= button_bounds["x"]
    assert button_bounds["x"] + button_bounds["width"] <= field_bounds["x"] + field_bounds["width"] + 1
    assert field_bounds["y"] - 1 <= button_bounds["y"]
    assert button_bounds["y"] + button_bounds["height"] <= field_bounds["y"] + field_bounds["height"] + 1
    if page.viewport_size["width"] <= 640:
        assert button_bounds["width"] >= 40 and button_bounds["height"] >= 40

    _select_pills(page, "地點", ["小吃部"])
    _select_pills(page, "食物種類", ["速食"])
    _query(page, "麥當勞")
    expect(page.locator(".st-key-search_results").get_by_role("heading", name="麥當勞", exact=True)).to_be_visible()
    query.fill("尚未按 Enter 的文字")
    clear.click()
    expect(query).to_have_value("")
    expect(page.locator(".st-key-search_results")).to_have_count(0)
    _expect_count(page, 1)
    for label, name in (("地點", "小吃部"), ("食物種類", "速食")):
        _show_filter_group(page, label)
        expect(page.get_by_role("toolbar", name=label, exact=True).get_by_role("button", name=name, exact=True)).to_have_attribute("aria-pressed", "true")

    _query(page, "麥當勞")
    query.focus()
    query.press("Tab")
    expect(clear).to_be_focused()
    clear.press("Enter")
    expect(query).to_have_value("")
    _expect_count(page, 1)


def test_homophone_typo_directly_shows_a_real_store_and_review_form_in_search_results(page):
    _select_pills(page, "地點", ["清夜"])
    query = _query(page, "麥當牢")
    expect(query).to_have_value("麥當牢")
    results = page.locator(".st-key-search_results")
    expect(results).to_have_count(1)
    expect(results.get_by_text("找到 1 間讀音或字詞相近的店家", exact=True)).to_be_visible()
    expect(results.get_by_role("heading", name="麥當勞", exact=True)).to_be_visible()
    expect(results.get_by_test_id("stForm")).to_have_count(1)
    expect(results.get_by_role("textbox", name="您的暱稱", exact=True)).to_be_visible()
    expect(results.get_by_role("textbox", name="評論內容", exact=True)).to_be_visible()
    expect(results.get_by_role("slider")).to_have_attribute("step", "0.5")
    expect(results.get_by_role("button", name="發布評論", exact=True)).to_be_disabled()
    expect(results.get_by_text(re.compile("找到 0 間|找不到完全符合"))).to_have_count(0)
    expect(page.get_by_role("heading", name="你是不是想找這些店家？", exact=True)).to_have_count(0)
    expect(page.locator(".st-key-search_suggestions")).to_have_count(0)
    _expect_count(page, 0)

    _query(page, "ZXQ987654321外太空不存在的店")
    expect(results.get_by_test_id("stForm")).to_have_count(0)
    expect(results.get_by_text("找不到相近的店家，請試試其他店名或較短的關鍵字。", exact=True)).to_be_visible()
    page.get_by_role("button", name="清除搜尋", exact=True).click()
    expect(query).to_have_value("")
    expect(results).to_have_count(0)
    _expect_count(page, 9)


def test_typing_short_homophone_and_exact_names_updates_search_without_enter_or_blur(page):
    query = page.get_by_role("textbox", name="搜尋店家", exact=True)
    query.fill("麥當牢")
    results = page.locator(".st-key-search_results")
    expect(results.get_by_role("heading", name="麥當勞", exact=True)).to_be_visible()
    expect(query).to_be_focused()
    expect(query).to_have_value("麥當牢")
    expect(results.get_by_role("textbox", name="評論內容", exact=True)).to_be_visible()
    expect(results.get_by_role("slider")).to_have_attribute("step", "0.5")

    query.fill("")
    expect(results).to_have_count(0)
    expect(query).to_be_focused()
    query.fill("麥當勞")
    expect(results.get_by_role("heading", name="麥當勞", exact=True)).to_be_visible()
    expect(query).to_be_focused()
    expect(results.get_by_role("button", name="發布評論", exact=True)).to_be_disabled()


def test_rapid_typing_and_clear_cancel_pending_live_search_updates(page):
    query = page.get_by_role("textbox", name="搜尋店家", exact=True)
    query.fill("包子傷行")
    query.fill("麥當牢")
    expect(page.locator(".st-key-search_results").get_by_role(
        "heading", name="麥當勞", exact=True
    )).to_be_visible()
    expect(query).to_be_focused()
    expect(query).to_have_value("麥當牢")

    query.fill("麥當勞")
    page.get_by_role("button", name="清除搜尋", exact=True).click()
    expect(query).to_have_value("")
    expect(page.locator(".st-key-search_results")).to_have_count(0)
    # A cancelled 350 ms callback must stay cancelled after its original deadline.
    page.wait_for_timeout(600)
    expect(query).to_have_value("")
    expect(page.locator(".st-key-search_results")).to_have_count(0)

    query.fill("包子傷行")
    query.fill("麥當勞")
    results = page.locator(".st-key-search_results")
    expect(results.get_by_role("heading", name="麥當勞", exact=True)).to_be_visible()
    page.wait_for_timeout(600)
    expect(query).to_be_focused()
    expect(query).to_have_value("麥當勞")
    expect(results.get_by_role("heading", name="包子商行", exact=True)).to_have_count(0)


def test_favorites_sync_between_cards_and_survive_reload(page):
    name = "包子商行"
    _query(page, name)
    _expect_count(page, 1)
    list_header = page.get_by_text("收藏清單", exact=True)
    expect(list_header).to_be_visible()
    empty = page.get_by_text("還沒有收藏。點餐廳的星號就能加入。", exact=True)
    expect(empty).to_be_visible()

    catalog_button = page.locator(".st-key-catalog_grid").get_by_role(
        "button", name=f"收藏 {name}", exact=True
    )
    expect(catalog_button).to_have_attribute("aria-pressed", "false")
    catalog_button.click()
    expect(catalog_button).to_have_attribute("aria-pressed", "true")
    favorite_list = page.locator(".favorite-list")
    expect(favorite_list.get_by_role("link", name=name, exact=True)).to_be_visible()

    search_button = page.locator(".st-key-search_results").get_by_role(
        "button", name=f"收藏 {name}", exact=True
    )
    expect(search_button).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="幫我決定這一餐", exact=True).click()
    recommendation_button = page.locator(".st-key-pick_panel").get_by_role(
        "button", name=f"收藏 {name}", exact=True
    )
    expect(recommendation_button).to_have_attribute("aria-pressed", "true")

    page.reload()
    _wait_for_catalog_load(page)
    _query(page, name)
    _expect_count(page, 1)
    expect(catalog_button).to_have_attribute("aria-pressed", "true")
    expect(list_header).to_be_visible()
    expect(favorite_list.get_by_role("link", name=name, exact=True)).to_be_visible()
    favorite_list.get_by_role("button", name=f"取消收藏 {name}", exact=True).click()
    expect(empty).to_be_visible()
    expect(catalog_button).to_have_attribute("aria-pressed", "false")

    page.reload()
    _wait_for_catalog_load(page)
    _query(page, name)
    _expect_count(page, 1)
    expect(catalog_button).to_have_attribute("aria-pressed", "false")


def test_favorites_switch_limits_draws_and_updates_when_favorites_change(page):
    switch = page.get_by_role("switch", name="只推薦已收藏餐廳", exact=True)
    pick = page.locator(".st-key-pick_meal button")
    expect(switch).not_to_be_checked()
    switch.check()
    _wait_idle(page)
    # Streamlit hides the native input behind its clickable switch label.
    page.locator(".st-key-weighted_recommendation_mode").get_by_text("加權推薦", exact=True).click()
    expect(page.get_by_role("switch", name="加權推薦", exact=True)).not_to_be_checked()
    _wait_idle(page)
    _expect_count(page, 119, available=0)
    expect(pick).to_be_disabled()
    expect(page.get_by_text("目前沒有符合條件的已收藏餐廳。可以先收藏店家，或調整篩選條件。", exact=True)).to_be_visible()

    catalog = page.locator(".st-key-catalog_grid")
    names = ("包子商行", "麥當勞")
    for name in names:
        _query(page, name)
        _expect_count(page, 1, available=0)
        catalog.get_by_role("button", name=f"收藏 {name}", exact=True).click()
        _expect_count(page, 1, available=1)
    _query(page, "")
    _expect_count(page, 119, available=2)
    pool = page.locator(".wheel-entries li")
    expect(pool).to_have_count(2)
    assert set(pool.all_text_contents()) == {"包子商行", "麥當勞"}

    _select_pills(page, "地點", ["清夜"])
    _expect_count(page, 9, available=0)
    expect(pick).to_be_disabled()
    _toggle_pill_off(page, "地點", "清夜")
    _expect_count(page, 119, available=2)

    pick.click()
    result = page.locator(f"{RESULT} h2")
    expect(result).to_be_visible()
    first = result.inner_text()
    assert first in {"包子商行", "麥當勞"}

    page.get_by_text("輪盤動畫", exact=True).click()
    expect(pool).to_have_count(0)
    _wait_idle(page)
    expect(result).to_have_count(1)
    pick.click()
    _wait_idle(page)
    expect(result).to_have_text(re.compile("包子商行|麥當勞"))

    expect(page.get_by_role("heading", name="收藏清單", exact=True)).to_be_visible()
    for name in names:
        page.get_by_role("button", name=f"取消收藏 {name}", exact=True).click()
    _expect_count(page, 119, available=0)
    expect(pick).to_be_disabled()
    expect(result).to_have_count(0)

    page.get_by_role("button", name="清除全部條件", exact=True).click()
    expect(switch).not_to_be_checked()
    _expect_count(page, 119)
    expect(pick).to_be_enabled()


def test_small_wheel_keeps_long_names_upright_and_inside_zoom(page):
    names = [
        "包子商行", "麥當勞", "杜蘭小麥 - 義大利麵.披薩", "好富熟成黑咖哩.台式蓋飯",
    ]
    workbook = _workbook([EXCEL_HEADERS, *[[name, "小吃部", "Bento", 2] for name in names]])
    dialog = _upload(page, workbook, "四間餐廳.xlsx")
    expect(dialog).not_to_be_visible()
    _expect_count(page, 4)

    wheel = page.locator(".restaurant-wheel")
    labels = wheel.locator(".wheel-label")
    expect(labels).to_have_count(4)
    assert sorted(labels.all_text_contents()) == sorted(names)
    page.locator(".st-key-pick_meal button").click()
    expect(wheel.locator(".wheel-face")).to_have_css("transform", "matrix(1.12, 0, 0, 1.12, 0, 0)", timeout=10_000)
    result = page.locator(f"{RESULT} h2")
    expect(result).to_be_visible()
    expect(wheel.locator(".wheel-winner .wheel-label")).to_have_text(result.inner_text())
    assert labels.evaluate_all(
        """labels => labels.every(label => {
            const sector = label.parentElement;
            const rotor = sector.parentElement;
            const rotation = [rotor, sector, label].reduce(
                (matrix, element) => matrix.multiply(new DOMMatrix(getComputedStyle(element).transform)),
                new DOMMatrix()
            );
            const bounds = label.getBoundingClientRect();
            const view = label.closest('.wheel-viewport').getBoundingClientRect();
            return Math.abs(rotation.b) < .001 && rotation.a > .999 &&
                bounds.left >= view.left && bounds.right <= view.right &&
                bounds.top >= view.top && bounds.bottom <= view.bottom &&
                label.scrollHeight <= label.clientHeight + 1;
        })"""
    )


def test_tutorial_visit_refresh_opt_out_and_manual_reopen(browser, app_url):
    with browser.new_page(viewport={"width": 375, "height": 812}) as page:
        page.set_default_timeout(15_000)
        page.goto(app_url)
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("新手教學", timeout=15_000)
        expect(dialog).to_contain_text("推薦分數是偏好符合度，不是店家評價")
        expect(dialog).to_contain_text("缺少價格或座標資料的因素不計分")
        dialog.get_by_role("button", name="關閉", exact=True).click()
        expect(dialog).to_have_count(0)
        _query(page, "包子商行")
        _expect_count(page, 1)
        expect(dialog).to_have_count(0)
        page.reload()
        expect(dialog).to_contain_text("新手教學", timeout=15_000)
        dialog.get_by_role("button", name="不再顯示").click()
        expect(dialog).to_have_count(0)
        assert page.evaluate("localStorage.getItem('nthu-food:tutorial-hidden')") == "true"

        page.add_init_script("""window.sawDialog = false;
            new MutationObserver(() => {
                if (document.querySelector('[role=dialog]')) window.sawDialog = true;
            }).observe(document, {childList:true, subtree:true});""")
        page.reload()
        _wait_for_catalog_load(page)
        _expect_count(page, 119)
        assert not page.evaluate("window.sawDialog")
        page.get_by_role("button", name="使用說明").click()
        expect(dialog).to_contain_text("新手教學")
        page.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        for action, title in (("登入 / 註冊", "我的帳戶"), ("匯入 Excel 名單", "匯入餐廳名單"),
                              ("設定餐廳位置", "Google Maps 餐廳座標"), ("使用說明", "新手教學")):
            page.get_by_role("button", name=action, exact=True).click()
            expect(dialog).to_have_count(1)
            expect(dialog).to_contain_text(title)
            if action == "登入 / 註冊":
                registration_tab = dialog.get_by_role("tab", name="註冊", exact=True)
                if registration_tab.count():
                    registration_tab.click()
                    password = dialog.get_by_role("textbox", name="密碼", exact=True)
                    if password.count():
                        password.focus()
                page.keyboard.press("Escape")
            else:
                page.mouse.click(5, 5)
            expect(dialog).to_have_count(0)
            _wait_idle(page)
            expect(page.get_by_test_id("stException")).to_have_count(0)


def test_tutorial_storage_blocked(browser, app_url):
    with browser.new_page() as page:
        page.add_init_script("""
            for (const method of ["getItem", "setItem"]) {
                const original = Storage.prototype[method];
                Storage.prototype[method] = function (key, ...args) {
                    if (key === "nthu-food:tutorial-hidden") throw new DOMException("Blocked");
                    return original.call(this, key, ...args);
                };
            }
        """)
        page.goto(app_url)
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("新手教學", timeout=15_000)
        dialog.get_by_role("button", name="不再顯示").click()
        expect(dialog).to_contain_text("瀏覽器無法儲存設定")
        dialog.get_by_role("button").first.click()  # Streamlit's X
        expect(dialog).to_have_count(0)
        _query(page, "麥當勞")
        _expect_count(page, 1)
        expect(dialog).to_have_count(0)
        expect(page.get_by_test_id("stException")).to_have_count(0)


def test_375_layout_snow_and_snowman(browser, app_url):
    with browser.new_page(viewport={"width": 375, "height": 812}) as page:
        page.add_init_script("""
            localStorage.setItem("nthu-food:tutorial-hidden", "true");
            window.snowStarts = 0;
            addEventListener("animationstart", e => {
                if (e.animationName === "snowfall") window.snowStarts++;
            });
        """)
        page.goto(app_url)
        _wait_for_catalog_load(page)
        _expect_count(page, 119)
        expect(page.locator(".holiday-snow")).to_have_css("pointer-events", "none")
        flakes = page.locator(".holiday-snow i")
        page.wait_for_function("window.snowStarts > 0")
        starts = flakes.count()
        page.wait_for_function("n => window.snowStarts === n", arg=starts)
        assert flakes.first.evaluate("e => getComputedStyle(e).animationIterationCount === 'infinite'")
        page.mouse.click(170, 165)
        burst = page.locator(".snow-burst")
        expect(burst).to_have_count(1)
        expect(burst).to_have_css("pointer-events", "none")
        expect(burst).to_have_css("left", "170px")
        expect(burst).to_have_css("top", "165px")
        expect(burst.locator("i")).to_have_count(8)
        expect(burst).to_have_count(0)
        panels = [".st-key-" + key for key in (
            "site_header", "top_search", "location_panel", "filters_panel",
            "pick_panel", "favorites_panel", "catalog_grid", "source_strip",
        )]
        positions = [page.locator(selector).bounding_box()["y"] for selector in panels]
        assert positions == sorted(positions)
        expect(page.get_by_role("button", name="⌖ 取得我的位置")).to_be_visible()
        expect(page.get_by_text("只顯示目前營業的餐廳", exact=True)).to_be_visible()
        expect(page.locator(".st-key-radius_choice button:disabled")).to_have_count(8)
        for tab in ("地點", "食物種類"):
            _show_filter_group(page, tab)
            assert page.evaluate("""() => {
                const main = document.querySelector('.stMain');
                return document.documentElement.scrollWidth <= innerWidth &&
                    main.scrollWidth <= main.clientWidth &&
                    [...document.querySelectorAll('.st-key-filters_panel button[data-variant=pills]')]
                        .filter(e => e.offsetWidth).every(e => e.getBoundingClientRect().right <= innerWidth);
            }""")
        _query(page, "麥當勞")
        _expect_count(page, 1)
        snowman = page.get_by_role("button", name="雪人幫我挑", exact=True)
        snowman.click()
        expect(page.get_by_test_id("stToastText")).to_have_text("雪人幫你挑了：麥當勞")
        expect(page.locator(RESULT)).to_have_count(0)
        expect(page.locator(".st-key-recent_recommendations")).to_have_count(0)
        page.get_by_role("switch", name="只推薦已收藏餐廳").check()
        _expect_count(page, 1, available=0)
        snowman.click()
        expect(page.get_by_text("雪人找不到符合條件", exact=False)).to_be_visible()
        expect(flakes).to_have_count(starts)
        assert page.evaluate("window.snowStarts") == starts
        toggle = page.get_by_text("關閉節日特效", exact=True)
        toggle.click()
        expect(snowman).to_have_count(0)
        expect(flakes).to_have_count(0)
        page.mouse.click(170, 165)
        expect(burst).to_have_count(0)
        toggle.click()
        expect(snowman).to_have_count(1)
        expect(flakes).to_have_count(starts)
        page.emulate_media(reduced_motion="reduce")
        expect(flakes).to_have_count(0)
        page.mouse.click(170, 165)
        expect(burst).to_have_count(0)
        page.emulate_media(reduced_motion="no-preference")
        expect(flakes).to_have_count(starts)
        page.emulate_media(reduced_motion="reduce")
        page.reload()
        _wait_for_catalog_load(page)
        _expect_count(page, 119)
        expect(page.locator(".holiday-snow")).to_have_css("display", "none")
        expect(page.locator(".holiday-snow i")).to_have_count(0)
        assert page.evaluate("window.snowStarts") == 0


def test_touch_snowflakes_do_not_accumulate_or_block_controls(browser, app_url):
    with browser.new_page(viewport={"width": 375, "height": 812}, has_touch=True) as page:
        page.add_init_script('localStorage.setItem("nthu-food:tutorial-hidden", "true")')
        page.goto(app_url)
        _wait_for_catalog_load(page)
        burst = page.locator(".snow-burst")
        page.touchscreen.tap(171, 165)
        expect(burst).to_have_count(1)
        expect(burst).to_have_css("left", "171px")
        page.get_by_role("button", name="使用說明").tap()
        expect(page.get_by_role("dialog")).to_contain_text("新手教學")
        expect(burst).to_have_count(0)
        page.get_by_role("button", name="關閉", exact=True).tap()
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(burst).to_have_count(0)
        page.mouse.wheel(0, 400)
        page.wait_for_function("document.querySelector('.stMain').scrollTop > 0")
        expect(burst).to_have_count(0)
        page.touchscreen.tap(170, 165)
        expect(burst).to_have_count(1)
        expect(burst).to_have_css("top", "165px")
        expect(burst).to_have_count(0)
