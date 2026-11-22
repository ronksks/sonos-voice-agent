"""In-process tests of shared cache publication and its HTTP consumers."""

from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from agent import create_app
from config import load_settings
from sonos_service import SonosService, SpeakerRegistry, reset_service
from tests.conftest import FakeDidlFavorite, build_fake_household


@pytest.fixture
def cached_household():
    settings = load_settings({})
    devices = build_fake_household()
    scans = []

    def discover(**kwargs):
        scans.append(kwargs)
        return [device for device in devices.values() if device.is_visible]

    service = SonosService(settings, registry=SpeakerRegistry(settings, discover_fn=discover))
    try:
        yield SimpleNamespace(settings=settings, devices=devices, service=service, scans=scans)
    finally:
        reset_service(None)


def test_health_reads_only_background_cache(cached_household):
    calls = []

    def respond(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"models": [{"name": "qwen2.5:3b"}]})

    ollama = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    app = create_app(cached_household.settings, service=cached_household.service,
                     ollama_client=ollama, enable_warmup=False)
    with TestClient(app) as client:
        for _ in range(3):
            body = client.get("/health?strict=true").json()
            assert body["status"] == "healthy"
            assert body["cache"]["cached_rooms"] == ["bedroom", "kids_room", "living_room"]
            assert body["cache"]["favorites_count"] == 3
        assert calls == ["/api/tags"]
        assert len(cached_household.scans) == 1

        refreshed = Event()
        library = cached_household.devices["living_room"].music_library
        original = library.get_sonos_favorites

        def fetch_favorites():
            refreshed.set()
            return original() + [FakeDidlFavorite("Bae Bee", "x-fake:lullaby")]

        library.get_sonos_favorites = fetch_favorites
        assert client.get("/health?refresh=true").status_code == 200
        assert refreshed.wait(1)
        deadline = monotonic() + 1
        while client.get("/health").json()["cache"]["favorites_count"] != 4:
            assert monotonic() < deadline
            sleep(0.01)
        assert len(calls) == 2
        assert all(not device.calls for device in cached_household.devices.values())


def test_snapshot_keeps_last_good_data_on_failed_refresh(cached_household, monkeypatch):
    svc = cached_household.service
    devices = cached_household.devices
    devices["kids_room"].join(devices["living_room"])
    snapshot = svc.refresh_household_cache()
    assert snapshot.groups == (("bedroom", ("bedroom",)), ("living_room", ("kids_room", "living_room")))
    assert snapshot.room_names["kids_room"] == "Kids Room"
    assert svc.get_favorite_titles() == ["Pink Noise", "GLGLZ", "KAN 88"]

    def unavailable():
        raise OSError("temporary outage")

    monkeypatch.setattr(devices["living_room"].music_library, "get_sonos_favorites", unavailable)
    updated = svc.refresh_household_cache()
    assert updated.favorite_titles == snapshot.favorite_titles

    cached_household.devices.clear()
    assert svc.refresh_household_cache() is updated
    assert svc.registry.get_speaker("kids_room")[1].player_name == "Kids Room"


def test_empty_favorites_remain_cached(cached_household):
    library = cached_household.devices["living_room"].music_library
    library._favorites.clear()
    svc = cached_household.service
    assert svc.refresh_household_cache().favorite_titles == ()
    assert svc.get_favorite_titles() == []
    assert svc.list_favorites().count == 0
    assert library.fetch_count == 1



def test_periodic_refresh_publishes_without_a_health_request(cached_household, monkeypatch):
    settings = load_settings({"VOICE_CACHE_REFRESH_SECONDS": "0.05"})
    service = cached_household.service
    library = cached_household.devices["living_room"].music_library
    refresh_observed = Event()
    original = library.get_sonos_favorites

    def fetch_favorites():
        favorites = original()
        if library.fetch_count > 1:
            refresh_observed.set()
            return favorites + [FakeDidlFavorite("Bae Bee", "x-fake:lullaby")]
        return favorites

    monkeypatch.setattr(library, "get_sonos_favorites", fetch_favorites)
    ollama = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"models": []})))
    app = create_app(settings, service=service, ollama_client=ollama, enable_warmup=False)
    with TestClient(app):
        assert refresh_observed.wait(2)
        deadline = monotonic() + 1
        while "Bae Bee" not in service.get_favorite_titles():
            assert monotonic() < deadline
            sleep(0.01)
        assert all(not device.calls for device in cached_household.devices.values())
