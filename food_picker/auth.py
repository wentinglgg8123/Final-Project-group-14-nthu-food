"""Supabase Auth and RLS-protected user profile API client."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http.client import HTTPException
import json
import math
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from .preferences import DEFAULT_PREFERENCES, PreferenceValidationError, validate_preferences


class AuthError(RuntimeError):
    """A safe, user-facing authentication or profile error."""


@dataclass(frozen=True)
class AuthSession:
    user_id: str
    email: str
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float
    display_name: str = ""


@dataclass(frozen=True)
class UserProfile:
    user_id: str
    display_name: str
    preferences: dict[str, list]


_CONFIG_ERROR = "帳戶服務設定不完整或格式有誤，請聯絡網站管理員。"
_REMOTE_ERROR = "帳戶服務暫時無法使用，請稍後再試。"
_MAX_RESPONSE_BYTES = 512_000
_MIN_PASSWORD_LENGTH = 8
_RESTAURANT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")


class _NoRedirect(HTTPRedirectHandler):
    """Never forward API keys or user tokens to a redirect destination."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_request(request: Request, *, timeout: float):
    return build_opener(_NoRedirect()).open(request, timeout=timeout)


def _base_url(value: object) -> str:
    if not isinstance(value, str):
        raise AuthError(_CONFIG_ERROR)
    try:
        cleaned = value.strip()
        parsed = urlsplit(cleaned)
        local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
        valid = (
            (parsed.scheme == "https" or local_http)
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and parsed.path in ("", "/")
            and not parsed.query
            and not parsed.fragment
            and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in cleaned)
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        valid = False
    if not valid:
        raise AuthError(_CONFIG_ERROR)
    return value.strip().rstrip("/")


def _auth_error(status: int, payload: object) -> str:
    code = ""
    if isinstance(payload, dict):
        code = str(payload.get("error_code") or payload.get("code") or "").casefold()
    messages = {
        "invalid_credentials": "電子郵件或密碼不正確。",
        "email_not_confirmed": "請先確認電子郵件，再登入。",
        "user_already_exists": "此電子郵件已註冊，請直接登入。",
        "email_exists": "此電子郵件已註冊，請直接登入。",
        "weak_password": "密碼未符合 Supabase 的安全要求，請更換密碼。",
        "signup_disabled": "目前未開放註冊，請聯絡網站管理員。",
        "over_email_send_rate_limit": "驗證郵件寄送過於頻繁，請稍後再試。",
        "email_address_invalid": "電子郵件格式無效，請檢查後再試。",
    }
    if code in messages:
        return messages[code]
    if status == 429:
        return "操作過於頻繁，請稍後再試。"
    if status in (401, 403):
        return "登入狀態已失效，請重新登入。"
    if status in (400, 422):
        return "帳戶資料無效，請檢查電子郵件與密碼後再試。"
    return _REMOTE_ERROR


def _user_id(value: object) -> str:
    if not isinstance(value, str):
        raise AuthError(_REMOTE_ERROR)
    try:
        return str(UUID(value))
    except (ValueError, AttributeError):
        raise AuthError(_REMOTE_ERROR) from None


def _session_from_payload(payload: object, previous: AuthSession | None = None) -> AuthSession:
    if not isinstance(payload, dict):
        raise AuthError(_REMOTE_ERROR)
    user = payload.get("user")
    if user is None and payload.get("access_token"):
        user = payload
    if not isinstance(user, dict):
        raise AuthError(_REMOTE_ERROR)
    user_id = _user_id(user.get("id"))
    email = user.get("email", previous.email if previous else "")
    if not isinstance(email, str):
        raise AuthError(_REMOTE_ERROR)
    access_token = payload.get("access_token")
    refresh_token = payload.get("refresh_token")
    if not isinstance(access_token, str) or not 1 <= len(access_token) <= 16_384:
        raise AuthError(_REMOTE_ERROR)
    if not isinstance(refresh_token, str) or not 1 <= len(refresh_token) <= 16_384:
        if previous is None:
            raise AuthError(_REMOTE_ERROR)
        refresh_token = previous.refresh_token
    expires_at = payload.get("expires_at")
    if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)):
        expires_in = payload.get("expires_in", 3600)
        if isinstance(expires_in, bool) or not isinstance(expires_in, (int, float)):
            raise AuthError(_REMOTE_ERROR)
        expires_at = time.time() + expires_in
    if not math.isfinite(expires_at) or expires_at <= 0:
        raise AuthError(_REMOTE_ERROR)
    metadata = user.get("user_metadata", {})
    display_name = metadata.get("display_name", "") if isinstance(metadata, dict) else ""
    if not isinstance(display_name, str):
        display_name = ""
    if previous is not None and not display_name:
        display_name = previous.display_name
    return AuthSession(
        user_id=user_id,
        email=email,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=float(expires_at),
        display_name=display_name[:40],
    )


