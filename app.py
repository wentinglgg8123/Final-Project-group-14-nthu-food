"""Python food discovery website with a quiet, light interface."""

from dataclasses import replace
from html import escape
from pathlib import Path
from random import SystemRandom
from unicodedata import normalize

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from food_picker.distance import distance_text, nearest_first
from food_picker.location_ui import coordinate_dialog, render_location
from food_picker.holiday import render_effects, render_snowman, snowman_pick
from food_picker.tutorial import render_tutorial, should_show_tutorial
from food_picker.catalog import location_label, restaurant_categories
from food_picker.auth_ui import (
    account_dialog, apply_pending_account_preferences, render_account_controls,
)
from food_picker.defaults import DEFAULT_DATA_PATH
from food_picker.excel import build_template, export_restaurants, parse_excel
from food_picker.favorite_controls import (
    favorite_draw_ids, render_favorite_button, render_favorite_draw_filter, render_favorites,
    reset_favorite_draw_filter,
)
from food_picker.models import Filters, Restaurant, ValidationError
from food_picker.presentation import (
    DISPLAY_PRICE_RANGES, area_label, coin_label, feature_labels, food_icon, hours_html, map_url, poster_tone,
    price_html, price_legend_html, restaurant_card, table_rows,
)
from food_picker.recommendations import (
    RankedRestaurant, RecommendationPreferences, rank_restaurants,
)
from food_picker.radius_ui import render_radius_menu, render_radius_preview, selected_radius
from food_picker.reviews import ReviewError, configured_review_store
from food_picker.review_ui import render_reviews
from food_picker.search import find_restaurants, suggest_restaurants
from food_picker.session import PickerSession
from food_picker.wheel_controls import render_wheel, render_wheel_entries

ROOT = Path(__file__).parent
MIME_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BUDGET_UNSPECIFIED = "不指定"
FILTER_DEFAULTS = {
    "location_choices": [], "category_choices": [], "excluded_category_choices": [], "price_choices": [],
    "occasion_choice": [], "pace_choice": [], "query_choice": "", "include_closed": False,
    "max_price_choice": None, "radius_choice": "不限距離", "custom_radius": None, "open_now_only": False,
    "recommendation_budget_level": BUDGET_UNSPECIFIED,
    "recommendation_distance_weight": 3,
    "recommendation_price_weight": 3, "weighted_recommendation_mode": True,
}
CATALOG_PAGE_SIZE = 6
SEARCH_PAGE_SIZE = 3


class PageReviews:
    """Reuse one review connection and each restaurant's results within a page run."""

    def __init__(self) -> None:
        self.store = None
        self.failed = False
        self.reviews = {}
        self.notice_shown = False
        try:
            try:
                config = st.secrets.get("reviews", {})
            except FileNotFoundError:
                config = {}
            self.store = configured_review_store(config)
        except ReviewError:
            self.failed = True

    def load(self, restaurants: list[Restaurant]) -> dict:
        if self.store is not None and not self.failed:
            missing = list(dict.fromkeys(r.id for r in restaurants if r.id not in self.reviews))
            if missing:
                try:
                    self.reviews.update(self.store.load_reviews(missing, limit=3))
                except ReviewError:
                    self.failed = True
        return {r.id: self.reviews.get(r.id, []) for r in restaurants}

    def show_status(self) -> None:
        if self.notice_shown:
            return
        if self.failed:
            st.warning("評論暫時無法載入，請稍後再試。")
        elif self.store is None:
            st.info("評論尚未啟用，請網站管理員完成資料庫設定。")
        elif not self.store.ratings_ready:
            st.info("評分功能尚待啟用，請網站管理員執行資料庫升級。")
        else:
            return
        self.notice_shown = True


def picker() -> PickerSession:
    if "picker" not in st.session_state:
        st.session_state["picker"] = PickerSession()
    return st.session_state["picker"]


def reset_filters() -> None:
    for key, value in FILTER_DEFAULTS.items():
        st.session_state[key] = list(value) if isinstance(value, list) else value
    reset_favorite_draw_filter()


