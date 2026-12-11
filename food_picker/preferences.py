"""Validation and defaults for preferences stored with a user's profile."""

from collections.abc import Mapping


OCCASIONS = ("一個人吃", "約會", "聚餐")
PACES = ("快速上菜", "慢慢享用")
PREFERENCE_KEYS = ("locations", "categories", "price_levels", "occasions", "paces")
DEFAULT_PREFERENCES: dict[str, list] = {
    "locations": [],
    "categories": [],
    "price_levels": [],
    "occasions": [],
    "paces": [],
}


class PreferenceValidationError(ValueError):
    """Stored or submitted preferences have an unsupported shape or value."""


def validate_preferences(value: object) -> dict[str, list]:
    """Return a fresh, strictly validated preference object."""
    if not isinstance(value, Mapping):
        raise PreferenceValidationError("偏好設定格式無效，請重新儲存。")
    if set(value) - set(PREFERENCE_KEYS):
        raise PreferenceValidationError("偏好設定包含不支援的欄位，請重新儲存。")

    result: dict[str, list] = {}
    for key in PREFERENCE_KEYS:
        items = value.get(key, [])
        if not isinstance(items, list) or len(items) > 100:
            raise PreferenceValidationError("偏好設定格式無效，請重新儲存。")
        if key == "price_levels":
            if any(type(item) is not int or item not in range(1, 6) for item in items):
                raise PreferenceValidationError("價格偏好格式無效，請重新儲存。")
        else:
            if any(not isinstance(item, str) or not item or len(item) > 80 for item in items):
                raise PreferenceValidationError("偏好設定格式無效，請重新儲存。")
            if key == "occasions" and any(item not in OCCASIONS for item in items):
                raise PreferenceValidationError("用餐情境偏好格式無效，請重新儲存。")
            if key == "paces" and any(item not in PACES for item in items):
                raise PreferenceValidationError("用餐節奏偏好格式無效，請重新儲存。")
        result[key] = list(dict.fromkeys(items))
    return result