class SupabaseAuthClient:
    """Small bounded client using Supabase Auth and RLS-protected PostgREST."""

    def __init__(
        self,
        url: str,
        anon_key: str,
        *,
        transport: Callable | None = None,
        timeout: float = 8.0,
    ) -> None:
        self._url = _base_url(url)
        if (
            not isinstance(anon_key, str)
            or not anon_key.strip()
            or any(char.isspace() for char in anon_key)
        ):
            raise AuthError(_CONFIG_ERROR)
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or not 0 < timeout <= 15
        ):
            raise AuthError(_CONFIG_ERROR)
        self._anon_key = anon_key.strip()
        self._transport = transport if transport is not None else _open_request
        self._timeout = float(timeout)

    def _request(
        self,
        method: str,
        path: str,
        payload: object = None,
        *,
        access_token: str | None = None,
        prefer: str | None = None,
    ) -> object:
        headers = {
            "apikey": self._anon_key,
            "Authorization": f"Bearer {access_token or self._anon_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if prefer is not None:
            headers["Prefer"] = prefer
        data = (
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None else None
        )
        request = Request(self._url + path, data=data, headers=headers, method=method)
        try:
            with self._transport(request, timeout=self._timeout) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(raw) > _MAX_RESPONSE_BYTES:
                raise AuthError(_REMOTE_ERROR)
            if not raw:
                return {}
            return json.loads(raw)
        except HTTPError as error:
            try:
                raw = error.read(_MAX_RESPONSE_BYTES)
                response_payload = json.loads(raw) if raw else {}
            except (OSError, ValueError, UnicodeError):
                response_payload = {}
            if path.startswith("/auth/"):
                raise AuthError(_auth_error(error.code, response_payload)) from None
            if error.code == 404 and path.startswith("/rest/v1/user_favorites"):
                raise AuthError("我的最愛尚未啟用，請管理員執行 sql/user_favorites.sql。") from None
            if error.code == 404 and path.startswith("/rest/v1/user_profiles"):
                raise AuthError(
                    "個人資料資料表尚未建立，請管理員執行 sql/user_profiles.sql。"
                ) from None
            if error.code == 401:
                raise AuthError("登入狀態已失效，請重新登入。") from None
            if error.code == 403:
                raise AuthError("無法讀寫個人資料，請管理員檢查 Supabase 權限與 RLS 設定。") from None
            raise AuthError(_REMOTE_ERROR) from None
        except AuthError:
            raise
        except (
            URLError, OSError, TimeoutError, HTTPException,
            ValueError, TypeError, UnicodeError,
        ):
            raise AuthError(_REMOTE_ERROR) from None

    @staticmethod
    def _email_password(email: object, password: object) -> tuple[str, str]:
        if not isinstance(email, str) or not isinstance(password, str):
            raise AuthError("請輸入有效的電子郵件與密碼。")
        cleaned_email = email.strip().casefold()
        if not cleaned_email or len(cleaned_email) > 320 or "@" not in cleaned_email:
            raise AuthError("請輸入有效的電子郵件地址。")
        if not _MIN_PASSWORD_LENGTH <= len(password) <= 128:
            raise AuthError(f"密碼長度須為 {_MIN_PASSWORD_LENGTH} 至 128 個字元。")
        return cleaned_email, password

    def register(self, email: str, password: str, display_name: str = "") -> AuthSession | None:
        email, password = self._email_password(email, password)
        if not isinstance(display_name, str) or len(display_name.strip()) > 40:
            raise AuthError("顯示名稱最多 40 個字。")
        payload = self._request(
            "POST",
            "/auth/v1/signup",
            {"email": email, "password": password, "data": {"display_name": display_name.strip()}},
        )
        if not isinstance(payload, dict):
            raise AuthError(_REMOTE_ERROR)
        if payload.get("access_token"):
            return _session_from_payload(payload)
        if not isinstance(payload.get("user", payload), dict):
            raise AuthError(_REMOTE_ERROR)
        return None

    def login(self, email: str, password: str) -> AuthSession:
        email, password = self._email_password(email, password)
        payload = self._request(
            "POST",
            "/auth/v1/token?grant_type=password",
            {"email": email, "password": password},
        )
        return _session_from_payload(payload)

    def refresh(self, session: AuthSession) -> AuthSession:
        payload = self._request(
            "POST",
            "/auth/v1/token?grant_type=refresh_token",
            {"refresh_token": session.refresh_token},
        )
        return _session_from_payload(payload, previous=session)

    def refresh_if_needed(self, session: AuthSession) -> AuthSession:
        if session.expires_at <= time.time() + 60:
            return self.refresh(session)
        return session

    def logout(self, session: AuthSession) -> None:
        self._request("POST", "/auth/v1/logout", access_token=session.access_token)

    def load_favorites(self, session: AuthSession) -> dict[str, dict[str, str]]:
        """Read newest first. A page stays below the bounded HTTP response size."""
        favorites = {}
        page_size = 100
        offset = 0
        while True:
            rows = self._request(
                "GET",
                f"/rest/v1/user_favorites?user_id=eq.{session.user_id}"
                "&select=user_id,restaurant_id,name,location&order=created_at.desc,restaurant_id"
                f"&limit={page_size}&offset={offset}",
                access_token=session.access_token,
            )
            if not isinstance(rows, list) or len(rows) > page_size:
                raise AuthError(_REMOTE_ERROR)
            for row in rows:
                if not isinstance(row, dict) or row.get("user_id") != session.user_id:
                    raise AuthError(_REMOTE_ERROR)
                rid, name, location = row.get("restaurant_id"), row.get("name"), row.get("location")
                if not (
                    isinstance(rid, str) and _RESTAURANT_ID.fullmatch(rid)
                    and isinstance(name, str) and 1 <= len(name) <= 200
                    and isinstance(location, str) and len(location) <= 200
                ):
                    raise AuthError(_REMOTE_ERROR)
                favorites[rid] = {"id": rid, "name": name, "location": location}
            if len(rows) < page_size:
                return favorites
            offset += len(rows)

    def add_favorites(self, session: AuthSession, items: list[dict[str, str]]) -> None:
        if not items:
            return
        self._request(
            "POST",
            "/rest/v1/user_favorites?on_conflict=user_id,restaurant_id",
            [
                {"user_id": session.user_id, "restaurant_id": item["id"],
                 "name": item["name"], "location": item["location"]}
                for item in items
            ],
            access_token=session.access_token,
            prefer="resolution=ignore-duplicates,return=minimal",
        )

    def remove_favorite(self, session: AuthSession, restaurant_id: str) -> None:
        if not _RESTAURANT_ID.fullmatch(restaurant_id):
            raise AuthError("餐廳識別碼無效。")
        self._request(
            "DELETE",
            f"/rest/v1/user_favorites?user_id=eq.{session.user_id}&restaurant_id=eq.{restaurant_id}",
            access_token=session.access_token,
            prefer="return=minimal",
        )

    def load_profile(self, session: AuthSession) -> UserProfile:
        payload = self._request(
            "GET",
            (
                "/rest/v1/user_profiles"
                f"?user_id=eq.{session.user_id}"
                "&select=user_id,display_name,preferences&limit=1"
            ),
            access_token=session.access_token,
        )
        if not isinstance(payload, list) or len(payload) > 1:
            raise AuthError(_REMOTE_ERROR)
        if not payload:
            return self.save_profile(session, session.display_name, DEFAULT_PREFERENCES)
        row = payload[0]
        if not isinstance(row, dict) or _user_id(row.get("user_id")) != session.user_id:
            raise AuthError(_REMOTE_ERROR)
        display_name = row.get("display_name", "")
        try:
            preferences = validate_preferences(row.get("preferences", {}))
        except PreferenceValidationError as error:
            raise AuthError(str(error)) from None
        if not isinstance(display_name, str) or len(display_name) > 40:
            raise AuthError(_REMOTE_ERROR)
        return UserProfile(session.user_id, display_name, preferences)

    def save_profile(
        self, session: AuthSession, display_name: str, preferences: object,
    ) -> UserProfile:
        if not isinstance(display_name, str) or len(display_name.strip()) > 40:
            raise AuthError("顯示名稱最多 40 個字。")
        try:
            clean_preferences = validate_preferences(preferences)
        except PreferenceValidationError as error:
            raise AuthError(str(error)) from None
        payload = self._request(
            "POST",
            "/rest/v1/user_profiles?on_conflict=user_id",
            {
                "user_id": session.user_id,
                "display_name": display_name.strip(),
                "preferences": clean_preferences,
            },
            access_token=session.access_token,
            prefer="resolution=merge-duplicates,return=representation",
        )
        if not isinstance(payload, list) or len(payload) != 1:
            raise AuthError(_REMOTE_ERROR)
        row = payload[0]
        if not isinstance(row, dict) or _user_id(row.get("user_id")) != session.user_id:
            raise AuthError(_REMOTE_ERROR)
        try:
            stored_preferences = validate_preferences(row.get("preferences"))
        except PreferenceValidationError:
            raise AuthError(_REMOTE_ERROR) from None
        stored_name = row.get("display_name")
        if not isinstance(stored_name, str) or len(stored_name) > 40:
            raise AuthError(_REMOTE_ERROR)
        return UserProfile(session.user_id, stored_name, stored_preferences)


def configured_auth_client(
    config: Mapping[str, object] | None = None,
) -> SupabaseAuthClient | None:
    """Load the public Supabase URL/key from secrets or environment variables."""
    if config is not None and not isinstance(config, Mapping):
        raise AuthError(_CONFIG_ERROR)
    url = config.get("url") if config else None
    anon_key = config.get("anon_key") if config else None
    if url is None or isinstance(url, str) and not url.strip():
        url = os.environ.get("SUPABASE_URL", "")
    if anon_key is None or isinstance(anon_key, str) and not anon_key.strip():
        anon_key = os.environ.get("SUPABASE_ANON_KEY", "")
    if not isinstance(url, str) or not isinstance(anon_key, str):
        raise AuthError(_CONFIG_ERROR)
    if not url.strip() and not anon_key.strip():
        return None
    if not url.strip() or not anon_key.strip():
        raise AuthError(_CONFIG_ERROR)
    return SupabaseAuthClient(url, anon_key)