def set_filter_choices(key: str, choices: list) -> None:
    st.session_state[key] = list(choices)


def set_catalog_page(index: int) -> None:
    st.session_state["catalog_page"] = max(0, index)


def set_search_page(index: int) -> None:
    st.session_state["search_page"] = max(0, index)


def clear_search() -> None:
    st.session_state["query_choice"] = ""
    st.session_state["search_page"] = 0
    st.session_state.pop("search_signature", None)


def read_filters() -> Filters:
    occasions = st.session_state.get("occasion_choice", [])
    paces = st.session_state.get("pace_choice", [])
    return Filters(
        locations=tuple(st.session_state.get("location_choices", [])),
        categories=tuple(st.session_state.get("category_choices", [])),
        excluded_categories=tuple(st.session_state.get("excluded_category_choices", [])),
        price_levels=tuple(st.session_state.get("price_choices", [])),
        max_price=st.session_state.get("max_price_choice"),
        query=st.session_state.get("query_choice", "").strip(),
        one_person="一個人吃" in occasions, dating="約會" in occasions,
        gathering="聚餐" in occasions, fast_serve="快速上菜" in paces,
        slow_eat="慢慢享用" in paces,
        include_closed=st.session_state.get("include_closed", False),
        open_now_only=st.session_state.get("open_now_only", False),
        radius_meters=selected_radius() if picker().user_location is not None else None,
    )


def recommendation_picker(state: PickerSession, favorite_ids: frozenset[str] | None) -> PickerSession:
    if favorite_ids is None:
        return state
    return replace(state, restaurants=[r for r in state.restaurants if r.id in favorite_ids])


def pick_meal() -> None:
    state, filters, favorite_ids = picker(), read_filters(), favorite_draw_ids()
    draw_state = recommendation_picker(state, favorite_ids)
    previous_id = state.selected.id if state.selected else None
    weighted_mode = st.session_state.get("weighted_recommendation_mode", True)
    if weighted_mode:
        selected = draw_state.choose_recommended(
            filters,
            read_recommendation_preferences(),
            favorite_only=favorite_ids is not None,
        )
    else:
        selected = draw_state.choose(filters)
    state.selected, state.history = draw_state.selected, draw_state.history
    if selected is None:
        st.session_state.pop("last_pick_weighted_mode", None)
    else:
        st.session_state["last_pick_weighted_mode"] = weighted_mode
    if selected is not None and st.session_state.get("wheel_mode", True):
        spin = st.session_state.get("wheel_round", 0) + 1
        st.session_state["wheel_round"] = spin
        preferences = read_recommendation_preferences() if weighted_mode else None
        st.session_state["wheel_animation"] = (
            spin, (filters, favorite_ids, weighted_mode, preferences),
            selected.id, previous_id,
        )


def clear_import() -> None:
    picker().reset()
    reset_filters()
    st.session_state["upload_generation"] = st.session_state.get("upload_generation", 0) + 1
    st.session_state["notice"] = "已恢復內建完整名單。"


@st.cache_data(show_spinner=False)
def template_bytes() -> bytes:
    return build_template()


def close_import_dialog() -> None:
    st.session_state["import_dialog_open"] = False


