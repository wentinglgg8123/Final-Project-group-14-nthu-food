"""Optional winter decorations and a draw independent of recommendation history."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from random import SystemRandom

import streamlit as st
from streamlit.components.v2 import component

from .models import Restaurant


HOLIDAY_ENABLED = True

_SNOW_SCRIPT = Path(__file__).resolve().parents[1] / "static" / "holiday.js"


@lru_cache(maxsize=8)
def _snow_component(script: str):
    # Like the wheel, refresh changed JavaScript even if Streamlit keeps Python loaded.
    version = sha256(script.encode("utf-8")).hexdigest()[:16]
    return component(
        f"holiday_snow_{version}",
        html='<div class="holiday-snow" aria-hidden="true"></div>',
        js=script,
        isolate_styles=False,
    )


def render_snowman() -> bool:
    if not HOLIDAY_ENABLED or st.session_state.get("disable_holiday"):
        return False
    return st.button("雪人幫我挑", key="snowman", help="從符合條件的店家隨機挑一間")


def render_effects() -> None:
    if HOLIDAY_ENABLED:
        disabled = st.toggle("關閉節日特效", key="disable_holiday", width="content")
        snow = _snow_component(_SNOW_SCRIPT.read_text(encoding="utf-8"))
        snow(key="snowfall", width="content", data={"disabled": disabled})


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
