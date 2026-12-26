"""Account forms and saved restaurant preferences for the Streamlit page."""

from collections.abc import Mapping, Sequence

import streamlit as st

from .auth import AuthError, AuthSession, SupabaseAuthClient, UserProfile, configured_auth_client
from .catalog import location_label, restaurant_categories
from .models import Restaurant
from .preferences import OCCASIONS, PACES


_PROFILE_FORM_KEYS = (
    "profile_display_name",
    "profile_locations",
    "profile_categories",
    "profile_price_levels",
    "profile_occasions",
    "profile_paces",
)


def _client() -> SupabaseAuthClient | None:
    try:
        config = st.secrets.get("supabase", {})
    except FileNotFoundError:
        config = {}
    return configured_auth_client(config)


def require_client() -> SupabaseAuthClient:
    client = _client()
    if client is None:
        raise AuthError("帳戶服務尚未設定。")
    return client


def reload_favorites() -> None:
    st.session_state.pop("account_favorites", None)
    st.session_state.pop("favorites_error", None)


def _prepare_favorites(client: SupabaseAuthClient | None, session: AuthSession | None) -> None:
    """Refresh after login or a change. Never carry a guest filter into an account."""
    owner = session.user_id if session else None
    if owner != st.session_state.get("favorites_owner"):
        reload_favorites()
        st.session_state["favorites_owner"] = owner
        st.session_state.pop("account_favorites_only", None)
        st.session_state.pop("favorite_draw_filter", None)
    if not session or "account_favorites" in st.session_state or "favorites_error" in st.session_state:
        return
    try:
        if client is None:
            raise AuthError("帳戶服務尚未設定。")
        st.session_state["account_favorites"] = client.load_favorites(session)
    except AuthError as error:
        st.session_state["favorites_error"] = str(error)
        st.session_state.pop("account_favorites_only", None)


def _favorite_summary() -> None:
    if error := st.session_state.get("favorites_error"):
        st.warning(error)
        return
    items = st.session_state.get("account_favorites", {})
    with st.expander(f"我的最愛 · {len(items)} 間"):
        if items:
            st.text("\n".join(f"★ {item['name']}　{item['location']}" for item in items.values()))
        else:
            st.caption("在餐廳卡片按「☆ 收藏」就能加入我的最愛。")
        st.caption("可在主頁「我的最愛」移除餐廳、匯入訪客收藏，或重新載入其他裝置的變更。")


def _clear_session() -> None:
    for key in (
        "auth_session",
        "favorites_owner",
        "account_favorites",
        "favorites_error",
        "account_favorites_only",
        "user_profile",
        "profile_user_id",
        "profile_form_user_id",
        "profile_display_name",
        "profile_locations",
        "profile_categories",
        "profile_price_levels",
        "profile_occasions",
        "profile_paces",
        "account_login_email",
        "account_register_name",
        "account_register_email",
        "apply_profile_on_account_open",
        "pending_account_preferences",
    ):
        st.session_state.pop(key, None)
    for key in (
        "location_choices",
        "category_choices",
        "price_choices",
        "occasion_choice",
        "pace_choice",
    ):
        st.session_state[key] = []


def _show_notice(notice: object) -> None:
    if isinstance(notice, tuple) and len(notice) == 2:
        kind, message = notice
        if kind in {"error", "success", "info"} and isinstance(message, str):
            {"error": st.error, "success": st.success, "info": st.info}[kind](message)
            return
    if isinstance(notice, str):
        st.info(notice)


def _available_preferences(restaurants: Sequence[Restaurant]) -> tuple[list[str], list[str]]:
    locations = sorted(
        {restaurant.location for restaurant in restaurants if restaurant.location},
        key=location_label,
    )
    categories = sorted({
        category
        for restaurant in restaurants
        for category in restaurant_categories(restaurant)
    })
    return locations, categories


def _apply_preferences(preferences: Mapping[str, list], restaurants: Sequence[Restaurant]) -> None:
    locations, categories = _available_preferences(restaurants)
    st.session_state["location_choices"] = [
        value for value in preferences["locations"] if value in locations
    ]
    st.session_state["category_choices"] = [
        value for value in preferences["categories"] if value in categories
    ]
    st.session_state["price_choices"] = list(preferences["price_levels"])
    st.session_state["occasion_choice"] = list(preferences["occasions"])
    st.session_state["pace_choice"] = list(preferences["paces"])


