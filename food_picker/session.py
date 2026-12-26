"""Keep each visitor's current catalog and recommendations in their own session."""

from dataclasses import dataclass, field, replace
from random import Random

from .distance import UserLocation, straight_line_meters, valid_coordinates
from .models import ValidationError
from .catalog import choose_restaurant, filter_restaurants
from .defaults import load_default_catalog
from .models import Filters, ParseResult, Restaurant
from .recommendations import RecommendationPreferences, rank_restaurants


@dataclass
class PickerSession:
    """Framework-independent state; uploaded spreadsheets are never written to disk."""

    restaurants: list[Restaurant] | None = None
    filename: str | None = None
    warnings: list[str] = field(default_factory=list)
    selected: Restaurant | None = None
    history: list[Restaurant] = field(default_factory=list)
    user_location: UserLocation | None = None

    def __post_init__(self) -> None:
        if self.restaurants is None:
            result = load_default_catalog()
            self.restaurants = list(result.restaurants)
            self.warnings = list(result.warnings)
        else:
            self.restaurants = list(self.restaurants)

    @property
    def is_default(self) -> bool:
        return self.filename is None

    @property
    def is_demo(self) -> bool:
        """Compatibility property: the built-in catalog now contains the supplied real data."""
        return False

    def import_catalog(self, result: ParseResult, filename: str) -> None:
        self.restaurants = list(result.restaurants)
        self.filename = filename
        self.warnings = list(result.warnings)
        self.selected = None
        self.history = []

    def reset(self) -> None:
        result = load_default_catalog()
        self.restaurants = list(result.restaurants)
        self.filename = None
        self.warnings = list(result.warnings)
        self.selected = None
        self.history = []

    def candidates(self, filters: Filters) -> list[Restaurant]:
        assert self.restaurants is not None
        matches = filter_restaurants(self.restaurants, filters)
        origin, radius = self.user_location, filters.radius_meters
        if origin is None or radius is None:
            return matches
        return [
            restaurant for restaurant in matches
            if (meters := straight_line_meters(origin, restaurant)) is not None and meters <= radius
        ]

    def current(self, filters: Filters) -> Restaurant | None:
        if self.selected and not self.selected.is_closed and any(r.id == self.selected.id for r in self.candidates(filters)):
            return self.selected
        return None

    def choose(self, filters: Filters, rng: Random | None = None) -> Restaurant | None:
        eligible = [restaurant for restaurant in self.candidates(filters) if not restaurant.is_closed]
        self.selected = choose_restaurant(eligible, rng)
        if self.selected:
            self.history = [self.selected, *[r for r in self.history if r.id != self.selected.id]][:3]
        return self.selected

    def choose_recommended(
        self, filters: Filters, preferences: RecommendationPreferences,
        rng: Random | None = None,
        *, favorite_only: bool = False,
    ) -> Restaurant | None:
        eligible = [restaurant for restaurant in self.candidates(filters) if not restaurant.is_closed]
        ranked = rank_restaurants(
            eligible,
            preferences,
            self.user_location,
            filters=filters,
            favorite_only=favorite_only,
        )
        top_score = ranked[0].score if ranked else None
        top_ranked = [
            item.restaurant for item in ranked
            if item.score == top_score
        ]
        self.selected = choose_restaurant(top_ranked, rng)
        if self.selected:
            self.history = [self.selected, *[r for r in self.history if r.id != self.selected.id]][:3]
        return self.selected

    def set_coordinates(self, restaurant_id: str, latitude: float, longitude: float) -> None:
        if not valid_coordinates(latitude, longitude):
            raise ValidationError('餐廳座標無效。')
        current = next((r for r in self.restaurants if r.id == restaurant_id), None)
        if current is None:
            raise ValidationError('找不到這間餐廳，請重新選擇。')
        updated = replace(current, latitude=latitude, longitude=longitude)
        self.restaurants = [updated if r.id == restaurant_id else r for r in self.restaurants]
        if self.selected and self.selected.id == restaurant_id:
            self.selected = updated
        self.history = [updated if r.id == restaurant_id else r for r in self.history]
