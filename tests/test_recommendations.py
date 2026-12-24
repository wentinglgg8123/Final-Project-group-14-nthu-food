from dataclasses import replace

import pytest

from food_picker.defaults import load_default_catalog
from food_picker.distance import UserLocation
from food_picker.models import Filters
from food_picker.recommendations import RecommendationPreferences, rank_restaurants
from food_picker.session import PickerSession


def restaurant(name, *, price_level, latitude=0, longitude=0):
    base = load_default_catalog().restaurants[0]
    return replace(
        base, id=name, name=name, price_level=price_level,
        latitude=latitude, longitude=longitude,
    )


def test_user_weights_change_the_ranking_and_reasons_explain_each_score():
    near_expensive = restaurant("近但較貴", price_level=5)
    far_on_budget = restaurant("遠但符合預算", price_level=3, longitude=0.045)
    origin = UserLocation(0, 0)

    distance_first = rank_restaurants(
        [far_on_budget, near_expensive],
        RecommendationPreferences(budget_level=3, distance_weight=5, price_weight=0),
        origin,
    )
    price_first = rank_restaurants(
        [near_expensive, far_on_budget],
        RecommendationPreferences(budget_level=3, distance_weight=0, price_weight=5),
        origin,
    )

    assert [item.restaurant for item in distance_first] == [near_expensive, far_on_budget]
    assert [item.restaurant for item in price_first] == [far_on_budget, near_expensive]
    assert "直線距離 0 公尺" in distance_first[0].reasons[0]
    assert any("目標 3 級" in reason for reason in price_first[0].reasons)


def test_missing_price_does_not_reduce_the_score_from_available_distance():
    known_price = restaurant("已知價位", price_level=3)
    unknown_price = restaurant("未提供價位", price_level=None)

    ranked = rank_restaurants(
        [known_price, unknown_price],
        RecommendationPreferences(budget_level=3, distance_weight=3, price_weight=3),
        UserLocation(0, 0),
    )

    assert ranked[0].score == ranked[1].score == 100
    assert any("未提供價位" in reason for reason in ranked[1].reasons)


def test_session_selects_highest_rank_and_advances_without_repeating():
    far = restaurant("遠店", price_level=3, longitude=0.045)
    near = restaurant("近店", price_level=5)
    session = PickerSession(restaurants=[far, near])
    session.user_location = UserLocation(0, 0)
    preferences = RecommendationPreferences(budget_level=3, distance_weight=5, price_weight=0)

    assert session.choose_recommended(Filters(), preferences) == near
    assert session.choose_recommended(Filters(), preferences) == far
    assert session.history == [far, near]


@pytest.mark.parametrize(
    "values",
    [
        {"budget_level": 0.5},
        {"budget_level": 2.25},
        {"budget_level": float("nan")},
        {"distance_weight": -1},
        {"price_weight": 6},
        {"distance_weight": True},
    ],
)
def test_invalid_recommendation_preferences_are_rejected(values):
    with pytest.raises(ValueError):
        RecommendationPreferences(**values)
