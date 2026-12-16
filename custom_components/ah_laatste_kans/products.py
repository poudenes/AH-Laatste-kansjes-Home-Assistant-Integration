"""Product details and history, shared by every hub of a country.

- details from AH (picture, vega/vegan, Nutri-Score, description), refreshed a few times a day;
- the complete bonus folder of every week (this week and, from Friday, next week), so the bonus history
  of every product is known, also of products that never had a Laatste Kans sticker before;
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
FOLDER_EVERY = timedelta(hours=6)   # how often the bonus folder is read
FOLDER_RETRY = timedelta(minutes=15)  # after a failure
FOLDER_DAYS = 400                   # keep folder history this long
CYCLE_MAX_DAYS = 42                 # longer promotions (e.g. a 'festive favourite' for weeks) say nothing about a cycle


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
        # Bonus folder: promotions by id, and per product the ids of its promotions.
        self._folder_store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.bonus_folder_{country.lower()}")
        self.folder: dict[str, Any] | None = None
        self._folder_tried: datetime | None = None
        # This week's and next week's folder with every product and price, for the bonus card (memory only).
        self.view: dict[str, Any] = {"weeks": [], "promotions": [], "updated": None}
        self.api: AHApi | None = None
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        if self.products is None:
            data = await self._store.async_load() or {}
            self.products = data.get("products") or {}
        if self.folder is None:
            self.folder = await self._folder_store.async_load() or {}
            self.folder.setdefault("segments", {})
            self.folder.setdefault("products", {})

    # ---- bonus folder ----

    async def _update_folder(self, api: AHApi, now: datetime, today: date) -> None:
        assert self.folder is not None
        self.api = api
        checked = self.folder.get("checked")
        # After a restart the card needs the folder again, so read it then too.
        if self.view["promotions"] and checked and now - datetime.fromisoformat(checked) < FOLDER_EVERY:
            return
        if self._folder_tried and now - self._folder_tried < FOLDER_RETRY:
            return
        self._folder_tried = now
        try:
            periods = await api.bonus_periods()
            current = {(p["start"], p["end"]) for p in periods}
            weeks = set(current)
            for start, end in current:
                # The week after it: AH shows it from Friday (before that only a few promotions).
                nxt = _day(end) + timedelta(days=1)
                weeks.add((nxt.isoformat(), (nxt + timedelta(days=6)).isoformat()))
            promotions = []
            per_week: dict[tuple[str, str], int] = {}
            for start, end in sorted(weeks):
                found = await api.bonus_folder(start, end)
                per_week[(start, end)] = len(found)
                promotions += found
        except AHError as err:  # the folder is a nice-to-have: try again in a while
            _LOGGER.warning("Bonusfolder ophalen mislukt (over %s minuten opnieuw): %s", int(FOLDER_RETRY.total_seconds() // 60), err)
            return
        self._make_view(promotions, sorted(weeks), current, per_week, now)
        segments, index = self.folder["segments"], self.folder["products"]
        for promo in promotions:
            if not promo["start"] or not promo["end"]:
                continue
            segments[promo["id"]] = {k: promo[k] for k in ("title", "label", "category", "start", "end", "store_only")}
            for pid in promo["product_ids"]:
                ids = index.setdefault(str(pid), [])
                if promo["id"] not in ids:
                    ids.append(promo["id"])
        oldest = (today - timedelta(days=FOLDER_DAYS)).isoformat()
        for sid in [sid for sid, seg in segments.items() if seg["end"] < oldest]:
            del segments[sid]
        for pid in list(index):
            index[pid] = [sid for sid in index[pid] if sid in segments]
            if not index[pid]:
                del index[pid]
        self.folder["checked"] = now.isoformat()
        self.folder["weeks"] = sorted({w[0] for w in weeks} | set(self.folder.get("weeks") or []))[-60:]
        self._folder_store.async_delay_save(lambda: self.folder, 10)

    def _make_view(
        self,
        promotions: list[dict[str, Any]],
        weeks: list[tuple[str, str]],
        current: set[tuple[str, str]],
        per_week: dict[tuple[str, str], int],
        now: datetime,
    ) -> None:
        from .const import COUNTRIES

        webshop = COUNTRIES.get(self.country, COUNTRIES["NL"])["webshop"]
        seen: dict[str, dict[str, Any]] = {}
        for promo in promotions:
            if not promo["start"] or not promo["end"] or promo["id"] in seen:
                continue  # a promotion of several weeks comes back in every week
            products = promo.get("products") or []
            cheapest = min((x for x in products if x["price"] is not None), key=lambda x: x["price"], default=None)
            url = f"{webshop}/bonus/groep/{promo['id']}"
            if len(products) == 1:
                url = f"{webshop}/producten/product/wi{products[0]['id']}"
            seen[promo["id"]] = {
                **{k: promo.get(k) for k in ("id", "title", "label", "category", "start", "end", "store_only", "image", "image_large")},
                "url": url,
                "count": len(products) or len(promo["product_ids"]),
                "price": cheapest["price"] if cheapest else None,
                "was": cheapest["was"] if cheapest else None,
                # compact: [id, title, brand, unit, price, was]
                "products": [[x["id"], x["title"], x["brand"], x["unit"], x["price"], x["was"]] for x in products],
            }
        self.view = {
            "weeks": [
                {"start": start, "end": end, "current": (start, end) in current, "count": per_week.get((start, end), 0)}
                for start, end in weeks
            ],
            "promotions": list(seen.values()),
            "updated": now.isoformat(),
            "webshop": webshop,
        }

    async def async_promotion_images(self, promotion_id: str) -> dict[int, str]:
        """Pictures of the products of one promotion (asked by the bonus card)."""
        promo = next((p for p in self.view["promotions"] if p["id"] == str(promotion_id)), None)
        if promo is None or self.api is None:
            return {}
        return await self.api.bonus_product_images(promo["id"], promo["start"], promo["end"])

    def _folder_segments(self, product_id: int | str) -> list[dict[str, Any]]:
        folder = self.folder or {}
        segments = folder.get("segments") or {}
        return [
            {"id": sid, **segments[sid]}
            for sid in (folder.get("products") or {}).get(str(product_id), [])
            if sid in segments
        ]

    def bonus_periods_of(self, product_id: int | str) -> list[dict[str, Any]]:
        """Every bonus period known for a product: from the folder and from the product itself."""
        p = (self.products or {}).get(str(product_id)) or {}
        periods = [dict(x) for x in p.get("bonus") or []]
        for seg in self._folder_segments(product_id):
            length = (_day(seg["end"]) - _day(seg["start"])).days + 1
            if length <= CYCLE_MAX_DAYS:
                periods.append({"start": seg["start"], "end": seg["end"], "label": seg["label"]})
        return periods

    def bonus_status(self, product_id: int | str, today: date) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """(bonus right now, next announced bonus) of a product."""
        p = (self.products or {}).get(str(product_id)) or {}
        segs = self._folder_segments(product_id)
        current = next((s for s in segs if _day(s["start"]) <= today <= _day(s["end"])), None) or p.get("bonus_now")
        upcoming = sorted((s for s in segs if _day(s["start"]) > today), key=lambda s: s["start"])
        return current, (upcoming[0] if upcoming else None)

    def folder_matches(self, keywords: list[str], today: date) -> dict[str, list[dict[str, Any]]]:
        """Promotions of this week and of next week whose title matches a watchlist keyword."""
        result: dict[str, list[dict[str, Any]]] = {"now": [], "next": []}
        words = [k.lower() for k in keywords if k.strip()]
        if not words:
            return result
        for sid, seg in ((self.folder or {}).get("segments") or {}).items():
            start, end = _day(seg["start"]), _day(seg["end"])
            if end < today:
                continue
            hits = [k for k in words if k in seg["title"].lower()]
            if hits:
                result["next" if start > today else "now"].append({"id": sid, **seg, "keywords": hits})
        for lst in result.values():
            lst.sort(key=lambda s: (s["start"], s["title"]))
        return result

    @property
    def folder_weeks(self) -> list[str]:
        return list((self.folder or {}).get("weeks") or [])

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
            await self._update_folder(api, now, today)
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
        bonus, upcoming = self.bonus_status(product_id, dt_util.now().date())
        return {
            "image": d.get("image"),
            "diet": d.get("diet"),
            "nutri": d.get("nutri"),
            "bonus": bonus.get("label") if bonus else None,
            "bonus_next": upcoming["start"] if upcoming and not bonus else None,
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
        current, upcoming = self.bonus_status(product_id, today)
        return {
            "product_id": product_id,
            "title": p.get("title"),
            "details": p.get("details") or {},
            "bonus_now": current,
            "bonus_next": upcoming,
            "bonus": bonus_cycle(self.bonus_periods_of(product_id), today),
            "folder_since": (self.folder_weeks or [None])[0],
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
