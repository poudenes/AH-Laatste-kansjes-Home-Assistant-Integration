/*
 * AH Laatste Kans card for Home Assistant.
 *
 *   type: custom:ah-laatste-kans-card
 *   # all optional:
 *   title: Laatste Kansjes
 *   stores: [Vondellaan, Kanaalweg]   # stores by (part of) their name; default: all stores of the integration
 *   entities: [sensor.ah_vondellaan_200_utrecht_laatste_kans]   # or by sensor, as before
 *   store_select: true       # dropdown to pick one store; follows the select entities of every hub
 *                            # (or give one entity_id or a list, e.g. select.ah_laatste_kans_laatste_kans_winkel)
 *   min_discount: 0          # only show products with at least this discount (%)
 *   exact_discount: 40       # or only products with exactly this discount (%)
 *   min_price: 0.50          # only products with a new price from ...
 *   max_price: 1.40          # ... up to and including this price (euro)
 *   best_before: tomorrow    # THT filter: today | tomorrow | day_after_tomorrow | until_tomorrow |
 *                            # until_day_after_tomorrow | after_today | after_tomorrow | min_3_days | min_4_days
 *   only_bonus: false        # only products that are also in the bonus (switch "Extra bonus" in the card)
 *   sort: discount           # discount | saving | price | expiry | name
 *   group_by_category: false # products per product group (like the AH app); checkbox "Groeperen" in the card
 *   group_order: [Vlees, Vis, Kaas]   # these groups first when grouping, the rest after them (A-Z)
 *   group_by_store: true     # false = one grid over all stores
 *   max_items: 0             # per store (0 = all); ignored when grouping per product group
 *   columns: 0               # products per row, e.g. 1 or 2 (bigger pictures); 0 = as many as fit
 *   tile_width: 200          # minimum width of a product (px): as many per row as fit, on every screen
 *                            # (wins over columns)
 *   image_size: 160          # height of the pictures (px); default 96, or growing with columns
 *   show_images: true
 *   view: tiles              # tiles | list; also a switch in the card (remembered)
 *   # Tap the picture (or in the list the small picture) for the product overview with bonus history;
 *   # tap the text to open the product at AH; the cart button puts it on your shopping list.
 *   show_controls: true      # search box, Groeperen, discount, price from/to and sort in the card
 *   remember: true           # keep the choices in the bar after a refresh (per card, per device)
 *   cart: true               # cart button: adds "Koopjes (40%) product" to the todo list chosen (tap again: removes it)
 *                            # in the integration settings (hidden when no list is chosen)
 *   fonts:                   # text on the product tiles; a number is a size in em, or give an object
 *     article: 1.1           # product name
 *     brand: 14px            # brand and content/weight
 *     price: 0.9             # original (struck-through) price
 *     discount: { size: 1.4, weight: 800, color: "#e00" }   # new price
 *     amount: { size: 1.2, family: monospace }              # number in stock
 *   color:                   # text colour per part (same keys as fonts); "default" = the normal colour
 *     article: default
 *     brand: yellow          # a colour name, #ffcc00, or rgb(...)
 *     price: 255,255,0       # red, green, blue (0-255)
 *     discount: 0.70,0.30    # x,y colour as in Home Assistant lights (xy_color)
 *     amount: green
 *     group: default
 *     group: 15px            # product group headers (when grouping)
 */
const CARD_VERSION = "0.1.35";
const ALL_STORES = "Alle winkels";  // first option of the select entity

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const euro = (v) =>
  v === null || v === undefined || v === "" ? "" : new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR" }).format(v);

// Days until the best-before date (0 = today), or null without a date.
function daysLeft(iso) {
  if (!iso) return null;
  const d = new Date(iso + "T00:00:00");
  if (isNaN(d)) return null;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return Math.round((d - today) / 86400000);
}

/*
 * Best-before (THT) filter. Value "eq:N" = exactly N days left, "min:N" = at least N days left,
 * "max:N" = at most N days left. In YAML also by name, e.g. best_before: tomorrow.
 */
const EXPIRY = [
  ["", "Alle data", null],
  ["Precies", [["eq:0", "Vandaag"], ["eq:1", "Morgen"], ["eq:2", "Overmorgen"]]],
  ["Uiterlijk", [["max:1", "Vandaag of morgen"], ["max:2", "T/m overmorgen"]]],
  ["Nog goed", [["min:1", "Na vandaag (≥ 1 dag)"], ["min:2", "Na morgen (≥ 2 dagen)"], ["min:3", "≥ 3 dagen"], ["min:4", "≥ 4 dagen"]]],
];
const EXPIRY_NAMES = {
  today: "eq:0", tomorrow: "eq:1", day_after_tomorrow: "eq:2",
  until_tomorrow: "max:1", until_day_after_tomorrow: "max:2",
  after_today: "min:1", after_tomorrow: "min:2", min_3_days: "min:3", min_4_days: "min:4",
};
function expiryValue(v) {
  const text = String(v ?? "").trim().toLowerCase();
  if (EXPIRY_NAMES[text]) return EXPIRY_NAMES[text];
  return /^(eq|min|max):\d+$/.test(text) ? text : "";
}
function expiryMatch(filter, iso) {
  if (!filter) return true;
  const days = daysLeft(iso);
  if (days === null) return false;
  const [kind, value] = filter.split(":");
  const n = Number(value);
  return kind === "eq" ? days === n : kind === "max" ? days <= n : days >= n;
}

function expiryInfo(iso) {
  if (!iso) return { text: "", urgent: false };
  const d = new Date(iso + "T00:00:00");
  if (isNaN(d)) return { text: "", urgent: false };
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.round((d - today) / 86400000);
  if (days < 0) return { text: "Verlopen", urgent: true };
  if (days === 0) return { text: "Vandaag THT", urgent: true };
  if (days === 1) return { text: "Morgen THT", urgent: true };
  return { text: "THT " + d.toLocaleDateString("nl-NL", { weekday: "short", day: "numeric", month: "short" }), urgent: false };
}

const SORTS = {
  discount: { label: "Hoogste korting", fn: (a, b) => b.discount - a.discount || saving(b) - saving(a) },
  saving: { label: "Meeste besparing", fn: (a, b) => saving(b) - saving(a) },
  price: { label: "Laagste prijs", fn: (a, b) => (a.price ?? 999) - (b.price ?? 999) },
  expiry: { label: "Eerst verlopen", fn: (a, b) => String(a.expires || "9999").localeCompare(String(b.expires || "9999")) },
  name: { label: "Naam", fn: (a, b) => String(a.title).localeCompare(String(b.title), "nl") },
};
const category = (i) => String(i.category || "Overig");
/*
 * Card option `group_order`: product groups that come first (in this order) when grouping; the rest follow
 * alphabetically. A name may be a part: "vlees" also matches "Vleeswaren", unless that one is in the list itself.
 */
function groupCompare(order) {
  const names = [].concat(order || []).map((n) => String(n).trim().toLowerCase()).filter(Boolean);
  const cache = new Map();
  const rank = (cat) => {
    if (!cache.has(cat)) {
      const c = cat.toLowerCase();
      let r = names.indexOf(c);
      if (r < 0) r = names.findIndex((n) => c.includes(n));
      cache.set(cat, r < 0 ? Infinity : r);
    }
    return cache.get(cat);
  };
  return (a, b) => {
    const ca = category(a), cb = category(b);
    const ra = rank(ca), rb = rank(cb);
    return ra !== rb ? (ra < rb ? -1 : 1) : ca.localeCompare(cb, "nl");
  };
}
// Discounts AH uses on its stickers.
const DISCOUNTS = [25, 35, 40, 50, 70, 90];
// "1,40", "1.40", "€ 1,40" -> 1.4; empty or nonsense -> null.
function price(v) {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(String(v).replace(/[€\s]/g, "").replace(",", "."));
  return isFinite(n) && n >= 0 ? n : null;
}
const priceText = (v) => (v === null ? "" : v.toFixed(2).replace(".", ","));  // 0.5 -> "0,50"
// Card option `fonts`: which element each key styles.
const FONT_PARTS = {
  article: ".item .t", brand: ".item .brand", price: ".item .was", discount: ".item .now", amount: ".item .stock",
  group: ".cat-h",
};
/*
 * Card option `color`: one colour per part, written in any of these ways:
 *   default / normal / ""      -> leave the colour as it is
 *   yellow, #ffcc00, rgb(..)   -> as CSS colour
 *   255,255,0  or [255,255,0]  -> red, green, blue 0-255 (a 4th value is opacity)
 *   0.70,0.30  or [0.7, 0.3]   -> CIE x,y as with Home Assistant lights (xy_color)
 */
function cssColor(v) {
  if (v === null || v === undefined) return null;
  const nums = Array.isArray(v)
    ? v.map(Number)
    : /^\s*[\d.]+(\s*,\s*[\d.]+){1,3}\s*$/.test(String(v)) ? String(v).split(",").map(Number) : null;
  if (nums && nums.every((n) => isFinite(n) && n >= 0)) {
    if (nums.length === 2) return xyToRgb(nums[0], nums[1]);
    if (nums.length >= 3) {
      const [r, g, b] = nums.map((n) => Math.round(Math.min(255, n)));
      return nums.length === 4 ? `rgba(${r}, ${g}, ${b}, ${Math.min(1, nums[3])})` : `rgb(${r}, ${g}, ${b})`;
    }
  }
  const text = cssValue(v);
  return !text || /^(default|normal|standaard|none|auto)$/i.test(text) ? null : text;
}

// CIE 1931 x,y (as in HA's xy_color) to an sRGB colour at full brightness.
function xyToRgb(x, y) {
  if (!(y > 0) || x < 0 || x > 1 || y > 1) return null;
  const Y = 1, X = (Y / y) * x, Z = (Y / y) * (1 - x - y);
  let rgb = [
    X * 3.2406 - Y * 1.5372 - Z * 0.4986,
    -X * 0.9689 + Y * 1.8758 + Z * 0.0415,
    X * 0.0557 - Y * 0.204 + Z * 1.057,
  ].map((c) => Math.max(0, c));
  const max = Math.max(...rgb) || 1;
  rgb = rgb.map((c) => c / max).map((c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(c, 1 / 2.4) - 0.055));
  const [r, g, b] = rgb.map((c) => Math.round(Math.min(1, Math.max(0, c)) * 255));
  return `rgb(${r}, ${g}, ${b})`;
}

function colorCss(colors) {
  if (!colors || typeof colors !== "object" || Array.isArray(colors)) return "";
  let css = "";
  for (const [key, selector] of Object.entries(FONT_PARTS)) {
    const color = cssColor(colors[key]);
    if (color) css += `${selector} { color: ${color}; }\n`;
  }
  return css;
}

// Only plain CSS values: no ; { } < > that could break out of the rule.
const cssValue = (v) => String(v).replace(/[;{}<>\\]/g, "").trim();
const cssSize = (v) => (typeof v === "number" || /^\d+(\.\d+)?$/.test(String(v).trim()) ? `${Number(v)}em` : cssValue(v));

function fontCss(fonts) {
  if (!fonts || typeof fonts !== "object") return "";
  let css = "";
  for (const [key, selector] of Object.entries(FONT_PARTS)) {
    let f = fonts[key];
    if (f === undefined || f === null || f === "") continue;
    if (typeof f !== "object") f = { size: f };
    const rules = [];
    if (f.size !== undefined && f.size !== "") rules.push(`font-size: ${cssSize(f.size)}`);
    if (f.weight !== undefined && f.weight !== "") rules.push(`font-weight: ${cssValue(f.weight)}`);
    if (f.family) rules.push(`font-family: ${cssValue(f.family)}`);
    if (f.style) rules.push(`font-style: ${cssValue(f.style)}`);
    if (f.color) rules.push(`color: ${cssValue(f.color)}`);
    if (rules.length) css += `${selector} { ${rules.join("; ")}; }\n`;
  }
  return css;
}

