"""Consent-based browser location and explicit Google Maps restaurant coordinates."""
from math import ceil
from pathlib import Path

import streamlit as st
import streamlit.components.v2 as components

from .distance import UserLocation, distance_text, nearest_first, parse_google_coordinates, valid_coordinates
from .models import ValidationError
from .places import configured_places_key, find_places
from .presentation import map_url

ASSETS = Path(__file__).resolve().parents[1] / 'static'
_control = components.component(
    'browser_location',
    html="""<div class="controls">
        <button data-locate type="button">⌖ 取得我的位置</button>
        <button data-review type="button" hidden>先核對目前結果</button>
        <button data-clear type="button" hidden>清除位置</button>
        <span data-status role="status" aria-live="polite"></span></div>""",
    css='\n.controls{display:flex;gap:10px;align-items:center;\nflex-wrap:wrap;font:14px sans-serif;color:#5e6d62}button{min-height:44px;border:1px solid #b8cdbd;background:#fff;color:#27624e;border-radius:7px;padding:10px 14px;cursor:pointer}[data-locate]{font-weight:600;border-color:#27624e;background:#e1efe7}button:focus-visible{outline:3px solid #27624e}button:disabled{opacity:.6;cursor:wait}[hidden]{display:none!important}',
    js=(ASSETS / 'geolocation.js').read_text(encoding='utf-8'),
)
ERRORS = {
    'denied': '未取得定位權限。請在網址列的位置權限設定允許此網站，再按一次取得位置。',
    'timeout': '定位逾時，請到訊號較好的位置再試一次。',
    'insecure': '瀏覽器定位需要 HTTPS 網站或本機 localhost。',
    'unsupported': '這個瀏覽器不支援定位，請換用支援定位的瀏覽器。',
    'unavailable': '裝置目前無法提供位置，請確認定位服務已開啟。',
}


def handle_location_event(state, event):
    """Validate frontend input; never accept arbitrary component coordinates."""
    if not isinstance(event, dict):
        return
    kind = event.get('kind')
    if kind == 'clear':
        state.user_location = None
        st.session_state.pop('location_source', None)
        st.session_state.pop('pending_location', None)
        st.session_state['distance_order'] = '原始順序'
        st.session_state['radius_choice'] = '不限距離'
        st.session_state.pop('custom_radius', None)
        st.session_state.pop('location_error', None)
    elif kind == 'position':
        origin = UserLocation(event.get('latitude'), event.get('longitude'), event.get('accuracy', 0))
        stable = event.get('stable') is True and 0 < (origin.accuracy or 0) <= 30
        st.session_state['pending_location'] = (origin, 'stable' if stable else 'uncertain')
        st.session_state.pop('location_error', None)
    elif kind == 'error':
        st.session_state['location_error'] = ERRORS.get(event.get('code'), ERRORS['unavailable'])


def close_coordinate_dialog():
    st.session_state['coordinates_dialog_open'] = False


@st.dialog('Google Maps 餐廳座標', width='medium', on_dismiss=close_coordinate_dialog)
def coordinate_dialog(state):
    records = {r.id: r for r in state.restaurants}
    if st.session_state.get('coordinate_restaurant') not in records:
        st.session_state.pop('coordinate_restaurant', None)
    chosen = st.selectbox('要設定位置的餐廳', list(records), format_func=lambda key: records[key].name,
                          key='coordinate_restaurant')
    restaurant = records[chosen]
    st.caption(f"目前選擇：{restaurant.name}")
    st.markdown(f'[到 Google Maps 確認這間店的位置]({map_url(restaurant)})')
    st.caption('確認店家分店後，對地圖中的店家圖釘按右鍵，複製最上方的「緯度, 經度」。也接受含店家座標的完整 Google Maps 網址；相機中心 @ 座標與短分享網址不會被當成店家位置。')
    if valid_coordinates(restaurant.latitude, restaurant.longitude):
        st.caption(f'目前店家座標：{restaurant.latitude}, {restaurant.longitude}')
    current = f'{restaurant.latitude}, {restaurant.longitude}' if valid_coordinates(restaurant.latitude, restaurant.longitude) else ''
    with st.form(f'coordinate_manual_{chosen}'):
        value = st.text_input('Google Maps 座標或完整店家網址', value=current, key=f'coordinate_value_{chosen}')
        if st.form_submit_button('套用座標', key='apply_coordinates', type='primary'):
            try:
                latitude, longitude = parse_google_coordinates(value)
                state.set_coordinates(chosen, latitude, longitude)
            except ValidationError as error:
                st.error(str(error))
            else:
                close_coordinate_dialog()
                st.rerun()
    st.divider()
    try:
        config = st.secrets.get('google_maps', {})
    except FileNotFoundError:
        config = {}
    api_key = configured_places_key(config)
    if not api_key:
        st.caption('Google Maps 自動查詢尚未啟用；目前可直接貼入 Google Maps 座標。')
    if st.button('從 Google Maps 查詢店家', key='lookup_places', disabled=not api_key):
        try:
            with st.spinner('正在查詢 Google Maps 店家…'):
                st.session_state[f'places_{chosen}'] = find_places(restaurant, api_key)
                st.session_state.pop(f'place_candidate_{chosen}', None)
        except ValidationError as error:
            st.error(str(error))
    candidates = st.session_state.get(f'places_{chosen}', [])
    if candidates:
        st.caption('資料來源：Google Maps。請核對名稱、地址與分店，確認後才套用。')
        index = st.selectbox('Google Maps 查詢結果', range(len(candidates)),
                             format_func=lambda i: f'{candidates[i].name} — {candidates[i].address}',
                             key=f'place_candidate_{chosen}')
        if st.button('使用這間店的座標', key='apply_place'):
            candidate = candidates[index]
            state.set_coordinates(chosen, candidate.latitude, candidate.longitude)
            close_coordinate_dialog()
            st.rerun()
    elif f'places_{chosen}' in st.session_state:
        st.info('Google Maps 沒有回傳可用座標，請確認店名或手動貼入位置。')
    st.caption('套用的店家座標只保存在目前工作階段。可從餐廳名單的「匯出篩選名單」下載含座標的 Excel，下次再匯入。')


