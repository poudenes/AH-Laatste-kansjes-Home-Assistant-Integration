"""Tests for the HTTP layer against a fake AH."""

from __future__ import annotations

import time

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.ah_laatste_kans.api import AHApi, AHAuthError, AHError

BASE = "https://api.ah.nl"


async def test_exchange_refresh_and_bargains(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    saved = []
    aioclient_mock.post(f"{BASE}/mobile-auth/v1/auth/token",
                        json={"access_token": "a1", "refresh_token": "r1", "expires_in": 3600, "member_id": 7})
    aioclient_mock.post(f"{BASE}/graphql", json={"data": {"bargainItems": [
        {"product": {"id": 123, "title": "Brie", "brand": "AH", "salesUnitSize": "200 g"},
         "categoryTitle": "Kaas", "markdown": {"markdownExpirationDate": "2026-11-09", "markdownPercentage": "35"},
         "stock": "3", "bargainPrice": {"priceWas": "2.99", "priceNow": "1,94"}}]}})
    api = AHApi(async_get_clientsession(hass), "NL", token_callback=saved.append)

    tokens = await api.exchange_code("abc")
    assert tokens["access_token"] == "a1" and tokens["member_id"] == "7"
    assert saved and saved[-1]["refresh_token"] == "r1"

    items = await api.bargains("1868")
    assert items == [{
        "product_id": 123, "title": "Brie", "brand": "AH", "unit": "200 g", "category": "Kaas",
        "discount": 35, "price": 1.94, "was": 2.99, "stock": 3, "expires": "2026-11-09", "image": None,
        "url": "https://www.ah.nl/producten/product/wi123",
    }]
    sent = aioclient_mock.mock_calls[-1]
    assert sent[3]["Authorization"] == "Bearer a1"
    assert sent[3]["x-client-name"] == "appie-ios"


async def test_expired_token_is_refreshed(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/mobile-auth/v1/auth/token/refresh",
                        json={"access_token": "a2", "refresh_token": "r2", "expires_in": 3600})
    aioclient_mock.post(f"{BASE}/graphql", json={"data": {"storesSearch": {"result": [
        {"id": 1868, "name": "AH", "storeType": "REGULAR",
         "address": {"street": "Vondellaan", "houseNumber": 200, "postalCode": "3521GZ", "city": "Utrecht"}}]}}})
    api = AHApi(async_get_clientsession(hass), "NL",
                {"access_token": "old", "refresh_token": "r1", "expires_at": time.time() - 10})
    stores = await api.search_stores("3521 gz", 5)
    assert stores[0]["id"] == "1868" and stores[0]["house_number"] == "200"
    assert api.tokens["access_token"] == "a2"
    assert aioclient_mock.mock_calls[0][2] == {"clientId": "appie-ios", "refreshToken": "r1"}


REDACTED = {"data": {"bargainItems": None}, "errors": [{"message": "Subgraph errors redacted"}]}


def _api(hass: HomeAssistant) -> AHApi:
    return AHApi(async_get_clientsession(hass), "NL",
                 {"access_token": "a", "refresh_token": "r", "expires_at": time.time() + 999})


async def test_redacted_with_refused_refresh_is_auth_error(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/graphql", json=REDACTED)
    aioclient_mock.post(f"{BASE}/mobile-auth/v1/auth/token/refresh", status=400, text="invalid_grant")
    with pytest.raises(AHAuthError):
        await _api(hass).bargains("1868")


async def test_redacted_with_valid_login_is_not_auth_error(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A fresh token and still 'redacted': a hiccup at AH, not a reason to log in again."""
    aioclient_mock.post(f"{BASE}/graphql", json=REDACTED)
    aioclient_mock.post(f"{BASE}/mobile-auth/v1/auth/token/refresh",
                        json={"access_token": "a2", "refresh_token": "r2", "expires_in": 3600})
    api = _api(hass)
    with pytest.raises(AHError) as err:
        await api.bargains("1868")
    assert not isinstance(err.value, AHAuthError)
    assert api.tokens["access_token"] == "a2"


async def test_refresh_server_error_is_not_auth_error(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/mobile-auth/v1/auth/token/refresh", status=503, text="maintenance")
    api = AHApi(async_get_clientsession(hass), "NL",
                {"access_token": "old", "refresh_token": "r1", "expires_at": time.time() - 10})
    with pytest.raises(AHError) as err:
        await api.bargains("1868")
    assert not isinstance(err.value, AHAuthError)
    assert api.tokens["refresh_token"] == "r1"  # kept for the next try


async def test_refused_code(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/mobile-auth/v1/auth/token", status=400, text="invalid_grant")
    api = AHApi(async_get_clientsession(hass), "NL")
    with pytest.raises(AHAuthError):
        await api.exchange_code("old")


def test_parse_details() -> None:
    from custom_components.ah_laatste_kans.api import parse_details

    d = parse_details({
        "propertyIcons": ["goedkoopje", "vegan"], "nutriscore": "a",
        "descriptionHighlights": "<p>Lekker</p><ul><li>Vers||Zonder suiker</li></ul>",
        "isBonus": True, "bonusStartDate": "2026-12-14", "bonusEndDate": "2026-12-20", "bonusMechanism": "2e Halve Prijs",
    })
    assert d["diet"] == "vegan" and d["nutri"] == "A"
    assert d["description"] == "Lekker\n• Vers\n• Zonder suiker"
    assert d["bonus"] == {"start": "2026-12-14", "end": "2026-12-20", "label": "2e Halve Prijs", "infinite": False}
    forever = parse_details({"propertyIcons": ["vega"], "isBonus": True, "bonusStartDate": "2026-12-16",
                             "bonusEndDate": "2999-12-31", "discountLabels": [{"defaultDescription": "5% volume voordeel"}]})
    assert forever["diet"] == "vega" and forever["bonus"]["end"] is None and forever["bonus"]["infinite"]
    assert parse_details({})["bonus"] is None and parse_details({})["diet"] is None


def test_bonus_cycle() -> None:
    from datetime import date
    from custom_components.ah_laatste_kans.products import bonus_cycle

    p = lambda s, e: {"start": s, "end": e, "label": "Bonus"}
    learning = bonus_cycle([p("2026-09-01", "2026-09-07"), p("2026-09-08", "2026-09-14")], date(2026, 10, 1))
    assert learning["status"] == "learning" and learning["count"] == 1  # back-to-back weeks are one period
    assert learning["last"]["end"] == "2026-09-14"

    periods = [p("2026-07-06", "2026-07-12"), p("2026-08-03", "2026-08-09"), p("2026-08-31", "2026-09-06")]
    c = bonus_cycle(periods, date(2026, 9, 10))
    assert c["status"] == "predicted" and c["every_days"] == 28 and c["regular"]
    assert (c["next_start"], c["next_end"]) == ("2026-09-28", "2026-10-04")
    # Long after the last one: the predicted date rolls forward, never in the past.
    assert bonus_cycle(periods, date(2026, 11, 1))["next_start"] == "2026-11-23"
    # In the bonus right now: the next one after it.
    now = bonus_cycle(periods + [p("2026-09-28", "2026-10-04")], date(2026, 9, 30))
    assert now["current"]["start"] == "2026-09-28" and now["next_start"] == "2026-10-26"


def test_parse_promotion() -> None:
    from custom_components.ah_laatste_kans.api import parse_promotion

    p = parse_promotion({"id": 825464, "title": "Alle AH Roerbakgroenten", "category": "Groente", "storeOnly": True,
                         "periodStart": "2026-12-14", "periodEnd": "2026-12-20", "productIds": [41080, "185765"],
                         "promotionLabels": [{"topText": "2 voor", "centerText": None, "bottomText": "2.99"}]})
    assert p == {"id": "825464", "title": "Alle AH Roerbakgroenten", "label": "2 voor 2.99", "category": "Groente",
                 "start": "2026-12-14", "end": "2026-12-20", "store_only": True, "product_ids": [41080, 185765],
                 "image": None, "image_large": None, "products": []}
    full = parse_promotion({"id": 9, "images": [{"url": "big", "width": 708}, {"url": "small", "width": 200}],
                            "products": [{"id": 1, "title": "A", "brand": "B", "salesUnitSize": "1 st",
                                          "price": {"now": {"amount": 1.5}, "was": {"amount": 2.0}}},
                                         {"id": 2, "title": "C", "price": {"now": {"amount": 2.19}, "was": {"amount": 2.19}}}]})
    assert (full["image"], full["image_large"]) == ("small", "big")
    assert full["products"][0] == {"id": 1, "title": "A", "brand": "B", "unit": "1 st", "price": 1.5, "was": 2.0}
    assert full["products"][1]["was"] is None  # same price: no struck-through price
    assert parse_promotion({"id": 1, "promotionLabels": []})["label"] == "Bonus"


async def test_bonus_folder_uses_anonymous_session(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/mobile-auth/v1/auth/token/anonymous", json={"access_token": "anon", "expires_in": 3600})
    aioclient_mock.get(f"{BASE}/mobile-services/bonuspage/v3/metadata",
                       json={"periods": [{"bonusStartDate": "2026-12-14", "bonusEndDate": "2026-12-20", "nextPeriodVisibleFrom": "2026-12-18"}]})
    # Part of the answer has an error: the data that came back is still used.
    aioclient_mock.post(f"{BASE}/graphql", json={"data": {"bonusPromotions": [
        {"id": 1, "title": "Alle AH Rauwkost", "promotionType": "NATIONAL", "periodStart": "2026-12-14", "periodEnd": "2026-12-20",
         "productIds": [5], "promotionLabels": [{"topText": "2 voor", "bottomText": "4.00"}], "products": []},
        {"id": 2, "title": "Etos", "promotionType": "ETOS", "periodStart": "2026-12-14", "periodEnd": "2026-12-20"}]},
        "errors": [{"message": "Subgraph errors redacted"}]})
    # The member login is broken: it must not matter for the folder.
    api = AHApi(async_get_clientsession(hass), "NL", {"access_token": "member", "refresh_token": "r", "expires_at": time.time() + 999})

    assert await api.bonus_periods() == [{"start": "2026-12-14", "end": "2026-12-20", "next_visible": "2026-12-18"}]
    promos = await api.bonus_folder("2026-12-14", "2026-12-20")
    assert [p["label"] for p in promos] == ["2 voor 4.00"]  # drugstore deals left out
    auth = [call[3].get("Authorization") for call in aioclient_mock.mock_calls if call[1].path != "/mobile-auth/v1/auth/token/anonymous"]
    assert auth == ["Bearer anon", "Bearer anon"]
    assert sum(1 for call in aioclient_mock.mock_calls if call[1].path.endswith("/anonymous")) == 1  # session reused