// Card option `columns`: a fixed number of products per row; the pictures grow with the tiles.
function columnsCss(columns) {
  const n = Math.floor(Number(columns));
  if (!(n >= 1)) return "";
  return `.grid { grid-template-columns: repeat(${Math.min(n, 12)}, minmax(0, 1fr)); }
        .img { height: auto; aspect-ratio: 1 / 1; max-height: 360px; }
        .img img { width: 100%; height: 100%; }`;
}

// Card options `tile_width` and `image_size`: a number is px, or any CSS size.
const pxSize = (v) => (typeof v === "number" || /^\d+(\.\d+)?$/.test(String(v).trim()) ? `${Number(v)}px` : cssValue(v));

function layoutCss(c) {
  let css = "";
  if (c.tile_width) css += `.grid { grid-template-columns: repeat(auto-fill, minmax(min(${pxSize(c.tile_width)}, 100%), 1fr)); }\n`;
  if (c.image_size) css += `.img { height: ${pxSize(c.image_size)}; aspect-ratio: auto; max-height: none; }\n`;
  return css;
}

function saving(i) {
  return Math.max(0, (i.was || 0) - (i.price || 0));
}

// Vega / vegan label as AH shows it.
function dietHtml(diet, cls = "") {
  if (!diet) return "";
  return `<span class="diet ${cls}" title="${diet === "vegan" ? "Veganistisch" : "Vegetarisch"}"><ha-icon icon="mdi:leaf"></ha-icon>${diet === "vegan" ? "Vegan" : "Vega"}</span>`;
}
const NUTRI_COLORS = { A: "#038141", B: "#85bb2f", C: "#fecb02", D: "#ee8100", E: "#e63e11" };
const nutriHtml = (n) =>
  n && NUTRI_COLORS[n] ? `<span class="nutri" style="background:${NUTRI_COLORS[n]}" title="Nutri-Score ${n}">${n}</span>` : "";
const dateText = (iso, opts = { day: "numeric", month: "short" }) =>
  iso ? new Date(iso + "T00:00:00").toLocaleDateString("nl-NL", opts) : "";
const dayDiff = (iso) => daysLeft(iso);
// How often a product had a Laatste Kans sticker in the last 30 days.
function kansRate(n) {
  if (n <= 2) return ["Zelden te vinden", "Ligt er af en toe; wachten is riskant."];
  if (n <= 7) return ["Af en toe", "Komt geregeld terug, maar niet elke week."];
  if (n <= 15) return ["Regelmatig", "Grote kans dat hij snel weer ligt."];
  return ["Vaak te vinden", "Ligt bijna altijd; geen haast nodig."];
}

// Styles of both cards (Laatste Kans and Bonus).
function cardCss(c) {
  return `
        :host { display: block; }
        ha-card { overflow: hidden; }
        .head { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 12px 16px 4px; }
        .title { font-size: 1.25em; font-weight: 600; flex: 1 1 auto; }
        /* Store choice: the same kind of labelled box as the filters; the count next to it in the same size. */
        .head .store-field { flex: 0 1 300px; min-width: 200px; }
        .head .count { font-size: 1em; color: var(--secondary-text-color); white-space: nowrap; }
        [hidden] { display: none !important; }
        /* Filter bar: a round search bar, below it four boxes with a small label (2 per row on a phone). */
        .controls { container-type: inline-size; display: flex; flex-direction: column; gap: 10px; padding: 4px 16px 12px; }
        .controls .search {
          display: flex; align-items: center; gap: 8px; height: 42px; padding: 0 14px; border-radius: 21px;
          background: rgba(127, 127, 127, 0.12); border: 1px solid var(--divider-color); color: var(--secondary-text-color);
          --mdc-icon-size: 20px;
        }
        .controls .search input { all: unset; flex: 1; min-width: 0; font: inherit; color: var(--primary-text-color); }
        .controls .search input::placeholder { color: var(--secondary-text-color); }
        .controls .row {
          display: grid; gap: 8px;
          grid-template-columns: minmax(0, 0.8fr) minmax(0, 0.8fr) minmax(0, 1fr) minmax(0, 1.1fr) minmax(0, 1.1fr) minmax(0, 1fr);
        }
        @container (max-width: 700px) {
          .controls .row { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
          .controls .field.price { order: 9; grid-column: 1 / -1; }
        }
        .field {
          position: relative; display: flex; flex-direction: column; gap: 2px; min-width: 0; padding: 6px 10px;
          border-radius: 10px; background: rgba(127, 127, 127, 0.12); border: 1px solid var(--divider-color);
        }
        .field:focus-within { border-color: var(--primary-color); }
        .lbl { font-size: 0.68em; letter-spacing: 0.05em; text-transform: uppercase; color: var(--secondary-text-color); }
        .controls .val { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-height: 24px; color: var(--primary-text-color); }
        .field select {
          all: unset; width: 100%; min-height: 24px; padding-right: 18px; font: inherit; color: var(--primary-text-color);
          cursor: pointer; text-overflow: ellipsis; white-space: nowrap; overflow: hidden; box-sizing: border-box;
        }
        .field select option, .field select optgroup { color: initial; background: initial; }
        .field.sel::after {
          content: ""; position: absolute; right: 12px; bottom: 14px; pointer-events: none;
          border: 5px solid transparent; border-top-color: var(--secondary-text-color); border-bottom-width: 0;
        }
        .controls .price input {
          all: unset; width: 3.2em; min-width: 0; text-align: center; font: inherit; color: var(--primary-text-color);
          border-bottom: 1px dashed var(--divider-color);
        }
        .controls .price input::placeholder { color: var(--secondary-text-color); }
        .controls .price .val { justify-content: flex-start; gap: 8px; color: var(--secondary-text-color); }
        .controls .switch {
          appearance: none; -webkit-appearance: none; margin: 0; flex: none; position: relative; width: 36px; height: 20px;
          border-radius: 10px; background: var(--divider-color); cursor: pointer; transition: background 0.2s;
        }
        .controls .switch::after {
          content: ""; position: absolute; top: 2px; left: 2px; width: 16px; height: 16px; border-radius: 50%;
          background: #fff; box-shadow: 0 1px 2px rgba(0, 0, 0, 0.4); transition: transform 0.2s;
        }
        .controls .switch:checked { background: var(--primary-color); }
        .controls .switch:checked::after { transform: translateX(16px); }
        label.field { cursor: pointer; }
        .store { padding: 4px 16px 12px; }
        .store-h { display: flex; align-items: baseline; gap: 8px; margin: 8px 0; }
        .store-h b { font-size: 1.05em; }
        .muted { color: var(--secondary-text-color); font-size: 0.85em; }
        .warn { color: var(--warning-color, #f4b400); font-size: 0.85em; }
        .cat-h { display: flex; align-items: baseline; gap: 8px; margin: 14px 0 6px; font-weight: 600; font-size: 0.95em; border-bottom: 1px solid var(--divider-color); padding-bottom: 4px; }
        .cat-h:first-child { margin-top: 0; }
        .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; }
        .item {
          position: relative; display: flex; flex-direction: column; gap: 4px; padding: 8px;
          border-radius: 12px; border: 1px solid var(--divider-color); background: var(--secondary-background-color);
          color: inherit; text-decoration: none; min-width: 0;
        }
        .img {
          position: relative; height: 96px; border-radius: 8px; background: #fff; display: flex; align-items: center; justify-content: center;
          overflow: hidden; padding: 0; border: none; width: 100%; cursor: zoom-in; font: inherit;
        }
        .info { display: flex; flex-direction: column; gap: 4px; color: inherit; text-decoration: none; min-width: 0; }
        a.info:hover .t { text-decoration: underline; }
        .diet {
          display: inline-flex; align-items: center; gap: 3px; padding: 1px 7px 1px 5px; border-radius: 6px; white-space: nowrap;
          font-size: 0.75em; font-weight: 700; color: #2e9d48; border: 1px solid #2e9d48; background: rgba(46, 157, 72, 0.12);
          --mdc-icon-size: 13px;
        }
        .img .diet { position: absolute; left: 4px; bottom: 4px; background: rgba(255, 255, 255, 0.92); }
        .bonus-tag {
          position: absolute; right: 4px; bottom: 4px; padding: 1px 6px; border-radius: 6px; font-size: 0.7em; font-weight: 800;
          color: #fff; background: #ff7900; text-transform: uppercase;
        }
        .bonus-tag.next { background: #0a7fd8; text-transform: none; }
        .nutri {
          display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; border-radius: 50%;
          color: #fff; font-weight: 800; font-size: 0.8em; flex: none;
        }
        /* View switch next to the count */
        .views { display: inline-flex; border: 1px solid var(--divider-color); border-radius: 10px; overflow: hidden; flex: none; }
        .views button {
          all: unset; cursor: pointer; padding: 6px 10px; color: var(--secondary-text-color); --mdc-icon-size: 20px; display: flex;
        }
        .views button.on { background: var(--primary-color); color: var(--text-primary-color, #fff); }
        /* List view: one row per product */
        .rows { display: flex; flex-direction: column; container-type: inline-size; }
        .lrow.item {
          display: grid; align-items: center; gap: 10px; padding: 8px 4px; border: none; border-radius: 0; background: none;
          border-bottom: 1px solid var(--divider-color);
          grid-template-columns: 40px 56px minmax(0, 2.4fr) minmax(0, 1.3fr) 56px minmax(0, 1fr) 30px minmax(0, 1.2fr) 40px;
        }
        .lrow .cart { position: static; width: 36px; height: 36px; border-radius: 50%; }
        .lrow .cart-ph { width: 36px; }
        .lrow .img { height: 56px; width: 56px; border-radius: 8px; }
        .lrow .t { min-height: 0; -webkit-line-clamp: 2; }
        .lrow .info { gap: 2px; }
        .lrow .tags { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
        .chip { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.75em; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
        .chip.cat { background: rgba(127, 127, 127, 0.18); color: var(--primary-text-color); font-weight: 600; }
        .chip.disc { background: #d32f2f; color: #fff; }
        .chip.disc.mid { background: #f08a24; }
        .chip.exp { background: #2e9d48; color: #fff; }
        .chip.exp.soon { background: #f08a24; }
        .chip.exp.urgent { background: #d32f2f; }
        .lrow .prices { flex-wrap: wrap; gap: 4px 6px; }
        .lrow .stock-n { font-weight: 700; text-align: center; }
        @container (max-width: 760px) {
          .lrow.item { grid-template-columns: 40px 56px minmax(0, 1fr) auto auto; }
          .lrow .c-cat, .lrow .c-nutri, .lrow .c-stock { display: none; }
          .lrow .c-exp { grid-column: 3 / -1; }
        }
        @container (max-width: 520px) {
          .lrow.item {
            grid-template-columns: 36px 56px auto minmax(0, 1fr); row-gap: 4px; column-gap: 10px;
            grid-template-areas: "cart img info info" "cart img disc price" "cart img exp exp";
          }
          .lrow > .cart, .lrow > .cart-ph { grid-area: cart; }
          .lrow > .img { grid-area: img; }
          .lrow > .info { grid-area: info; }
          .lrow > .c-disc { grid-area: disc; }
          .lrow > .c-price { grid-area: price; flex-wrap: nowrap; white-space: nowrap; }
          .lrow > .c-exp { grid-area: exp; grid-column: auto; }
          .lrow .c-cat, .lrow .c-nutri, .lrow .c-stock { display: none; }
        }
        /* Product overview */
        dialog.ov {
          border: none; padding: 0; border-radius: 16px; width: min(520px, 94vw); max-height: 90vh; overflow: auto;
          background: var(--card-background-color, var(--ha-card-background, #1c1c1c)); color: var(--primary-text-color);
          box-shadow: 0 10px 40px rgba(0, 0, 0, 0.5);
        }
        dialog.ov::backdrop { background: rgba(0, 0, 0, 0.55); }
        .ov .ov-in { padding: 18px; display: flex; flex-direction: column; gap: 14px; }
        .ov .x { all: unset; position: absolute; top: 10px; right: 12px; cursor: pointer; font-size: 26px; line-height: 1; color: var(--secondary-text-color); padding: 4px; }
        .ov .top { display: flex; gap: 14px; align-items: flex-start; padding-right: 24px; }
        .ov .pic { width: 110px; height: 110px; flex: none; border-radius: 14px; background: #fff; display: flex; align-items: center; justify-content: center; overflow: hidden; }
        .ov .pic img { max-width: 100%; max-height: 100%; object-fit: contain; }
        .ov h2 { margin: 0; font-size: 1.3em; line-height: 1.2; }
        .ov .sub { color: var(--secondary-text-color); margin-top: 2px; }
        .ov .pline { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 6px; }
        .ov .big { font-size: 1.7em; font-weight: 800; color: #2e9d48; }
        .ov .pline .was { font-size: 1em; }
        .ov .pct { border: 1px solid #2e9d48; color: #2e9d48; border-radius: 8px; padding: 1px 7px; font-weight: 800; }
        .ov .lk { background: #d32f2f; color: #fff; border-radius: 8px; padding: 2px 8px; font-weight: 800; }
        .ov .facts { display: flex; flex-wrap: wrap; gap: 4px 14px; color: var(--secondary-text-color); border-top: 1px solid var(--divider-color); border-bottom: 1px solid var(--divider-color); padding: 10px 0; }
        .ov .facts .urgent { color: var(--error-color, #d32f2f); }
        .ov .btns { display: flex; flex-wrap: wrap; gap: 8px; }
        .ov .btn {
          all: unset; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; padding: 8px 14px; border-radius: 10px;
          border: 1px solid var(--primary-color); color: var(--primary-color); font-weight: 600; --mdc-icon-size: 18px;
        }
        .ov .btn.fill { background: #0a7fd8; border-color: #0a7fd8; color: #fff; }
        .ov .btn.done { background: #2e9d48; border-color: #2e9d48; color: #fff; }
        .ov .box { border-radius: 12px; padding: 10px 12px; border: 1px solid rgba(240, 138, 36, 0.55); background: rgba(240, 138, 36, 0.1); line-height: 1.4; }
        .ov .box.blue { border-color: rgba(10, 127, 216, 0.55); background: rgba(10, 127, 216, 0.1); }
        .ov .box.green { border-color: rgba(46, 157, 72, 0.6); background: rgba(46, 157, 72, 0.12); }
        .ov .box b.h { color: #f08a24; }
        .ov .box.blue b.h { color: #3ea0ff; }
        .ov .box.green b.h { color: #2e9d48; }
        .ov .dots { letter-spacing: 2px; }
        .ov .hist { margin: 6px 0 0; padding-left: 18px; color: var(--secondary-text-color); font-size: 0.92em; }
        .ov .desc { white-space: pre-line; color: var(--secondary-text-color); font-size: 0.92em; }
        .ov .muted { font-size: 0.85em; }
        .img img { max-width: 100%; max-height: 100%; object-fit: contain; }
        .img .ph { font-size: 32px; opacity: 0.35; }
        .sticker {
          position: absolute; top: 6px; right: 6px; transform: rotate(-6deg); color: #fff; font-weight: 800; font-size: 0.85em;
          padding: 3px 7px; border-radius: 999px; background: #f08a24; box-shadow: 0 1px 2px rgba(0,0,0,.3);
        }
        .sticker.hot { background: #d32f2f; }
        .t { font-weight: 600; font-size: 0.9em; line-height: 1.2; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; min-height: 2.4em; }
        .prices { display: flex; align-items: baseline; gap: 6px; }
        .was { text-decoration: line-through; color: var(--secondary-text-color); font-size: 0.8em; }
        .now { font-weight: 800; color: #f08a24; font-size: 1.1em; }
        .row { display: flex; justify-content: space-between; align-items: center; gap: 4px; font-size: 0.9em; color: var(--secondary-text-color); }
        .urgent { color: var(--error-color, #d32f2f); font-weight: 600; }
        .cart {
          /* flush in the top-left corner of the picture: same rounding as the picture, so no white corner shows */
          position: absolute; top: 8px; left: 8px; z-index: 1; width: 40px; height: 40px; padding: 0; border: none;
          border-radius: 8px 0 14px 0;
          display: flex; align-items: center; justify-content: center; cursor: pointer;
          background: #0a7fd8; color: #fff;  /* fixed blue + white icon, independent of the theme */
          --mdc-icon-size: 22px;
        }
        .cart.done { background: #2e9d48; }
        .cart[disabled] { cursor: default; opacity: 0.6; }
        .stock { background: var(--divider-color); border-radius: 999px; padding: 1px 6px; font-weight: 700; color: var(--primary-text-color); }
        ${columnsCss(c.tile_width ? 0 : c.columns)}
        ${layoutCss(c)}
        ${fontCss(c.fonts)}
        ${colorCss(c.color || c.colors)}
        .empty { padding: 16px; color: var(--secondary-text-color); text-align: center; }
`;
}

