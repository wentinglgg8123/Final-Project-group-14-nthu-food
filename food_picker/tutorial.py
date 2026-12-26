"""One automatic introduction per visit, with a browser-local opt-out."""

from pathlib import Path

import streamlit as st
from streamlit.components.v2 import component


_storage = component(
    "tutorial_storage",
    html='<div class="tutorial-storage"></div>',
    js=(Path(__file__).resolve().parents[1] / "static" / "tutorial.js").read_text(encoding="utf-8"),
    isolate_styles=False,
)


def close_tutorial() -> None:
    st.session_state["tutorial_open"] = False


def should_show_tutorial(*, manual: bool, other_dialog: bool) -> bool:
    """An explicit action takes precedence even if the browser reply is delayed."""
    if st.session_state.get("tutorial_open"):
        return True
    if other_dialog:
        st.session_state["tutorial_checked"] = True
        return False
    if not manual:
        if st.session_state.get("tutorial_checked"):
            return False
        hidden = st.session_state.get("tutorial_read", {}).get("hidden")
        if hidden is None:
            _storage(
                key="tutorial_read", data="read", default={"hidden": None},
                on_hidden_change=lambda: None,
            )
            return False
        if hidden:
            st.session_state["tutorial_checked"] = True
            return False
    st.session_state["tutorial_checked"] = True
    st.session_state["tutorial_open"] = True
    return True


@st.dialog("新手教學｜找下一餐", on_dismiss=close_tutorial)
def render_tutorial() -> None:
    st.markdown("**1. 搜尋或篩選**  \n輸入店名，或挑選價格、用餐情境和節奏。切換「地點」和「食物種類」就能複選。沒選的條件不限。")
    st.markdown("**2. 想找附近的店？**  \n按「取得我的位置」，核對後再選搜尋半徑。距離以直線計算，未定位時不計分。")
    st.markdown("**3. 選擇推薦方式**  \n開啟「加權推薦」時，已選地點、料理、價格範圍、用餐情境與節奏都會納入符合度；已定位的距離和指定預算也會依權重計分。沒有可用偏好時，所有店家同分並等機率抽選。關閉時則從符合條件的店家中隨機抽選。")
    st.markdown("**4. 幫我決定這一餐**  \n加權模式固定推薦唯一最高分店家；最高分同分時隨機抽選並顯示輪盤。關閉加權模式則每次獨立隨機抽選，可能連續抽到同一家。點星號收藏後，可開啟「只推薦已收藏餐廳」。")
    st.caption("加權推薦分數是偏好符合度，不是店家評價；缺少價格或座標資料的因素不計分。")
    with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center"):
        saved = _storage(
            key="tutorial_save", data="save", width="content", on_saved_change=lambda: None,
        )
        if st.button("關閉", key="close_tutorial", type="primary") or saved.saved:
            close_tutorial()
            st.rerun()
