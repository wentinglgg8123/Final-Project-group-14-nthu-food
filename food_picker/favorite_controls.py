"""Keep guest favorites in the browser and account favorites behind Supabase RLS."""

from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlencode

import streamlit as st
from streamlit.components.v2 import component

from . import auth_ui
from .auth import AuthError, AuthSession
from .models import Restaurant
from .presentation import area_label, map_url


_favorites = component(
    "restaurant_favorites",
    html='<div class="restaurant-favorites"></div>',
    js=(Path(__file__).resolve().parents[1] / "static" / "favorites.js").read_text(encoding="utf-8"),
    isolate_styles=False,
)
_FILTER_KEY = "favorite_draw_filter"
_ACCOUNT_FILTER = "account_favorites_only"


def _account() -> AuthSession | None:
    session = st.session_state.get("auth_session")
    return session if isinstance(session, AuthSession) else None


def _item(restaurant: Restaurant) -> dict[str, str]:
    return {
        "id": restaurant.id, "name": restaurant.name,
        "location": area_label(restaurant), "url": map_url(restaurant),
    }


def _change(
    session: AuthSession, *, add: Sequence[Restaurant] = (), remove: str | None = None,
) -> None:
    if session != _account() or session.user_id != st.session_state.get("favorites_owner"):
        return
    try:
        client = auth_ui.require_client()
        if remove is not None:
            client.remove_favorite(session, remove)
        else:
            client.add_favorites(session, [_item(r) for r in add])
    except AuthError as error:
        st.error(f"無法確認收藏是否已更新，請重新載入清單。{error}")
        return
    auth_ui.reload_favorites()
    st.rerun()


def render_favorite_button(restaurant: Restaurant, *, context: str) -> None:
    key = f"favorite_{context}_{restaurant.id}"
    data = {"restaurant": _item(restaurant)}
    session = _account()
    if not session:
        _favorites(key=key, data=data)
        return
    items = st.session_state.get("account_favorites")
    if items is None:
        st.caption("帳號收藏暫時無法使用，請至我的最愛重試。")
        return
    saved = restaurant.id in items
    result = _favorites(
        key=f"{key}_{session.user_id}", data={**data, "saved": saved},
        on_action_change=lambda: None,
    )
    if result.action == "add" and not saved:
        _change(session, add=[restaurant])
    elif result.action == "remove" and saved:
        _change(session, remove=restaurant.id)


def _render_account_list(session: AuthSession, restaurants: Sequence[Restaurant]) -> None:
    items = st.session_state.get("account_favorites")
    if items is None:
        st.warning(st.session_state.get("favorites_error", "無法載入我的最愛。"))
        st.button("重新載入我的最愛", on_click=auth_ui.reload_favorites)
        return

    with st.container(horizontal=True, vertical_alignment="center"):
        st.caption(f"已登入 · 共 {len(items)} 間。重新載入可查看其他裝置的變更。")
        st.button("重新載入", key="reload_favorites", on_click=auth_ui.reload_favorites, icon=":material/refresh:")
    catalog = {r.id: r for r in restaurants}
    display = []
    for rid, item in items.items():
        if rid in catalog:
            display.append(_item(catalog[rid]))
        else:
            query = urlencode({"api": 1, "query": item["name"] + " " + item["location"]})
            display.append({**item, "url": "https://www.google.com/maps/search/?" + query})
    result = _favorites(
        key=f"account_list_{session.user_id}", data={"items": display},
        on_action_change=lambda: None,
    )
    action = result.action
    if isinstance(action, dict):
        rid = action.get("remove")
        if isinstance(rid, str) and rid in items:
            _change(session, remove=rid)
        ids = action.get("import")
        if isinstance(ids, list):
            requested = {i for i in ids if isinstance(i, str)}
            matches = [r for r in restaurants if r.id in requested and r.id not in items]
            if matches:
                _change(session, add=matches)
            else:
                st.info("目前名單中沒有可新增的訪客收藏。")


def render_favorites(restaurants: Sequence[Restaurant]) -> None:
    with st.container(key="favorites_panel", border=True):
        st.subheader("我的最愛" if _account() else "收藏清單", anchor=False)
        if session := _account():
            _render_account_list(session, restaurants)
        else:
            st.caption("訪客收藏只保存在此瀏覽器。登入後可選擇匯入帳號。")
            _favorites(key="favorites_list")


def favorite_draw_ids() -> frozenset[str] | None:
    if session := _account():
        if not st.session_state.get(_ACCOUNT_FILTER):
            return None
        if session.user_id != st.session_state.get("favorites_owner"):
            return frozenset()
        return frozenset(st.session_state.get("account_favorites", {}))
    ids = st.session_state.get(_FILTER_KEY, {}).get("ids")
    if ids is None:
        return None
    if not isinstance(ids, list):
        return frozenset()
    return frozenset(value for value in ids if isinstance(value, str))


def reset_favorite_draw_filter() -> None:
    if _ACCOUNT_FILTER in st.session_state:
        st.session_state[_ACCOUNT_FILTER] = False
    if _FILTER_KEY in st.session_state:
        st.session_state[_FILTER_KEY]["ids"] = None


def render_favorite_draw_filter() -> None:
    if _account():
        st.toggle("只推薦已收藏餐廳", key=_ACCOUNT_FILTER, disabled="favorites_error" in st.session_state)
        return
    ids = favorite_draw_ids()
    _favorites(
        key=_FILTER_KEY, width="content",
        data={"drawFilter": True, "ids": sorted(ids) if ids is not None else None},
        default={"ids": None},
        on_ids_change=lambda: None,
    )
