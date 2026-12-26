"""Browser consent and distance UI, using simulated device/store coordinates."""
import signal
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest
from playwright.sync_api import sync_playwright, expect

pytestmark = pytest.mark.browser


@pytest.fixture(scope='module')
def location_site():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen([sys.executable, '-m', 'streamlit', 'run', 'streamlit_app.py',
                                '--server.port', str(port), '--server.address', '127.0.0.1',
                                '--server.headless', 'true'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f'http://127.0.0.1:{port}'
    try:
        for _ in range(150):
            try:
                with urlopen(url + '/_stcore/health', timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(.1)
        else:
            pytest.fail('Server did not start')
        yield url
    finally:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _open_location_page(page, url):
    page.add_init_script('localStorage.setItem("nthu-food:tutorial-hidden", "true")')
    page.goto(url)
    expect(page.get_by_role('heading', name='找離我近的餐廳')).to_be_visible(timeout=30000)
    expect(page.locator('.st-key-tutorial_read')).to_have_count(0)


def test_radius_menu_filters_wheel_and_catalog_and_resets_with_location(location_site):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path='/usr/bin/chromium', args=['--no-sandbox'])
        context = browser.new_context(
            viewport={'width': 390, 'height': 844},
            geolocation={'latitude': 24.79434, 'longitude': 120.99342},
            permissions=['geolocation'],
        )
        page = context.new_page()
        _open_location_page(page, location_site)
        context.set_geolocation({'latitude': 24.79434, 'longitude': 120.99342})
        page.get_by_role('button', name='⌖ 取得我的位置', exact=True).click()
        page.get_by_role('button', name='先核對目前結果').click()
        page.get_by_role('button', name='確認使用此位置').click()
        expect(page.get_by_text('已使用你確認的位置', exact=False)).to_be_visible()
        radius = page.get_by_role('radiogroup', name='搜尋半徑')
        expect(radius.get_by_role('radio')).to_have_text([
            '不限距離', '100 公尺', '300 公尺', '500 公尺', '1 公里', '3 公里', '5 公里', '自訂距離',
        ])
        radius.get_by_role('radio', name='100 公尺', exact=True).click()
        expect(page.get_by_text('8 間符合條件 · 8 間可推薦', exact=True)).to_be_visible()
        expect(radius.get_by_role('radio', name='100 公尺')).to_be_checked()
        page.get_by_text('查看半徑範圍', exact=True).click()
        expect(page.locator('.radius-marker')).to_have_count(8)
        expect(page.locator('.wheel-entries li')).to_have_count(8)
        radius.get_by_role('radio', name='自訂距離', exact=True).click()
        field = page.get_by_role('spinbutton', name='自訂半徑（公尺）')
        field.fill('700')
        field.press('Enter')
        expect(page.get_by_text('71 間符合條件 · 71 間可推薦', exact=True)).to_be_visible()
        expect(field).to_have_value('700')
        expect(page.locator('.wheel-entries li')).to_have_count(71)
        page.get_by_role('button', name='清除位置', exact=True).click()
        expect(page.get_by_text('119 間符合條件 · 119 間可推薦', exact=True)).to_be_visible()
        expect(page.locator('.radius-diagram')).to_have_count(0)
        expect(radius.get_by_role('radio', name='不限距離')).to_be_checked()
        expect(radius.get_by_role('radio', name='100 公尺')).to_be_disabled()
        expect(page.locator('.wheel-entries li')).to_have_count(119)
        browser.close()


@pytest.mark.parametrize('viewport',[{'width':1440,'height':1000},{'width':390,'height':844}],ids=['desktop','mobile'])
def test_granted_location_google_points_nearest_sort_and_clear(location_site, viewport):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path='/usr/bin/chromium', headless=True, args=['--no-sandbox'])
        context = browser.new_context(viewport=viewport, geolocation={'latitude':24.8,'longitude':120.97,'accuracy':5}, permissions=['geolocation'])
        page = context.new_page()
        errors=[]
        page.on('pageerror',lambda error: errors.append(str(error)))
        page.add_init_script('''window.geoRequests=0;const original=navigator.geolocation.watchPosition.bind(navigator.geolocation);navigator.geolocation.watchPosition=(...args)=>{window.geoRequests++;return original(...args);};''')
        try:
            _open_location_page(page, location_site)
            cards=page.locator('.st-key-catalog_grid')
            headings=cards.locator('.food-card h3')
            expect(headings).to_have_count(6)
            initial_order=headings.all_text_contents()
            locate=page.get_by_role('button',name='⌖ 取得我的位置',exact=True)
            expect(locate).to_be_visible(timeout=30000)
            assert page.evaluate('window.geoRequests')==0
            context.set_geolocation({'latitude':24.8,'longitude':120.97,'accuracy':5})
            locate.click()
            page.get_by_role('button', name='先核對目前結果').click()
            expect(page.get_by_text('定位精度不足或未取得兩筆', exact=False)).to_be_visible()
            expect(headings).to_have_text(initial_order)
            page.get_by_role('button', name='確認使用此位置').click()
            expect(page.get_by_text('裝置回報精度約 ±5 公尺。定位未通過穩定性檢查',exact=False)).to_be_visible(timeout=20000)
            # Streamlit keeps the previous location panel until the rerun finishes.
            expect(page.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
            coverage = page.get_by_text('目前 119/119 間餐廳可計算距離。', exact=True)
            expect(coverage).to_have_count(1)
            expect(coverage).to_be_visible()
            for name, value in [('包子商行','24.81,120.97'),('麥當勞','https://www.google.com/maps/place/test/@1,2,15z/data=!3d24.8001!4d120.97')]:
                page.get_by_role('button',name='設定餐廳位置',exact=True).click()
                dialog=page.get_by_role('dialog')
                expect(dialog).to_be_visible()
                dialog.get_by_role('combobox').first.click()
                page.get_by_role('option',name=name,exact=True).click()
                expect(dialog.get_by_text(f'目前選擇：{name}',exact=True)).to_be_visible()
                text=dialog.get_by_role('textbox',name='Google Maps 座標或完整店家網址',exact=True)
                expect(text).to_have_value('24.79434, 120.99342')
                text.fill(value)
                dialog.get_by_role('button',name='套用座標',exact=True).click()
                expect(dialog).not_to_be_visible(timeout=15000)
                expect(page.get_by_test_id('stApp')).to_have_attribute('data-test-script-state', 'notRunning')
            expect(headings.first).to_have_text('麥當勞')
            expect(cards).to_contain_text('直線距離約 11 公尺')
            expect(cards).to_contain_text('直線距離約 1.11 公里')
            assert '24.8' not in page.url and '120.97' not in page.url
            page.get_by_role('button',name='清除位置',exact=True).click()
            expect(page.get_by_role('button',name='⌖ 取得我的位置',exact=True)).to_be_visible()
            expect(headings).to_have_text(initial_order)
            expect(cards.get_by_text('直線距離約 11 公尺',exact=True)).to_have_count(0)
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            assert not errors,errors
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize('code,text',[(1,'未取得定位權限'),(3,'定位逾時')])
def test_denied_and_timeout_do_not_replace_catalog(location_site,code,text):
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
        page=browser.new_page()
        page.add_init_script(f"navigator.geolocation.watchPosition=(ok,fail)=>fail({{code:{code}}});")
        try:
            _open_location_page(page, location_site)
            locate=page.get_by_role('button',name='⌖ 取得我的位置',exact=True)
            expect(locate).to_be_visible(timeout=30000)
            locate.click()
            expect(page.get_by_text(text,exact=False)).to_be_visible(timeout=15000)
            expect(page.get_by_role('button',name='幫我決定這一餐',exact=True)).to_be_enabled()
            expect(page.locator('.st-key-catalog_grid .food-card')).to_have_count(6)
        finally:
            browser.close()


def test_clear_cancels_an_inflight_location_request(location_site):
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
        page=browser.new_page()
        page.add_init_script('navigator.geolocation.watchPosition=(ok)=>setTimeout(()=>ok({coords:{latitude:24.8,longitude:120.97,accuracy:5}}),800);')
        try:
            _open_location_page(page, location_site)
            locate=page.get_by_role('button',name='⌖ 取得我的位置',exact=True)
            expect(locate).to_be_visible(timeout=30000)
            locate.click()
            page.get_by_role('button',name='清除位置',exact=True).click()
            page.wait_for_timeout(1000)  # Outlive the deliberately delayed device callback.
            expect(page.get_by_role('button',name='確認使用此位置')).to_have_count(0)
            expect(locate).to_be_visible()
        finally:
            browser.close()


def test_location_agreement_and_manual_correction(location_site):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path='/usr/bin/chromium', args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        page.add_init_script("""
            window.stopped = [];
            navigator.geolocation.clearWatch = id => stopped.push(id);
            navigator.geolocation.watchPosition = (ok, fail, options) => {
                window.options = options;
                window.fix = (lat, accuracy, age) => ok({
                    coords: {latitude:lat, longitude:120.99342, accuracy},
                    timestamp:Date.now() - age,
                });
                return 42;
            };
        """)
        try:
            _open_location_page(page, location_site)
            page.get_by_role('button', name='⌖ 取得我的位置').click()
            assert page.evaluate('window.options.enableHighAccuracy && window.options.maximumAge === 0')
            page.evaluate("""() => {
                fix(24.9, 2, 60000); // cached
                fix(24.9, 2, 500);   // outlier
                fix(24.79434, 8, 250);
            }""")
            expect(page.locator('[data-status]')).to_contain_text('已取樣 2 次')
            page.evaluate('fix(24.79438, 12, 0)')
            expect(page.get_by_text('兩次定位結果相近', exact=False)).to_be_visible()
            expect(page.get_by_text('24.794340, 120.993420', exact=False)).to_be_visible()
            assert page.evaluate('window.stopped') == [42]
            confirm = page.get_by_role('button', name='確認使用此位置')
            confirm.click()
            expect(page.get_by_text('已取得你的位置；裝置回報精度約 ±8 公尺。')).to_be_visible()
            page.get_by_role('button', name='⌖ 更新我的位置').click()
            page.evaluate('fix(24.9, 850, 0)')
            page.get_by_role('button', name='先核對目前結果').click()
            expect(page.get_by_text('定位精度不足', exact=False)).to_be_visible()
            expect(page.get_by_text('確認前仍沿用原本的位置。')).to_be_visible()
            page.get_by_role('button', name='手動設定我的位置').click()
            field = page.get_by_role('textbox', name='我的緯度, 經度')
            field.fill('24.8, 120.97')
            page.get_by_role('button', name='核對座標').click()
            expect(page.get_by_text('24.800000, 120.970000')).to_be_visible()
            page.keyboard.press('Escape')
            confirm.click()
            expect(page.get_by_text('已使用手動設定的位置。')).to_be_visible()
            assert '120.97' not in page.url
            page.get_by_role('button', name='清除位置', exact=True).click()
            expect(page.get_by_text('已使用手動設定的位置。')).to_have_count(0)
        finally:
            browser.close()
