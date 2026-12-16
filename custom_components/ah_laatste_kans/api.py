"""Client for the (unofficial, undocumented) API of the Albert Heijn app.

Endpoints as documented by the community project github.com/gwillem/appie-go.
AH can change or block this API at any moment.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date
import logging
import re
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import aiohttp

from .const import COUNTRIES

_LOGGER = logging.getLogger(__name__)

USER_AGENT = "Appie/9.28 (iPhone17,3; iPhone; CPU OS 26_1 like Mac OS X)"
CLIENT_VERSION = "9.28"
TIMEOUT = aiohttp.ClientTimeout(total=30)

STORES_QUERY = """
query StoresSearch($filter: StoresFilterInput) {
  storesSearch(filter: $filter, limit: %d) {
    result { id name storeType address { street houseNumber houseNumberExtra postalCode city } }
  }
}
"""

BARGAINS_QUERY = """
query BargainItems($storeId: String!) {
  bargainItems(storeId: $storeId) {
    product { id title brand salesUnitSize }
    categoryTitle
    markdown { markdownType markdownExpirationDate markdownPercentage }
    stock
    bargainPrice { priceWas priceNow }
  }
}
"""

# The bonus folder of a period: every promotion with its products.
BONUS_FOLDER_QUERY = """
query BonusFolder($start: String, $end: String) {
  bonusPromotions(input: {periodStart: $start, periodEnd: $end}) {
    id title category storeOnly promotionType periodStart periodEnd productIds
    promotionLabels { topText centerText bottomText }
    images { url width }
    products { id title brand salesUnitSize price { now { amount } was { amount } } }
  }
}
"""
# Pictures of the products of one promotion (for the overview in the bonus card).
BONUS_PRODUCTS_QUERY = """
query BonusProducts($id: String, $start: String, $end: String) {
  bonusPromotions(input: {id: $id, periodStart: $start, periodEnd: $end}) {
    id products { id imagePack { small { url } } }
  }
}
"""
# Promotions that are a real bonus (not drugstore/wine shop deals or free delivery).
FOLDER_TYPES = {"NATIONAL", "AHONLINE"}


class AHError(Exception):
    """General API error."""

    def __init__(self, message: str = "", status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class AHAuthError(AHError):
    """The login is missing, expired or refused."""


class AHConnectionError(AHError):
    """AH could not be reached."""


def extract_code(text: str) -> str | None:
    """Get the login code from what the user pasted: the full appie:// URL, a log line, or just the code."""
    text = (text or "").strip().strip("'\"")
    match = re.search(r"appie://login-exit\?[^\s'\"]+", text)
    if match:
        text = match.group(0)
    if "code=" in text:
        query = urlparse(text).query or text.split("?", 1)[-1]
        codes = parse_qs(query).get("code")
        return codes[0] if codes else None
    if re.fullmatch(r"[A-Za-z0-9._~\-]{8,}", text):
        return text
    return None


def login_url(country: str) -> str:
    """URL of AH's own login page (the user logs in there, including the 6-digit code)."""
    cfg = COUNTRIES[country]
    return (
        f"{cfg['login']}/login?client_id={cfg['client_id']}"
        "&response_type=code&redirect_uri=appie://login-exit"
    )