class AHLaatsteKansCard extends HTMLElement {
  setConfig(config) {
    this._config = {
      title: "Laatste Kansjes",
      min_discount: 0,
      sort: "discount",
      group_by_store: true,
      max_items: 0,
      columns: 0,
      show_images: true,
      show_controls: true,
      cart: true,
      view: "tiles",
      ...(config || {}),
    };
    this._ui = {
      text: "",
      // Discount filter: "min:40" = 40% or more, "eq:40" = exactly 40%.
      disc: Number(this._config.exact_discount)
        ? `eq:${Number(this._config.exact_discount)}`
        : `min:${Number(this._config.min_discount) || 0}`,
      minPrice: price(this._config.min_price),
      maxPrice: price(this._config.max_price),
      expiry: expiryValue(this._config.best_before),
      sort: SORTS[this._config.sort] ? this._config.sort : "discount",
      // `sort: group` was the old way to turn grouping on.
      group: !!this._config.group_by_category || this._config.sort === "group",
      view: this._config.view === "list" ? "list" : "tiles",
      // Only Laatste Kans products that are also in the bonus: the bonus comes on top of the sticker discount.
      bonus: !!this._config.only_bonus,
    };
    // What you chose in the card (Groeperen, discount, price, sort) survives a refresh, per card and per device.
    Object.assign(this._ui, this._loadUi());
    this._built = false;
    this._sig = null;
    this._cart = [];          // products behind the cart buttons, by index
    this._shown = [];         // products behind the pictures (product overview), by index
    this._onList = new Map(); // todo entity -> names of open items on that list (button is ticked)
    this._listsSig = null;
  }

  // Key per card: its title and which stores it shows, so two cards keep their own choices.
  _uiKey() {
    const c = this._config;
    return "ah-laatste-kans-card:" + JSON.stringify([c.title, c.stores, c.entities, c.store_select]);
  }

  _loadUi() {
    if (this._config.remember === false) return {};
    try {
      const saved = JSON.parse(localStorage.getItem(this._uiKey()) || "{}");
      const ui = {};
      if (typeof saved.group === "boolean") ui.group = saved.group;
      if (/^(min|eq):\d+$/.test(saved.disc || "")) ui.disc = saved.disc;
      if (SORTS[saved.sort]) ui.sort = saved.sort;
      for (const k of ["minPrice", "maxPrice"]) if (k in saved) ui[k] = price(saved[k]);
      if (typeof saved.expiry === "string") ui.expiry = expiryValue(saved.expiry);
      if (saved.view === "tiles" || saved.view === "list") ui.view = saved.view;
      if (typeof saved.bonus === "boolean") ui.bonus = saved.bonus;
      return ui;
    } catch (err) {
      return {};
    }
  }