def _review_location(state, origin, source):
    st.markdown("**核對篩選起點**")
    if source == 'uncertain':
        st.warning('定位精度不足或未取得兩筆一致的讀值。請核對附近店家，或手動修正座標。')
    elif source == 'stable':
        st.caption('兩次定位結果相近，仍請核對實際位置。')
    else:
        st.caption('手動輸入的位置')
    precision = f' · 裝置回報約 ±{ceil(origin.accuracy)} 公尺' if origin.accuracy else ''
    st.text(f'{origin.latitude:.6f}, {origin.longitude:.6f}{precision}')
    nearby = nearest_first(state.restaurants, origin)
    if nearby and valid_coordinates(nearby[0].latitude, nearby[0].longitude):
        place = nearby[0]
        st.text(f'名單中最近的店家：{place.name}（{place.location}） · {distance_text(place, origin)}')
    if state.user_location:
        st.caption('確認前仍沿用原本的位置。')
    with st.container(horizontal=True):
        if st.button('確認使用此位置', type='primary', key='confirm_origin'):
            if state.user_location is None:
                st.session_state['distance_order'] = '距離由近到遠'
            state.user_location = origin
            st.session_state['location_source'] = source
            st.session_state.pop('pending_location')
            st.rerun()
        if st.button('放棄這次定位', key='discard_origin'):
            st.session_state.pop('pending_location')
            st.rerun()
        if state.user_location and st.button('清除位置', key='clear_origin'):
            handle_location_event(state, {'kind': 'clear'})
            st.rerun()


def _manual_location():
    with st.popover('手動設定我的位置'):
        st.caption('在地圖上長按或右鍵點選你的實際位置，複製緯度和經度後貼到這裡。')
        with st.form('manual_origin', clear_on_submit=True):
            value = st.text_input('我的緯度, 經度', placeholder='例如 24.79434, 120.99342',
                                  max_chars=80, key='origin_coordinates')
            if st.form_submit_button('核對座標'):
                try:
                    if '://' in value:
                        raise ValidationError()
                    origin = UserLocation(*parse_google_coordinates(value))
                except ValidationError:
                    st.error('請填入有效的「緯度, 經度」，例如 24.79434, 120.99342。')
                else:
                    st.session_state['pending_location'] = (origin, 'manual')
                    st.session_state.pop('location_error', None)
                    st.rerun()


def open_coordinate_dialog():
    st.session_state['coordinates_dialog_open'] = True


def render_location(state):
    with st.container(key='location_panel', gap='xsmall'):
        st.subheader('找離我近的餐廳', anchor=False)
        st.caption('按下按鈕才會定位，最多等 12 秒。核對後再決定是否使用這個位置。')
        if pending := st.session_state.get('pending_location'):
            _review_location(state, *pending)
        with st.container(horizontal=True, vertical_alignment='center', gap='small'):
            if not pending:
                result = _control(key='location_control', width='content', data={'active': state.user_location is not None},
                                  on_event_change=lambda: None)
                event = result.event
                if isinstance(event, dict) and event.get('nonce') and event['nonce'] != st.session_state.get('last_location_event'):
                    st.session_state['last_location_event'] = event['nonce']
                    try:
                        handle_location_event(state, event)
                    except ValidationError as error:
                        st.session_state['location_error'] = str(error)
                    st.rerun()
            _manual_location()
            st.button('設定餐廳位置', key='edit_coordinates', type='tertiary',
                      on_click=open_coordinate_dialog)
        if message := st.session_state.get('location_error'):
            st.warning(message + (' 仍使用先前取得的位置，可按清除位置移除。' if state.user_location else ''))
        if state.user_location:
            accuracy = state.user_location.accuracy
            if st.session_state.get('location_source') == 'manual':
                st.success('已使用手動設定的位置。')
            elif st.session_state.get('location_source') == 'uncertain' or not accuracy or accuracy > 30:
                precision = f'約 ±{ceil(accuracy)} 公尺' if accuracy else '未知'
                st.warning(f'已使用你確認的位置，裝置回報精度{precision}。定位未通過穩定性檢查，距離篩選可能有誤差。')
            else:
                st.success(f'已取得你的位置；裝置回報精度約 ±{ceil(accuracy)} 公尺。')
            st.selectbox(
                '餐廳名單排序', ('原始順序', '距離由近到遠'), key='distance_order',
                format_func=lambda option: '隨機順序' if option == '原始順序' else option,
            )
            st.caption('距離是兩點間的直線距離，不是道路長度、步行時間或即時路線。沒有座標的店家排在最後。')
        known = sum(valid_coordinates(r.latitude, r.longitude) for r in state.restaurants)
        st.caption(f'目前 {known}/{len(state.restaurants)} 間餐廳可計算距離。')
        if known < len(state.restaurants):
            st.info('名單中有店家尚未填入 Google Maps 座標；補上後才能比較遠近。')
