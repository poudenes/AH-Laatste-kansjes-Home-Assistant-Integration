"""Constants for the AH Laatste Kans integration."""

from __future__ import annotations

DOMAIN = "ah_laatste_kans"
VERSION = "0.1.34"

CONF_COUNTRY = "country"
CONF_TOKENS = "tokens"
CONF_CODE = "code"
CONF_POSTCODE = "postcode"
CONF_STORE_COUNT = "store_count"
CONF_STORES = "stores"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_KEYWORDS = "keywords"
CONF_TODO_LIST = "todo_list"

DEFAULT_COUNTRY = "NL"
DEFAULT_STORE_COUNT = 5
DEFAULT_SCAN_INTERVAL = 30  # minutes
MIN_SCAN_INTERVAL = 15

# Fired for every Laatste Kans product that was not there at the previous update.
EVENT_NEW_BARGAIN = f"{DOMAIN}_new_bargain"
# Fired once when a watchlist keyword matches a promotion in next week's bonus folder.
EVENT_BONUS_MATCH = f"{DOMAIN}_bonus_match"

CARD_URL = f"/{DOMAIN}/ah-laatste-kans-card.js"

# First option of the store choice (select entity): show every store.
ALL_STORES = "Alle winkels"

COUNTRIES: dict[str, dict[str, str]] = {
    "NL": {
        "name": "Nederland",
        "api": "https://api.ah.nl",
        "login": "https://login.ah.nl",
        "client_id": "appie-ios",
        "application": "AHWEBSHOP",
        "webshop": "https://www.ah.nl",
    },
    "BE": {
        "name": "België",
        "api": "https://api.ah.be",
        "login": "https://login.ah.be",
        "client_id": "appie-be-ios",
        "application": "AHBEWEBSHOP",
        "webshop": "https://www.ah.be",
    },
}