  _uiChanged() {
    if (this._config.remember !== false) {
      const { group, disc, sort, minPrice, maxPrice, expiry, view, bonus } = this._ui;
      try {
        localStorage.setItem(this._uiKey(), JSON.stringify({ group, disc, sort, minPrice, maxPrice, expiry, view, bonus }));
      } catch (err) {
        /* private mode or storage full: just do not remember */
      }
    }
    this._renderList();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._built) this._build();
    const sig = [...this._entities(), ...this._selectEntities()]
      .map((id) => (hass.states[id] ? hass.states[id].last_updated : "x"))
      .join("|");
    if (sig !== this._sig) {
      this._sig = sig;
      this._renderList();
    }
    // The todo lists themselves: their state (open items) changes when something is added, ticked off or removed,
    // also from another device or the todo panel.
    const lists = this._todoLists();
    const listsSig = lists.map((id) => `${id}:${hass.states[id]?.last_updated}`).join("|");
    if (listsSig !== this._listsSig) {
      this._listsSig = listsSig;
      this._loadLists(lists);
    }
  }

  _todoLists() {
    if (!this._config.cart || !this._hass) return [];
    const ids = this._entities().map((id) => this._hass.states[id]?.attributes.todo_list).filter((id) => id && this._hass.states[id]);
    return [...new Set(ids)];
  }

  async _loadLists(lists) {
    const run = (this._listsRun = (this._listsRun || 0) + 1);
    const map = new Map();
    await Promise.all(
      lists.map(async (id) => {
        try {
          const res = await this._hass.callWS({ type: "todo/item/list", entity_id: id });
          map.set(id, new Set((res.items || []).filter((t) => t.status !== "completed").map((t) => t.summary)));
        } catch (err) {
          map.set(id, this._onList.get(id) || new Set());
        }
      })
    );
    if (run !== this._listsRun) return;  // a newer load is under way
    this._onList = map;
    this._renderList();
  }

  getCardSize() {
    return 8;
  }

  static getStubConfig() {
    return {};
  }

  // All store sensors this card may show: `entities`, or every store of the integration, narrowed by `stores`.
  _entities() {
    if (!this._hass) return [];
    let ids;
    if (Array.isArray(this._config.entities) && this._config.entities.length) {
      ids = this._config.entities;
    } else {
      ids = Object.keys(this._hass.states)
        .filter((id) => {
          const a = this._hass.states[id].attributes || {};
          return id.startsWith("sensor.") && a.integration === "ah_laatste_kans" && Array.isArray(a.items);
        })
        .sort();
    }
    const names = [].concat(this._config.stores || []).map((n) => String(n).trim().toLowerCase()).filter(Boolean);
    if (!names.length) return ids;
    return ids.filter((id) => {
      const a = (this._hass.states[id] || {}).attributes || {};
      const label = String(a.store || a.friendly_name || id).toLowerCase();
      return names.some((n) => label.includes(n));
    });
  }

  // The select entities that pick one store: one per hub (AH account / postcode) of the integration.
  _selectEntities() {
    const opt = this._config.store_select;
    if (!opt || !this._hass) return [];
    if (typeof opt === "string" || Array.isArray(opt)) return [].concat(opt).filter((id) => this._hass.states[id]);
    const reg = this._hass.entities || {};
    return Object.keys(this._hass.states)
      .filter((id) => id.startsWith("select.") && reg[id]?.platform === "ah_laatste_kans")
      .sort();
  }

  // The chosen store over all hubs: the first select that is not on 'Alle winkels'.
  _choice() {
    for (const id of this._selectEntities()) {
      const state = this._hass.states[id].state;
      if (state && state !== ALL_STORES && (this._hass.states[id].attributes.options || []).includes(state)) return state;
    }
    return ALL_STORES;
  }

  // Pick a store in the select of its own hub, and put the other hubs on 'Alle winkels'.
  _choose(option) {
    for (const id of this._selectEntities()) {
      const st = this._hass.states[id];
      const target = option !== ALL_STORES && (st.attributes.options || []).includes(option) ? option : ALL_STORES;
      if (st.state !== target) this._hass.callService("select", "select_option", { entity_id: id, option: target });
    }
  }

  // The stores to draw right now: the chosen one, or all of them.
  _shownStores() {
    const stores = this._entities().map((id) => this._hass.states[id]).filter(Boolean);
    const choice = this._choice();
    const chosen = stores.filter((st) => st.attributes.store === choice);
    // 'Alle winkels', or a store this card does not show: show all of this card's stores.
    return chosen.length ? chosen : stores;
  }

  _renderStorePicker() {
    const picker = this._root.getElementById("store");
    if (!picker) return;
    const selects = this._selectEntities();
    this._root.getElementById("storeField").hidden = !selects.length;
    if (!selects.length) return;
    // The stores of every hub, but only those this card may show.
    const allowed = new Set(this._entities().map((id) => this._hass.states[id]?.attributes.store));
    const options = [ALL_STORES];
    for (const id of selects) {
      for (const o of this._hass.states[id].attributes.options || []) {
        if (o !== ALL_STORES && allowed.has(o) && !options.includes(o)) options.push(o);
      }
    }
    const html = options.map((o) => `<option value="${esc(o)}">${esc(o)}</option>`).join("");
    if (picker.innerHTML !== html) picker.innerHTML = html;
    // A store this card does not show counts as 'Alle winkels' (see _shownStores).
    const choice = this._choice();
    picker.value = options.includes(choice) ? choice : ALL_STORES;
  }

  _build() {
    this._built = true;
    const root = this.attachShadow ? this.shadowRoot || this.attachShadow({ mode: "open" }) : this;
    const c = this._config;
    root.innerHTML = `
      <style>${cardCss(c)}</style>
      <ha-card>
        <div class="head"><div class="title">${esc(c.title)}</div>${c.store_select ? `<label class="field sel store-field" id="storeField" hidden><span class="lbl">Winkel</span><select id="store"></select></label>` : ""}<div class="count" id="count"></div>
          <div class="views" role="group" aria-label="Weergave">
            <button id="vTiles" title="Tegels"><ha-icon icon="mdi:view-grid-outline"></ha-icon></button>
            <button id="vList" title="Lijst"><ha-icon icon="mdi:view-list"></ha-icon></button>
          </div></div>
        ${
          c.show_controls
            ? `<div class="controls">
                 <div class="search"><ha-icon icon="mdi:magnify"></ha-icon><input id="q" type="search" placeholder="Zoek product of merk"></div>
                 <div class="row">
                   <label class="field"><span class="lbl">Groeperen</span>
                     <span class="val"><span id="grpText">Uit</span><input id="grp" type="checkbox" class="switch"></span></label>
                   <label class="field" title="Alleen kansjes die ook in de bonus zijn: bonus én stickerkorting"><span class="lbl">Extra bonus</span>
                     <span class="val"><span id="bonText">Uit</span><input id="bon" type="checkbox" class="switch"></span></label>
                   <label class="field sel"><span class="lbl">Korting</span>
                     <select id="min"><option value="min:0">Alle kortingen</option>
                       <optgroup label="Vanaf">${DISCOUNTS.slice(0, -1).map((v) => `<option value="min:${v}">≥ ${v}%</option>`).join("")}</optgroup>
                       <optgroup label="Precies">${DISCOUNTS.map((v) => `<option value="eq:${v}">${v}%</option>`).join("")}</optgroup>
                     </select></label>
                   <label class="field sel"><span class="lbl">THT</span>
                     <select id="tht">${EXPIRY.map(([group, opts, _]) =>
                       Array.isArray(opts)
                         ? `<optgroup label="${group}">${opts.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</optgroup>`
                         : `<option value="">${opts}</option>`).join("")}</select></label>
                   <div class="field price"><span class="lbl">Prijs (€)</span>
                     <span class="val"><input id="pmin" type="text" inputmode="decimal" placeholder="van" title="Nieuwe prijs vanaf">tot<input id="pmax" type="text" inputmode="decimal" placeholder="tot" title="Nieuwe prijs tot en met"></span></div>
                   <label class="field sel"><span class="lbl">Sorteren</span>
                     <select id="sort">${Object.entries(SORTS).map(([k, s]) => `<option value="${k}">${s.label}</option>`).join("")}</select></label>
                 </div>
               </div>`
            : ""
        }
        <div id="list"></div>
      </ha-card>
      <dialog class="ov" id="ov"></dialog>`;
    this._root = root;
    root.getElementById("list").addEventListener("click", (ev) => {
      const btn = ev.target.closest && ev.target.closest(".cart");
      if (btn) {
        ev.preventDefault();
        ev.stopPropagation();
        this._toggleCart(btn);
        return;
      }
      const pic = ev.target.closest && ev.target.closest(".img[data-p]");
      if (pic) {
        ev.preventDefault();
        this._openOverview(this._shown[Number(pic.dataset.p)]);
      }
    });
    const ov = root.getElementById("ov");
    ov.addEventListener("click", (ev) => {
      if (ev.target === ov || ev.target.closest(".x")) ov.close();  // outside the box or ×
      const cart = ev.target.closest(".ov-cart");
      if (cart) this._toggleCart(cart, true);
      const share = ev.target.closest(".ov-share");
      if (share) this._share(this._ovItem);
    });
    const setView = (view) => {
      this._ui.view = view;
      root.getElementById("vTiles").classList.toggle("on", view === "tiles");
      root.getElementById("vList").classList.toggle("on", view === "list");
    };
    setView(this._ui.view);
    root.getElementById("vTiles").addEventListener("click", () => { setView("tiles"); this._uiChanged(); });
    root.getElementById("vList").addEventListener("click", () => { setView("list"); this._uiChanged(); });
    const picker = root.getElementById("store");
    if (picker) {
      picker.addEventListener("change", () => this._choose(picker.value));
    }
    if (c.show_controls) {
      const q = root.getElementById("q");
      const min = root.getElementById("min");
      const sort = root.getElementById("sort");
      if (![...min.options].some((o) => o.value === this._ui.disc)) {
        const [kind, v] = this._ui.disc.split(":");
        min.insertAdjacentHTML("beforeend", `<option value="${this._ui.disc}">${kind === "eq" ? "" : "≥ "}${v}%</option>`);
      }
      min.value = this._ui.disc;
      const pmin = root.getElementById("pmin");
      const pmax = root.getElementById("pmax");
      pmin.value = priceText(this._ui.minPrice);
      pmax.value = priceText(this._ui.maxPrice);
      pmin.addEventListener("input", () => { this._ui.minPrice = price(pmin.value); this._uiChanged(); });
      pmax.addEventListener("input", () => { this._ui.maxPrice = price(pmax.value); this._uiChanged(); });
      sort.value = this._ui.sort;
      const tht = root.getElementById("tht");
      tht.value = this._ui.expiry;
      tht.addEventListener("change", () => { this._ui.expiry = tht.value; this._uiChanged(); });
      const grp = root.getElementById("grp");
      const grpText = root.getElementById("grpText");
      grp.checked = this._ui.group;
      grpText.textContent = grp.checked ? "Aan" : "Uit";
      grp.addEventListener("change", () => {
        this._ui.group = grp.checked;
        grpText.textContent = grp.checked ? "Aan" : "Uit";
        this._uiChanged();
      });
      const bon = root.getElementById("bon");
      const bonText = root.getElementById("bonText");
      bon.checked = this._ui.bonus;
      bonText.textContent = bon.checked ? "Aan" : "Uit";
      bon.addEventListener("change", () => {
        this._ui.bonus = bon.checked;
        bonText.textContent = bon.checked ? "Aan" : "Uit";
        this._uiChanged();
      });
      q.addEventListener("input", () => { this._ui.text = q.value; this._renderList(); });
      min.addEventListener("change", () => { this._ui.disc = min.value; this._uiChanged(); });
      sort.addEventListener("change", () => { this._ui.sort = sort.value; this._uiChanged(); });
    }
  }

  _filter(items) {
    const text = this._ui.text.trim().toLowerCase();
    const [kind, value] = this._ui.disc.split(":");
    const disc = Number(value) || 0;
    const { minPrice, maxPrice } = this._ui;
    return items
      .filter((i) => (kind === "eq" ? (i.discount || 0) === disc : (i.discount || 0) >= disc))
      .filter((i) => minPrice === null || (i.price ?? -1) >= minPrice - 0.001)
      .filter((i) => maxPrice === null || (i.price ?? Infinity) <= maxPrice + 0.001)
      .filter((i) => expiryMatch(this._ui.expiry, i.expires))
      .filter((i) => !this._ui.bonus || !!i.bonus)
      .filter((i) => !text || `${i.title} ${i.brand}`.toLowerCase().includes(text))
      .sort(this._ui.group
        ? ((byGroup) => (a, b) => byGroup(a, b) || SORTS[this._ui.sort].fn(a, b))(groupCompare(this._config.group_order))
        : SORTS[this._ui.sort].fn);
  }

  _listName(i) {
    return `Koopjes (${i.discount}%) ${i.title}`;
  }

  _isOnList(i, todo) {
    return !!this._onList.get(todo)?.has(this._listName(i));
  }

  _setCartButton(btn, done) {
    btn.classList.toggle("done", done);
    btn.querySelector("ha-icon").setAttribute("icon", done ? "mdi:cart-check" : "mdi:cart-plus");
    btn.title = done ? "Staat op je lijst (tik om weg te halen)" : "Op de boodschappenlijst";
    const text = btn.querySelector(".txt");
    if (text) text.textContent = done ? "Op je lijst" : "Op boodschappenlijst";
  }

  // First tap: on the todo list. Tap again: off the list.
  async _toggleCart(btn, fromOverview = false) {
    if (fromOverview) {
      await this._toggleCartItem(btn, this._ovItem);
      this._renderList();  // the tick on the tile follows
      return;
    }
    const entry = this._cart[Number(btn.dataset.i)];
    if (entry) await this._toggleCartItem(btn, entry.item);
  }

  async _toggleCartItem(btn, item) {
    const entry = item && item._todo && this._hass.states[item._todo] ? { item, todo: item._todo } : null;
    if (!entry || btn.disabled) return;
    const { item: i, todo } = entry;
    const name = this._listName(i);
    if (!this._onList.has(todo)) this._onList.set(todo, new Set());
    const names = this._onList.get(todo);
    btn.disabled = true;
    if (names.has(name)) {
      try {
        await this._hass.callService("todo", "remove_item", { entity_id: todo, item: name });
        names.delete(name);
        this._setCartButton(btn, false);
        this._toast(`Van de lijst gehaald: ${name}`);
      } catch (err) {
        this._toast(`Weghalen mislukt: ${err.message || err}`);
      }
      btn.disabled = false;
      return;
    }
    const data = { entity_id: todo, item: name };
    // Price, store and date as the item's description, when the list supports that (64 = SET_DESCRIPTION_ON_ITEM).
    const features = this._hass.states[todo]?.attributes.supported_features || 0;
    if (features & 64) data.description = this._cartDescription(i);
    try {
      await this._hass.callService("todo", "add_item", data);
      names.add(name);
      this._setCartButton(btn, true);
      this._toast(`Op de lijst: ${name}`);
    } catch (err) {
      this._toast(`Toevoegen mislukt: ${err.message || err}`);
    }
    btn.disabled = false;
  }

  // ---- product overview (tap on the picture) ----

  async _openOverview(item) {
    if (!item) return;
    const ov = this._root.getElementById("ov");
    this._ovItem = item;
    this._renderOverview(item, null);
    if (!ov.open) ov.showModal ? ov.showModal() : ov.setAttribute("open", "");
    try {
      const info = await this._hass.callWS({ type: "ah_laatste_kans/product", product_id: item.product_id, store_id: item._store_id });
      if (this._ovItem === item) this._renderOverview(item, info);
    } catch (err) {
      if (this._ovItem === item) this._renderOverview(item, { error: err.message || String(err) });
    }
  }

  _renderOverview(i, info) {
    const ov = this._root.getElementById("ov");
    const d = (info && info.details) || {};
    const days = daysLeft(i.expires);
    const exp = days === null ? "" : days < 0 ? "Verlopen" : days === 0 ? "Laatste kans - vandaag!" : days === 1 ? "Bijna verlopen - morgen" : `THT ${dateText(i.expires, { weekday: "long", day: "numeric", month: "long" })}`;
    const st = this._entities().map((id) => this._hass.states[id]).find((s) => s && s.attributes.store_id === i._store_id);
    const mins = st ? Math.round((Date.now() - new Date(st.last_updated)) / 60000) : null;
    const updated = mins === null ? "" : mins < 1 ? "net bijgewerkt" : mins < 60 ? `${mins} min geleden bijgewerkt` : `${Math.round(mins / 60)} uur geleden bijgewerkt`;
    const todo = i._todo && this._hass.states[i._todo] && this._config.cart ? i._todo : null;
    const onList = todo && this._isOnList(i, todo);
    const facts = [
      exp && `<span class="${days !== null && days <= 0 ? "urgent" : ""}">⏳ ${esc(exp)}</span>`,
      i.stock ? `<span>📦 ${esc(i.stock)} op voorraad</span>` : "",
      i._store_name ? `<span>📍 ${esc(i._store_name)}</span>` : "",
      updated && `<span>🔄 ${esc(updated)}</span>`,
    ].filter(Boolean).join("");
    const sub = [i.unit, category(i)].filter(Boolean).join(" · ");
    let boxes = "";
    if (!info) {
      boxes = `<div class="muted">Bonus- en Laatste Kans-historie laden…</div>`;
    } else if (info.error) {
      boxes = `<div class="muted">Geen historie beschikbaar (${esc(info.error)}). Na de volgende update van de integratie wel.</div>`;
    } else {
      boxes = this._kansBox(info) + this._bonusBox(info);
    }
    ov.innerHTML = `<div class="ov-in">
      <button class="x" title="Sluiten" aria-label="Sluiten">×</button>
      <div class="top">
        <div class="pic">${i.image ? `<img src="${esc(i.image)}" alt="">` : `<span class="ph">🛒</span>`}</div>
        <div>
          <h2>${esc(i.title)}</h2>
          <div class="sub">${esc(sub)}</div>
          <div class="pline"><span class="big">${euro(i.price)}</span>${i.was ? `<span class="was">${euro(i.was)}</span>` : ""}
            <span class="pct">-${esc(i.discount)}%</span><span class="lk">Laatste kans</span></div>
          <div class="pline">${dietHtml(i.diet || d.diet)}${nutriHtml(i.nutri || d.nutri)}${i.brand ? `<span class="muted">${esc(i.brand)}</span>` : ""}</div>
        </div>
      </div>
      <div class="facts">${facts}</div>
      <div class="btns">
        ${i.url ? `<a class="btn" href="${esc(i.url)}" target="_blank" rel="noreferrer"><ha-icon icon="mdi:open-in-new"></ha-icon>Bekijk bij AH</a>` : ""}
        ${todo ? `<button class="btn fill ov-cart${onList ? " done" : ""}"><ha-icon icon="mdi:cart-${onList ? "check" : "plus"}"></ha-icon><span class="txt">${onList ? "Op je lijst" : "Op boodschappenlijst"}</span></button>` : ""}
        ${i.url ? `<button class="btn ov-share"><ha-icon icon="mdi:share-variant"></ha-icon>Deel</button>` : ""}
      </div>
      ${boxes}
      ${d.description ? `<div class="desc">${esc(d.description)}</div>` : ""}
    </div>`;
  }

  _kansBox(info) {
    const n = info.kans_30d || 0;
    const [head, text] = kansRate(n);
    const since = info.first_seen && dayDiff(info.first_seen) > -29
      ? ` Gemeten sinds ${dateText(info.first_seen, { day: "numeric", month: "long" })}, dus nog maar ${1 - dayDiff(info.first_seen)} dag${dayDiff(info.first_seen) === 0 ? "" : "en"}.`
      : "";
    const elsewhere = info.kans_stores > 1 ? ` In al je winkels samen: ${info.kans_30d_all} dag${info.kans_30d_all === 1 ? "" : "en"}.` : "";
    return `<div class="box"><b class="h">⏱️ ${head} (${n}× in 30d)</b> Op ${n} dag${n === 1 ? "" : "en"} van de laatste 30 met een Laatste Kans-sticker in deze winkel. ${text}${elsewhere}${since}</div>`;
  }

  _bonusBox(info) {
    const b = info.bonus || {};
    const period = (p) => `${dateText(p.start)} t/m ${dateText(p.end)}`;
    let html = "";
    const now = info.bonus_now;
    if (now) {
      html += `<div class="box green"><b class="h">🏷️ Nu in de bonus: ${esc(now.label)}</b> ${now.end ? `Van ${period(now)}.` : "Vast voordeel, zonder einddatum."}</div>`;
    }
    const next = info.bonus_next;
    if (next) {
      const left = dayDiff(next.start);
      html += `<div class="box blue"><b class="h">📣 Binnenkort in de bonus: ${esc(next.label)}</b>
        Van ${period(next)}${left > 0 ? ` (over ${left} dag${left === 1 ? "" : "en"})` : ""} · ${esc(next.title)}${next.store_only ? " · alleen in de winkel" : ""}.</div>`;
    }
    if (b.status === "predicted") {
      const weeks = Math.round(b.every_days / 7);
      const left = dayDiff(b.next_start);
      html += `<div class="box blue"><b class="h">📅 Volgende bonus verwacht: ${dateText(b.next_start, { weekday: "short", day: "numeric", month: "long" })} t/m ${dateText(b.next_end)}</b>
        ${left > 0 ? `Over ${left} dag${left === 1 ? "" : "en"}. ` : ""}Komt ongeveer elke ${weeks >= 2 ? `${weeks} weken` : `${b.every_days} dagen`} terug
        (${b.regular ? "regelmatig" : `onregelmatig: tussen ${b.min_days} en ${b.max_days} dagen`}), op basis van ${b.count} bonusperiodes.</div>`;
    } else {
      const seen = b.count || 0;
      const dots = "●".repeat(Math.min(seen, b.needed)) + "○".repeat(Math.max(0, b.needed - seen));
      const last = b.last || (b.periods || []).slice(-1)[0];
      const rest = b.needed - seen;
      html += `<div class="box"><b class="h">🔬 Leerfase · <span class="dots">[${dots}]</span> ${seen} van ${b.needed} bonusperiodes</b>
        ${last ? `Laatste bonus was van ${period(last)}. ` : `Nog geen bonus gezien${(info.folder_since || info.first_seen) ? ` sinds ${dateText(info.folder_since || info.first_seen, { day: "numeric", month: "long" })}` : ""}. `}
        Na nog ${rest} bonusperiode${rest === 1 ? "" : "s"} kan de herhalingscyclus voorspeld worden.</div>`;
    }
    const hist = (b.periods || []).slice().reverse().slice(0, 6);
    if (hist.length) {
      html += `<div class="muted">Bonusgeschiedenis${info.folder_since ? ` (bonusfolder gevolgd sinds ${dateText(info.folder_since, { day: "numeric", month: "long", year: "numeric" })})` : ""}:<ul class="hist">${hist.map((p) => `<li>${period(p)} · ${esc(p.label || "Bonus")}</li>`).join("")}</ul></div>`;
    }
    return html;
  }

  async _share(i) {
    if (!i || !i.url) return;
    const text = `${i.title}: ${euro(i.price)} (-${i.discount}%) bij ${i._store_name || "AH"}`;
    try {
      if (navigator.share) await navigator.share({ title: i.title, text, url: i.url });
      else {
        await navigator.clipboard.writeText(`${text}\n${i.url}`);
        this._toast("Link gekopieerd");
      }
    } catch (err) {
      /* cancelled */
    }
  }

  _cartDescription(i) {
    return [
      [i.brand, i.unit].filter(Boolean).join(" · "),
      `${euro(i.price)}${i.was ? ` (was ${euro(i.was)})` : ""}`,
      i.bonus ? `Ook bonus: ${i.bonus}` : "",
      i._store_name,
      expiryInfo(i.expires).text,
    ].filter(Boolean).join("\n");
  }

  _toast(message) {
    this.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
  }

  _itemHtml(i, storeName) {
    const exp = expiryInfo(i.expires);
    this._shown.push(i);
    const n = this._shown.length - 1;
    const img = this._config.show_images
      ? `<button class="img" data-p="${n}" title="Productoverzicht">${i.image ? `<img loading="lazy" src="${esc(i.image)}" alt="">` : `<span class="ph">🛒</span>`}${dietHtml(i.diet)}${i.bonus ? `<span class="bonus-tag" title="${esc(i.bonus)}">Bonus</span>` : i.bonus_next ? `<span class="bonus-tag next" title="Komt in de bonus">Bonus ${esc(dateText(i.bonus_next, { weekday: "short", day: "numeric", month: "numeric" }))}</span>` : ""}</button>`
      : "";
    const tag = i.url ? "a" : "div";
    const href = i.url ? ` href="${esc(i.url)}" target="_blank" rel="noreferrer" title="Bekijk bij AH"` : "";
    return `<div class="item">
      ${img}
      ${this._cartHtml(i)}
      <span class="sticker${i.discount >= 50 ? " hot" : ""}">-${esc(i.discount)}%</span>
      <${tag} class="info"${href}>
        <div class="t">${esc(i.title)}</div>
        <div class="muted brand">${esc([i.brand, i.unit].filter(Boolean).join(" · "))}</div>
        ${!this._config.show_images && i.diet ? `<div>${dietHtml(i.diet)}</div>` : ""}
        <div class="prices">${i.was ? `<span class="was">${euro(i.was)}</span>` : ""}<span class="now">${euro(i.price)}</span></div>
        <div class="row"><span class="${exp.urgent ? "urgent" : ""}">${esc(exp.text)}</span>${i.stock ? `<span class="stock">×${esc(i.stock)}</span>` : ""}</div>
        ${storeName ? `<div class="muted">${esc(storeName)}</div>` : ""}
      </${tag}>
    </div>`;
  }

  // List view: picture = overview, text = AH, cart in front.
  _rowHtml(i, storeName) {
    this._shown.push(i);
    const n = this._shown.length - 1;
    const days = daysLeft(i.expires);
    const exp = days === null ? "" : days < 0 ? "Verlopen" : days === 0 ? "Laatste kans - vandaag!" : days === 1 ? "Bijna verlopen - morgen" : `Over ${days} dagen`;
    const expCls = days === null ? "" : days <= 0 ? " urgent" : days === 1 ? " soon" : "";
    const tag = i.url ? "a" : "div";
    const href = i.url ? ` href="${esc(i.url)}" target="_blank" rel="noreferrer" title="Bekijk bij AH"` : "";
    const cart = this._cartHtml(i) || `<span class="cart-ph"></span>`;
    return `<div class="lrow item">
      ${cart}
      <button class="img" data-p="${n}" title="Productoverzicht">${i.image ? `<img loading="lazy" src="${esc(i.image)}" alt="">` : `<span class="ph">🛒</span>`}</button>
      <${tag} class="info"${href}>
        <div class="tags"><span class="t">${esc(i.title)}</span>${dietHtml(i.diet)}</div>
        <div class="muted brand">${esc([i.brand, i.unit].filter(Boolean).join(" · "))}${storeName ? ` · ${esc(storeName)}` : ""}</div>
      </${tag}>
      <span class="c-cat"><span class="chip cat" title="${esc(category(i))}">${esc(category(i))}</span></span>
      <span class="c-disc"><span class="chip disc${i.discount >= 50 ? "" : " mid"}">-${esc(i.discount)}%</span></span>
      <span class="prices c-price">${i.was ? `<span class="was">${euro(i.was)}</span>` : ""}<span class="now">${euro(i.price)}</span></span>
      <span class="c-nutri">${nutriHtml(i.nutri)}</span>
      <span class="c-exp">${exp ? `<span class="chip exp${expCls}">${esc(exp)}</span>` : ""}</span>
      <span class="c-stock stock-n" title="Op voorraad">${i.stock ? esc(i.stock) : ""}</span>
    </div>`;
  }

  _cartHtml(i) {
    const todo = i._todo;
    if (!this._config.cart || !todo || !this._hass.states[todo]) return "";
    const done = this._isOnList(i, todo);
    this._cart.push({ item: i, todo });
    return `<button class="cart${done ? " done" : ""}" data-i="${this._cart.length - 1}"
      title="${done ? "Staat op je lijst (tik om weg te halen)" : "Op de boodschappenlijst"}"><ha-icon icon="mdi:cart-${done ? "check" : "plus"}"></ha-icon></button>`;
  }

  // One grid, or when grouping a header and a grid per product group.
  _gridHtml(items, tile) {
    const wrap = this._ui.view === "list" ? "rows" : "grid";
    if (this._ui.view === "list") tile = (i) => this._rowHtml(i, this._config.group_by_store ? null : i._store);
    if (!this._ui.group) return `<div class="${wrap}">${items.map(tile).join("")}</div>`;
    const groups = new Map();
    for (const i of items) {
      const cat = category(i);
      if (!groups.has(cat)) groups.set(cat, []);
      groups.get(cat).push(i);
    }
    return [...groups]
      .map(([cat, list]) => `<div class="cat-h">${esc(cat)}<span class="muted">${list.length}</span></div><div class="${wrap}">${list.map(tile).join("")}</div>`)
      .join("");
  }

  _renderList() {
    if (!this._root || !this._hass) return;
    this._cart = [];
    this._shown = [];
    const list = this._root.getElementById("list");
    this._renderStorePicker();
    const stores = this._shownStores();
    if (!stores.length) {
      list.innerHTML = `<div class="empty">Geen AH Laatste Kans-winkels gevonden. Voeg de integratie toe of kies winkels.</div>`;
      this._root.getElementById("count").textContent = "";
      return;
    }
    // Grouped always shows everything: a limit would cut off the last groups.
    const max = this._ui.group ? 0 : Number(this._config.max_items) || 0;
    let total = 0;
    let html = "";
    if (this._config.group_by_store) {
      for (const st of stores) {
        const a = st.attributes;
        const extra = { _store: a.store, _store_name: a.store, _store_id: a.store_id, _todo: a.todo_list };
        let items = this._filter((a.items || []).map((i) => ({ ...i, ...extra })));
        total += items.length;
        if (max) items = items.slice(0, max);
        html += `<div class="store">
          <div class="store-h"><b>${esc(a.store || a.friendly_name)}</b><span class="muted">${items.length} producten</span>
          ${a.error ? `<span class="warn" title="${esc(a.error)}">⚠︎ verouderd</span>` : ""}</div>
          ${items.length ? this._gridHtml(items, (i) => this._itemHtml(i)) : `<div class="muted">Niets dat past bij je filter.</div>`}
        </div>`;
      }
    } else {
      let all = [];
      for (const st of stores) for (const i of st.attributes.items || []) all.push({ ...i, _store: st.attributes.store, _store_name: st.attributes.store, _store_id: st.attributes.store_id, _todo: st.attributes.todo_list });
      all = this._filter(all);
      total = all.length;
      if (max) all = all.slice(0, max);
      html = all.length
        ? `<div class="store">${this._gridHtml(all, (i) => this._itemHtml(i, i._store))}</div>`
        : `<div class="empty">Niets dat past bij je filter.</div>`;
    }
    list.innerHTML = html;
    this._root.getElementById("count").textContent = `${total} kansjes · ${stores.length} winkel${stores.length === 1 ? "" : "s"}`;
  }
}