def _num(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", ".").strip())
    except ValueError:
        return None


def _best_image(images: list[dict[str, Any]] | None) -> str | None:
    best: tuple[int, str] | None = None
    for img in images or []:
        url = img.get("url")
        if not url:
            continue
        width = int(_num(img.get("width")) or 400)
        score = abs(width - 400)
        if best is None or score < best[0]:
            best = (score, url)
    return best[1] if best else None


def parse_store(raw: dict[str, Any]) -> dict[str, str]:
    """Turn a storesSearch result into the dict we keep in the config entry."""
    addr = raw.get("address") or {}
    number = str(addr.get("houseNumber") or "")
    if addr.get("houseNumberExtra"):
        number += f" {addr['houseNumberExtra']}"
    return {
        "id": str(raw.get("id")),
        "name": raw.get("name") or "Albert Heijn",
        "store_type": raw.get("storeType") or "",
        "street": addr.get("street") or "",
        "house_number": number,
        "postal_code": addr.get("postalCode") or "",
        "city": addr.get("city") or "",
    }


def store_label(store: dict[str, str]) -> str:
    """Human-readable name of a store, e.g. 'AH Vondellaan 200, Utrecht'."""
    street = f"{store.get('street', '')} {store.get('house_number', '')}".strip()
    city = store.get("city", "")
    if street and city:
        return f"AH {street}, {city}"
    return f"AH {street or city or store.get('name', store.get('id', ''))}"


class AHApi:
    """Async client. Keeps the tokens and refreshes them when needed."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        country: str,
        tokens: dict[str, Any] | None = None,
        token_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._session = session
        self.country = country
        self._cfg = COUNTRIES[country]
        self._tokens: dict[str, Any] = dict(tokens or {})
        self._token_callback = token_callback
        self._lock = asyncio.Lock()
        # Public data (the bonus folder) is read with an anonymous session, as the AH app does before you log in:
        # it does not depend on (or disturb) your login.
        self._anon: dict[str, Any] = {"token": None, "expires_at": 0.0}

    @property
    def tokens(self) -> dict[str, Any]:
        return dict(self._tokens)

    def set_tokens(self, tokens: dict[str, Any]) -> None:
        """Take over a login (e.g. from another hub, or after logging in again)."""
        self._tokens = dict(tokens or {})

    def _headers(self, auth: bool, bearer: str | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "x-client-name": self._cfg["client_id"],
            "x-client-version": CLIENT_VERSION,
            "x-application": self._cfg["application"],
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        elif auth and self._tokens.get("access_token"):
            headers["Authorization"] = f"Bearer {self._tokens['access_token']}"
        return headers

    async def _anon_token(self, force: bool = False) -> str:
        if force or not self._anon["token"] or time.time() >= self._anon["expires_at"]:
            data = await self._request(
                "POST", "/mobile-auth/v1/auth/token/anonymous", json={"clientId": self._cfg["client_id"]}, auth=False
            )
            if not (data or {}).get("access_token"):
                raise AHError("AH gaf geen anonieme sessie")
            self._anon = {"token": data["access_token"], "expires_at": time.time() + (_num(data.get("expires_in")) or 3600) - 60}
        return str(self._anon["token"])

    async def _public(self, method: str, path: str, **kwargs: Any) -> Any:
        """A request with the anonymous session; a refused session is renewed once."""
        token = await self._anon_token()
        try:
            return await self._request(method, path, auth=False, bearer=token, **kwargs)
        except AHError as err:
            if err.status not in (401, 403):
                raise
            return await self._request(method, path, auth=False, bearer=await self._anon_token(force=True), **kwargs)

    async def public_graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        """GraphQL for public data. Data that came back is used, even when AH reports an error for a part of it."""
        data = await self._public("POST", "/graphql", json={"query": query, "variables": variables}) or {}
        errors = data.get("errors") or []
        if errors and not data.get("data"):
            raise AHError("; ".join(str(e.get("message", "")) for e in errors) or "onbekende fout")
        if errors:
            _LOGGER.debug("AH meldde een fout bij een deel van de gegevens: %s", errors[:2])
        return data.get("data") or {}

    # ---- tokens ----

    def _store_tokens(self, data: dict[str, Any]) -> None:
        if not data.get("access_token"):
            raise AHAuthError("AH gaf geen toegangstoken terug")
        self._tokens["access_token"] = data["access_token"]
        if data.get("refresh_token"):
            self._tokens["refresh_token"] = data["refresh_token"]
        if data.get("member_id"):
            self._tokens["member_id"] = str(data["member_id"])
        expires_in = _num(data.get("expires_in")) or 3600
        self._tokens["expires_at"] = time.time() + expires_in - 60
        if self._token_callback:
            self._token_callback(self.tokens)

    async def exchange_code(self, code: str) -> dict[str, Any]:
        """Trade the one-time login code for tokens."""
        try:
            data = await self._request(
                "POST",
                "/mobile-auth/v1/auth/token",
                json={"clientId": self._cfg["client_id"], "code": code},
                auth=False,
            )
        except AHConnectionError:
            raise
        except AHError as err:
            raise AHAuthError(f"Code geweigerd: {err}") from err
        self._store_tokens(data)
        return self.tokens

    async def _refresh(self) -> None:
        refresh_token = self._tokens.get("refresh_token")
        if not refresh_token:
            raise AHAuthError("Geen refresh-token; opnieuw inloggen nodig")
        try:
            data = await self._request(
                "POST",
                "/mobile-auth/v1/auth/token/refresh",
                json={"clientId": self._cfg["client_id"], "refreshToken": refresh_token},
                auth=False,
            )
        except AHConnectionError:
            raise
        except AHError as err:
            # Only a clear "no" (400/401/403, e.g. invalid_grant) means the login is gone.
            # A server error or rate limit (5xx, 429), often at night, is temporary: try again next time.
            if err.status in (400, 401, 403):
                raise AHAuthError(f"Token verversen geweigerd: {err}") from err
            raise AHError(f"Token verversen lukt even niet: {err}", err.status) from err
        self._store_tokens(data)

    async def _ensure_token(self, force: bool = False) -> None:
        async with self._lock:
            expired = time.time() >= float(self._tokens.get("expires_at") or 0)
            if force or not self._tokens.get("access_token") or expired:
                await self._refresh()

    # ---- HTTP ----

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: list[tuple[str, str]] | None = None,
        auth: bool = True,
        retry: bool = True,
        bearer: str | None = None,
    ) -> Any:
        if auth:
            await self._ensure_token()
        url = self._cfg["api"] + path
        try:
            async with self._session.request(
                method, url, json=json, params=params, headers=self._headers(auth, bearer), timeout=TIMEOUT
            ) as resp:
                status = resp.status
                if status < 400:
                    return await resp.json(content_type=None)
                body = (await resp.text())[:300]
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise AHConnectionError(f"AH niet bereikbaar: {err}") from err

        if auth and status in (401, 403):
            if retry:
                await self._ensure_token(force=True)
                return await self._request(method, path, json=json, params=params, auth=auth, retry=False)
            raise AHAuthError(f"HTTP {status}")
        raise AHError(f"HTTP {status}: {body}", status)

    async def graphql(self, query: str, variables: dict[str, Any], retry: bool = True) -> dict[str, Any]:
        data = await self._request("POST", "/graphql", json={"query": query, "variables": variables})
        errors = (data or {}).get("errors") or []
        if errors:
            msg = "; ".join(str(e.get("message", "")) for e in errors) or "onbekende fout"
            low = msg.lower()
            # AH hides the reason ("Subgraph errors redacted"). It can mean "not logged in", but also that
            # a backend is down. So: get a fresh token and try once more. Still an error with a token AH just
            # gave us? Then it is not the login, but a hiccup at AH.
            if "redacted" in low or "unauthor" in low or "authent" in low or "forbidden" in low:
                if retry:
                    await self._ensure_token(force=True)  # raises AHAuthError if AH refuses the login
                    return await self.graphql(query, variables, retry=False)
                raise AHError(f"AH gaf een fout terug (login is wel geldig): {msg}")
            raise AHError(msg)
        return (data or {}).get("data") or {}

    # ---- endpoints ----

    async def search_stores(self, postcode: str, limit: int) -> list[dict[str, str]]:
        limit = max(1, min(int(limit), 25))
        pc = postcode.replace(" ", "").upper()
        data = await self.graphql(STORES_QUERY % limit, {"filter": {"postalCode": pc}})
        results = ((data.get("storesSearch") or {}).get("result")) or []
        return [parse_store(r) for r in results if r.get("id") is not None]

    async def bargains(self, store_id: str) -> list[dict[str, Any]]:
        data = await self.graphql(BARGAINS_QUERY, {"storeId": str(store_id)})
        items: list[dict[str, Any]] = []
        for raw in data.get("bargainItems") or []:
            product = raw.get("product") or {}
            markdown = raw.get("markdown") or {}
            price = raw.get("bargainPrice") or {}
            now, was = _num(price.get("priceNow")), _num(price.get("priceWas"))
            pid = int(_num(product.get("id")) or 0)
            items.append(
                {
                    "product_id": pid,
                    "title": product.get("title") or "Onbekend product",
                    "brand": product.get("brand") or "",
                    "unit": product.get("salesUnitSize") or "",
                    "category": raw.get("categoryTitle") or "Overig",
                    "discount": round(_num(markdown.get("markdownPercentage")) or 0),
                    "price": now,
                    "was": was,
                    "stock": int(_num(raw.get("stock")) or 0),
                    "expires": (markdown.get("markdownExpirationDate") or "")[:10],
                    "image": None,
                    "url": f"{self._cfg['webshop']}/producten/product/wi{pid}" if pid else None,
                }
            )
        items.sort(key=lambda i: (-i["discount"], i["title"]))
        return items

    async def bonus_periods(self) -> list[dict[str, str | None]]:
        """The current bonus week(s), and from when the next week can be seen."""
        data = await self._public("GET", "/mobile-services/bonuspage/v3/metadata")
        return [
            {"start": p.get("bonusStartDate"), "end": p.get("bonusEndDate"), "next_visible": p.get("nextPeriodVisibleFrom")}
            for p in (data or {}).get("periods") or []
            if p.get("bonusStartDate") and p.get("bonusEndDate")
        ]

    async def bonus_folder(self, start: str, end: str) -> list[dict[str, Any]]:
        """All bonus promotions valid in this period, each with its product ids."""
        data = await self.public_graphql(BONUS_FOLDER_QUERY, {"start": start, "end": end})
        return [parse_promotion(p) for p in data.get("bonusPromotions") or [] if p.get("promotionType") in FOLDER_TYPES]

    async def bonus_product_images(self, promotion_id: str, start: str, end: str) -> dict[int, str]:
        data = await self.public_graphql(BONUS_PRODUCTS_QUERY, {"id": str(promotion_id), "start": start, "end": end})
        result: dict[int, str] = {}
        for promo in data.get("bonusPromotions") or []:
            for product in promo.get("products") or []:
                pack = product.get("imagePack") or []
                url = ((pack[0] if pack else {}).get("small") or {}).get("url")
                if product.get("id") and url:
                    result[int(product["id"])] = url
        return result

    async def product_details(self, ids: list[int]) -> dict[int, dict[str, Any]]:
        """Picture, vega/vegan, Nutri-Score, description and current bonus per product id (30 ids per call)."""
        result: dict[int, dict[str, Any]] = {}
        for start in range(0, len(ids), 30):
            chunk = ids[start : start + 30]
            params = [("ids", str(i)) for i in chunk] + [("sortOn", "INPUT_PRODUCT_IDS")]
            data = await self._request("GET", "/mobile-services/product/search/v2/products", params=params)
            for product in data or []:
                pid = int(_num(product.get("webshopId")) or 0)
                if pid:
                    result[pid] = parse_details(product)
        return result


def _plain(html: str | None) -> str:
    """AH's description HTML as plain text, '||' separated highlights on their own line."""
    text = re.sub(r"<li>", "\n• ", html or "")
    text = re.sub(r"<[^>]+>", " ", text).replace("||", "\n• ")
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line and line != "•")[:600]


