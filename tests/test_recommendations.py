from dataclasses import replace
import random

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


def test_unspecified_preferences_give_every_restaurant_the_same_score():
    restaurants = [
        restaurant("便宜店", price_level=1),
        restaurant("昂貴店", price_level=5),
    ]

    ranked = rank_restaurants(restaurants, RecommendationPreferences())

    assert [item.score for item in ranked] == [0, 0]
    assert all("所有候選同分" in item.reasons[-1] for item in ranked)


def test_budget_only_preference_ranks_by_price_without_location():
    cheap = restaurant("便宜店", price_level=1)
    on_budget = restaurant("符合預算", price_level=3)

    ranked = rank_restaurants(
        [cheap, on_budget],
        RecommendationPreferences(budget_level=3),
    )

    assert [item.restaurant for item in ranked] == [on_budget, cheap]


def test_half_level_price_data_is_scored_without_rounding():
    half_level = restaurant("半級價位", price_level=1.5)
    next_level = restaurant("下一級", price_level=2)

    ranked = rank_restaurants(
        [next_level, half_level],
        RecommendationPreferences(
            budget_level=1.5, distance_weight=0, price_weight=5,
        ),
    )

    assert ranked[0].restaurant == half_level
    assert ranked[0].score == 100
    assert ranked[1].score == 87.5


def test_selected_occasion_and_pace_preferences_are_scored():
    matching = replace(
        restaurant("符合偏好", price_level=None),
        one_person=True,
        fast_serve=True,
    )
    nonmatching = replace(
        restaurant("不符合偏好", price_level=None),
        one_person=False,
        fast_serve=False,
    )

    ranked = rank_restaurants(
        [nonmatching, matching],
        RecommendationPreferences(),
        filters=Filters(one_person=True, fast_serve=True),
    )

    assert {item.restaurant.id: item.score for item in ranked} == {
        "符合偏好": 100,
        "不符合偏好": 0,
    }


def test_location_cuisine_and_half_price_filters_contribute_to_fit_score():
    matching = replace(
        restaurant("符合偏好", price_level=1.5),
        location="Gongguan",
        genre="Bento",
    )
    nonmatching = replace(
        restaurant("不符合偏好", price_level=2),
        location="Shida",
        genre="Ramen",
    )

    ranked = rank_restaurants(
        [nonmatching, matching],
        RecommendationPreferences(),
        filters=Filters(
            locations=("Gongguan",),
            categories=("便當",),
            price_levels=(1,),
        ),
    )

    scores = {item.restaurant.id: item.score for item in ranked}
    assert scores["符合偏好"] == 92.5
    assert scores["不符合偏好"] == 0
    matching_reasons = next(item.reasons for item in ranked if item.restaurant == matching)
    assert "價格範圍偏好符合度 88 分" in matching_reasons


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


def test_session_keeps_selecting_a_unique_highest_rank():
    far = restaurant("遠店", price_level=3, longitude=0.045)
    near = restaurant("近店", price_level=5)
    session = PickerSession(restaurants=[far, near])
    session.user_location = UserLocation(0, 0)
    preferences = RecommendationPreferences(budget_level=3, distance_weight=5, price_weight=0)

    assert session.choose_recommended(Filters(), preferences) == near
    assert session.choose_recommended(Filters(), preferences) == near
    assert session.history == [near]


def test_session_randomly_selects_among_top_score_ties_with_replacement():
    first = restaurant("同分甲", price_level=3)
    second = restaurant("同分乙", price_level=3)
    session = PickerSession(restaurants=[first, second])
    preferences = RecommendationPreferences(budget_level=3, distance_weight=0, price_weight=5)
    rng = random.Random(2026)

    draws = [
        session.choose_recommended(Filters(), preferences, rng)
        for _ in range(30)
    ]

    draw_ids = [item.id for item in draws]
    assert set(draw_ids) == {first.id, second.id}
    assert any(first_id == second_id for first_id, second_id in zip(draw_ids, draw_ids[1:]))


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