/*
 * AH Bonus card: the complete bonus folder of this week and next week (the same in every store).
 *
 *   type: custom:ah-bonus-card
 *   # all optional:
 *   title: Bonus
 *   week: now                # now (this week) | next (next week, from Friday) | all
 *   sort: name               # name | price | ending | count | category
 *   group_by_category: false # per product group; switch "Groeperen" in the card
 *   group_order: [Vlees, Vis] # these groups first, the rest after them
 *   deal: "2e gratis"        # only this kind of deal; the list "Korting" in the card holds the deals of the week
 *   min_price: 0.50          # cheapest product of the promotion from ...
 *   max_price: 3             # ... up to and including (euro)
 *   view: tiles              # tiles | list
 *   max_items: 0, columns, tile_width, image_size, show_images, show_controls, remember, cart, fonts, color:
 *                            # as in the Laatste Kans card
 *
 * Tap the picture for the promotion with all its products and prices; tap the text to open it at AH; the cart
 * button puts "Bonus (2 voor 2.99) Alle Bonduelle ..." on the shopping list chosen in the integration settings.
 */
const BONUS_SORTS = {
  name: { label: "Naam", fn: (a, b) => a.title.localeCompare(b.title, "nl") },
  price: { label: "Laagste prijs", fn: (a, b) => (a.price ?? 999) - (b.price ?? 999) },
  ending: { label: "Eerst afgelopen", fn: (a, b) => a.end.localeCompare(b.end) || a.title.localeCompare(b.title, "nl") },
  count: { label: "Meeste producten", fn: (a, b) => b.count - a.count },
  category: { label: "Productgroep", fn: (a, b) => category(a).localeCompare(category(b), "nl") || a.title.localeCompare(b.title, "nl") },
};
/*
 * The kind of deal, for the list "Korting": a price is left out, so "2 voor 3.99" and "2 voor 4.00" are both
 * "2 voor …", "voor 1.49" is "Voor …", "per 100 gram 0.99" is "Per 100 gram …", "€1.50 korting" is "€ korting".
 * Percentages stay apart.
 */