def _set_account_session(
    client: SupabaseAuthClient,
    session: AuthSession,
    restaurants: Sequence[Restaurant],
) -> None:
    st.session_state["account_changed"] = True
    st.session_state["auth_session"] = session
    st.session_state.pop("user_profile", None)
    st.session_state.pop("profile_user_id", None)
    profile = client.load_profile(session)
    st.session_state["user_profile"] = profile
    st.session_state["profile_user_id"] = session.user_id
    st.session_state["pending_account_preferences"] = True


def _set_profile_form(profile: UserProfile, restaurants: Sequence[Restaurant]) -> None:
    locations, categories = _available_preferences(restaurants)
    st.session_state["profile_form_user_id"] = profile.user_id
    st.session_state["profile_display_name"] = profile.display_name
    st.session_state["profile_locations"] = [
        value for value in profile.preferences["locations"] if value in locations
    ]
    st.session_state["profile_categories"] = [
        value for value in profile.preferences["categories"] if value in categories
    ]
    st.session_state["profile_price_levels"] = list(profile.preferences["price_levels"])
    st.session_state["profile_occasions"] = list(profile.preferences["occasions"])
    st.session_state["profile_paces"] = list(profile.preferences["paces"])


def _restore_saved_profile(profile: UserProfile, restaurants: Sequence[Restaurant]) -> None:
    _set_profile_form(profile, restaurants)
    _apply_preferences(profile.preferences, restaurants)
    st.session_state["profile_notice"] = "已還原並套用上次儲存的偏好。"


def _clear_profile_preferences() -> None:
    for key in (
        "profile_locations",
        "profile_categories",
        "profile_price_levels",
        "profile_occasions",
        "profile_paces",
    ):
        st.session_state[key] = []


def _apply_saved_preferences(profile: UserProfile, restaurants: Sequence[Restaurant]) -> None:
    _apply_preferences(profile.preferences, restaurants)
    st.session_state["profile_notice"] = "已將已儲存的偏好套用到餐廳篩選。"


def _load_profile(client: SupabaseAuthClient, session: AuthSession) -> UserProfile:
    profile = st.session_state.get("user_profile")
    if isinstance(profile, UserProfile) and profile.user_id == session.user_id:
        return profile
    profile = client.load_profile(session)
    st.session_state["user_profile"] = profile
    st.session_state["profile_user_id"] = session.user_id
    return profile


def _submit_login(client: SupabaseAuthClient, restaurants: Sequence[Restaurant]) -> None:
    email = st.session_state.get("account_login_email", "")
    password = st.session_state.get("account_login_password", "")
    st.session_state.pop("account_login_password", None)
    try:
        session = client.login(email, password)
        _set_account_session(client, session, restaurants)
    except AuthError as error:
        st.session_state["auth_notice"] = ("error", str(error))
    else:
        st.session_state.pop("auth_notice", None)


def _login_form(client: SupabaseAuthClient | None, restaurants: Sequence[Restaurant]) -> None:
    st.subheader("登入")
    with st.form("account_login_form"):
        st.text_input("電子郵件", key="account_login_email")
        st.text_input("密碼", type="password", key="account_login_password")
        st.form_submit_button(
            "登入",
            key="account_login_submit",
            type="primary",
            disabled=client is None,
            width="stretch",
            on_click=_submit_login if client is not None else None,
            args=(client, restaurants) if client is not None else None,
        )


def _submit_registration(client: SupabaseAuthClient, restaurants: Sequence[Restaurant]) -> None:
    display_name = st.session_state.get("account_register_name", "")
    email = st.session_state.get("account_register_email", "")
    password = st.session_state.get("account_register_password", "")
    confirm = st.session_state.get("account_register_confirm", "")
    st.session_state.pop("account_register_password", None)
    st.session_state.pop("account_register_confirm", None)
    if password != confirm:
        st.session_state["auth_notice"] = ("error", "兩次輸入的密碼不一致。")
        return
    try:
        session = client.register(email, password, display_name)
        if session is not None:
            _set_account_session(client, session, restaurants)
    except AuthError as error:
        st.session_state["auth_notice"] = ("error", str(error))
    else:
        if session is None:
            st.session_state["auth_notice"] = (
                "success",
                "註冊資料已送出。請依 Supabase 設定確認電子郵件，再返回登入。",
            )
        else:
            st.session_state.pop("auth_notice", None)


