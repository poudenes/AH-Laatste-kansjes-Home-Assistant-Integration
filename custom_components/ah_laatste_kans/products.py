"""Product details and history, shared by every hub of a country.

- details from AH (picture, vega/vegan, Nutri-Score, description), refreshed a few times a day;
- the bonus periods AH announced for the product, to learn its bonus cycle;
- on which days the product had a Laatste Kans sticker, per store.

A product stays followed for a year after its last Laatste Kans sticker, so its next bonus is seen too.
Saved in .storage, so a restart keeps the history.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import logging
from statistics import median
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import AHApi, AHError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

DETAILS_EVERY = timedelta(hours=8)  # how often the bonus status of a product is checked
FOLLOW_DAYS = 365                   # keep following a product this long after its last sticker
KANS_DAYS = 60                      # keep the sticker days this long
BONUS_PERIODS_KEPT = 20
PERIODS_FOR_CYCLE = 3               # bonus periods needed before the next one is predicted


def _day(text: str | None) -> date | None:
    try:
        return date.fromisoformat(str(text)[:10])
    except (TypeError, ValueError):
        return None


def merge_periods(periods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Real bonus periods, oldest first; back-to-back weeks count as one period."""
    result: list[dict[str, Any]] = []
    for p in sorted((p for p in periods if _day(p.get("start")) and _day(p.get("end"))), key=lambda p: p["start"]):
        if result and _day(p["start"]) <= _day(result[-1]["end"]) + timedelta(days=1):
            if p["end"] > result[-1]["end"]:
                result[-1] = {**result[-1], "end": p["end"]}
            continue
        result.append(dict(p))
    return result


def bonus_cycle(periods: list[dict[str, Any]], today: date) -> dict[str, Any]:
    """What we know about the bonus rhythm of a product, and when the next bonus is expected."""
    merged = merge_periods(periods)
    current = next((p for p in merged if _day(p["start"]) <= today <= _day(p["end"])), None)
    info: dict[str, Any] = {
        "periods": merged,
        "count": len(merged),
        "needed": PERIODS_FOR_CYCLE,
        "current": current,
        "last": next((p for p in reversed(merged) if _day(p["end"]) < today), None),
    }
    if len(merged) < PERIODS_FOR_CYCLE:
        info["status"] = "learning"
        return info
    starts = [_day(p["start"]) for p in merged]
    gaps = [(b - a).days for a, b in zip(starts, starts[1:])]
    every = round(median(gaps))
    length = round(median((_day(p["end"]) - _day(p["start"])).days + 1 for p in merged))
    nxt = starts[-1] + timedelta(days=every)
    while nxt <= today and not (current and nxt <= _day(current["end"])):
        nxt += timedelta(days=every)
    if current:  # in the bonus right now: the next one after this one
        while nxt <= _day(current["end"]):
            nxt += timedelta(days=every)
    info.update(
        status="predicted",
        every_days=every,
        min_days=min(gaps),
        max_days=max(gaps),
        regular=max(gaps) - min(gaps) <= max(7, every * 0.3),
        next_start=nxt.isoformat(),
        next_end=(nxt + timedelta(days=length - 1)).isoformat(),
    )
    return info


