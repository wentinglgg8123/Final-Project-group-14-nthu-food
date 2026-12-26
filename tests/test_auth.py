"""Verify Supabase Auth requests, profile persistence, and account UI."""

from io import BytesIO
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from streamlit.testing.v1 import AppTest

from food_picker import auth_ui
from food_picker.auth import (
    AuthError,
    AuthSession,
    SupabaseAuthClient,
    UserProfile,
    configured_auth_client,
)
from food_picker.preferences import PreferenceValidationError, validate_preferences


URL = "https://auth-test.example.com"
ANON_KEY = "test-public-anon-key"
USER_ID = str(uuid4())
ACCESS_TOKEN = "test-user-access-token"
REFRESH_TOKEN = "test-refresh-token"


class FakeSupabase:
    def __init__(self):
        self.calls = []
        self.profile = None
        self.confirm_without_email = False

    def __call__(self, request, *, timeout):
        parsed = urlsplit(request.full_url)
        payload = json.loads(request.data) if request.data else None
        self.calls.append((request, payload))
        if parsed.path == "/auth/v1/signup":
            if self.confirm_without_email:
                result = {
                    "access_token": ACCESS_TOKEN,
                    "refresh_token": REFRESH_TOKEN,
                    "expires_in": 3600,
                    "user": {
                        "id": USER_ID,
                        "email": payload["email"],
                        "user_metadata": payload["data"],
                    },
                }
            else:
                result = {"id": USER_ID, "email": payload["email"]}
        elif parsed.path == "/auth/v1/token":
            result = {
                "access_token": ACCESS_TOKEN,
                "refresh_token": REFRESH_TOKEN,
                "expires_in": 3600,
                "user": {
                    "id": USER_ID,
                    "email": payload.get("email", "visitor@example.com"),
                    "user_metadata": {"display_name": "餐友"},
                },
            }
        elif parsed.path == "/auth/v1/logout":
            result = None
        elif parsed.path == "/rest/v1/user_profiles" and request.method == "GET":
            result = [self.profile] if self.profile else []
        elif parsed.path == "/rest/v1/user_profiles" and request.method == "POST":
            self.profile = {
                **payload,
                "created_at": "2026-12-11T00:00:00+00:00",
                "updated_at": "2026-12-11T00:00:00+00:00",
            }
            result = [self.profile]
        else:
            raise AssertionError(f"Unexpected request: {request.method} {parsed.path}")
        return BytesIO(json.dumps(result).encode() if result is not None else b"")


@pytest.fixture
def remote():
    return FakeSupabase()


@pytest.fixture
def client(remote):
    return SupabaseAuthClient(URL, ANON_KEY, transport=remote)


def test_configuration_requires_url_and_public_anon_key(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)
    assert configured_auth_client() is None
    with pytest.raises(AuthError, match="設定不完整"):
        configured_auth_client({"url": URL})
    with pytest.raises(AuthError, match="設定不完整"):
        configured_auth_client({"url": "http://example.com", "anon_key": ANON_KEY})
    config = {"url": URL, "anon_key": ANON_KEY}
    assert isinstance(configured_auth_client(config), SupabaseAuthClient)


def test_registration_handles_confirmation_and_immediate_session(client, remote):
    assert client.register(" Visitor@Example.com ", "a-secure-password", "餐友") is None
    request, payload = remote.calls[-1]
    assert request.full_url == f"{URL}/auth/v1/signup"
    assert request.get_header("Authorization") == f"Bearer {ANON_KEY}"
    assert payload == {
        "email": "visitor@example.com",
        "password": "a-secure-password",
        "data": {"display_name": "餐友"},
    }

    remote.confirm_without_email = True
    session = client.register("visitor@example.com", "a-secure-password", "餐友")
    assert session is not None
    assert session.user_id == USER_ID
    assert session.display_name == "餐友"


def test_login_uses_auth_and_keeps_tokens_out_of_session_repr(client, remote):
    session = client.login("visitor@example.com", "a-secure-password")
    request, payload = remote.calls[0]
    assert request.full_url == f"{URL}/auth/v1/token?grant_type=password"
    assert request.get_header("Authorization") == f"Bearer {ANON_KEY}"
    assert payload == {"email": "visitor@example.com", "password": "a-secure-password"}
    assert session.user_id == USER_ID
    assert session.email == "visitor@example.com"
    assert ACCESS_TOKEN not in repr(session)
    assert REFRESH_TOKEN not in repr(session)


