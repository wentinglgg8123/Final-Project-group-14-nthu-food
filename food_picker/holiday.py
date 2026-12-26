"""Optional winter decorations and a draw independent of recommendation history."""

from pathlib import Path
from random import SystemRandom

import streamlit as st
from streamlit.components.v2 import component

from .models import Restaurant


HOLIDAY_ENABLED = True

_snow = component(
    "holiday_snow",
    html='<div class="holiday-snow" aria-hidden="true"></div>',
    js=(Path(__file__).resolve().parents[1] / "static" / "holiday.js").read_text(encoding="utf-8"),
    isolate_styles=False,
)


def render_snowman() -> bool:
    if not HOLIDAY_ENABLED or st.session_state.get("disable_holiday"):
        return False
    return st.button("雪人幫我挑", key="snowman", help="從符合條件的店家隨機挑一間")


def render_effects() -> None:
    if HOLIDAY_ENABLED:
        disabled = st.toggle("關閉節日特效", key="disable_holiday", width="content")
        _snow(key="snowfall", width="content", data={"disabled": disabled})


def snowman_pick(candidates: list[Restaurant], favorite_ids: frozenset[str] | None) -> str:
    pool = [
        r for r in candidates
        if not r.is_closed and (favorite_ids is None or r.id in favorite_ids)
    ]
    if not pool:
        return "雪人找不到符合條件的餐廳，試試調整篩選條件或收藏清單。"
    message = f"雪人幫你挑了：{SystemRandom().choice(pool).name}"
    st.toast(message)
    return message
