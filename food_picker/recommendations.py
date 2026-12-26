"""Explainable restaurant ranking based on each visitor's preferences."""

from dataclasses import dataclass

from .distance import UserLocation, straight_line_meters
from .models import Restaurant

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
) -> list[RankedRestaurant]:
    """Rank by a weighted mean of known distance and price-fit signals."""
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
        score = weighted_score / total_weight if total_weight else 0.0
        if not total_weight:
            reasons.append("沒有可用的偏好資料，所有候選同分")
        ranked.append((score, index, restaurant, tuple(reasons)))

    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [
        RankedRestaurant(restaurant, score, reasons)
        for score, _, restaurant, reasons in ranked
    ]
