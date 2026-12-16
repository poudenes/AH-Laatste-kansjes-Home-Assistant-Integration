"""Tests for the AH Laatste Kans integration (AH itself is mocked)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events, async_fire_time_changed

from custom_components.ah_laatste_kans.api import AHAuthError, extract_code
from custom_components.ah_laatste_kans.const import DOMAIN, EVENT_NEW_BARGAIN

API = "custom_components.ah_laatste_kans.api.AHApi"

STORES = [
    {"id": "1868", "name": "AH", "store_type": "REGULAR", "street": "Vondellaan", "house_number": "200",
     "postal_code": "3521GZ", "city": "Utrecht"},
    {"id": "1500", "name": "AH", "store_type": "XL", "street": "Kanaalweg", "house_number": "1",
     "postal_code": "3526KL", "city": "Utrecht"},
]


def item(pid: int, title: str, discount: int, price: float, was: float, expires: str = "2026-11-09") -> dict[str, Any]:
    return {"product_id": pid, "title": title, "brand": "AH", "unit": "1 st", "category": "Zuivel",
            "discount": discount, "price": price, "was": was, "stock": 2, "expires": expires,
            "image": None, "url": f"https://www.ah.nl/producten/product/wi{pid}"}


BARGAINS = {
    "1868": [item(1, "Campina Volle yoghurt", 70, 0.59, 1.95), item(2, "AH Zalmfilet", 35, 3.89, 5.99)],
    "1500": [item(3, "AH Kokosbowl", 70, 1.77, 5.89)],
}


DETAILS = {
    1: {"image": "https://img/1.png", "diet": "vega", "nutri": "C", "category": "Zuivel", "subcategory": "Yoghurt",
        "price": 1.95, "description": "• Romig",
        "bonus": {"start": "2026-11-02", "end": "2026-11-08", "label": "2e halve prijs", "infinite": False}},
}


def promo(pid: str, title: str, label: str, start: str, end: str, ids: list[int]) -> dict[str, Any]:
    return {"id": pid, "title": title, "label": label, "category": "Vis", "start": start, "end": end,
            "store_only": False, "product_ids": ids, "image": f"https://img/{pid}.png", "image_large": None,
            "products": [{"id": i, "title": f"Product {i}", "brand": "AH", "unit": "1 st", "price": 2.0 + i, "was": None} for i in ids]}


FOLDER = {
    "2026-11-02": [promo("p1", "Campina yoghurt", "2e halve prijs", "2026-11-02", "2026-11-08", [1])],
    "2026-11-09": [promo("p2", "Alle AH Zalmfilet", "25% korting", "2026-11-09", "2026-11-15", [2, 77])],
}


def tokens() -> dict[str, Any]:
    return {"access_token": "acc", "refresh_token": "ref", "member_id": "42", "expires_at": 9999999999}


@pytest.fixture
def mock_api():
    async def bargains(self, store_id):
        return [dict(i) for i in BARGAINS[store_id]]

    with (
        patch(f"{API}.exchange_code", AsyncMock(return_value=tokens())),
        patch(f"{API}.search_stores", AsyncMock(return_value=STORES)),
        patch(f"{API}.bargains", bargains),
        patch(f"{API}.product_details", AsyncMock(return_value=DETAILS)),
        patch(f"{API}.bonus_periods", AsyncMock(return_value=[{"start": "2026-11-02", "end": "2026-11-08", "next_visible": "2026-11-06"}])),
        patch(f"{API}.bonus_folder", AsyncMock(side_effect=lambda start, end: [dict(p) for p in FOLDER.get(start, [])])),
        patch(f"{API}.tokens", tokens()),
    ):
        yield


def make_entry(stores=STORES, keywords: str = "") -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="AH Laatste Kans (3521GZ)",
        unique_id="NL_42",
        data={"country": "NL", "tokens": tokens()},
        options={"postcode": "3521GZ", "stores": {s["id"]: s for s in stores}, "scan_interval": 30, "keywords": keywords},
    )


# ---------- login code parsing ----------

@pytest.mark.parametrize(
    "text,expected",
    [
        ("appie://login-exit?code=abc123DEF456", "abc123DEF456"),
        ("Failed to launch 'appie://login-exit?code=abc123DEF456&state=x' because the scheme does not have a registered handler.", "abc123DEF456"),
        ("  abc123DEF456  ", "abc123DEF456"),
        ("hallo", None),
        ("", None),
    ],
)
def test_extract_code(text, expected):
    assert extract_code(text) == expected


# ---------- config flow ----------

async def test_full_config_flow(hass: HomeAssistant, mock_api) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"country": "NL"})
    assert result["step_id"] == "login"
    assert "login.ah.nl/login?client_id=appie-ios" in result["description_placeholders"]["login_url"]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "nope"})
    assert result["errors"] == {"base": "invalid_code"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": "appie://login-exit?code=abcdefgh1234"}
    )
    assert result["step_id"] == "postcode"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"postcode": "3521 gz", "store_count": 5})
    assert result["step_id"] == "stores"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"stores": ["1868"]})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "AH Laatste Kans (3521GZ)"
    assert result["data"]["tokens"]["refresh_token"] == "ref"
    assert list(result["options"]["stores"]) == ["1868"]
    assert hass.states.get("sensor.ah_vondellaan_200_utrecht_laatste_kans").state == "2"


async def test_login_refused(hass: HomeAssistant) -> None:
    with patch(f"{API}.exchange_code", AsyncMock(side_effect=AHAuthError("x"))):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"country": "NL"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "abcdefgh1234"})
    assert result["errors"] == {"base": "auth_failed"}


async def test_no_stores(hass: HomeAssistant, mock_api) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"country": "NL"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "abcdefgh1234"})
    with patch(f"{API}.search_stores", AsyncMock(return_value=[])):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"postcode": "9999ZZ", "store_count": 5})
    assert result["errors"] == {"base": "no_stores"}


# ---------- sensors ----------

async def test_sensors(hass: HomeAssistant, mock_api) -> None:
    entry = make_entry(keywords="zalm, kokos")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    store = hass.states.get("sensor.ah_vondellaan_200_utrecht_laatste_kans")
    assert store.state == "2"
    attrs = store.attributes
    assert attrs["integration"] == DOMAIN
    assert attrs["store"] == "AH Vondellaan 200, Utrecht"
    assert attrs["best_discount"] == 70
    assert attrs["items"][0]["title"] == "Campina Volle yoghurt"
    assert attrs["items"][0]["image"] == "https://img/1.png"

    assert hass.states.get("sensor.ah_kanaalweg_1_utrecht_laatste_kans").state == "1"
    total = hass.states.get("sensor.ah_laatste_kans_laatste_kans_total")
    assert total.state == "3"
    assert len(total.attributes["top"]) == 3
    watch = hass.states.get("sensor.ah_laatste_kans_laatste_kans_watchlist")
    assert watch.state == "2"
    assert {m["title"] for m in watch.attributes["matches"]} == {"AH Zalmfilet", "AH Kokosbowl"}

    # The big lists are kept out of the recorder (they can be more than 16 KB).
    assert {"items", "categories"} <= set(store.state_info["unrecorded_attributes"])
    assert "matches" in watch.state_info["unrecorded_attributes"]
    ent = er.async_get(hass)
    reg = ent.async_get("sensor.ah_vondellaan_200_utrecht_laatste_kans")
    assert reg is not None and reg.config_entry_id == entry.entry_id


async def test_new_bargain_event(hass: HomeAssistant, mock_api) -> None:
    entry = make_entry(keywords="brie")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    events = async_capture_events(hass, EVENT_NEW_BARGAIN)

    BARGAINS["1868"].append(item(9, "Président Brie", 50, 1.50, 2.99))
    try:
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    finally:
        BARGAINS["1868"].pop()

    assert len(events) == 1
    data = events[0].data
    assert data["title"] == "Président Brie"
    assert data["store"] == "AH Vondellaan 200, Utrecht"
    assert data["watched"] is True and data["matched_keywords"] == ["brie"]


async def test_existing_watch_match_fires_once(hass: HomeAssistant, mock_api) -> None:
    """A product already on the shelf fires once for the watchlist, not again on a refresh or restart."""
    events = async_capture_events(hass, EVENT_NEW_BARGAIN)
    entry = make_entry(keywords="zalm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # Only the watchlist match; the other products on the shelf stay quiet after a start.
    assert [e.data["title"] for e in events] == ["AH Zalmfilet"]
    assert events[0].data["watched"] is True and events[0].data["matched_keywords"] == ["zalm"]

    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 1

    # Let the list reach the disk, then restart the integration.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(events) == 1


# ---------- options: stores on/off ----------

async def test_options_switch_store_off(hass: HomeAssistant, mock_api) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    devices = dr.async_get(hass)
    assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 3  # 2 stores + hub

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "stores"})
    assert result["step_id"] == "stores"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"stores": ["1500"]})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert list(entry.options["stores"]) == ["1500"]
    assert hass.states.get("sensor.ah_vondellaan_200_utrecht_laatste_kans") is None
    assert hass.states.get("sensor.ah_kanaalweg_1_utrecht_laatste_kans").state == "1"
    assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 2


async def test_options_search_other_postcode(hass: HomeAssistant, mock_api) -> None:
    entry = make_entry(stores=STORES[:1])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "search"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"postcode": "3526KL", "store_count": 5})
    assert result["step_id"] == "stores"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"stores": ["1868", "1500"]})
    await hass.async_block_till_done()
    assert set(entry.options["stores"]) == {"1868", "1500"}
    assert entry.options["postcode"] == "3526KL"
    assert hass.states.get("sensor.ah_kanaalweg_1_utrecht_laatste_kans").state == "1"


async def test_options_settings(hass: HomeAssistant, mock_api) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"scan_interval": 60, "keywords": "yoghurt"})
    await hass.async_block_till_done()
    assert entry.options["scan_interval"] == 60
    assert entry.runtime_data.update_interval == timedelta(minutes=60)
    assert hass.states.get("sensor.ah_laatste_kans_laatste_kans_watchlist").state == "1"
    store = "sensor.ah_vondellaan_200_utrecht_laatste_kans"
    assert hass.states.get(store).attributes["todo_list"] is None

    # The todo list for the card's cart button; it can be emptied again.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 60, "todo_list": "todo.boodschappen"}
    )
    await hass.async_block_till_done()
    assert entry.options["todo_list"] == "todo.boodschappen"
    assert hass.states.get(store).attributes["todo_list"] == "todo.boodschappen"

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"scan_interval": 60})
    await hass.async_block_till_done()
    assert hass.states.get(store).attributes["todo_list"] is None
    # An emptied watchlist stays empty (the frontend leaves an empty field out of the input).
    assert entry.options["keywords"] == ""
    assert hass.states.get("sensor.ah_laatste_kans_laatste_kans_watchlist").state == "0"


# ---------- token refresh does not reload; auth failure starts reauth ----------

async def test_token_update_does_not_reload(hass: HomeAssistant, mock_api) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    hass.config_entries.async_update_entry(entry, data={**entry.data, "tokens": {**tokens(), "access_token": "new"}})
    await hass.async_block_till_done()
    assert entry.runtime_data is coordinator
    assert entry.state is ConfigEntryState.LOADED


async def test_auth_failure_starts_reauth(hass: HomeAssistant, mock_api) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    with patch(f"{API}.bargains", AsyncMock(side_effect=AHAuthError("redacted"))):
        # One or two refusals (e.g. maintenance at night): just try again later, no new login yet.
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert not hass.config_entries.flow.async_progress()
        await hass.config_entries.async_reload(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        # The third refusal in a row: log in again.
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == config_entries.SOURCE_REAUTH for f in flows)

    flow = next(f for f in flows if f["context"]["source"] == config_entries.SOURCE_REAUTH)
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "abcdefgh1234"})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED


async def test_one_store_failing_keeps_others(hass: HomeAssistant, mock_api) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    async def flaky(self, store_id):
        if store_id == "1500":
            raise AHAuthError("redacted")
        return [dict(i) for i in BARGAINS[store_id]]

    with patch(f"{API}.bargains", flaky):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    st = hass.states.get("sensor.ah_kanaalweg_1_utrecht_laatste_kans")
    assert st.state == "1"  # last known list
    assert st.attributes["error"]
    assert hass.states.get("sensor.ah_vondellaan_200_utrecht_laatste_kans").state == "2"


# ---------- store choice (select entity) ----------

SELECT = "select.ah_laatste_kans_laatste_kans_store"


async def test_store_select_follows_options(hass: HomeAssistant, mock_api) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get(SELECT)
    assert state.state == "Alle winkels"
    assert state.attributes["options"] == ["Alle winkels", "AH Vondellaan 200, Utrecht", "AH Kanaalweg 1, Utrecht"]

    await hass.services.async_call(
        "select", "select_option", {"entity_id": SELECT, "option": "AH Kanaalweg 1, Utrecht"}, blocking=True
    )
    assert hass.states.get(SELECT).state == "AH Kanaalweg 1, Utrecht"

    # The choice survives a reload.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SELECT).state == "AH Kanaalweg 1, Utrecht"

    # Switching that store off removes it from the list and falls back to all stores.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "stores"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"stores": ["1868"]})
    await hass.async_block_till_done()
    state = hass.states.get(SELECT)
    assert state.attributes["options"] == ["Alle winkels", "AH Vondellaan 200, Utrecht"]
    assert state.state == "Alle winkels"


# ---------- one login for every hub ----------

def second_entry(token_overrides: dict[str, Any] | None = None) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="AH Laatste Kans (1082SG)",
        data={"country": "NL", "tokens": {**tokens(), **(token_overrides or {})}},
        options={"postcode": "1082SG", "stores": {"1500": STORES[1]}, "scan_interval": 30, "keywords": ""},
    )


async def test_new_hub_skips_login(hass: HomeAssistant, mock_api) -> None:
    first = make_entry(stores=STORES[:1])
    first.add_to_hass(hass)
    assert await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"country": "NL"})
    assert result["step_id"] == "postcode"  # already logged in: no code needed
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"postcode": "1082SG", "store_count": 5})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"stores": ["1500"]})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY

    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 2 and all(e.state is ConfigEntryState.LOADED for e in entries)
    assert entries[0].runtime_data.api is entries[1].runtime_data.api  # one shared login


async def test_refreshed_tokens_saved_in_every_hub(hass: HomeAssistant, mock_api) -> None:
    first = make_entry()
    first.add_to_hass(hass)
    second = second_entry({"access_token": "newer", "expires_at": 99999999999})
    second.add_to_hass(hass)
    await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    api = first.runtime_data.api
    assert api is second.runtime_data.api
    assert api._tokens["access_token"] == "newer"  # the most recent login of the hubs wins

    api._token_callback({"access_token": "fresh", "refresh_token": "r9", "expires_at": 1})
    await hass.async_block_till_done()
    assert first.data["tokens"]["refresh_token"] == "r9"
    assert second.data["tokens"]["refresh_token"] == "r9"
    assert first.state is ConfigEntryState.LOADED  # a token update does not reload


async def test_logging_in_again_fixes_every_hub(hass: HomeAssistant, mock_api) -> None:
    first = make_entry()
    first.add_to_hass(hass)
    second = second_entry({"refresh_token": "old"})
    second.add_to_hass(hass)
    with patch(f"{API}.bargains", AsyncMock(side_effect=AHAuthError("redacted"))):
        await hass.config_entries.async_setup(first.entry_id)
        await hass.async_block_till_done()
        for _ in range(2):
            for entry in (first, second):
                await hass.config_entries.async_reload(entry.entry_id)
                await hass.async_block_till_done()
    reauths = [f for f in hass.config_entries.flow.async_progress() if f["context"]["source"] == config_entries.SOURCE_REAUTH]
    assert {f["context"]["entry_id"] for f in reauths} == {first.entry_id, second.entry_id}

    flow = next(f for f in reauths if f["context"]["entry_id"] == first.entry_id)
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"code": "abcdefgh1234"})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reauth_successful"
    # One login: both hubs have it, both work again, and the other login request is gone.
    assert first.data["tokens"]["refresh_token"] == "ref" == second.data["tokens"]["refresh_token"]
    assert first.state is ConfigEntryState.LOADED and second.state is ConfigEntryState.LOADED
    assert not [f for f in hass.config_entries.flow.async_progress() if f["context"]["source"] == config_entries.SOURCE_REAUTH]


# ---------- product details, bonus history and cycle ----------

async def test_product_details_on_items_and_websocket(hass: HomeAssistant, mock_api, hass_ws_client) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    with patch("custom_components.ah_laatste_kans.products.dt_util.now", return_value=dt_util.as_local(dt_util.parse_datetime("2026-11-05T12:00:00+01:00"))):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        attrs = hass.states.get("sensor.ah_vondellaan_200_utrecht_laatste_kans").attributes
        first = next(i for i in attrs["items"] if i["product_id"] == 1)
        assert first["diet"] == "vega" and first["nutri"] == "C" and first["bonus"] == "2e halve prijs"

        client = await hass_ws_client(hass)
        await client.send_json({"id": 1, "type": "ah_laatste_kans/product", "product_id": 1, "store_id": "1868"})
        msg = await client.receive_json()
    assert msg["success"], msg
    info = msg["result"]
    assert info["details"]["description"] == "• Romig"
    assert info["bonus"]["status"] == "learning" and info["bonus"]["count"] == 1
    assert info["bonus"]["current"]["label"] == "2e halve prijs"
    assert info["kans_30d"] == 1

    await client.send_json({"id": 2, "type": "ah_laatste_kans/product", "product_id": 999})
    msg = await client.receive_json()
    assert not msg["success"] and msg["error"]["code"] == "not_found"


async def test_bonus_folder_next_week(hass: HomeAssistant, mock_api, hass_ws_client) -> None:
    events = async_capture_events(hass, "ah_laatste_kans_bonus_match")
    entry = make_entry(keywords="zalm, kaas")
    entry.add_to_hass(hass)
    with patch("custom_components.ah_laatste_kans.products.dt_util.now", return_value=dt_util.as_local(dt_util.parse_datetime("2026-11-05T12:00:00+01:00"))):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        # Next week's folder has salmon: sensor and one event.
        state = hass.states.get("sensor.ah_laatste_kans_bonus_watchlist_next_week")
        assert state.state == "1"
        assert state.attributes["next_week"][0]["label"] == "25% korting"
        assert len(events) == 1 and events[0].data["matched_keywords"] == ["zalm"] and events[0].data["start"] == "2026-11-09"

        attrs = hass.states.get("sensor.ah_vondellaan_200_utrecht_laatste_kans").attributes
        salmon = next(i for i in attrs["items"] if i["product_id"] == 2)
        assert salmon["bonus"] is None and salmon["bonus_next"] == "2026-11-09"

        client = await hass_ws_client(hass)
        await client.send_json({"id": 1, "type": "ah_laatste_kans/product", "product_id": 2, "store_id": "1868"})
        info = (await client.receive_json())["result"]
        assert info["bonus_next"]["label"] == "25% korting" and info["folder_since"] == "2026-11-02"

        # A next update does not report the same promotion again.
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert len(events) == 1


def test_folder_periods_feed_the_cycle(hass: HomeAssistant) -> None:
    from datetime import date
    from custom_components.ah_laatste_kans.products import ProductTracker, bonus_cycle

    t = ProductTracker(hass, "NL")
    t.products = {"5": {"bonus": [{"start": "2026-08-31", "end": "2026-09-06", "label": "Bonus"}]}}
    t.folder = {
        "segments": {
            "a": {"title": "X", "label": "2e gratis", "category": None, "start": "2026-07-06", "end": "2026-07-12", "store_only": False},
            "b": {"title": "X", "label": "1+1", "category": None, "start": "2026-08-03", "end": "2026-08-09", "store_only": False},
            "long": {"title": "Kerst", "label": "Feestfavoriet", "category": None, "start": "2026-10-01", "end": "2026-12-27", "store_only": False},
        },
        "products": {"5": ["a", "b", "long"]},
    }
    periods = t.bonus_periods_of(5)
    assert len(periods) == 3  # the 12-week promotion does not count for the cycle
    c = bonus_cycle(periods, date(2026, 9, 10))
    assert c["status"] == "predicted" and c["next_start"] == "2026-09-28"
    now, nxt = t.bonus_status(5, date(2026, 11, 1))
    assert now["label"] == "Feestfavoriet" and nxt is None


async def test_bonus_card_data(hass: HomeAssistant, mock_api, hass_ws_client) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    with patch("custom_components.ah_laatste_kans.products.dt_util.now", return_value=dt_util.as_local(dt_util.parse_datetime("2026-11-05T12:00:00+01:00"))):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    state = hass.states.get("sensor.ah_laatste_kans_bonus_folder")
    assert state.state == "1" and state.attributes["bonus_folder"] is True
    assert [w["current"] for w in state.attributes["weeks"]] == [True, False]

    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "ah_laatste_kans/bonus"})
    view = (await client.receive_json())["result"]
    assert [p["id"] for p in view["promotions"]] == ["p1", "p2"]
    salmon = view["promotions"][1]
    assert salmon["count"] == 2 and salmon["price"] == 4.0 and salmon["url"].endswith("/bonus/groep/p2")
    assert view["promotions"][0]["url"].endswith("/producten/product/wi1")  # one product: straight to it

    with patch(f"{API}.bonus_product_images", AsyncMock(return_value={2: "https://img/p2-2.png"})):
        await client.send_json({"id": 2, "type": "ah_laatste_kans/bonus_products", "promotion_id": "p2"})
        res = await client.receive_json()
    assert res["result"]["images"] == {"2": "https://img/p2-2.png"}