@st.dialog("匯入餐廳名單", width="medium", on_dismiss=close_import_dialog)
def import_dialog() -> None:
    st.write("網站已內建完整名單；也可以用你自己的 Excel 暫時替換。")
    uploaded = st.file_uploader(
        "選擇 Excel 餐廳名單", type=["xlsx"], max_upload_size=5,
        key=f"upload_{st.session_state.get('upload_generation', 0)}",
        help="讀取第一張工作表，最大 5 MB、5,000 筆資料。",
    )
    if st.button("確認匯入", type="primary", disabled=uploaded is None, width="stretch"):
        assert uploaded is not None
        try:
            result = parse_excel(uploaded.getvalue(), uploaded.name)
        except ValidationError as exc:
            st.error(str(exc))
        else:
            close_import_dialog()
            picker().import_catalog(result, uploaded.name)
            reset_filters()
            st.session_state["notice"] = f"已匯入 {len(result.restaurants)} 間餐廳，開始你的美食探索。"
            st.session_state["upload_generation"] = st.session_state.get("upload_generation", 0) + 1
            st.rerun()
    st.markdown("**支援這份名單的完整欄位：**")
    st.code("Restaurant, Location, Genre（或 Gener）, Price, OnePerson, Dating,\nGathering, FastServe, SlowEat, Coordinates, Comments,\nAvailable time, special available time", language=None)
    st.caption("Price 填 1–5，可用 0.5 級距；1.5 顯示一枚半金幣。料理可用逗號分隔多種類別；用餐情境／節奏填 O 表示有標記。營業時間直接填文字，Coordinates 可留白。舊版中文欄位格式也可使用。")
    st.download_button(
        "下載 Excel 範本", template_bytes(), file_name="清大食刻表_餐廳名單範本.xlsx",
        mime=MIME_XLSX, on_click="ignore", key="dialog_template", icon=":material/download:",
        width="stretch",
    )
    st.info("自訂名單會傳送至本站 Python 服務解析，僅保留於你的工作階段；重新整理後會回到內建名單。")


def render_header(state: PickerSession) -> DeltaGenerator | None:
    with st.container(key="site_header", gap="xsmall"):
        with st.container(horizontal=True, vertical_alignment="center", key="navigation"):
            with st.container(horizontal=True, vertical_alignment="center", key="identity"):
                st.html('<header class="brand" id="top"><h1><a href="#top" class="wordmark">清大食刻表</a></h1><span>找一家，吃頓好的。</span></header>', width="content")
                pick_random = render_snowman()
            manual = st.button("使用說明", key="open_tutorial", icon=":material/help_outline:")
            client = render_account_controls()
            if st.button("匯入 Excel 名單", key="open_import", icon=":material/upload:", type="tertiary"):
                st.session_state["import_dialog_open"] = True
        with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
            snowman_message = st.empty() if pick_random else None
            render_effects()

    # Button callbacks (including coordinates further down the page) run before
    # this dispatch. Resolve all four requests before rendering filter widgets.
    account = st.session_state.get("account_dialog_open", False)
    upload = st.session_state.get("import_dialog_open", False)
    coordinates = st.session_state.get("coordinates_dialog_open", False)
    if should_show_tutorial(manual=manual, other_dialog=account or upload or coordinates):
        render_tutorial()
    elif account:
        account_dialog(client, state.restaurants)
    elif upload:
        import_dialog()
    elif coordinates:
        coordinate_dialog(state)
    apply_pending_account_preferences(state.restaurants)
    return snowman_message


def render_restaurant_cards(restaurants: list[Restaurant], access: PageReviews, *, context: str) -> None:
    reviews = access.load(restaurants)
    access.show_status()
    for offset in range(0, len(restaurants), 3):
        columns = st.columns(3, gap="medium")
        for column, restaurant in zip(columns, restaurants[offset:offset + 3]):
            with column:
                key = f"restaurant_{restaurant.id}" if context == "catalog" else f"{context}_restaurant_{restaurant.id}"
                with st.container(border=True, key=key):
                    st.html(restaurant_card(restaurant))
                    render_favorite_button(restaurant, context=context)
                    if picker().user_location is not None:
                        st.caption(distance_text(restaurant, picker().user_location))
                    render_reviews(restaurant, access.store, reviews.get(restaurant.id, []),
                                   load_error=access.failed, context=context)