def test_profile_reads_and_upserts_only_for_authenticated_user(client, remote):
    session = client.login("visitor@example.com", "a-secure-password")
    profile = client.load_profile(session)
    assert profile.user_id == USER_ID
    assert profile.display_name == "餐友"
    assert profile.preferences["locations"] == []

    preferences = {
        "locations": ["小吃部"],
        "categories": ["便當"],
        "price_levels": [1, 2],
        "occasions": ["一個人吃"],
        "paces": ["快速上菜"],
    }
    saved = client.save_profile(session, "我的餐友名稱", preferences)
    assert saved.display_name == "我的餐友名稱"
    assert saved.preferences["categories"] == ["便當"]
    profile_requests = [
        (request, payload) for request, payload in remote.calls
        if urlsplit(request.full_url).path == "/rest/v1/user_profiles"
    ]
    assert profile_requests[0][0].get_header("Authorization") == f"Bearer {ACCESS_TOKEN}"
    assert profile_requests[-1][0].get_header("Authorization") == f"Bearer {ACCESS_TOKEN}"
    assert profile_requests[-1][1]["user_id"] == USER_ID
    assert profile_requests[-1][1]["preferences"]["price_levels"] == [1, 2]
    assert all(
        next(
            (value for name, value in request.header_items() if name.casefold() == "apikey"),
            None,
        )
        == ANON_KEY
        for request, _ in profile_requests
    )


@pytest.mark.parametrize("value", [
    None,
    {"locations": "小吃部"},
    {"price_levels": [True]},
    {"occasions": ["看電影"]},
    {"paces": ["快一點"]},
    {"unexpected": []},
])
def test_preferences_reject_malformed_or_unsupported_values(value):
    with pytest.raises(PreferenceValidationError):
        validate_preferences(value)


def test_expired_session_refresh_uses_refresh_token(client, remote):
    session = AuthSession(USER_ID, "visitor@example.com", ACCESS_TOKEN, REFRESH_TOKEN, 1, "餐友")
    refreshed = client.refresh_if_needed(session)
    request, payload = remote.calls[0]
    assert request.full_url == f"{URL}/auth/v1/token?grant_type=refresh_token"
    assert payload == {"refresh_token": REFRESH_TOKEN}
    assert refreshed.expires_at > session.expires_at


def test_logout_uses_current_access_token(client, remote):
    session = client.login("visitor@example.com", "a-secure-password")
    client.logout(session)
    request, _ = remote.calls[-1]
    assert request.full_url == f"{URL}/auth/v1/logout"
    assert request.get_header("Authorization") == f"Bearer {ACCESS_TOKEN}"
    assert request.get_header("Apikey") == ANON_KEY


def test_auth_errors_are_sanitized_and_password_validation_is_local():
    def reject(request, *, timeout):
        raise HTTPError(
            request.full_url, 400, "bad credentials", {},
            BytesIO(b'{"error_code":"invalid_credentials","msg":"secret detail"}'),
        )

    client = SupabaseAuthClient(URL, ANON_KEY, transport=reject)
    with pytest.raises(AuthError, match="電子郵件或密碼不正確") as error:
        client.login("visitor@example.com", "a-secure-password")
    assert "secret detail" not in str(error.value)
    with pytest.raises(AuthError, match="密碼長度"):
        client.login("visitor@example.com", "short")