function dealKind(label) {
  const l = String(label || "Bonus").trim().replace(/\s*(…|\.\.\.)$/, " 0"); // "2 voor" or "2 voor …" in YAML
  const price = "\\d+(?:[.,]\\d{1,2})?";
  let m;
  if ((m = l.match(new RegExp(`^(\\d+) voor ${price}$`, "i")))) return `${m[1]} voor …`;
  if ((m = l.match(new RegExp(`^(\\d+ stuks) ${price}$`, "i")))) return `${m[1]} …`;
  if ((m = l.match(new RegExp(`^(per .+?) ${price}$`, "i")))) return `${m[1][0].toUpperCase()}${m[1].slice(1)} …`;
  if (new RegExp(`^voor ${price}$`, "i").test(l)) return "Voor …";
  if (new RegExp(`^€ ?${price} korting$`, "i").test(l) || /^€ ?(korting)?$/i.test(l)) return "€ korting";
  if ((m = l.match(/^(\d+ voor|voor|\d+ stuks|per .+)$/i))) return dealKind(`${m[1]} 0`); // YAML without a price
  return l.replace(/ 0$/, "");
}
const BONUS_WEEKS = { now: "Deze week", next: "Volgende week", all: "Beide weken" };

class AHBonusCard extends AHLaatsteKansCard {
  setConfig(config) {
    this._config = {
      title: "Bonus", sort: "name", week: "now", max_items: 0, columns: 0, show_images: true,
      show_controls: true, cart: true, view: "tiles", ...(config || {}),
    };
    const c = this._config;
    this._ui = {
      text: "",
      group: !!c.group_by_category,
      week: BONUS_WEEKS[c.week] ? c.week : "now",
      deal: c.deal ? dealKind(c.deal) : "",
      minPrice: price(c.min_price),
      maxPrice: price(c.max_price),
      sort: BONUS_SORTS[c.sort] ? c.sort : "name",
      view: c.view === "list" ? "list" : "tiles",
    };
    Object.assign(this._ui, this._loadUi());
    this._built = false;
    this._data = null;
    this._dataSig = null;
    this._cart = [];
    this._shown = [];
    this._onList = new Map();
    this._listsSig = null;
  }

  _uiKey() {
    return "ah-bonus-card:" + JSON.stringify([this._config.title, this._config.country]);
  }

  _loadUi() {
    if (this._config.remember === false) return {};
    try {
      const saved = JSON.parse(localStorage.getItem(this._uiKey()) || "{}");
      const ui = {};
      if (typeof saved.group === "boolean") ui.group = saved.group;
      if (BONUS_WEEKS[saved.week]) ui.week = saved.week;
      if (typeof saved.deal === "string") ui.deal = saved.deal && dealKind(saved.deal);
      if (BONUS_SORTS[saved.sort]) ui.sort = saved.sort;
      if (saved.view === "tiles" || saved.view === "list") ui.view = saved.view;
      for (const k of ["minPrice", "maxPrice"]) if (k in saved) ui[k] = price(saved[k]);
      return ui;
    } catch (err) {
      return {};
    }
  }

  _uiChanged() {
    if (this._config.remember !== false) {
      const { group, week, deal, sort, minPrice, maxPrice, view } = this._ui;
      try {
        localStorage.setItem(this._uiKey(), JSON.stringify({ group, week, deal, sort, minPrice, maxPrice, view }));
      } catch (err) {
        /* not remembered */
      }
    }
    this._renderList();
  }

  // The bonus sensor(s) of the integration: their 'updated' says when the folder changed.
  _bonusSensors() {
    if (!this._hass) return [];
    return Object.keys(this._hass.states)
      .filter((id) => {
        const a = this._hass.states[id].attributes || {};
        return id.startsWith("sensor.") && a.bonus_folder && (!this._config.country || a.country === this._config.country);
      })
      .sort();
  }

