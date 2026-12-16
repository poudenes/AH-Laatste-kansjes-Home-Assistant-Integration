"""Fetches the Laatste Kans products of the selected stores."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AHApi, AHAuthError, AHConnectionError, AHError, store_label
from .products import get_tracker
from .const import (
    CONF_COUNTRY,
    CONF_KEYWORDS,
    CONF_SCAN_INTERVAL,
    CONF_STORES,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_BONUS_MATCH,
    EVENT_NEW_BARGAIN,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

# AH must refuse the login this many updates in a row before HA asks to log in again;
# a single refusal (e.g. during maintenance at night) is not enough.
AUTH_FAILURES_BEFORE_REAUTH = 3

type AHConfigEntry = ConfigEntry[AHCoordinator]


def parse_keywords(text: str | None) -> list[str]:
    """'zalm, Ben & Jerry, kaas' -> ['zalm', 'Ben & Jerry', 'kaas']."""
    return [k.strip() for k in (text or "").replace("\n", ",").split(",") if k.strip()]


def notified_store_key(entry_id: str) -> str:
    return f"{DOMAIN}.{entry_id}.notified"


def item_key(store_id: str, item: dict[str, Any]) -> str:
    """Identifies one sticker batch, to know which products are new."""
    return f"{store_id}|{item['product_id']}|{item['expires']}|{item['discount']}"


class AHCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """One coordinator per config entry: all selected stores in one go."""

    config_entry: AHConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AHConfigEntry, api: AHApi) -> None:
        minutes = max(MIN_SCAN_INTERVAL, int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
        )
        self.api = api
        # Options as they were at setup: a change means "reload", a token update does not.
        self.options_snapshot = dict(entry.options)
        # Product details and history, shared with the other hubs of this country.
        self.tracker = get_tracker(hass, entry.data.get(CONF_COUNTRY, "NL"))
        self._seen: set[str] | None = None
        # Watchlist matches that already fired an event; kept on disk so a restart does not notify again.
        self._notified_store: Store[list[str]] = Store(hass, 1, notified_store_key(entry.entry_id))
        self._notified: set[str] | None = None

    @property
    def _auth_failures(self) -> dict[str, int]:
        """Refusals in a row per entry; kept in hass.data so a setup retry does not start counting again."""
        return self.hass.data.setdefault(DOMAIN, {}).setdefault("auth_failures", {})

    @property
    def stores(self) -> dict[str, dict[str, str]]:
        return dict(self.config_entry.options.get(CONF_STORES, {}))

    @property
    def keywords(self) -> list[str]:
        return parse_keywords(self.config_entry.options.get(CONF_KEYWORDS))

    async def _async_update_data(self) -> dict[str, Any]:
        if self._notified is None:
            self._notified = set(await self._notified_store.async_load() or [])
        stores = self.stores
        semaphore = asyncio.Semaphore(3)  # at most 3 stores at the same time: be nice to AH

        async def fetch(store_id: str) -> tuple[str, list[dict[str, Any]] | None, AHError | None]:
            async with semaphore:
                try:
                    return store_id, await self.api.bargains(store_id), None
                except AHError as err:
                    return store_id, None, err

        results = await asyncio.gather(*(fetch(sid) for sid in stores))
        errors = [err for _, items, err in results if err is not None]
        if stores and len(errors) == len(stores):
            if any(isinstance(e, AHAuthError) for e in errors):
                count = self._auth_failures.get(self.config_entry.entry_id, 0) + 1
                self._auth_failures[self.config_entry.entry_id] = count
                if count >= AUTH_FAILURES_BEFORE_REAUTH:
                    self._auth_failures.pop(self.config_entry.entry_id, None)
                    raise ConfigEntryAuthFailed("AH wil dat je opnieuw inlogt")
                _LOGGER.warning(
                    "AH weigert de login (%s van %s keer, daarna opnieuw inloggen): %s",
                    count, AUTH_FAILURES_BEFORE_REAUTH, errors[0],
                )
            raise UpdateFailed(f"Geen enkele winkel kon worden opgehaald: {errors[0]}")
        self._auth_failures.pop(self.config_entry.entry_id, None)

        previous = (self.data or {}).get("stores", {})
        data_stores: dict[str, dict[str, Any]] = {}
        for store_id, items, err in results:
            if err is not None:
                _LOGGER.warning("Winkel %s ophalen mislukt: %s", store_id, err)
                # Keep the last known list, but say it is stale.
                old = previous.get(store_id, {})
                data_stores[store_id] = {"items": old.get("items", []), "error": str(err)}
            else:
                data_stores[store_id] = {"items": items or [], "error": None}

        await self.tracker.async_update(self.api, data_stores)
        self._fire_new_bargain_events(data_stores)
        bonus_watch = self.tracker.folder_matches(self.keywords, dt_util.now().date())
        self._fire_bonus_events(bonus_watch)

        return {
            "stores": data_stores,
            "updated": dt_util.utcnow().isoformat(),
            "watch": self._watch_matches(data_stores),
            "bonus_watch": bonus_watch,
        }

    def _fire_new_bargain_events(self, data_stores: dict[str, dict[str, Any]]) -> None:
        """Fire an event for every new product, and once for every watchlist match.

        After a start everything already on the shelf counts as known, so there is no flood of events,
        except watchlist matches that were never reported: those fire once (also after a restart,
        thanks to the list on disk), so a freshly saved watchlist reports what is there right now.
        """
        keys = {item_key(sid, i) for sid, s in data_stores.items() for i in s["items"]}
        first = self._seen is None
        notified = set(self._notified or ())
        keywords = [k.lower() for k in self.keywords]
        stores = self.stores
        for sid, store in data_stores.items():
            for item in store["items"]:
                key = item_key(sid, item)
                text = f"{item['title']} {item['brand']}".lower()
                hits = [k for k in keywords if k in text]
                is_new = not first and key not in self._seen
                if not is_new and not (hits and key not in notified):
                    continue
                if hits:
                    notified.add(key)
                self.hass.bus.async_fire(
                    EVENT_NEW_BARGAIN,
                    {
                        "store_id": sid,
                        "store": store_label(stores.get(sid, {"id": sid})),
                        "title": item["title"],
                        "brand": item["brand"],
                        "discount": item["discount"],
                        "price": item["price"],
                        "was": item["was"],
                        "stock": item["stock"],
                        "expires": item["expires"],
                        "image": item["image"],
                        "url": item["url"],
                        "watched": bool(hits),
                        "matched_keywords": hits,
                    },
                )
        self._seen = keys
        # Forget products that are gone, so the list on disk stays small
        # (but not those of a store that could not be fetched this time).
        failed = {sid for sid, s in data_stores.items() if s["error"]}
        notified = {k for k in notified if k in keys or k.split("|", 1)[0] in failed or k.startswith("bonus|")}
        if notified != self._notified:
            self._notified = notified
            self._notified_store.async_delay_save(lambda: sorted(notified), 1)

    def _fire_bonus_events(self, bonus_watch: dict[str, list[dict[str, Any]]]) -> None:
        """Once per promotion: a watchlist keyword is in next week's bonus folder."""
        notified = set(self._notified or ())
        for seg in bonus_watch["next"]:
            key = f"bonus|{seg['id']}"
            if key in notified:
                continue
            notified.add(key)
            self.hass.bus.async_fire(
                EVENT_BONUS_MATCH,
                {
                    "title": seg["title"],
                    "label": seg["label"],
                    "category": seg["category"],
                    "start": seg["start"],
                    "end": seg["end"],
                    "store_only": seg["store_only"],
                    "matched_keywords": seg["keywords"],
                },
            )
        # Forget promotions that are over (or no longer match), so the list stays small.
        live = {f"bonus|{s['id']}" for lst in bonus_watch.values() for s in lst}
        notified = {k for k in notified if not k.startswith("bonus|") or k in live}
        if notified != self._notified:
            self._notified = notified
            self._notified_store.async_delay_save(lambda: sorted(notified), 1)

    def _watch_matches(self, data_stores: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        keywords = [k.lower() for k in self.keywords]
        if not keywords:
            return []
        stores = self.stores
        matches = []
        for sid, store in data_stores.items():
            for item in store["items"]:
                text = f"{item['title']} {item['brand']}".lower()
                hits = [k for k in keywords if k in text]
                if hits:
                    matches.append({**item, "store_id": sid, "store": store_label(stores.get(sid, {"id": sid})), "keywords": hits})
        matches.sort(key=lambda i: -i["discount"])
        return matches