def parse_promotion(raw: dict[str, Any]) -> dict[str, Any]:
    labels = raw.get("promotionLabels") or [{}]
    parts = [labels[0].get(k) for k in ("topText", "centerText", "bottomText")]
    images = sorted((i for i in raw.get("images") or [] if i.get("url")), key=lambda i: i.get("width") or 0)
    small = next((i["url"] for i in images if (i.get("width") or 0) >= 200), images[-1]["url"] if images else None)
    products = []
    for prod in raw.get("products") or []:
        price = prod.get("price") or {}
        now, was = _num((price.get("now") or {}).get("amount")), _num((price.get("was") or {}).get("amount"))
        if prod.get("id"):
            products.append({
                "id": int(prod["id"]), "title": prod.get("title") or "", "brand": prod.get("brand") or "",
                "unit": prod.get("salesUnitSize") or "", "price": now, "was": was if was and now and was > now else None,
            })
    return {
        "id": str(raw.get("id")),
        "title": raw.get("title") or "",
        "label": " ".join(str(x) for x in parts if x) or "Bonus",
        "category": raw.get("category"),
        "start": (raw.get("periodStart") or "")[:10],
        "end": (raw.get("periodEnd") or "")[:10],
        "store_only": bool(raw.get("storeOnly")),
        "product_ids": [int(i) for i in raw.get("productIds") or [] if _num(i)],
        "image": small,
        "image_large": images[-1]["url"] if images else None,
        "products": products,
    }


