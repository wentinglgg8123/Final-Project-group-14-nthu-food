"""Holiday picks never enter the weighted recommendation or history."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

from food_picker import holiday
from food_picker.defaults import load_default_catalog


def test_snowman_uses_current_filters_without_changing_recommendation():
    page = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=20).run()
    page.button(key="pick_meal").click().run()
    state = page.session_state["picker"]
    before = state.selected, list(state.history), page.session_state["wheel_round"]
    assert before[0] and before[1]
    page.text_input(key="query_choice").set_value("麥當勞").run()
    page.button(key="snowman").click().run()
    assert not page.exception
    assert any("雪人幫你挑了：麥當勞" in toast.value for toast in page.toast)
    assert (state.selected, state.history, page.session_state["wheel_round"]) == before


def test_snowman_obeys_favorites_and_skips_closed_restaurants(monkeypatch):
    messages = []
    monkeypatch.setattr(holiday.st, "toast", messages.append)
    first, second, third = load_default_catalog().restaurants[:3]
    pool = [first, second, replace(third, is_closed=True)]
    holiday.snowman_pick(pool, frozenset([second.id, third.id]))
    assert messages.pop() == f"雪人幫你挑了：{second.name}"
    for favorites in (frozenset(), frozenset([third.id])):
        assert "找不到" in holiday.snowman_pick(pool, favorites)
    assert "找不到" in holiday.snowman_pick([], None)


def test_holiday_master_switch_disables_every_control(monkeypatch):
    monkeypatch.setattr(holiday, "HOLIDAY_ENABLED", False)
    page = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=20).run()
    assert not page.exception
    assert not any(button.key == "snowman" for button in page.button)
    assert not any(toggle.key == "disable_holiday" for toggle in page.toggle)
    assert "snowfall" not in page.session_state


def test_snow_updates_in_running_streamlit_session(monkeypatch, tmp_path):
    script = tmp_path / "holiday.js"
    register = Mock(side_effect=[Mock(), Mock()])
    monkeypatch.setattr(holiday, "_SNOW_SCRIPT", script)
    monkeypatch.setattr(holiday, "component", register)
    monkeypatch.setattr(holiday.st, "toggle", lambda *args, **kwargs: False)

    holiday._snow_component.cache_clear()
    try:
        script.write_text("export default function () { /* old */ }", encoding="utf-8")
        holiday.render_effects()
        holiday.render_effects()
        assert register.call_count == 1
        updated = "export default function () { /* new */ }"
        script.write_text(updated, encoding="utf-8")
        holiday.render_effects()
        first, second = register.call_args_list
        assert first.args[0] != second.args[0]
        assert second.kwargs["js"] == updated
    finally:
        holiday._snow_component.cache_clear()
