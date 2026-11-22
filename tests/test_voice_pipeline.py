"""End-to-end Siri requests with fake speakers, catalog, and Ollama."""

import asyncio
from contextlib import contextmanager
import json
import logging
import re
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import create_app
from config import load_settings
from sonos_service import MediaNotFoundError, SonosService, SonosServiceError, SpeakerRegistry, reset_service
from tests.conftest import FakeDidlFavorite, FakeShareLinkPlugin, build_fake_household


@contextmanager
def voice_fixture(*, actions=(), env=None, warmup=False, chat_handler=None, tracks=()):
    cfg = load_settings({"CACHE_TTL_SECONDS": "0", **(env or {})})
    household = build_fake_household()
    library = household["living_room"].music_library
    library._favorites = [
        FakeDidlFavorite("Bae Bee", "x-fake:lullabies"),
        FakeDidlFavorite("Pink Noise (Focus & Concentration)", "x-fake:pink"),
        FakeDidlFavorite("KAN 88 - כאן 88", "x-fake:kan"),
        FakeDidlFavorite("GLGLZ", "x-fake:glglz"),
    ]
    scans = []
    chat = []
    tags = []
    searches = []

    def discover(**kwargs):
        scans.append(kwargs)
        return [device for device in household.values() if device.is_visible]

    def search(url, *, params, timeout):
        searches.append(params["term"])
        return httpx.Response(200, json={"results": list(tracks)}, request=httpx.Request("GET", url))

    service = SonosService(cfg, registry=SpeakerRegistry(cfg, discover_fn=discover),
                           http_get=search, sharelink_factory=FakeShareLinkPlugin)

    async def ollama(request):
        if request.url.path == "/api/tags":
            tags.append(request.url.path)
            return httpx.Response(200, json={"models": [{"name": cfg.ollama_model}]})
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        chat.append(payload)
        if chat_handler:
            return await chat_handler(payload)
        return httpx.Response(200, json={"message": {"content": json.dumps({"actions": actions})}})

    app = create_app(cfg, service=service, ollama_client=httpx.AsyncClient(transport=httpx.MockTransport(ollama)),
                     enable_warmup=warmup)
    try:
        with TestClient(app) as client:
            yield SimpleNamespace(
                client=client, app=app, cfg=cfg, service=service, household=household, library=library,
                scans=scans, chat=chat, tags=tags, searches=searches,
            )
    finally:
        reset_service(None)


@pytest.mark.parametrize("utterance", [
    "Play baby in kids room", "play bay bee in kids room", "play lullabies in kids room",
    "play lullaby playlist in kids room", "תנגן שירי ערש בחדר הילדים",
])
def test_lullaby_fast_path_does_no_household_io_or_readback(utterance, monkeypatch):
    with voice_fixture() as fx:
        def no_readback(*args, **kwargs):
            raise AssertionError("Voice playback fetched full room state after success")

        monkeypatch.setattr(fx.service, "_build_room_state", no_readback)
        body = fx.client.post("/command", json={"command": utterance}).json()
        assert body == {
            "ok": True, "reply": "Playing Bae Bee in the Kids Room",
            "model_used": "fast-path", "actions_executed": 1,
        }
        assert [item["title"] for item in fx.household["kids_room"].queue] == ["Bae Bee"]
        assert not fx.household["bedroom"].calls
        assert len(fx.scans) == fx.library.fetch_count == 1
        assert fx.chat == fx.searches == []
        assert len(fx.tags) == 1


def test_fast_transport_and_volume_keep_existing_device_guardrails():
    with voice_fixture(env={"MAX_VOLUME_BY_ROOM": '{"kids_room": 25}'}) as fx:
        volume = fx.client.post("/command", json={"command": "Set volume to 42 in kids room"}).json()
        assert volume["model_used"] == "fast-path"
        assert volume["reply"] == "Volume is 25 in the Kids Room"
        assert fx.household["kids_room"].volume == 25

        mute = fx.client.post("/command", json={"command": "Mute the kids room"}).json()
        assert mute["reply"] == "Muted the Kids Room"
        assert fx.household["kids_room"].mute is True

        group = fx.client.post("/command", json={"command": "Group kids room with living room"}).json()
        assert group["model_used"] == "fast-path"
        assert fx.household["kids_room"].group.coordinator is fx.household["living_room"]
        stop = fx.client.post("/command", json={"command": "Stop kids room"}).json()
        assert stop["reply"] == "Stopped playback in the Kids Room"
        assert fx.household["living_room"].transport_state == "STOPPED"
        assert len(fx.scans) == 1
        assert fx.chat == []


