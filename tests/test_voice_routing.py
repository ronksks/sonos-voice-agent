"""Behavior and latency of the deterministic bilingual router."""

from time import perf_counter

import pytest

from agent import _fast_path_parse
from config import load_settings

SETTINGS = load_settings({})
ROOMS = ["bedroom", "kids_room", "living_room"]


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        ("play in the kids room", {"tool": "play", "room": "kids_room", "source": "resume"}),
        ("Resume playback in bedroom", {"tool": "play", "room": "bedroom", "source": "resume"}),
        ("Pause living room", {"tool": "pause", "room": "living_room"}),
        ("Stop bedroom", {"tool": "stop", "room": "bedroom"}),
        ("Next track in kids room", {"tool": "next", "room": "kids_room"}),
        ("previous song in the bedroom", {"tool": "previous", "room": "bedroom"}),
        ("Mute the kids room", {"tool": "mute", "room": "kids_room", "mute": True}),
        ("Unmute the living room", {"tool": "mute", "room": "living_room", "mute": False}),
        ("Turn down the volume in kids room", {"tool": "adjust_volume", "room": "kids_room", "delta": -10}),
        ("Volume up in kids room", {"tool": "adjust_volume", "room": "kids_room", "delta": 10}),
        ("Volume up by 5 in kids room", {"tool": "adjust_volume", "room": "kids_room", "delta": 5}),
        ("Set the volume to 23 in kids room", {"tool": "set_volume", "room": "kids_room", "volume": 23}),
        ("Set volume in kids room to 23%", {"tool": "set_volume", "room": "kids_room", "volume": 23}),
        ("Group kids room with living room", {"tool": "group", "room": "kids_room", "target_room": "living_room"}),
        ("Ungroup bedroom", {"tool": "ungroup", "room": "bedroom"}),
        ("תנגן בחדר הילדים", {"tool": "play", "room": "kids_room", "source": "resume"}),
        ("תעצור את הניגון בסלון", {"tool": "stop", "room": "living_room"}),
        ("תעצור בסלון", {"tool": "stop", "room": "living_room"}),
        ("השהה בסלון", {"tool": "pause", "room": "living_room"}),
        ("דלג בחדר ילדים", {"tool": "next", "room": "kids_room"}),
        ("השיר הקודם בחדר שינה", {"tool": "previous", "room": "bedroom"}),
        ("תשתיק בחדר הילדים", {"tool": "mute", "room": "kids_room", "mute": True}),
        ("בטל השתקה בסלון", {"tool": "mute", "room": "living_room", "mute": False}),
        ("הגבר את הווליום בסלון", {"tool": "adjust_volume", "room": "living_room", "delta": 10}),
        ("תנמיך בחדר ילדים", {"tool": "adjust_volume", "room": "kids_room", "delta": -10}),
        ("הגדר עוצמה ל־22 בסלון", {"tool": "set_volume", "room": "living_room", "volume": 22}),
        ("חבר את חדר הילדים לסלון", {"tool": "group", "room": "kids_room", "target_room": "living_room"}),
        ("תפריד את חדר הילדים", {"tool": "ungroup", "room": "kids_room"}),
        ("Pause in the garage", {"tool": "pause", "room": "garage"}),
    ],
)
def test_anchors_high_frequency_commands(utterance, expected):
    actions = _fast_path_parse(utterance, SETTINGS, ROOMS)
    assert actions is not None
    assert [action.model_dump(exclude_none=True) for action in actions] == [expected]


@pytest.mark.parametrize("utterance", [
    "pause living room and set kids timer 30m",
    "Play Bae Bee in kids room then mute",
    "תעצור בסלון ואז תשתיק בחדר הילדים",
    "play Bae Bee in kids room and bedroom",
    "please don't mute the living room",
    "pause if someone is listening in the living room",
])
def test_routes_non_atomic_utterances_away_from_fast_path(utterance):
    from media_resolver import FavoriteCatalog

    assert _fast_path_parse(utterance, SETTINGS, ROOMS, FavoriteCatalog(["Bae Bee"], {})) is None


@pytest.mark.parametrize(("utterance", "query", "room"), [
    ("Play baby in kids room", "Bae Bee", "kids_room"),
    ("Play bay bee in kids room", "Bae Bee", "kids_room"),
    ("Play lullabies in kids room", "Bae Bee", "kids_room"),
    ("Play lullaby playlist in kids room", "Bae Bee", "kids_room"),
    ("תנגן שירי ערש בחדר הילדים", "Bae Bee", "kids_room"),
    ("שים את גלגל״צ בסלון", "GLGLZ", "living_room"),
    ("תנגן כאן 88 בחדר שינה", "KAN 88 - כאן 88", "bedroom"),
    ("Play Classical in Spatial Audio", "Classical in Spatial Audio", "living_room"),
    ("Play Classical in Spatial Audio in kids room", "Classical in Spatial Audio", "kids_room"),
    ("Play Bedroom Pop in kids room", "Bedroom Pop", "kids_room"),
    ("Play Lock, Stock and Two Smoking Barrels", "Lock, Stock and Two Smoking Barrels", "living_room"),
    ("Play Today's Chill in bedroom", "Today’s Chill", "bedroom"),
    ("Play Bae Bee in the garage", "Bae Bee", "garage"),
])
def test_uses_the_saved_title_and_intended_room(utterance, query, room):
    from media_resolver import FavoriteCatalog

    catalog = FavoriteCatalog([
        "Bae Bee", "GLGLZ", "KAN 88 - כאן 88", "Classical in Spatial Audio",
        "Bedroom Pop", "Lock, Stock and Two Smoking Barrels", "Today’s Chill",
    ], SETTINGS.favorite_aliases)
    actions = _fast_path_parse(utterance, SETTINGS, ROOMS, catalog)
    assert actions is not None
    assert actions[0].model_dump(exclude_none=True) == {
        "tool": "play", "room": room, "source": "favorite", "query": query,
    }


def test_fast_path_latency_with_a_cached_catalog():
    from media_resolver import FavoriteCatalog

    catalog = FavoriteCatalog(["Bae Bee"] + [f"Saved Favorite {i}" for i in range(100)], {})
    elapsed_ms = []
    for _ in range(150):
        start = perf_counter()
        result = _fast_path_parse("Play bay bee in kids room", SETTINGS, ROOMS, catalog)
        elapsed_ms.append((perf_counter() - start) * 1000)
        assert result[0].query == "Bae Bee"
    assert sorted(elapsed_ms)[int(len(elapsed_ms) * 0.95)] < 10

