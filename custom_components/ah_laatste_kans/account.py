"""One AH login for every hub of the same country.

All hubs (config entries) of a country share one API client and so one set of tokens:
- a token refresh by one hub is saved in every hub, so their logins never drift apart;
- a new hub can skip the login step;
- logging in again for one hub fixes all of them.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AHApi
from .const import CONF_COUNTRY, CONF_TOKENS, DOMAIN


def country_entries(hass: HomeAssistant, country: str) -> list[ConfigEntry]:
    return [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get(CONF_COUNTRY) == country]


def _expires(tokens: dict[str, Any] | None) -> float:
    return float((tokens or {}).get("expires_at") or 0)


def best_tokens(hass: HomeAssistant, country: str) -> dict[str, Any] | None:
    """The most recent login among the hubs of this country (the one that expires last)."""
    candidates = [e.data.get(CONF_TOKENS) for e in country_entries(hass, country)]
    candidates = [t for t in candidates if t and t.get("refresh_token")]
    return max(candidates, key=_expires, default=None)


def has_login(hass: HomeAssistant, country: str) -> bool:
    return best_tokens(hass, country) is not None


@callback
def save_tokens(hass: HomeAssistant, country: str, tokens: dict[str, Any]) -> None:
    """Store the (refreshed) tokens in every hub of this country."""
    for entry in country_entries(hass, country):
        if entry.data.get(CONF_TOKENS) != tokens:
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_TOKENS: dict(tokens)})


def shared_api(hass: HomeAssistant, country: str, tokens: dict[str, Any] | None = None) -> AHApi:
    """The one API client of this country. `tokens` (e.g. of a hub that just logged in) wins when newer."""
    apis: dict[str, AHApi] = hass.data.setdefault(DOMAIN, {}).setdefault("apis", {})
    api = apis.get(country)
    if api is None:
        api = AHApi(
            async_get_clientsession(hass),
            country,
            best_tokens(hass, country),
            lambda new: save_tokens(hass, country, new),
        )
        apis[country] = api
    if tokens and tokens.get("refresh_token") and _expires(tokens) > _expires(api._tokens):
        api.set_tokens(tokens)
    return api


@callback
def async_new_login(
    hass: HomeAssistant, country: str, tokens: dict[str, Any], current_flow: str | None = None
) -> None:
    """After logging in again: give every hub the new login, close their other login requests, reload them."""
    apis: dict[str, AHApi] = hass.data.setdefault(DOMAIN, {}).setdefault("apis", {})
    if country in apis:
        apis[country].set_tokens(tokens)
    save_tokens(hass, country, tokens)
    entries = country_entries(hass, country)
    ids = {e.entry_id for e in entries}
    for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        context = flow.get("context") or {}
        if flow["flow_id"] != current_flow and context.get("source") == SOURCE_REAUTH and context.get("entry_id") in ids:
            hass.config_entries.flow.async_abort(flow["flow_id"])
    for entry in entries:
        if entry.disabled_by is None:
            hass.config_entries.async_schedule_reload(entry.entry_id)
