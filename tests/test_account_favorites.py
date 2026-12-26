"""Account favorites use the signed-in user's token, independently of guest storage."""

from io import BytesIO
import json
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from food_picker.auth import AuthError, AuthSession, SupabaseAuthClient
from food_picker import favorite_controls as controls


def session():
    return AuthSession(str(uuid4()), "visitor@example.com", "user-token", "refresh", 1e12)


def test_favorite_mutations_are_scoped_and_do_not_replace_other_rows():
    owner = session()
    calls = []

    def transport(request, *, timeout):
        assert request.get_header("Authorization") == "Bearer user-token"
        assert request.get_header("Apikey") == "public"
        url = urlsplit(request.full_url)
        assert url.path == "/rest/v1/user_favorites"
        params = parse_qs(url.query)
        calls.append(request.method)
        if request.method == "POST":
            assert params == {"on_conflict": ["user_id,restaurant_id"]}
            assert "ignore-duplicates" in request.get_header("Prefer")
            assert json.loads(request.data) == [
                {"user_id": owner.user_id, "restaurant_id": "shop_1", "name": "麵館", "location": "清夜"}
            ]
        else:
            assert params == {"user_id": ["eq." + owner.user_id], "restaurant_id": ["eq.shop_1"]}
        return BytesIO()

    client = SupabaseAuthClient("https://test.example", "public", transport=transport)
    item = {"id": "shop_1", "name": "麵館", "location": "清夜", "user_id": "ignored"}
    client.add_favorites(owner, [item])
    client.add_favorites(owner, [])
    client.remove_favorite(owner, "shop_1")
    with pytest.raises(AuthError):
        client.remove_favorite(owner, "shop_1&or=()")
    assert calls == ["POST", "DELETE"]


def test_favorites_paginate_and_reject_unexpected_owner():
    owner = session()
    rows = [
        {"user_id": owner.user_id, "restaurant_id": f"r{i}", "name": "麵館", "location": "清夜"}
        for i in range(119)
    ]

    def transport(request, *, timeout):
        assert request.get_header("Authorization") == "Bearer user-token"
        params = parse_qs(urlsplit(request.full_url).query)
        assert params["user_id"] == ["eq." + owner.user_id]
        start = int(params["offset"][0])
        stop = start + int(params["limit"][0])
        return BytesIO(json.dumps(rows[start:stop]).encode())

    client = SupabaseAuthClient("https://test.example", "public", transport=transport)
    assert list(client.load_favorites(owner)) == [f"r{i}" for i in range(119)]
    rows[-1]["user_id"] = str(uuid4())
    with pytest.raises(AuthError):
        client.load_favorites(owner)


def test_missing_table_has_setup_hint():
    def unavailable(request, *, timeout):
        raise HTTPError(request.full_url, 404, "missing", {}, BytesIO(b"{}"))

    client = SupabaseAuthClient("https://test.example", "public", transport=unavailable)
    with pytest.raises(AuthError, match=r"sql/user_favorites\.sql"):
        client.load_favorites(session())


def test_switch_accounts_and_failed_load_do_not_reuse_another_list(monkeypatch):
    first, second = session(), session()
    state = {"auth_session": first, "favorite_draw_filter": {"ids": ["guest"]}}
    monkeypatch.setattr(controls.st, "session_state", state)

    class FakeClient:
        def load_favorites(self, current):
            if current == second:
                raise AuthError("無法載入")
            return {"private": {}}

    controls.auth_ui._prepare_favorites(FakeClient(), first)
    assert controls.favorite_draw_ids() is None
    state["account_favorites_only"] = True
    assert controls.favorite_draw_ids() == {"private"}
    state["auth_session"] = second
    controls.auth_ui._prepare_favorites(FakeClient(), second)
    assert state["favorites_error"] == "無法載入"
    assert "account_favorites" not in state
    assert controls.favorite_draw_ids() is None
    state.pop("auth_session")
    controls.auth_ui._prepare_favorites(None, None)
    assert "favorites_error" not in state
    state["favorite_draw_filter"] = {"ids": ["guest"]}
    assert controls.favorite_draw_ids() == {"guest"}