def test_compound_model_request_uses_exact_context_and_local_resolution(caplog):
    actions = [
        {"tool": "play", "source": "apple_music", "query": "lullabies", "room": "kids_room"},
        {"tool": "set_sleep_timer", "room": "kids_room", "minutes": 20},
    ]
    with voice_fixture(actions=actions, env={"OLLAMA_NUM_PREDICT": "144"}) as fx:
        with caplog.at_level(logging.INFO, logger="sonos_agent"):
            body = fx.client.post("/command", json={
                "command": "Play lullabies in kids room and set the sleep timer for 20 minutes",
            }).json()
        assert body["ok"] is True
        assert body["model_used"] == fx.cfg.ollama_model
        assert body["actions_executed"] == 2
        assert body["reply"].startswith("Playing Bae Bee in the Kids Room")
        assert fx.household["kids_room"].get_sleep_timer() == 1200
        assert fx.searches == []

        payload, = fx.chat
        system = payload["messages"][0]["content"]
        data = json.loads(re.search(r"<context_data>(.*?)</context_data>", system).group(1))
        assert data["valid_rooms"] == ["bedroom", "kids_room", "living_room"]
        assert data["saved_favorites"] == ["Bae Bee", "Pink Noise (Focus & Concentration)", "KAN 88 - כאן 88", "GLGLZ"]
        assert data["favorite_aliases"]["lullabies"] == "Bae Bee"
        assert data["favorite_aliases"]["כאן 88"] == "KAN 88 - כאן 88"
        assert data["favorite_aliases"]["גלגלצ"] == "GLGLZ"
        assert payload["keep_alive"] == "24h"
        assert payload["options"]["num_predict"] == 144
        assert payload["format"]["additionalProperties"] is False
        assert fx.tags == ["/api/tags"]
        timing, = [r.getMessage() for r in caplog.records if "total_ms=" in r.getMessage()]
        for stage in ("cache", "fast_path", "llm", "sonos", "total"):
            assert re.search(rf"{stage}_ms=\d+\.\d+", timing)


@pytest.mark.parametrize("fail_twice", [False, True])
def test_media_miss_recovers_once_with_semantically_related_favorite(monkeypatch, fail_twice):
    with voice_fixture() as fx:
        calls = []
        original = fx.service.play_media

        def play_media(query, **kwargs):
            calls.append((query, kwargs["room"], kwargs["source"]))
            if query == "Bae Bee" or fail_twice:
                raise MediaNotFoundError(f"No playable media for {query}.")
            return original(query, **kwargs)

        monkeypatch.setattr(fx.service, "play_media", play_media)
        body = fx.client.post("/command", json={"command": "Play sleep in kids room"}).json()
        assert calls == [
            ("Bae Bee", "kids_room", "favorite"),
            ("Pink Noise (Focus & Concentration)", "kids_room", "favorite"),
        ]
        assert fx.chat == fx.searches == []
        if fail_twice:
            assert body["error_code"] == "media_not_found"
            assert not fx.household["kids_room"].calls
        else:
            assert body["reply"] == "Playing Pink Noise (Focus & Concentration) in the Kids Room"


def test_execution_failure_after_selection_never_retries(monkeypatch):
    with voice_fixture() as fx:
        calls = []

        def play_media(query, **kwargs):
            calls.append(query)
            raise SonosServiceError("Speaker action failed.", code="speaker_unreachable")

        monkeypatch.setattr(fx.service, "play_media", play_media)
        body = fx.client.post("/command", json={"command": "Play sleep in kids room"}).json()
        assert body["error_code"] == "speaker_unreachable"
        assert calls == ["Bae Bee"]


def test_catalog_search_is_a_single_recovery_and_stays_in_the_same_room():
    actions = [{"tool": "play", "source": "favorite", "query": "Unknown song", "room": "kids_room"}]
    tracks = [{"trackViewUrl": "https://music.apple.com/il/song/test/1", "trackName": "Unknown song"}]
    with voice_fixture(actions=actions, tracks=tracks) as fx:
        body = fx.client.post("/command", json={"command": "Play Unknown song in kids room"}).json()
        assert body["ok"] is True
        assert body["reply"] == "Playing Unknown song in the Kids Room"
        assert fx.searches == ["Unknown song"]
        assert not fx.household["bedroom"].calls