class ProductTracker:
    """Details and history of the Laatste Kans products of one country."""

    def __init__(self, hass: HomeAssistant, country: str) -> None:
        self.hass = hass
        self.country = country
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.products_{country.lower()}")
        self.products: dict[str, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        if self.products is None:
            data = await self._store.async_load() or {}
            self.products = data.get("products") or {}

    def _save(self) -> None:
        self._store.async_delay_save(lambda: {"products": self.products}, 10)

    async def async_update(self, api: AHApi, data_stores: dict[str, dict[str, Any]]) -> None:
        """Note today's stickers, refresh the details that are due, and put them on the items."""
        async with self._lock:
            await self.async_load()
            assert self.products is not None
            now = dt_util.utcnow()
            today = dt_util.now().date()
            for store_id, store in data_stores.items():
                if store.get("error"):
                    continue
                for item in store["items"]:
                    if not item["product_id"]:
                        continue
                    p = self.products.setdefault(str(item["product_id"]), {"first_seen": today.isoformat()})
                    p["title"] = item["title"]
                    p["last_kans"] = today.isoformat()
                    days = p.setdefault("kans", {}).setdefault(store_id, [])
                    if today.isoformat() not in days:
                        days.append(today.isoformat())
            self._prune(today)
            due = [
                int(pid) for pid, p in self.products.items()
                if not p.get("checked") or now - datetime.fromisoformat(p["checked"]) >= DETAILS_EVERY
            ]
            if due:
                try:
                    details = await api.product_details(due)
                except AHError as err:  # details are a nice-to-have
                    _LOGGER.debug("Productinfo ophalen mislukt: %s", err)
                    details = {}
                for pid, d in details.items():
                    self._apply(str(pid), d, now)
                if details:
                    # Products AH did not return: try again later, not at every update.
                    for pid in due:
                        if pid not in details:
                            self.products[str(pid)]["checked"] = now.isoformat()
            self._save()
            for store in data_stores.values():
                for item in store["items"]:
                    item.update(self.item_extras(item["product_id"]))

    def _apply(self, pid: str, d: dict[str, Any], now: datetime) -> None:
        assert self.products is not None
        p = self.products.setdefault(pid, {})
        p["checked"] = now.isoformat()
        p["details"] = {k: v for k, v in d.items() if k != "bonus"}
        bonus = d.get("bonus")
        p["bonus_now"] = bonus
        if bonus and bonus.get("end"):
            periods = p.setdefault("bonus", [])
            same = next((x for x in periods if x["start"] == bonus["start"]), None)
            if same:
                same.update(end=bonus["end"], label=bonus["label"])
            else:
                periods.append({"start": bonus["start"], "end": bonus["end"], "label": bonus["label"]})
                periods.sort(key=lambda x: x["start"])
                del periods[:-BONUS_PERIODS_KEPT]

    def _prune(self, today: date) -> None:
        assert self.products is not None
        oldest = (today - timedelta(days=KANS_DAYS)).isoformat()
        for pid in list(self.products):
            p = self.products[pid]
            for sid in list(p.get("kans", {})):
                p["kans"][sid] = [d for d in p["kans"][sid] if d >= oldest]
                if not p["kans"][sid]:
                    del p["kans"][sid]
            last = _day(p.get("last_kans"))
            if last is None or (today - last).days > FOLLOW_DAYS:
                del self.products[pid]

    def item_extras(self, product_id: int) -> dict[str, Any]:
        """The small extras that go on every item of a store sensor."""
        p = (self.products or {}).get(str(product_id)) or {}
        d = p.get("details") or {}
        bonus = p.get("bonus_now")
        return {
            "image": d.get("image"),
            "diet": d.get("diet"),
            "nutri": d.get("nutri"),
            "bonus": bonus.get("label") if bonus else None,
        }

    def describe(self, product_id: int, store_id: str | None = None) -> dict[str, Any] | None:
        """Everything the card shows in the product overview."""
        p = (self.products or {}).get(str(product_id))
        if p is None:
            return None
        today = dt_util.now().date()
        since = (today - timedelta(days=29)).isoformat()
        kans = p.get("kans") or {}
        all_days = sorted({d for days in kans.values() for d in days})
        store_days = sorted(kans.get(str(store_id), [])) if store_id else all_days
        return {
            "product_id": product_id,
            "title": p.get("title"),
            "details": p.get("details") or {},
            "bonus_now": p.get("bonus_now"),
            "bonus": bonus_cycle(p.get("bonus") or [], today),
            "first_seen": p.get("first_seen"),
            "checked": p.get("checked"),
            "kans_30d": len([d for d in store_days if d >= since]),
            "kans_30d_all": len([d for d in all_days if d >= since]),
            "kans_last": store_days[-1] if store_days else None,
            "kans_stores": len(kans),
        }


def get_tracker(hass: HomeAssistant, country: str) -> ProductTracker:
    trackers: dict[str, ProductTracker] = hass.data.setdefault(DOMAIN, {}).setdefault("trackers", {})
    if country not in trackers:
        trackers[country] = ProductTracker(hass, country)
    return trackers[country]