def _submit_logout(client: SupabaseAuthClient, session: AuthSession) -> None:
    try:
        client.logout(session)
    except AuthError:
        _clear_session()
        st.session_state["auth_notice"] = (
            "已清除此裝置的登入狀態，但遠端登出未完成；請稍後重試或關閉工作階段。"
        )
    else:
        _clear_session()
        st.session_state["auth_notice"] = "已登出帳戶。"
    st.session_state["account_dialog_open"] = False
    st.session_state["account_changed"] = True


def _registration_form(
    client: SupabaseAuthClient | None,
    restaurants: Sequence[Restaurant],
) -> None:
    st.subheader("建立帳戶")
    with st.form("account_register_form"):
        st.text_input("顯示名稱", max_chars=40, key="account_register_name")
        st.text_input("電子郵件", key="account_register_email")
        st.text_input(
            "密碼",
            type="password",
            key="account_register_password",
            help="至少 8 個字元，仍須符合 Supabase 專案設定的密碼政策。",
        )
        st.text_input("再次輸入密碼", type="password", key="account_register_confirm")
        st.form_submit_button(
            "註冊",
            key="account_register_submit",
            type="primary",
            disabled=client is None,
            width="stretch",
            on_click=_submit_registration if client is not None else None,
            args=(client, restaurants) if client is not None else None,
        )


def _profile_form(
    client: SupabaseAuthClient,
    session: AuthSession,
    profile: UserProfile,
    restaurants: Sequence[Restaurant],
) -> None:
    if (
        st.session_state.get("profile_form_user_id") != session.user_id
        or any(key not in st.session_state for key in _PROFILE_FORM_KEYS)
    ):
        _set_profile_form(profile, restaurants)

    locations, categories = _available_preferences(restaurants)
    st.caption(f"登入電子郵件：{session.email}")
    with st.form("account_profile_form"):
        st.markdown("**個人資料**")
        st.text_input("顯示名稱", max_chars=40, key="profile_display_name")
        st.markdown("**推薦偏好**")
        st.caption(
            "已儲存偏好會在登入或儲存後套用到篩選；關閉再開會自動載入。"
            "空白代表不限制該項目。"
        )
        st.multiselect(
            "偏好地點",
            locations,
            key="profile_locations",
            format_func=location_label,
        )
        st.multiselect("喜歡的料理", categories, key="profile_categories")
        st.multiselect(
            "偏好價格等級",
            list(range(1, 6)),
            key="profile_price_levels",
            format_func=lambda level: "🪙" * level,
        )
        st.multiselect("用餐情境", list(OCCASIONS), key="profile_occasions")
        st.multiselect("用餐節奏", list(PACES), key="profile_paces")
        submitted = st.form_submit_button(
            "儲存個人資料與偏好",
            key="account_profile_submit",
            type="primary",
            width="stretch",
        )
    restore_col, clear_col = st.columns(2)
    with restore_col:
        st.button(
            "還原並套用已儲存資料",
            key="account_profile_restore",
            width="stretch",
            on_click=_restore_saved_profile,
            args=(profile, restaurants),
        )
    with clear_col:
        st.button(
            "清空偏好",
            key="account_profile_clear_preferences",
            type="secondary",
            width="stretch",
            on_click=_clear_profile_preferences,
        )
    st.button(
        "套用已儲存偏好",
        key="account_profile_apply_preferences",
        icon=":material/tune:",
        help="只更新目前的餐廳篩選，不會修改雲端個人資料。",
        width="stretch",
        on_click=_apply_saved_preferences,
        args=(profile, restaurants),
    )
    if notice := st.session_state.pop("profile_notice", None):
        st.success(notice)
    st.caption(
        "每次打開帳戶會自動載入並套用已儲存偏好，取代目前篩選；儲存後也會同步更新。"
        "清空只改表單，不會寫入帳戶。"
    )
    if submitted:
        preferences = {
            "locations": st.session_state["profile_locations"],
            "categories": st.session_state["profile_categories"],
            "price_levels": st.session_state["profile_price_levels"],
            "occasions": st.session_state["profile_occasions"],
            "paces": st.session_state["profile_paces"],
        }
        try:
            saved = client.save_profile(
                session,
                st.session_state["profile_display_name"],
                preferences,
            )
        except AuthError as error:
            st.error(str(error))
        else:
            st.session_state["user_profile"] = saved
            _apply_preferences(saved.preferences, restaurants)
            st.success("個人資料與偏好已儲存，篩選條件也已更新。")