  _entities() {
    return this._bonusSensors();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._built) this._build();
    const sensors = this._bonusSensors();
    const sig = sensors.map((id) => hass.states[id].attributes.updated).join("|");
    if (sig !== this._dataSig) {
      this._dataSig = sig;
      this._load();
    }
    // Laatste Kans products in your stores: a promotion with one of them gets an extra label.
    const lkSig = Object.keys(hass.states).filter((id) => hass.states[id].attributes?.integration === "ah_laatste_kans" && Array.isArray(hass.states[id].attributes.items))
      .map((id) => hass.states[id].last_updated).join("|");
    if (lkSig !== this._lkSig) {
      this._lkSig = lkSig;
      this._lk = new Set();
      for (const st of Object.values(hass.states)) {
        if (st.attributes?.integration === "ah_laatste_kans" && Array.isArray(st.attributes.items)) {
          for (const i of st.attributes.items) this._lk.add(i.product_id);
        }
      }
      this._renderList();
    }
    const lists = this._todoLists();
    const listsSig = lists.map((id) => `${id}:${hass.states[id]?.last_updated}`).join("|");
    if (listsSig !== this._listsSig) {
      this._listsSig = listsSig;
      this._loadLists(lists);
    }
  }

  async _load() {
    if (!this._hass) return;
    try {
      const msg = { type: "ah_laatste_kans/bonus" };
      if (this._config.country) msg.country = this._config.country;
      this._data = await this._hass.callWS(msg);
    } catch (err) {
      this._data = { error: err.message || String(err), weeks: [], promotions: [] };
    }
    this._renderList();
  }

  _build() {
    this._built = true;
    const root = this.shadowRoot || this.attachShadow({ mode: "open" });
    const c = this._config;
    root.innerHTML = `
      <style>${cardCss(c)}
        .sticker.bonus { background: #ff7900; transform: none; border-radius: 8px; max-width: calc(100% - 60px); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .controls .row.bonus-row { grid-template-columns: minmax(0, 0.8fr) minmax(0, 1fr) minmax(0, 1.2fr) minmax(0, 1.2fr) minmax(0, 1fr); }
        @container (max-width: 700px) { .controls .row.bonus-row { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); } }
        .chip.lab { background: #ff7900; color: #fff; }
        .chip.lk { background: #d32f2f; color: #fff; }
        .chip.next { background: #0a7fd8; color: #fff; }
        .item .lkline { margin-top: 2px; }
        .brow.item {
          display: grid; align-items: center; gap: 10px; padding: 8px 4px; border: none; border-radius: 0; background: none;
          border-bottom: 1px solid var(--divider-color);
          grid-template-columns: 40px 56px minmax(0, 2.6fr) minmax(0, 1fr) minmax(0, 0.9fr) minmax(0, 1.2fr);
        }
        .brow .cart { position: static; width: 36px; height: 36px; border-radius: 50%; }
        .brow .cart-ph { width: 36px; }
        .brow .img { height: 56px; width: 56px; }
        .brow .t { min-height: 0; }
        .brow .info { gap: 2px; }
        .brow .prices { flex-wrap: wrap; gap: 4px 6px; }
        @container (max-width: 520px) {
          .brow.item {
            grid-template-columns: 36px 56px auto minmax(0, 1fr); row-gap: 4px;
            grid-template-areas: "cart img info info" "cart img lab price" "cart img when when";
          }
          .brow > .cart, .brow > .cart-ph { grid-area: cart; }
          .brow > .img { grid-area: img; }
          .brow > .info { grid-area: info; }
          .brow > .c-lab { grid-area: lab; }
          .brow > .c-price { grid-area: price; white-space: nowrap; }
          .brow > .c-when { grid-area: when; }
        }
        .ov .plist { display: flex; flex-direction: column; }
        .ov .prow { display: grid; grid-template-columns: 44px minmax(0, 1fr) auto; gap: 10px; align-items: center; padding: 6px 0; border-top: 1px solid var(--divider-color); color: inherit; text-decoration: none; }
        .ov .prow.has-cart { grid-template-columns: 34px 44px minmax(0, 1fr) auto; }
        .ov .prow .plink { display: contents; color: inherit; text-decoration: none; }
        .ov .prow .pcart { position: static; width: 34px; height: 34px; border-radius: 50%; --mdc-icon-size: 19px; }
        .ov .prow:hover .pt { text-decoration: underline; }
        .ov .prow .pic { width: 44px; height: 44px; border-radius: 8px; }
        .ov .prow .pt { font-weight: 600; font-size: 0.95em; }
        .ov .prow .pp { text-align: right; white-space: nowrap; }
        .ov .prow .pp .now { font-size: 1em; }
      </style>
      <ha-card>
        <div class="head"><div class="title">${esc(c.title)}</div><div class="count" id="count"></div>
          <div class="views" role="group" aria-label="Weergave">
            <button id="vTiles" title="Tegels"><ha-icon icon="mdi:view-grid-outline"></ha-icon></button>
            <button id="vList" title="Lijst"><ha-icon icon="mdi:view-list"></ha-icon></button>
          </div></div>
        ${c.show_controls ? `<div class="controls">
          <div class="search"><ha-icon icon="mdi:magnify"></ha-icon><input id="q" type="search" placeholder="Zoek aanbieding, product of merk"></div>
          <div class="row bonus-row">
            <label class="field"><span class="lbl">Groeperen</span>
              <span class="val"><span id="grpText">Uit</span><input id="grp" type="checkbox" class="switch"></span></label>
            <label class="field sel"><span class="lbl">Week</span>
              <select id="week">${Object.entries(BONUS_WEEKS).map(([k, l]) => `<option value="${k}">${l}</option>`).join("")}</select></label>
            <label class="field sel"><span class="lbl">Korting</span>
              <select id="deal"><option value="">Alle kortingen</option></select></label>
            <div class="field price"><span class="lbl">Prijs (€)</span>
              <span class="val"><input id="pmin" type="text" inputmode="decimal" placeholder="van" title="Goedkoopste product vanaf">tot<input id="pmax" type="text" inputmode="decimal" placeholder="tot" title="Goedkoopste product tot en met"></span></div>
            <label class="field sel"><span class="lbl">Sorteren</span>
              <select id="sort">${Object.entries(BONUS_SORTS).map(([k, s]) => `<option value="${k}">${s.label}</option>`).join("")}</select></label>
          </div></div>` : ""}
        <div id="list"></div>
      </ha-card>
      <dialog class="ov" id="ov"></dialog>`;
    this._root = root;
    root.getElementById("list").addEventListener("click", (ev) => {
      const btn = ev.target.closest && ev.target.closest(".cart");
      if (btn) {
        ev.preventDefault();
        this._toggleCart(btn);
        return;
      }
      const pic = ev.target.closest && ev.target.closest(".img[data-p]");
      if (pic) {
        ev.preventDefault();
        this._openOverview(this._shown[Number(pic.dataset.p)]);
      }
    });
    const ov = root.getElementById("ov");
    ov.addEventListener("click", (ev) => {
      if (ev.target === ov || ev.target.closest(".x")) ov.close();
      const cart = ev.target.closest(".ov-cart");
      if (cart) this._toggleCart(cart, true);
      const pcart = ev.target.closest(".pcart");
      if (pcart) this._toggleCartItem(pcart, this._ovProducts[Number(pcart.dataset.k)]);
      const share = ev.target.closest(".ov-share");
      if (share) this._share(this._ovItem);
    });
    const setView = (view) => {
      this._ui.view = view;
      root.getElementById("vTiles").classList.toggle("on", view === "tiles");
      root.getElementById("vList").classList.toggle("on", view === "list");
    };
    setView(this._ui.view);
    root.getElementById("vTiles").addEventListener("click", () => { setView("tiles"); this._uiChanged(); });
    root.getElementById("vList").addEventListener("click", () => { setView("list"); this._uiChanged(); });
    if (c.show_controls) {
      const q = root.getElementById("q");
      q.addEventListener("input", () => { this._ui.text = q.value; this._renderList(); });
      const grp = root.getElementById("grp");
      const grpText = root.getElementById("grpText");
      grp.checked = this._ui.group;
      grpText.textContent = grp.checked ? "Aan" : "Uit";
      grp.addEventListener("change", () => { this._ui.group = grp.checked; grpText.textContent = grp.checked ? "Aan" : "Uit"; this._uiChanged(); });
      const week = root.getElementById("week");
      week.value = this._ui.week;
      week.addEventListener("change", () => { this._ui.week = week.value; this._uiChanged(); });
      const deal = root.getElementById("deal");
      deal.addEventListener("change", () => { this._ui.deal = deal.value; this._uiChanged(); });
      this._dealSig = null;
      const sort = root.getElementById("sort");
      sort.value = this._ui.sort;
      sort.addEventListener("change", () => { this._ui.sort = sort.value; this._uiChanged(); });
      const pmin = root.getElementById("pmin");
      const pmax = root.getElementById("pmax");
      pmin.value = priceText(this._ui.minPrice);
      pmax.value = priceText(this._ui.maxPrice);
      pmin.addEventListener("input", () => { this._ui.minPrice = price(pmin.value); this._uiChanged(); });
      pmax.addEventListener("input", () => { this._ui.maxPrice = price(pmax.value); this._uiChanged(); });
    }
  }

  _todoLists() {
    if (!this._config.cart || !this._hass) return [];
    const ids = this._bonusSensors().map((id) => this._hass.states[id]?.attributes.todo_list).filter((id) => id && this._hass.states[id]);
    return [...new Set(ids)];
  }

  _listName(i) {
    return `Bonus (${i.label}) ${i.title}`;
  }

  _cartDescription(i) {
    return [
      i.unit ? [i.brand, i.unit].filter(Boolean).join(" · ") : "",
      `${i.count > 1 ? `${i.count} producten, vanaf ` : ""}${euro(i.price)}`,
      i.category,
      this._when(i).text,
      i.store_only ? "Alleen in de winkel" : "",
    ].filter(Boolean).join("\n");
  }

  _weeks() {
    const weeks = (this._data && this._data.weeks) || [];
    return { now: weeks.filter((w) => w.current), next: weeks.filter((w) => !w.current) };
  }

  // Valid in which of the two weeks.
  _inWeek(p, which) {
    const overlaps = (w) => p.start <= w.end && p.end >= w.start;
    const { now, next } = this._weeks();
    if (which === "now") return now.some(overlaps);
    if (which === "next") return next.some(overlaps);
    return now.some(overlaps) || next.some(overlaps);
  }

  _when(p) {
    const days = daysLeft(p.start);
    if (days > 0) return { text: `vanaf ${dateText(p.start, { weekday: "short", day: "numeric", month: "short" })}`, next: true };
    const left = daysLeft(p.end);
    const end = dateText(p.end, { weekday: "short", day: "numeric", month: "short" });
    return { text: left === 0 ? "t/m vandaag" : `t/m ${end}`, next: false, soon: left <= 1 };
  }

  _lkCount(p) {
    if (!this._lk || !this._lk.size) return 0;
    return (p.products || []).filter((x) => this._lk.has(x[0])).length;
  }

  _filterPromos() {
    const all = (this._data && this._data.promotions) || [];
    const text = this._ui.text.trim().toLowerCase();
    const { minPrice, maxPrice } = this._ui;
    const today = new Date().toISOString().slice(0, 10);
    const sort = BONUS_SORTS[this._ui.sort].fn;
    const inWeek = all.filter((p) => p.end >= today && this._inWeek(p, this._ui.week));
    this._fillDeals(inWeek);
    const deal = this._ui.deal;
    return inWeek
      .filter((p) => !deal || dealKind(p.label) === deal)
      .filter((p) => minPrice === null || (p.price ?? -1) >= minPrice - 0.001)
      .filter((p) => maxPrice === null || (p.price ?? Infinity) <= maxPrice + 0.001)
      .filter((p) => !text || `${p.title} ${p.category || ""} ${(p.products || []).map((x) => `${x[1]} ${x[2]}`).join(" ")}`.toLowerCase().includes(text))
      .sort(this._ui.group ? ((byGroup) => (a, b) => byGroup(a, b) || sort(a, b))(groupCompare(this._config.group_order)) : sort);
  }

  // The list "Korting": the deals of the chosen week, numbers first (1-9, in number order), then A-Z.
  _fillDeals(promos) {
    const select = this._root && this._root.getElementById("deal");
    if (!select) return;
    const counts = new Map();
    for (const p of promos) counts.set(dealKind(p.label), (counts.get(dealKind(p.label)) || 0) + 1);
    const chosen = this._ui.deal;
    if (chosen && !counts.has(chosen)) counts.set(chosen, 0); // keep a remembered choice visible, with 0
    const deals = [...counts.keys()].sort((a, b) => {
      const da = /^\d/.test(a), db = /^\d/.test(b);
      return da !== db ? (da ? -1 : 1) : a.localeCompare(b, "nl", { numeric: true, sensitivity: "base" });
    });
    const sig = JSON.stringify([...deals.map((d) => [d, counts.get(d)]), chosen]);
    if (sig === this._dealSig) return;
    this._dealSig = sig;
    select.innerHTML = `<option value="">Alle kortingen</option>` +
      deals.map((d) => `<option value="${esc(d)}">${esc(d)} (${counts.get(d)})</option>`).join("");
    select.value = chosen;
  }

  _priceHtml(p) {
    return `${p.was ? `<span class="was">${euro(p.was)}</span>` : ""}<span class="now">${p.count > 1 && p.price !== null ? `<small>vanaf</small> ` : ""}${euro(p.price)}</span>`;
  }

  _itemHtml(p) {
    this._shown.push(p);
    const n = this._shown.length - 1;
    const w = this._when(p);
    const lk = this._lkCount(p);
    const img = this._config.show_images
      ? `<button class="img" data-p="${n}" title="Alle producten">${p.image ? `<img loading="lazy" src="${esc(p.image)}" alt="">` : `<span class="ph">🏷️</span>`}</button>`
      : "";
    return `<div class="item">
      ${img}
      ${this._cartHtml(p)}
      <span class="sticker bonus" title="${esc(p.label)}">${esc(p.label)}</span>
      <a class="info" href="${esc(p.url)}" target="_blank" rel="noreferrer" title="Bekijk bij AH">
        <div class="t">${esc(p.title)}</div>
        <div class="muted brand">${p.count > 1 ? `${p.count} producten · ` : ""}${esc(category(p))}</div>
        <div class="prices">${this._priceHtml(p)}</div>
        <div class="row"><span class="${w.next ? "" : w.soon ? "urgent" : ""}">${esc(w.text)}</span>${p.store_only ? `<span class="muted">alleen winkel</span>` : ""}</div>
        ${lk ? `<div class="lkline"><span class="chip lk" title="Ook met Laatste Kans-sticker in je winkel: extra korting">+ Laatste Kans</span></div>` : ""}
      </a>
    </div>`;
  }

  _rowHtml(p) {
    this._shown.push(p);
    const n = this._shown.length - 1;
    const w = this._when(p);
    const lk = this._lkCount(p);
    return `<div class="brow item">
      ${this._cartHtml(p) || `<span class="cart-ph"></span>`}
      <button class="img" data-p="${n}" title="Alle producten">${p.image ? `<img loading="lazy" src="${esc(p.image)}" alt="">` : `<span class="ph">🏷️</span>`}</button>
      <a class="info" href="${esc(p.url)}" target="_blank" rel="noreferrer" title="Bekijk bij AH">
        <span class="t">${esc(p.title)}</span>
        <span class="muted brand">${p.count > 1 ? `${p.count} producten · ` : ""}${esc(category(p))}${p.store_only ? " · alleen winkel" : ""}</span>
      </a>
      <span class="c-lab"><span class="chip lab">${esc(p.label)}</span>${lk ? ` <span class="chip lk">+ LK</span>` : ""}</span>
      <span class="prices c-price">${this._priceHtml(p)}</span>
      <span class="c-when"><span class="chip ${w.next ? "next" : w.soon ? "exp urgent" : "cat"}">${esc(w.text)}</span></span>
    </div>`;
  }

  _cartHtml(p) {
    const todo = this._todoLists()[0];
    if (!todo) return "";
    p._todo = todo;
    return super._cartHtml(p);
  }

  _renderList() {
    if (!this._root || !this._hass) return;
    this._cart = [];
    this._shown = [];
    const list = this._root.getElementById("list");
    const count = this._root.getElementById("count");
    if (!this._bonusSensors().length) {
      list.innerHTML = `<div class="empty">Geen AH Laatste Kans-integratie gevonden (of nog een oude versie).</div>`;
      return;
    }
    if (!this._data) {
      list.innerHTML = `<div class="empty">Bonusfolder laden…</div>`;
      return;
    }
    if (this._data.error) {
      list.innerHTML = `<div class="empty">Bonusfolder niet beschikbaar: ${esc(this._data.error)}</div>`;
      return;
    }
    let promos = this._filterPromos();
    const total = promos.length;
    const max = this._ui.group ? 0 : Number(this._config.max_items) || 0;
    if (max) promos = promos.slice(0, max);
    const { next } = this._weeks();
    let note = "";
    if (this._ui.week === "next" && !total) {
      note = next.length && next[0].count < 30
        ? `AH zet de bonus van volgende week meestal op vrijdag online; nu staan er pas ${next[0].count} aanbiedingen.`
        : "Niets dat past bij je filter.";
    }
    const early = this._ui.week === "next" && next.length && next[0].count < 30 && total
      ? `<div class="muted" style="padding: 0 16px 4px">AH zet de bonus van volgende week meestal op vrijdag online; nu staan er pas ${next[0].count}.</div>`
      : "";
    list.innerHTML = promos.length
      ? `${early}<div class="store">${this._gridHtml(promos, (p) => this._itemHtml(p))}</div>`
      : `<div class="empty">${note || (this._data.promotions.length ? "Niets dat past bij je filter." : "De bonusfolder is nog niet opgehaald. De integratie probeert het bij elke update opnieuw; blijft dit staan, kijk dan in het logboek (zoek op Bonusfolder).")}</div>`;
    const week = this._weeks()[this._ui.week === "next" ? "next" : "now"][0];
    count.textContent = `${total} aanbieding${total === 1 ? "" : "en"}${week && this._ui.week !== "all" ? ` · ${dateText(week.start)} – ${dateText(week.end)}` : ""}`;
  }

  _gridHtml(items, tile) {
    if (this._ui.view === "list") tile = (p) => this._rowHtml(p);
    const wrap = this._ui.view === "list" ? "rows" : "grid";
    if (!this._ui.group) return `<div class="${wrap}">${items.map(tile).join("")}</div>`;
    const groups = new Map();
    for (const p of items) {
      if (!groups.has(category(p))) groups.set(category(p), []);
      groups.get(category(p)).push(p);
    }
    return [...groups].map(([cat, l]) => `<div class="cat-h">${esc(cat)}<span class="muted">${l.length}</span></div><div class="${wrap}">${l.map(tile).join("")}</div>`).join("");
  }

  // ---- overview: the promotion with all its products ----

  async _openOverview(p) {
    if (!p) return;
    const ov = this._root.getElementById("ov");
    this._ovItem = p;
    this._ovImages = {};
    this._renderOverview(p);
    if (!ov.open) ov.showModal ? ov.showModal() : ov.setAttribute("open", "");
    try {
      const res = await this._hass.callWS({ type: "ah_laatste_kans/bonus_products", promotion_id: p.id });
      if (this._ovItem === p) {
        this._ovImages = res.images || {};
        this._renderOverview(p);
      }
    } catch (err) {
      /* pictures are a nice-to-have */
    }
  }

  _renderOverview(p) {
    const ov = this._root.getElementById("ov");
    const w = this._when(p);
    const todo = this._todoLists()[0];
    const onList = todo && this._isOnList(p, todo);
    const webshop = (this._data && this._data.webshop) || "https://www.ah.nl";
    const products = (p.products || []).slice().sort((a, b) => (a[4] ?? 999) - (b[4] ?? 999));
    const lk = this._lkCount(p);
    // One product of the promotion as its own item for the shopping list: "Bonus (2e gratis) AH Halfvolle melk".
    this._ovProducts = products.map(([id, title, brand, unit, now]) => ({
      id, title, brand, unit, price: now ?? null, count: 1, label: p.label, category: p.category,
      start: p.start, end: p.end, store_only: p.store_only, _todo: todo,
    }));
    ov.innerHTML = `<div class="ov-in">
      <button class="x" title="Sluiten" aria-label="Sluiten">×</button>
      <div class="top">
        <div class="pic">${p.image_large || p.image ? `<img src="${esc(p.image_large || p.image)}" alt="">` : `<span class="ph">🏷️</span>`}</div>
        <div>
          <h2>${esc(p.title)}</h2>
          <div class="sub">${p.count > 1 ? `${p.count} producten · ` : ""}${esc(category(p))}</div>
          <div class="pline"><span class="chip lab" style="font-size:1em">${esc(p.label)}</span>${p.price !== null ? `<span class="big">${p.count > 1 ? `<small style="font-size:.5em">vanaf</small> ` : ""}${euro(p.price)}</span>` : ""}${p.was ? `<span class="was">${euro(p.was)}</span>` : ""}</div>
        </div>
      </div>
      <div class="facts">
        <span>📅 ${esc(dateText(p.start, { weekday: "short", day: "numeric", month: "short" }))} t/m ${esc(dateText(p.end, { weekday: "short", day: "numeric", month: "short" }))}${w.next ? " (nog niet begonnen)" : ""}</span>
        <span>${p.store_only ? "🏬 Alleen in de winkel" : "🛒 In de winkel en online"}</span>
      </div>
      <div class="btns">
        <a class="btn" href="${esc(p.url)}" target="_blank" rel="noreferrer"><ha-icon icon="mdi:open-in-new"></ha-icon>Bekijk bij AH</a>
        ${todo ? `<button class="btn fill ov-cart${onList ? " done" : ""}"><ha-icon icon="mdi:cart-${onList ? "check" : "plus"}"></ha-icon><span class="txt">${onList ? "Op je lijst" : "Op boodschappenlijst"}</span></button>` : ""}
        <button class="btn ov-share"><ha-icon icon="mdi:share-variant"></ha-icon>Deel</button>
      </div>
      ${lk ? `<div class="box"><b class="h">🔥 Extra korting</b> ${lk} van deze producten ${lk === 1 ? "heeft" : "hebben"} nu ook een Laatste Kans-sticker in je winkel: de bonus komt bovenop de stickerkorting.</div>` : ""}
      <div class="plist">${products.map((x, k) => {
        const [id, title, brand, unit, now, was] = x;
        const img = this._ovImages[String(id)];
        const cart = todo && this._config.cart !== false;
        const done = cart && this._isOnList(this._ovProducts[k], todo);
        return `<div class="prow${cart ? " has-cart" : ""}">
          ${cart ? `<button class="cart pcart${done ? " done" : ""}" data-k="${k}" title="${done ? "Staat op je lijst (tik om weg te halen)" : "Op de boodschappenlijst"}"><ha-icon icon="mdi:cart-${done ? "check" : "plus"}"></ha-icon></button>` : ""}
          <a class="plink" href="${esc(webshop)}/producten/product/wi${esc(id)}" target="_blank" rel="noreferrer">
          <span class="pic">${img ? `<img loading="lazy" src="${esc(img)}" alt="">` : ""}</span>
          <span><div class="pt">${esc(title)}${this._lk && this._lk.has(id) ? ` <span class="chip lk">Laatste Kans</span>` : ""}</div><div class="muted">${esc([brand, unit].filter(Boolean).join(" · "))}</div></span>
          <span class="pp">${was ? `<span class="was">${euro(was)}</span> ` : ""}<span class="now">${euro(now)}</span></span>
          </a>
        </div>`;
      }).join("")}</div>
    </div>`;
  }

  async _share(p) {
    if (!p) return;
    const text = `AH Bonus: ${p.title} (${p.label}), ${this._when(p).text}`;
    try {
      if (navigator.share) await navigator.share({ title: p.title, text, url: p.url });
      else {
        await navigator.clipboard.writeText(`${text}\n${p.url}`);
        this._toast("Link gekopieerd");
      }
    } catch (err) {
      /* cancelled */
    }
  }

  getCardSize() {
    return 8;
  }
}

if (!customElements.get("ah-bonus-card")) {
  customElements.define("ah-bonus-card", AHBonusCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "ah-bonus-card",
    name: "AH Bonus",
    description: "De bonusfolder van deze en volgende week",
    preview: true,
  });
}

if (!customElements.get("ah-laatste-kans-card")) {
  customElements.define("ah-laatste-kans-card", AHLaatsteKansCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "ah-laatste-kans-card",
    name: "AH Laatste Kans",
    description: "Laatste Kans-stickers per Albert Heijn-winkel",
    preview: true,
  });
  console.info(`%c AH-LAATSTE-KANS-CARD %c ${CARD_VERSION} `, "color:#fff;background:#00a0e3;font-weight:700", "color:#00a0e3");
}
