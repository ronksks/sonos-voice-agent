"""Independent expectations for Favorite selection."""

import pytest

from config import load_settings


@pytest.mark.parametrize(("query", "titles", "expected"), [
    ("baby", ["Bae Bee"], "Bae Bee"),
    ("bay bee", ["Bae Bee"], "Bae Bee"),
    ("Lullaby playlist", ["Bae Bee"], "Bae Bee"),
    ("LUlLaBIES", ["Bae Bee", "Lullabies"], "Lullabies"),
    ("mellow mx", ["Mellow Mix", "The Main Mix"], "Mellow Mix"),
    ("white noise", ["Pink Noise (Focus & Concentration)", "Bae Bee"], "Pink Noise (Focus & Concentration)"),
    ("sleep", ["Pink Noise (Focus & Concentration)"], "Pink Noise (Focus & Concentration)"),
    ("רעש לבן", ["Pink Noise (Focus & Concentration)"], "Pink Noise (Focus & Concentration)"),
    ("Radio Kan 88", ["KAN 88 - כאן 88", "GLGLZ"], "KAN 88 - כאן 88"),
    ("גלגלצ", ["KAN 88 - כאן 88", "GLGLZ"], "GLGLZ"),
    ("Barry", ["Berry", "Burry"], None),
    ("random song", ["The Main Mix", "1"], None),
    ("88", ["KAN 88 - כאן 88", "1"], None),
])
def test_resolves_a_unique_saved_title(query, titles, expected):
    from media_resolver import FavoriteCatalog

    catalog = FavoriteCatalog(titles, load_settings({}).favorite_aliases)
    assert catalog.resolve(query) == expected


def test_configured_alias_may_target_a_real_favorite_only():
    from media_resolver import FavoriteCatalog

    assert FavoriteCatalog(["Coffee Shop Essentials"], {"coffee": "Coffee Shop Essentials"}).resolve(
        "COFFEE"
    ) == "Coffee Shop Essentials"
    assert FavoriteCatalog([], {"coffee": "Coffee Shop Essentials"}).resolve("coffee") is None