def close_account_dialog() -> None:
    st.session_state["account_dialog_open"] = False
    st.session_state.pop("apply_profile_on_account_open", None)


def apply_pending_account_preferences(restaurants: Sequence[Restaurant]) -> None:
    if not st.session_state.pop("pending_account_preferences", False):
        return
    profile = st.session_state.get("user_profile")
    session = st.session_state.get("auth_session")
    if isinstance(profile, UserProfile) and isinstance(session, AuthSession):
        if profile.user_id == session.user_id:
            _apply_preferences(profile.preferences, restaurants)


@st.dialog("我的帳戶", width="medium", on_dismiss=close_account_dialog)
def account_dialog(
    client: SupabaseAuthClient | None,
    restaurants: Sequence[Restaurant],
) -> None:
    st.html(
        """<span data-account-dialog-escape hidden></span>
        <script>
        (() => {
          if (window.__nthuAccountEscapeHandler) return;
          window.__nthuAccountEscapeHandler = true;
          document.addEventListener("keydown", (event) => {
            if (event.key !== "Escape") return;
            const marker = document.querySelector("[data-account-dialog-escape]");
            const dialog = marker?.closest('[role="dialog"]');
            const closeButton = dialog?.querySelector(
              '[data-testid="stDialogCloseButton"], button[aria-label="Close"]'
            );
            if (!closeButton) return;
            event.preventDefault();
            event.stopImmediatePropagation();
            closeButton.click();
          }, true);
        })();
        </script>""",
        unsafe_allow_javascript=True,
    )
    # Dialog submissions rerun only the fragment. Refresh all cards on identity changes.
    if st.session_state.pop("account_changed", False):
        st.rerun()
    if client is None:
        st.error("帳戶功能尚未設定，請網站管理員設定 Supabase 專案網址及 anon key。")
        return
    session = st.session_state.get("auth_session")
    if not isinstance(session, AuthSession):
        if notice := st.session_state.pop("auth_notice", None):
            _show_notice(notice)
        login_tab, register_tab = st.tabs(["登入", "註冊"])
        with login_tab:
            _login_form(client, restaurants)
        with register_tab:
            _registration_form(client, restaurants)
        return

    _favorite_summary()
    st.subheader("個人資料與偏好")
    try:
        profile = _load_profile(client, session)
    except AuthError as error:
        st.error(str(error))
    else:
        if st.session_state.pop("apply_profile_on_account_open", False):
            st.session_state["pending_account_preferences"] = True
        _profile_form(client, session, profile, restaurants)
    st.button(
        "登出",
        key="account_logout",
        width="stretch",
        on_click=_submit_logout,
        args=(client, session),
    )


def render_account_controls() -> SupabaseAuthClient | None:
    """Render the account button and refresh expiring sessions."""
    try:
        client = _client()
    except AuthError as error:
        client = None
        st.session_state["auth_configuration_error"] = str(error)
    else:
        st.session_state.pop("auth_configuration_error", None)

    session = st.session_state.get("auth_session")
    if isinstance(session, AuthSession) and client is not None:
        try:
            session = client.refresh_if_needed(session)
        except AuthError:
            _clear_session()
            st.session_state["auth_notice"] = "登入狀態已失效，請重新登入。"
            session = None
        else:
            st.session_state["auth_session"] = session

    _prepare_favorites(client, session if isinstance(session, AuthSession) else None)
    profile = st.session_state.get("user_profile")
    label = (
        profile.display_name
        if isinstance(session, AuthSession)
        and isinstance(profile, UserProfile)
        and profile.display_name
        else session.email if isinstance(session, AuthSession) else ""
    )
    button_label = f"帳戶：{label}" if label else "登入 / 註冊"
    if st.button(button_label, key="open_account", icon=":material/person:"):
        st.session_state["account_dialog_open"] = True
        st.session_state["apply_profile_on_account_open"] = True
    if notice := st.session_state.pop("auth_notice", None):
        _show_notice(notice)
    if error := st.session_state.get("auth_configuration_error"):
        st.warning(error)
    return client
