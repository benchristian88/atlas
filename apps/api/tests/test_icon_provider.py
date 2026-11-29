import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import AsyncMock

import pytest

from app.services import asset_icons, icon_previews, icon_provider
from tests.test_asset_icons import Response, fake_client, image_bytes


@pytest.fixture
def catalog():
    return icon_provider.load_index()


def test_pinned_index_search_is_offline_and_ranked(catalog, monkeypatch):
    fetch = AsyncMock(side_effect=AssertionError("search tried to fetch a preview"))
    monkeypatch.setattr(asset_icons, "fetch_icon", fetch)
    assert len(catalog.icons) > 3000
    assert len(catalog.search("")) == icon_provider.SEARCH_LIMIT
    assert catalog.search("...") == []
    assert catalog.search("zzzzzzzzzz") == []
    assert catalog.search("hassio")[0].id == "home-assistant"
    assert catalog.search("ASSIST HOm")[0].id == "home-assistant"
    matches = catalog.search("ÁdGuard-Home")
    assert matches[0].id == "adguard-home"
    assert len(matches) > 1
    assert matches == catalog.search("ÁdGuard-Home")
    assert catalog.source(matches[0]).endswith(f"/{catalog.revision}/webp/adguard-home.webp")
    assert catalog.source(matches[0], preview=True).endswith(f"/{catalog.revision}/sizes/webp-160/adguard-home.webp")
    fetch.assert_not_called()


@pytest.mark.parametrize(("name", "expected"), [
    ("adguard-home-02", "adguard-home"), ("homeassistant", "home-assistant"),
    ("immich", "immich"), ("uptime-kuma", "uptime-kuma"), ("HassIO", "home-assistant"),
    ("NetBox-101", "netbox"),
    ("server-01", None), ("immich kiosk", None), ("old immich", None), ("immich-02-03", None),
    ("immich-test", None), ("immich.example.com", None), ("", None), (None, None),
])
def test_conservative_discovery_names(catalog, name, expected):
    icon = catalog.match(name)
    assert (icon.id if icon else None) == expected


def write_index(tmp_path, rows):
    path = tmp_path / "icons.json"
    path.write_text(json.dumps({"revision": "a" * 40, "source_sha256": "b" * 64, "icons": rows}))
    return path


def test_alias_collision_with_any_public_name_blocks_discovery(tmp_path):
    catalog = icon_provider.load_index(write_index(tmp_path, [
        ["one", "One", ["Alias"], True, True],
        ["two", "Alias", [], False, True],
    ]))
    assert catalog.match("alias") is None
    assert catalog.match("alias-01") is None
    assert set(icon.id for icon in catalog.search("alias")) == {"one", "two"}


@pytest.mark.parametrize("rows", [
    [["../webp", "Name", [], True, True]],
    [["bad%2fpath", "Name", [], True, True]],
    [["one", "Name", ["bad\nlabel"], True, True]],
    [["one", "Name", ["label"], 1, True]],
    [["one", "Name", [], True, "Yes"]],
    [["one", "Name", [], True, True]] * 2,
    [],
])
def test_malformed_index_fails_closed(tmp_path, rows):
    with pytest.raises(ValueError):
        icon_provider.load_index(write_index(tmp_path, rows))


def test_preview_disallows_redirects_and_backs_off(monkeypatch):
    url = "https://public.example/icon.webp"
    calls = fake_client(monkeypatch, [Response(302, {"Location": "https://another.example/icon.webp"})])
    cache = icon_previews.PreviewCache()
    assert cache.get(url) is None
    assert cache.get(url) is None
    assert calls == [url]


def test_preview_cache_capacity_rate_and_recovery(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(icon_previews, "monotonic", lambda: now[0])
    monkeypatch.setattr(icon_previews, "MAX_ENTRIES", 2)
    monkeypatch.setattr(icon_previews, "MAX_ATTEMPTS_PER_MINUTE", 3)
    fetch = AsyncMock(return_value=image_bytes())
    monkeypatch.setattr(asset_icons, "fetch_icon", fetch)
    cache = icon_previews.PreviewCache()
    for name in ("one", "two", "one", "three"):
        assert cache.get(name) == fetch.return_value
    assert list(cache.entries) == ["one", "three"]
    assert cache.get("two") is None
    assert fetch.await_count == 3
    now[0] = 60
    assert cache.get("two") == fetch.return_value
    assert list(cache.entries) == ["three", "two"]


def test_preview_coalesces_duplicate_and_bounds_inflight(monkeypatch):
    one, two, release = Event(), Event(), Event()

    async def fetch(source, *, max_redirects):
        assert max_redirects == 0
        {"one": one, "two": two}[source].set()
        assert release.wait(5)
        return image_bytes()

    monkeypatch.setattr(asset_icons, "fetch_icon", fetch)
    cache = icon_previews.PreviewCache()
    with ThreadPoolExecutor(max_workers=2) as threads:
        try:
            first = threads.submit(cache.get, "one")
            second = threads.submit(cache.get, "two")
            assert one.wait(5) and two.wait(5)
            assert cache.get("one") is None
            assert cache.get("three") is None
        finally:
            release.set()
        assert first.result() == second.result() == image_bytes()
    assert cache.get("one") == image_bytes()