def test_explicit_apple_music_never_recovers_with_a_favorite():
    # The model's source guess differs from the explicit request.
    actions = [{"tool": "play", "source": "favorite", "query": "baby", "room": "kids_room"}]
    with voice_fixture(actions=actions) as fx:
        body = fx.client.post("/command", json={"command": "Play baby on Apple Music in kids room"}).json()
        assert body["error_code"] == "media_not_found"
        assert fx.searches == ["baby"]
        assert not fx.household["kids_room"].calls


def test_unknown_explicit_room_does_not_play_in_default_room():
    with voice_fixture() as fx:
        body = fx.client.post("/command", json={"command": "Play Bae Bee in the garage"}).json()
        assert body["error_code"] == "room_not_found"
        assert all(not device.calls for device in fx.household.values())
        assert len(fx.scans) == 1


def test_command_deadline_falls_back_when_ollama_stalls():
    cancelled = Event()

    async def stalled(_):
        try:
            await asyncio.sleep(0.15)
            return httpx.Response(200, json={"message": {"content": '{"actions":[{"tool":"pause"}]}'}})
        except asyncio.CancelledError:
            cancelled.set()
            raise

    with voice_fixture(env={"OLLAMA_INFERENCE_TIMEOUT": "0.025"}, chat_handler=stalled) as fx:
        body = fx.client.post("/command", json={"command": "Could you pause living room"}).json()
        assert body["ok"] is True
        assert body["model_used"] == "keyword-fallback"
        assert cancelled.is_set()
        assert fx.household["living_room"].transport_state == "PAUSED_PLAYBACK"


def test_malformed_model_action_cannot_set_a_default_volume():
    actions = [{"tool": "set_volume", "room": "living_room"}]
    with voice_fixture(actions=actions) as fx:
        result = fx.client.post("/command", json={"command": "Could you pause living room"}).json()
        assert result["model_used"] == "keyword-fallback"
        assert fx.household["living_room"].volume == 25
        assert fx.household["living_room"].transport_state == "PAUSED_PLAYBACK"


def test_warmup_loads_without_generating_and_honors_keep_alive_override():
    requested = Event()

    async def mark_ready(_):
        requested.set()
        return httpx.Response(200, json={"done": True, "done_reason": "load"})

    with voice_fixture(env={"OLLAMA_KEEP_ALIVE": "-1"}, warmup=True, chat_handler=mark_ready) as fx:
        assert requested.wait(1)
        payload, = fx.chat
        assert payload["keep_alive"] == -1
        assert not payload.get("messages")


def test_rejected_commands_still_log_latency(caplog):
    with voice_fixture(env={"SONOS_API_KEY": "test-only-secret"}) as fx:
        with caplog.at_level(logging.INFO, logger="sonos_agent"):
            assert fx.client.post("/command", json={"command": "play"}).status_code == 401
            assert fx.client.post("/command", json={}, headers={"X-API-Key": "test-only-secret"}).status_code == 422
        assert sum("total_ms=" in record.getMessage() for record in caplog.records) == 2



@pytest.mark.parametrize(("utterance", "title"), [
    ("Play Galgalatz in bedroom", "GLGLZ"),
    ("שים את גלגל״צ בחדר שינה", "GLGLZ"),
    ("תנגן כאן 88 בחדר שינה", "KAN 88 - כאן 88"),
])
def test_voice_radio_aliases_use_the_cached_favorite(utterance, title):
    with voice_fixture() as fx:
        body = fx.client.post("/command", json={"command": utterance}).json()
        assert body["model_used"] == "fast-path"
        assert body["reply"] == f"Playing {title} in the Bedroom"
        assert not fx.household["kids_room"].calls
        assert fx.searches == fx.chat == []


def test_mcp_and_voice_select_the_same_cached_media():
    with voice_fixture() as fx:
        fx.library._favorites.clear()  # Backing library changes before the next refresh.
        body = fx.client.post("/mcp", headers={"Accept": "application/json, text/event-stream"}, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "play_media",
                "arguments": {"query": "lullaby playlist", "room": "kids_room", "source": "favorite"},
            },
        }).json()["result"]
        assert body["isError"] is False
        assert body["structuredContent"]["details"]["title"] == "Bae Bee"
        assert body["structuredContent"]["state"]["room"] == "kids_room"
        voice = fx.client.post("/command", json={"command": "Play bay bee in kids room"}).json()
        assert voice["reply"] == "Playing Bae Bee in the Kids Room"
        assert fx.library.fetch_count == len(fx.scans) == 1