def parse_details(product: dict[str, Any]) -> dict[str, Any]:
    icons = [str(i).lower() for i in product.get("propertyIcons") or []]
    diet = "vegan" if "vegan" in icons else "vega" if "vega" in icons or "vegetarisch" in icons else None
    bonus = None
    start, end = (product.get("bonusStartDate") or "")[:10], (product.get("bonusEndDate") or "")[:10]
    if product.get("isBonus") and start:
        labels = product.get("discountLabels") or []
        label = product.get("bonusMechanism") or (labels[0].get("defaultDescription") if labels else None) or "Bonus"
        # 'Infinite' bonus (e.g. a permanent volume discount, end date 2999) is not a bonus week.
        infinite = bool(product.get("isInfiniteBonus")) or end[:4] >= "2100" or not end
        bonus = {"start": start, "end": None if infinite else end, "label": str(label), "infinite": infinite}
    return {
        "image": _best_image(product.get("images")),
        "diet": diet,
        "nutri": (product.get("nutriscore") or "").upper() or None,
        "category": product.get("mainCategory"),
        "subcategory": product.get("subCategory"),
        "price": _num(product.get("priceBeforeBonus")),
        "description": _plain(product.get("descriptionHighlights")),
        "bonus": bonus,
    }


def days_left(expires: str) -> int | None:
    """Days until the best-before date (0 = today)."""
    try:
        return (date.fromisoformat(expires) - date.today()).days
    except (TypeError, ValueError):
        return None
