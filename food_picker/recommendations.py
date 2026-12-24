"""Explainable restaurant ranking based on each visitor's preferences."""

from dataclasses import dataclass

from .distance import UserLocation, straight_line_meters
from .models import Restaurant

DISTANCE_SCORE_METERS = 5_000


@dataclass(frozen=True)
class RecommendationPreferences:
    budget_level: float = 3
    distance_weight: int = 3
    price_weight: int = 3


@dataclass(frozen=True)
class RankedRestaurant:
    restaurant: Restaurant
    score: float
    reasons: tuple[str, ...]


def rank_restaurants(
    restaurants: list[Restaurant],
    preferences: RecommendationPreferences,
    origin: UserLocation | None = None,
) -> list[RankedRestaurant]:
    """Rank by a weighted mean of known distance and price-fit signals."""
    ranked = []
    for index, restaurant in enumerate(restaurants):
        weighted_score = 0.0
        total_weight = 0
        reasons = []

        if preferences.distance_weight:
            meters = straight_line_meters(origin, restaurant) if origin is not None else None
            if meters is None:
                reasons.append("距離資料不足，未計入")
            else:
                distance_score = max(0.0, 100 * (1 - meters / DISTANCE_SCORE_METERS))
                weighted_score += distance_score * preferences.distance_weight
                total_weight += preferences.distance_weight
                distance_label = f"{round(meters)} 公尺" if meters < 1_000 else f"{meters / 1_000:.1f} 公里"
                reasons.append(f"直線距離 {distance_label}（{distance_score:.0f} 分）")
        else:
            reasons.append("距離權重為 0，未計入")

        if preferences.price_weight:
            level = restaurant.price_level
            if level is None:
                reasons.append("未提供價位，未計入價格")
            else:
                price_score = max(0.0, 100 - abs(level - preferences.budget_level) * 25)
                weighted_score += price_score * preferences.price_weight
                total_weight += preferences.price_weight
                reasons.append(
                    f"價位 {level:g} 級、目標 {preferences.budget_level:g} 級"
                    f"（符合度 {price_score:.0f} 分）"
                )
        else:
            reasons.append("價格權重為 0，未計入")

        score = weighted_score / total_weight if total_weight else 0.0
        if not total_weight:
            reasons.append("沒有可用的加權資料，依名單順序排列")
        ranked.append((score, index, restaurant, tuple(reasons)))

    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [
        RankedRestaurant(restaurant, score, reasons)
        for score, _, restaurant, reasons in ranked
    ]