def test_model_cannot_redirect_a_known_explicit_room():
    actions = [{"tool": "play", "source": "apple_music", "query": "New Release", "room": "bedroom"}]
    tracks = [{"trackViewUrl": "https://music.apple.com/il/song/test/2", "trackName": "New Release"}]
    with voice_fixture(actions=actions, tracks=tracks) as fx:
        body = fx.client.post("/command", json={"command": "Play New Release in kids room"}).json()
        assert body["reply"] == "Playing New Release in the Kids Room"
        assert not fx.household["bedroom"].calls


def test_model_cannot_replace_an_unknown_explicit_room_with_the_default():
    actions = [{"tool": "play", "source": "apple_music", "query": "New Release", "room": "living_room"}]
    tracks = [{"trackViewUrl": "https://music.apple.com/il/song/test/2", "trackName": "New Release"}]
    with voice_fixture(actions=actions, tracks=tracks) as fx:
        body = fx.client.post("/command", json={"command": "Play New Release in garage"}).json()
        assert body["error_code"] == "room_not_found"
        assert fx.searches == []
        assert not fx.household["living_room"].calls


def test_disabled_apple_music_is_not_used_for_automatic_recovery():
    actions = [{"tool": "play", "source": "favorite", "query": "New Release"}]
    with voice_fixture(actions=actions, env={"APPLE_MUSIC_SEARCH_ENABLED": "false"}) as fx:
        body = fx.client.post("/command", json={"command": "Play New Release"}).json()
        assert body["error_code"] == "media_not_found"
        assert fx.searches == []


def test_background_refresh_retries_failed_ollama_warmup():
    retried = Event()
    attempts = []

    async def warmup(payload):
        assert not payload.get("messages")
        attempts.append(payload)
        if len(attempts) == 1:
            return httpx.Response(503, json={"error": "starting up"})
        retried.set()
        return httpx.Response(200, json={"done": True, "done_reason": "load"})

    with voice_fixture(env={"VOICE_CACHE_REFRESH_SECONDS": "0.05"}, warmup=True, chat_handler=warmup):
        assert retried.wait(1)


def test_grouping_with_an_unknown_coordinator_keeps_rooms_unchanged():
    with voice_fixture() as fx:
        body = fx.client.post("/command", json={"command": "Group kids room with garage"}).json()
        assert body["error_code"] == "room_not_found"
        assert fx.household["kids_room"].group.coordinator is fx.household["kids_room"]
        assert not fx.household["kids_room"].calls
        assert fx.chat == []


def test_hebrew_apple_music_qualifier_is_a_source_not_a_room():
    actions = [{"tool": "play", "query": "שירי ערש", "room": "kids_room", "source": "favorite"}]
    with voice_fixture(actions=actions) as fx:
        body = fx.client.post("/command", json={"command": "תנגן שירי ערש באפל מיוזיק בחדר הילדים"}).json()
        assert body["error_code"] == "media_not_found"
        assert fx.searches == ["שירי ערש"]
        assert not fx.household["kids_room"].calls


def test_explicit_saved_favorite_uses_fast_path():
    with voice_fixture() as fx:
        body = fx.client.post("/command", json={"command": "Play Bae Bee on my favorites in kids room"}).json()
        assert body["reply"] == "Playing Bae Bee in the Kids Room"
        assert fx.chat == fx.searches == []


def test_unknown_bare_room_does_not_mutate_the_default_room():
    with voice_fixture() as fx:
        result = fx.client.post("/command", json={"command": "Mute garage"}).json()
        assert result["error_code"] == "room_not_found"
        assert not fx.household["living_room"].mute
        assert fx.chat == []


def test_timed_out_favorite_playback_is_never_sent_twice(monkeypatch):
    with voice_fixture() as fx:
        speaker = fx.household["kids_room"]
        original = speaker.play_from_queue

        def timeout_after_play(index):
            original(index)
            raise TimeoutError("Lost the playback response")

        monkeypatch.setattr(speaker, "play_from_queue", timeout_after_play)
        result = fx.client.post("/command", json={"command": "Play Bae Bee in kids room"}).json()
        assert result["error_code"] == "speaker_unreachable"
        assert speaker.calls.count("play_from_queue:0") == 1
        assert not speaker.played_uris
        assert fx.searches == []