def render_search(state: PickerSession, access: PageReviews) -> None:
    with st.container(key="top_search"):
        query = st.text_input(
            "搜尋店家", key="query_choice", max_chars=200,
            placeholder="輸入店名即時搜尋", icon=":material/search:",
            live="350ms",
        )
        st.button(
            "清除搜尋", key="clear_search_query", icon=":material/close:",
            type="tertiary", help="清除搜尋", on_click=clear_search,
        )
    normalized = normalize("NFKC", query).casefold().strip()
    if not normalized:
        return
    matches = find_restaurants(state.restaurants, query)
    similar = False
    if not matches:
        matches = suggest_restaurants(state.restaurants, query)
        similar = bool(matches)
    if st.session_state.get("distance_order") == "距離由近到遠":
        matches = nearest_first(matches, state.user_location)
    signature = (normalized, tuple(r.id for r in matches))
    if st.session_state.get("search_signature") != signature:
        st.session_state["search_signature"] = signature
        st.session_state["search_page"] = 0
    page_count = max(1, (len(matches) + SEARCH_PAGE_SIZE - 1) // SEARCH_PAGE_SIZE)
    page = min(st.session_state.get("search_page", 0), page_count - 1)
    visible = matches[page * SEARCH_PAGE_SIZE:(page + 1) * SEARCH_PAGE_SIZE]
    with st.container(key="search_results"):
        st.subheader("搜尋結果", anchor=False)
        if visible:
            st.caption(
                f"找到 {len(matches)} 間讀音或字詞相近的店家"
                if similar else f"找到 {len(matches)} 間店家 · 搜尋整份名單，不受下方篩選限制"
            )
            render_restaurant_cards(visible, access, context="search")
            if page_count > 1:
                with st.container(horizontal=True, vertical_alignment="center", key="search_pagination"):
                    st.button("上一頁搜尋結果", key="search_previous", disabled=page == 0,
                              on_click=set_search_page, args=(page - 1,))
                    st.caption(f"搜尋結果第 {page + 1} / {page_count} 頁", width="stretch")
                    st.button("下一頁搜尋結果", key="search_next", disabled=page + 1 >= page_count,
                              on_click=set_search_page, args=(page + 1,))
        else:
            st.info("找不到相近的店家，請試試其他店名或較短的關鍵字。")


def render_source(state: PickerSession) -> None:
    if notice := st.session_state.pop("notice", None):
        st.success(notice)
    available = sum(not r.is_closed for r in state.restaurants)
    with st.container(key="source_strip"):
        info, action = st.columns([3, 1], vertical_alignment="center")
        with info:
            if state.is_default:
                st.markdown(f"**內建餐廳名單** · {len(state.restaurants)} 筆資料 · {available} 間可推薦")
                st.caption("已註記歇業的店家會保留供查詢，不參與推薦。")
            else:
                st.html('<p class="source-filename"><strong>目前名單：</strong> ' + escape(str(state.filename)) + '</p>')
                st.caption(f"{len(state.restaurants)} 筆資料 · {available} 間可推薦 · 僅保留於目前工作階段")
        with action:
            if state.is_default:
                st.html('<span class="source-badge"><span></span> 內建完整名單</span>')
            else:
                st.button("恢復內建名單", on_click=clear_import, width="stretch")
    if state.warnings:
        with st.expander(f"資料提醒（{len(state.warnings)} 項）"):
            for warning in state.warnings:
                st.warning(warning)


def render_filter_group(label: str, options: list, key: str, format_func=str) -> None:
    count = len(st.session_state.get(key, []))
    title = f"{label} · 已選 {count} 項" if count else label
    with st.container(key=f"group_{key}", gap="xsmall"):
        with st.container(horizontal=True, vertical_alignment="center", gap="xsmall"):
            st.markdown(f"**{title}**", width="stretch")
            st.button("全選", key=f"select_all_{key}", on_click=set_filter_choices,
                      args=(key, options), type="tertiary", disabled=not options)
            st.button("取消", key=f"clear_{key}", on_click=set_filter_choices,
                      args=(key, []), type="tertiary", disabled=not options)
        st.pills(label, options, selection_mode="multi", format_func=format_func,
                 key=key, width="stretch", wrap=True, label_visibility="collapsed")


def render_filters(state: PickerSession) -> tuple[Filters, list[Restaurant]]:
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("篩選條件", anchor=False, width="stretch")
        st.button("清除全部條件", key="clear_all_filters", on_click=reset_filters,
                  type="tertiary", help="清除搜尋、篩選條件與本次推薦偏好")
    with st.container(horizontal=True, vertical_alignment="center", key="quick_filters"):
        st.checkbox(
            "只顯示目前營業的餐廳", key="open_now_only", width="content",
            help="以台北時間比對名單上的營業時段與固定公休。「假日」按週六、週日計算，臨時調整以店家公告為準。",
        )
        render_favorite_draw_filter()

    locations = sorted({r.location for r in state.restaurants if r.location}, key=location_label)
    cuisine_options = sorted({category for r in state.restaurants for category in restaurant_categories(r)})
    render_filter_group("價格等級", list(range(1, 6)), "price_choices", coin_label)
    st.html(price_legend_html())
    st.caption(f"半枚金幣符合相鄰兩組。1.5 枚（{DISPLAY_PRICE_RANGES[1.5]}）可選 1 枚或 2 枚。")
    occasions, paces = st.columns(2, gap="medium")
    with occasions:
        render_filter_group("用餐情境", ["一個人吃", "約會", "聚餐"], "occasion_choice")
    with paces:
        render_filter_group("用餐節奏", ["快速上菜", "慢慢享用"], "pace_choice")
    st.caption("未選就不限。同類型多選符合一項即可；地點、料理、價格、用餐情境與節奏各組之間仍須同時符合。")
    places, cuisines = st.tabs(["地點", "食物種類"], key="filter_tabs")
    with places:
        render_filter_group("地點", locations, "location_choices", location_label)
    with cuisines:
        render_filter_group("食物種類", cuisine_options, "category_choices")
    render_radius_menu(state.user_location)
    with st.expander("更多選項"):
        render_filter_group("排除料理種類", cuisine_options, "excluded_category_choices")
        st.caption("含有這些料理標籤的餐廳都會被排除。")
        st.checkbox("包含已註記歇業店家", key="include_closed", help="只供查詢，歇業店家不參與推薦。")
        if any(r.price is not None for r in state.restaurants):
            st.number_input("最高均消（元）", min_value=0.0, value=None, key="max_price_choice", help="僅適用舊版中文名單中提供均消的資料。")
    filters = read_filters()
    candidates = state.candidates(filters)
    favorite_ids = favorite_draw_ids()
    available = sum(not r.is_closed and (favorite_ids is None or r.id in favorite_ids) for r in candidates)
    st.caption(f"{len(candidates)} 間符合條件 · {available} 間可推薦")
    if state.user_location is not None and filters.radius_meters is not None:
        render_radius_preview(state.user_location, filters.radius_meters, candidates)
    return filters, candidates


@st.fragment(run_every=15)
def refresh_open_restaurants(filters: Filters, displayed_ids: tuple[str, ...]) -> None:
    if tuple(r.id for r in picker().candidates(filters)) != displayed_ids:
        st.session_state.pop("wheel_animation", None)
        st.rerun()


def read_recommendation_preferences() -> RecommendationPreferences:
    budget_target = st.session_state.get("recommendation_budget_level", BUDGET_UNSPECIFIED)
    return RecommendationPreferences(
        budget_level=None if budget_target == BUDGET_UNSPECIFIED else float(budget_target),
        distance_weight=st.session_state.get("recommendation_distance_weight", 3),
        price_weight=st.session_state.get("recommendation_price_weight", 3),
    )


def render_recommendation_preferences() -> RecommendationPreferences:
    if "recommendation_budget_enabled" in st.session_state:
        if not st.session_state.pop("recommendation_budget_enabled"):
            st.session_state["recommendation_budget_level"] = BUDGET_UNSPECIFIED
    with st.expander("調整推薦偏好"):
        st.select_slider(
            "預算目標",
            options=[BUDGET_UNSPECIFIED, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5],
            value=BUDGET_UNSPECIFIED,
            format_func=lambda value: (
                value if value == BUDGET_UNSPECIFIED else coin_label(value)
            ),
            key="recommendation_budget_level",
            help="選「不指定」時不依價格排序；選擇目標級距後才納入價格符合度。",
        )
        st.slider(
            "距離重要程度", min_value=0, max_value=5, value=3,
            key="recommendation_distance_weight",
            help="0 代表不納入距離；需要定位且餐廳有座標才會計分。",
        )
        st.slider(
            "價格符合度重要程度", min_value=0, max_value=5, value=3,
            key="recommendation_price_weight",
            help="選擇預算目標後才生效；0 代表不納入預算，未提供價位不扣分。",
        )
        st.caption(
            "已選地點、料理、價格範圍、用餐情境、節奏與收藏限制都會計入符合度；"
            "距離與預算依權重計分，缺少座標或價位時不扣分。沒有可用偏好時所有候選同分；分數不是店家評價。"
        )
    return read_recommendation_preferences()


def render_recommendation_result(
    state: PickerSession, current: Restaurant, access: PageReviews,
    recommendation: RankedRestaurant | None, *, animate: bool,
) -> None:
    with st.container(key="wheel_reveal" if animate else "pick_result"):
        tags = ''.join(f'<span class="tag">{escape(label)}</span>' for label in feature_labels(current))
        st.html(
            f'<section class="recommendation tone-{poster_tone(current)}" aria-label="餐廳推薦結果">'
            '<div class="result-visual" aria-hidden="true">'
            f'<span class="result-icon">{food_icon(current)}</span></div>'
            '<div class="result-copy"><p class="result-eyebrow">這次推薦給你</p>'
            f'<h2>{escape(current.name)}</h2>'
            f'<div class="result-meta"><a class="location-link" href="{escape(map_url(current), quote=True)}" target="_blank" rel="noopener noreferrer" aria-label="在 Google 地圖搜尋{escape(current.name, quote=True)}">{escape(current.address or area_label(current))} ↗</a><span>{escape(current.category)}</span><span>{price_html(current)}</span></div>'
            f'{hours_html(current)}'
            f'<div class="result-tags">{tags}</div>'
            f'<p class="result-note">{escape(current.note or "名單沒有額外備註，出發前記得確認營業資訊。")}</p>'
            '</div></section>'
        )
        if recommendation is not None:
            st.caption(f"偏好符合度 {recommendation.score:.0f}/100")
            st.caption("推薦理由：" + " · ".join(recommendation.reasons))
        else:
            st.caption("本次採隨機抽選。")
        if state.user_location is not None:
            st.caption(distance_text(current, state.user_location))
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.link_button("在 Google 地圖查看", map_url(current), icon=":material/map:")
            render_favorite_button(current, context="recommendation")
        reviews = access.load([current])
        access.show_status()
        with st.container(key="recommendation_reviews"):
            render_reviews(current, access.store, reviews.get(current.id, []),
                           load_error=access.failed, context="recommendation")


def shuffled_restaurants(restaurants: list[Restaurant], key: str) -> list[Restaurant]:
    restaurants_by_id = {restaurant.id: restaurant for restaurant in restaurants}
    order = st.session_state.get(key, [])
    if set(order) != restaurants_by_id.keys():
        order = list(restaurants_by_id)
        SystemRandom().shuffle(order)
        st.session_state[key] = order
    return [restaurants_by_id[restaurant_id] for restaurant_id in order]


def render_recommendation(
    state: PickerSession, filters: Filters, candidates: list[Restaurant], access: PageReviews,
) -> None:
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("今天吃什麼？", anchor=False, width="stretch")
        wheel_mode = st.toggle("輪盤動畫", value=True, key="wheel_mode", width="content")
        weighted_mode = st.toggle(
            "加權推薦",
            value=True,
            key="weighted_recommendation_mode",
            help="開啟時依已選偏好、距離與預算計算符合度；關閉時從符合條件的餐廳中隨機抽選。",
            width="content",
        )
    preferences = render_recommendation_preferences() if weighted_mode else None
    favorite_ids = favorite_draw_ids()
    eligible = [r for r in candidates if not r.is_closed and (favorite_ids is None or r.id in favorite_ids)]
    ranked = (
        rank_restaurants(
            eligible,
            preferences,
            state.user_location,
            filters=filters,
            favorite_only=favorite_ids is not None,
        )
        if preferences is not None else []
    )
    top_ranked = (
        [item.restaurant for item in ranked if item.score == ranked[0].score]
        if ranked else []
    )
    if weighted_mode:
        eligible = [item.restaurant for item in ranked]
    selected_id = state.selected.id if state.selected else None
    current = next((r for r in eligible if r.id == selected_id), None)
    wheel_pool = top_ranked if weighted_mode and len(top_ranked) > 1 else (
        eligible if not weighted_mode else []
    )
    if wheel_mode and wheel_pool:
        wheel_pool = shuffled_restaurants(wheel_pool, "wheel_order")
    spin, previous_id = None, None
    if animation := st.session_state.get("wheel_animation"):
        draw, draw_filters, winner_id, start_id = animation
        wheel_current = next((r for r in wheel_pool if r.id == winner_id), None)
        if (
            wheel_mode
            and wheel_current is not None
            and wheel_current.id == winner_id
            and (filters, favorite_ids, weighted_mode, preferences) == draw_filters
        ):
            spin, previous_id = draw, start_id
        else:
            st.session_state.pop("wheel_animation")
    with st.container(key="wheel_stage"):
        st.button(
            (
                "重算加權推薦" if current and weighted_mode
                else "再抽一次" if current
                else "幫我決定這一餐"
            ),
            on_click=pick_meal,
            type="primary", icon=":material/shuffle:", disabled=not eligible,
            width="stretch", key="pick_meal",
        )
        if not eligible:
            if favorite_ids is not None:
                st.info("目前沒有符合條件的已收藏餐廳。可以先收藏店家，或調整篩選條件。")
            else:
                st.html('<div class="empty-result"><h2>沒有符合條件的餐廳</h2><p>取消幾個條件，再試一次。</p></div>')
        elif wheel_mode and wheel_pool:
            wheel_current = next((r for r in wheel_pool if current and r.id == current.id), None)
            render_wheel(wheel_pool, wheel_current, spin, previous_id)
        elif weighted_mode and len(top_ranked) == 1:
            st.caption("加權推薦依最高符合度選出；沒有同分，因此不播放輪盤。")
        elif weighted_mode and top_ranked:
            st.caption("最高符合度有同分；輪盤動畫已關閉。")
    if wheel_mode and wheel_pool:
        render_wheel_entries(wheel_pool)
    if len(eligible) == 1:
        st.caption("目前只有 1 間可推薦，會推薦同一家。")
    if current is not None:
        current_rank = next(
            (
                item for item in ranked
                if item.restaurant.id == current.id
                and st.session_state.get("last_pick_weighted_mode", True)
            ),
            None,
        )
        render_recommendation_result(
            state, current, access, current_rank,
            animate=wheel_mode and bool(wheel_pool) and spin is not None,
        )
    if weighted_mode:
        with st.container(key="recommendation_ranking"):
            st.subheader("加權推薦排行", anchor=False)
            if ranked and all(item.score == ranked[0].score for item in ranked):
                st.caption("目前所有候選符合度相同，會在其中等機率抽選。")
            else:
                st.caption("依距離、預算與已選偏好計算符合度；同分時依名單順序。")
            for index, item in enumerate(ranked[:5], start=1):
                st.markdown(f"**{index}. {escape(item.restaurant.name)}** · 偏好符合度 {item.score:.0f}/100")
                st.caption(" · ".join(item.reasons))


def render_rail(title: str, subtitle: str, restaurants: list[Restaurant], key: str) -> None:
    if not restaurants:
        return
    st.html(
        f'<section class="collection" aria-label="{escape(title, quote=True)}" id="{key}">'
        f'<div class="collection-heading"><h2>{escape(title)}</h2><span>{escape(subtitle)}</span></div>'
        '<div class="poster-rail">' + ''.join(restaurant_card(r, i) for i, r in enumerate(restaurants)) + '</div></section>'
    )


def render_catalog(state: PickerSession, candidates: list[Restaurant], access: PageReviews) -> None:
    if st.session_state.get("distance_order") == "距離由近到遠":
        candidates = nearest_first(candidates, state.user_location)
        card_order = candidates
    else:
        candidate_ids = {restaurant.id for restaurant in candidates}
        card_order = [
            restaurant for restaurant in shuffled_restaurants(state.restaurants, "catalog_order")
            if restaurant.id in candidate_ids
        ]
    signature = tuple(restaurant.id for restaurant in card_order)
    if st.session_state.get("catalog_signature") != signature:
        st.session_state["catalog_page"] = 0
        st.session_state["catalog_signature"] = signature
    page_count = max(1, (len(candidates) + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE)
    page = min(st.session_state.get("catalog_page", 0), page_count - 1)
    visible = card_order[page * CATALOG_PAGE_SIZE:(page + 1) * CATALOG_PAGE_SIZE]
    st.html('<div id="catalog"></div>')
    st.subheader("餐廳名單", anchor=False)
    st.caption(f"{len(candidates)} 間符合條件 · 每頁 {CATALOG_PAGE_SIZE} 間，可直接在餐廳下方留言")
    if visible:
        with st.container(key="catalog_grid"):
            render_restaurant_cards(visible, access, context="catalog")
        with st.container(horizontal=True, vertical_alignment="center", key="catalog_pagination"):
            st.button("上一頁", key="catalog_previous", disabled=page == 0,
                      on_click=set_catalog_page, args=(page - 1,))
            st.caption(f"第 {page + 1} / {page_count} 頁", width="stretch")
            st.button("下一頁", key="catalog_next", disabled=page + 1 >= page_count,
                      on_click=set_catalog_page, args=(page + 1,))
    if not candidates:
        st.info("沒有符合條件的餐廳，調整上方篩選再試試。")
    with st.expander(f"查看全部符合條件的餐廳（{len(candidates)} 間）"):
        if candidates:
            st.dataframe(
                table_rows(candidates, state.user_location),
                hide_index=True, width="stretch",
                column_config={"Google 地圖": st.column_config.LinkColumn(
                    "Google 地圖", display_text="開啟餐廳地圖", help="以店名與地址／地點搜尋 Google 地圖。",
                ), **({"直線距離（公尺）": st.column_config.NumberColumn(format="%.0f", help="依裝置與店家座標計算，非步行路線；可點欄位排序。") } if state.user_location else {})},
            )
            st.download_button("匯出篩選名單", export_restaurants(candidates), file_name="清大食刻表_篩選餐廳.xlsx", mime=MIME_XLSX, on_click="ignore", icon=":material/download:")
        else:
            st.write("目前沒有符合條件的餐廳。")
    if state.history:
        with st.container(key="recent_recommendations"), st.expander("最近推薦"):
            render_rail("最近推薦", "保留最近 3 間不同的推薦", state.history, "recent")


def render_footer(state: PickerSession) -> None:
    render_source(state)
    st.download_button("下載完整名單", DEFAULT_DATA_PATH.read_bytes(), file_name="清大食物 最新版.xlsx", mime=MIME_XLSX, on_click="ignore", icon=":material/download:")
    st.caption("金幣代表參考價格範圍。店家資訊與實際消費請以現場為準。")
    st.caption("內建名單供所有訪客使用；你額外匯入的名單僅存於自己的工作階段，重新整理後會恢復內建名單。")


def main() -> None:
    st.set_page_config(page_title="清大食刻表｜簡單找到下一餐", page_icon="🍽️", layout="wide")
    st.html(ROOT / "static" / "styles.css")
    try:
        state = picker()
    except (OSError, ValidationError) as exc:
        st.error(f"無法載入內建名單：{exc}")
        st.stop()
    access = PageReviews()
    snowman_message = render_header(state)
    render_search(state, access)
    render_location(state)
    with st.container(border=True, key="filters_panel"):
        filters, candidates = render_filters(state)
    if snowman_message is not None:
        # Streamlit deduplicates toasts while the previous one is still visible.
        # Keep the latest pick readable by the button until the next interaction.
        snowman_message.text(snowman_pick(candidates, favorite_draw_ids()))
    with st.container(border=True, key="pick_panel"):
        render_recommendation(state, filters, candidates, access)
    render_favorites(state.restaurants)
    render_catalog(state, candidates, access)
    render_footer(state)
    if filters.open_now_only:
        refresh_open_restaurants(filters, tuple(r.id for r in candidates))


if __name__ == "__main__":
    main()