def test_login_applies_saved_preferences_and_logout_clears_account_filters(monkeypatch):
    session = AuthSession(
        USER_ID,
        "visitor@example.com",
        ACCESS_TOKEN,
        REFRESH_TOKEN,
        time.time() + 3600,
        "餐友",
    )
    initial = UserProfile(
        USER_ID,
        "餐友",
        {
            "locations": ["小吃部"],
            "categories": ["速食"],
            "price_levels": [2],
            "occasions": ["一個人吃"],
            "paces": ["快速上菜"],
        },
    )

    class AccountClient:
        profile = initial
        logged_out = False

        def refresh_if_needed(self, current):
            return current

        def login(self, email, password):
            assert (email, password) == ("visitor@example.com", "a-secure-password")
            return session

        def load_favorites(self, current):
            assert current.user_id == USER_ID
            return {"restaurant-test": {"id": "restaurant-test", "name": "測試餐廳", "location": "小吃部"}}

        def load_profile(self, current):
            assert current.user_id == USER_ID
            return self.profile

        def save_profile(self, current, display_name, preferences):
            self.profile = UserProfile(current.user_id, display_name, preferences)
            return self.profile

        def logout(self, current):
            assert current.user_id == USER_ID
            self.logged_out = True

    account = AccountClient()
    monkeypatch.setattr(auth_ui, "_client", lambda: account)
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    page = AppTest.from_file(str(app_path), default_timeout=20).run()
    assert not page.exception
    page.button(key="open_account").click().run()
    page.text_input(key="account_login_email").set_value("visitor@example.com")
    page.text_input(key="account_login_password").set_value("a-secure-password")
    page.button(key="account_login_submit").click().run()
    assert not page.exception
    assert page.pills(key="location_choices").value == ["小吃部"]
    assert page.pills(key="category_choices").value == ["速食"]
    assert page.pills(key="price_choices").value == [2]
    assert page.pills(key="occasion_choice").value == ["一個人吃"]
    assert page.pills(key="pace_choice").value == ["快速上菜"]
    assert "account_login_password" not in page.session_state
    assert "restaurant-test" in page.session_state["account_favorites"]
    assert any("測試餐廳" in element.value for element in page.text)

    page.pills(key="category_choices").set_value([])
    page.run()
    page.button(key="account_profile_apply_preferences").click().run()
    assert not page.exception
    assert page.pills(key="category_choices").value == ["速食"]
    assert account.profile.preferences["categories"] == ["速食"]

    page.multiselect(key="profile_categories").set_value(["便當"])
    page.button(key="account_profile_clear_preferences").click().run()
    assert not page.exception
    assert page.multiselect(key="profile_categories").value == []
    page.pills(key="category_choices").set_value([])
    page.run()
    page.button(key="account_profile_restore").click().run()
    assert not page.exception
    assert page.multiselect(key="profile_categories").value == ["速食"]
    assert page.pills(key="category_choices").value == ["速食"]

    page.multiselect(key="profile_categories").set_value(["便當"])
    page.button(key="account_profile_submit").click().run()
    assert not page.exception
    assert account.profile.preferences["categories"] == ["便當"]
    assert page.pills(key="category_choices").value == ["便當"]

    page.pills(key="location_choices").set_value([])
    page.pills(key="category_choices").set_value([])
    page.pills(key="price_choices").set_value([])
    page.pills(key="occasion_choice").set_value([])
    page.pills(key="pace_choice").set_value([])
    page.run()
    page.session_state["account_dialog_open"] = False
    page.run()
    assert "profile_categories" not in page.session_state
    page.button(key="open_account").click().run()
    assert not page.exception
    assert page.text_input(key="profile_display_name").value == "餐友"
    assert page.multiselect(key="profile_locations").value == ["小吃部"]
    assert page.multiselect(key="profile_categories").value == ["便當"]
    assert page.multiselect(key="profile_price_levels").value == [2]
    assert page.multiselect(key="profile_occasions").value == ["一個人吃"]
    assert page.multiselect(key="profile_paces").value == ["快速上菜"]
    assert page.pills(key="location_choices").value == ["小吃部"]
    assert page.pills(key="category_choices").value == ["便當"]
    assert page.pills(key="price_choices").value == [2]
    assert page.pills(key="occasion_choice").value == ["一個人吃"]
    assert page.pills(key="pace_choice").value == ["快速上菜"]

    page.button(key="account_logout").click().run()
    assert not page.exception
    assert account.logged_out
    assert "auth_session" not in page.session_state
    assert "account_favorites" not in page.session_state
    assert page.pills(key="location_choices").value == []
    assert page.pills(key="category_choices").value == []
