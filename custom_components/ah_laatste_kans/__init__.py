"""AH Laatste Kans: Albert Heijn 'Laatste Kans' stickers per store in Home Assistant."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .account import shared_api
from .const import CARD_URL, CONF_COUNTRY, CONF_STORES, CONF_TOKENS, DOMAIN, VERSION
from .coordinator import AHConfigEntry, AHCoordinator, notified_store_key

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SELECT, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the Lovelace card and load it on every dashboard."""
    card = Path(__file__).parent / "frontend" / "ah-laatste-kans-card.js"
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(card), False)])
    add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")
    websocket_api.async_register_command(hass, ws_product)
    websocket_api.async_register_command(hass, ws_bonus)
    websocket_api.async_register_command(hass, ws_bonus_products)
    return True


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/product",
        vol.Required("product_id"): vol.Coerce(int),
        vol.Optional("store_id"): vol.Any(str, int, None),
    }
)
@callback
def ws_product(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Product overview for the card: details, bonus history and cycle, Laatste Kans frequency."""
    store_id = msg.get("store_id")
    for tracker in hass.data.get(DOMAIN, {}).get("trackers", {}).values():
        info = tracker.describe(msg["product_id"], None if store_id is None else str(store_id))
        if info is not None:
            connection.send_result(msg["id"], info)
            return
    connection.send_error(msg["id"], "not_found", "Product niet gevonden")


def _trackers(hass: HomeAssistant, country: str | None) -> list[Any]:
    trackers = hass.data.get(DOMAIN, {}).get("trackers", {})
    return [t for c, t in trackers.items() if country in (None, c)]


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/bonus", vol.Optional("country"): str})
@callback
def ws_bonus(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """This week's and next week's bonus folder, for the bonus card."""
    for tracker in _trackers(hass, msg.get("country")):
        if tracker.view["promotions"]:
            connection.send_result(msg["id"], {"country": tracker.country, **tracker.view})
            return
    connection.send_result(msg["id"], {"country": msg.get("country"), "weeks": [], "promotions": [], "updated": None})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/bonus_products", vol.Required("promotion_id"): str, vol.Optional("country"): str}
)
@websocket_api.async_response
async def ws_bonus_products(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Pictures of the products of one promotion."""
    for tracker in _trackers(hass, msg.get("country")):
        if any(p["id"] == msg["promotion_id"] for p in tracker.view["promotions"]):
            try:
                images = await tracker.async_promotion_images(msg["promotion_id"])
            except Exception as err:  # noqa: BLE001 - AH errors go back to the card
                connection.send_error(msg["id"], "ah_error", str(err))
                return
            connection.send_result(msg["id"], {"images": {str(k): v for k, v in images.items()}})
            return
    connection.send_error(msg["id"], "not_found", "Aanbieding niet gevonden")


async def async_setup_entry(hass: HomeAssistant, entry: AHConfigEntry) -> bool:
    """Set up one hub: its stores, with the login it shares with the other hubs of the same country."""
    # Refreshed tokens are stored right away in every hub, so a restart does not need a new login.
    api = shared_api(hass, entry.data[CONF_COUNTRY], entry.data.get(CONF_TOKENS))
    coordinator = AHCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    _remove_deselected_stores(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AHConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: AHConfigEntry) -> None:
    """Clean up the list of already reported watchlist matches."""
    await Store(hass, 1, notified_store_key(entry.entry_id)).async_remove()


async def _async_entry_updated(hass: HomeAssistant, entry: AHConfigEntry) -> None:
    """Reload when the options change (stores, interval, watchlist); not when only the tokens are refreshed."""
    coordinator: AHCoordinator | None = getattr(entry, "runtime_data", None)
    if coordinator is None or dict(entry.options) != coordinator.options_snapshot:
        await hass.config_entries.async_reload(entry.entry_id)


def _remove_deselected_stores(hass: HomeAssistant, entry: AHConfigEntry) -> None:
    """A store that was switched off disappears with its device and sensor."""
    valid = {(DOMAIN, f"{entry.entry_id}_{sid}") for sid in entry.options.get(CONF_STORES, {})}
    valid.add((DOMAIN, f"{entry.entry_id}_hub"))
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if not device.identifiers & valid:
            registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)
