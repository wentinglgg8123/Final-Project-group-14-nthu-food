"""Explainable restaurant ranking based on each visitor's preferences."""

from dataclasses import dataclass

from .catalog import filter_restaurants
from .distance import UserLocation, straight_line_meters
from .models import Filters, Restaurant

DISTANCE_SCORE_METERS = 5_000
PRICE_SCORE_PER_LEVEL = 25


@dataclass(frozen=True)
class RecommendationPreferences:
    budget_level: float | None = None
    distance_weight: int = 3
    price_weight: int = 3

    def __post_init__(self) -> None:
        if self.budget_level is not None and (
            isinstance(self.budget_level, bool)
            or not isinstance(self.budget_level, (int, float))
            or not 1 <= self.budget_level <= 5
            or self.budget_level * 2 % 1
        ):
            raise ValueError("預算目標須為 1–5 級，並以半級為單位。")
        for label, weight in (
            ("距離", self.distance_weight),
            ("價格", self.price_weight),
        ):
            if isinstance(weight, bool) or not isinstance(weight, int) or not 0 <= weight <= 5:
                raise ValueError(f"{label}權重須為 0–5 的整數。")


@dataclass(frozen=True)
class RankedRestaurant:
    restaurant: Restaurant
    score: float
    reasons: tuple[str, ...]


def rank_restaurants(
    restaurants: list[Restaurant],
    preferences: RecommendationPreferences,
    origin: UserLocation | None = None,
    *,
    filters: Filters | None = None,
    favorite_only: bool = False,
) -> list[RankedRestaurant]:
    """Rank by available location, budget, and selected-filter fit signals."""
    filter_factors: list[tuple[str, dict[str, float], int]] = []

    def add_filter_factor(label: str, selected_filters: Filters, weight: int = 1) -> None:
        matched_ids = {
            restaurant.id
            for restaurant in filter_restaurants(restaurants, selected_filters)
        }
        filter_factors.append((
            label,
            {
                restaurant.id: 100.0 if restaurant.id in matched_ids else 0.0
                for restaurant in restaurants
            },
            weight,
        ))

    if filters is not None:
        if (
            filters.area != "all"
            or filters.location != "all"
            or filters.locations
        ):
            add_filter_factor(
                "地點",
                Filters(
                    area=filters.area,
                    location=filters.location,
                    locations=filters.locations,
                ),
            )
        if filters.category != "all" or filters.categories:
            add_filter_factor(
                "料理",
                Filters(category=filters.category, categories=filters.categories),
            )
        if filters.excluded_categories:
            add_filter_factor(
                "排除料理",
                Filters(excluded_categories=filters.excluded_categories),
            )
        if filters.one_person or filters.dating or filters.gathering:
            add_filter_factor(
                "用餐情境",
                Filters(
                    one_person=filters.one_person,
                    dating=filters.dating,
                    gathering=filters.gathering,
                ),
            )
        if filters.fast_serve or filters.slow_eat:
            add_filter_factor(
                "用餐節奏",
                Filters(fast_serve=filters.fast_serve, slow_eat=filters.slow_eat),
            )
        if filters.price_levels or filters.max_price_level is not None or filters.max_price is not None:
            price_filters = Filters(
                price_levels=filters.price_levels,
                max_price_level=filters.max_price_level,
                max_price=filters.max_price,
            )
            matching_ids = {
                restaurant.id
                for restaurant in filter_restaurants(restaurants, price_filters)
            }
            filter_factors.append((
                "價格範圍",
                {
                    restaurant.id: (
                        max(
                            0.0,
                            100 - PRICE_SCORE_PER_LEVEL * min(
                                abs(restaurant.price_level - target)
                                for target in filters.price_levels
                            ),
                        )
                        if restaurant.id in matching_ids
                        and filters.price_levels
                        and restaurant.price_level is not None
                        else 100.0 if restaurant.id in matching_ids else 0.0
                    )
                    for restaurant in restaurants
                },
                preferences.price_weight,
            ))
    if favorite_only:
        filter_factors.append((
            "收藏清單",
            {restaurant.id: 100.0 for restaurant in restaurants},
            1,
        ))

    ranked: list[tuple[float, int, Restaurant, tuple[str, ...]]] = []
    for index, restaurant in enumerate(restaurants):
        weighted_score = 0.0
        total_weight = 0
        reasons: list[str] = []

        if preferences.distance_weight:
            if origin is None:
                meters = None
                reasons.append("尚未定位，距離未計入")
            else:
                meters = straight_line_meters(origin, restaurant)
                if meters is None:
                    reasons.append("缺少店家座標，距離未計入")
            if meters is not None:
                distance_score = max(0.0, 100 * (1 - meters / DISTANCE_SCORE_METERS))
                weighted_score += distance_score * preferences.distance_weight
                total_weight += preferences.distance_weight
                if meters < 1_000:
                    distance_label = f"{round(meters)} 公尺"
                else:
                    distance_label = f"{meters / 1_000:.1f} 公里"
                reasons.append(f"直線距離 {distance_label}（{distance_score:.0f} 分）")
        else:
            reasons.append("距離權重為 0，未計入")

        if not preferences.price_weight:
            reasons.append("價格權重為 0，未計入")
        elif preferences.budget_level is None:
            reasons.append("未指定預算目標，未計入價格")
        else:
            level = restaurant.price_level
            if level is None:
                reasons.append("未提供價位，未計入價格")
            else:
                price_score = max(
                    0.0, 100 - abs(level - preferences.budget_level) * PRICE_SCORE_PER_LEVEL
                )
                weighted_score += price_score * preferences.price_weight
                total_weight += preferences.price_weight
                reasons.append(
                    f"價位 {level:g} 級、目標 {preferences.budget_level:g} 級"
                    f"（符合度 {price_score:.0f} 分）"
                )
        for label, scores, weight in filter_factors:
            if weight:
                fit = scores[restaurant.id]
                weighted_score += fit * weight
                total_weight += weight
                reasons.append(f"{label}偏好符合度 {fit:.0f} 分")
        score = weighted_score / total_weight if total_weight else 0.0
        if not total_weight:
            reasons.append("沒有可用的偏好資料，所有候選同分")
        ranked.append((score, index, restaurant, tuple(reasons)))

    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [
        RankedRestaurant(restaurant, score, reasons)
        for score, _, restaurant, reasons in ranked
    ]
