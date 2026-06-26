import re
import json
import time
import random
import threading
from datetime import datetime
from flask import Flask, jsonify, send_from_directory
from flask_cors import CORS
from bs4 import BeautifulSoup

# ── ANTI-BOT ENGINE ───────────────────────────────────────────────────────────
try:
    from curl_cffi import requests as cffi_requests
    USING_CURL_CFFI = True
except ImportError:
    import requests as std_requests
    USING_CURL_CFFI = False

app = Flask(__name__, static_folder="static")
CORS(app)

# ── PROXY KEY ROTATION ────────────────────────────────────────────────────────
# Add as many ScraperAPI keys as you have — they round-robin per request.
# Sign up free at: https://www.scraperapi.com/
SCRAPER_API_KEYS = [
    "92357bb823ade4e92b0ac816ec5747af",  # ← your existing key
    # "KEY_2_HERE",
    # "KEY_3_HERE",
]
_key_index = 0
_key_lock  = threading.Lock()

def _next_api_key():
    global _key_index
    with _key_lock:
        key = SCRAPER_API_KEYS[_key_index % len(SCRAPER_API_KEYS)]
        _key_index += 1
    return key

# ── USER-AGENT POOL ───────────────────────────────────────────────────────────
USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_4) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.4 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0",
]
IMPERSONATE_PROFILES = ["chrome99", "chrome107", "chrome110", "chrome116", "chrome124"]

def _random_headers():
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept-Language": random.choice(["en-US,en;q=0.9", "en-GB,en;q=0.8"]),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
        "Cache-Control": "max-age=0",
    }

# ── PRICE SANITY BOUNDS ───────────────────────────────────────────────────────
# Any scraped price outside this range is rejected as noise/false positive.
PRICE_MIN = 100    # tickets below $100 for a World Cup match are almost certainly wrong
PRICE_MAX = 25000  # anything over $25k is also noise

def _sane(price):
    """Return price if it's within realistic World Cup ticket bounds, else None."""
    if price is None:
        return None
    if PRICE_MIN <= price <= PRICE_MAX:
        return price
    return None

# ── SITE DEFINITIONS ──────────────────────────────────────────────────────────
# Sites removed: ticketcity (404), gotickets (404), viagogo (404)
# Sites kept/verified working: stubhub, vividseats, tickpick, ticketmaster,
#   seatgeek, gametime, seatpick, hellotickets, seat1st
SITES = [
    {
        "id": "stubhub",
        "name": "StubHub",
        "type": "Secondary market",
        "url": "https://www.stubhub.com/world-cup-kansas-city-tickets-6-27-2026/event/153021572/",
        "logo": "🎟",
        "fee_note": "Fees added at checkout",
        "guarantee": "FanProtect Guarantee",
    },
    {
        "id": "vividseats",
        "name": "Vivid Seats",
        "type": "Secondary market",
        "url": "https://www.vividseats.com/world-cup-soccer-tickets-geha-field-at-arrowhead-stadium-6-27-2026--sports-soccer/production/5080707",
        "logo": "🎫",
        "fee_note": "Prices include all fees",
        "guarantee": "100% Buyer Guarantee",
    },
    {
        "id": "tickpick",
        "name": "TickPick",
        "type": "No-fee marketplace",
        "url": "https://www.tickpick.com/buy-fifa-world-cup-26-group-j-algeria-vs-austria-match-69-tickets-arrowhead-stadium-6-27-26-9pm/6259644/",
        "logo": "✅",
        "fee_note": "No buyer fees ever",
        "guarantee": "BuyerTrust Guarantee",
    },
    {
        "id": "ticketmaster",
        "name": "Ticketmaster",
        "type": "Official resale",
        "url": "https://www.ticketmaster.com/world-cup-match-69-group-j-kansas-city-06-27-2026/event/Z7r9jZ1A7434K",
        "logo": "🎪",
        "fee_note": "Fees included in listed price",
        "guarantee": "100% Buyer Guarantee",
    },
    {
        "id": "seatgeek",
        "name": "SeatGeek",
        "type": "Secondary market",
        "url": "https://seatgeek.com/world-cup-soccer-tickets/2026-06-27-9-pm/geha-field-at-arrowhead-stadium-kansas-city-missouri/soccer/5905263",
        "logo": "📍",
        "fee_note": "Fees shown at checkout",
        "guarantee": "SeatGeek Guarantee",
    },
    {
        "id": "gametime",
        "name": "Gametime",
        "type": "Last-minute deals",
        "url": "https://gametime.co/2026-fifa-world-cup-tickets/performers/soccerworldcup",
        "logo": "⚡",
        "fee_note": "All-in pricing available",
        "guarantee": "Gametime Guarantee",
    },
    {
        "id": "seatpick",
        "name": "SeatPick",
        "type": "Price aggregator",
        "url": "https://seatpick.com/austria-vs-algeria-world-cup-2026-tickets/event/445968",
        "logo": "🔍",
        "fee_note": "Compares across platforms",
        "guarantee": "100% Guaranteed",
    },
    {
        "id": "hellotickets",
        "name": "Hellotickets",
        "type": "International seller",
        "url": "https://www.hellotickets.com/austria-vs-algeria-tickets/m-9052",
        "logo": "🌍",
        "fee_note": "€ pricing, instant e-ticket",
        "guarantee": "Secure purchase",
    },
    {
        "id": "seat1st",
        "name": "Seat1st",
        "type": "Secondary market",
        "url": "https://www.seat1st.com/sport-events/2026-fifa-world-cup-tickets",
        "logo": "1️⃣",
        "fee_note": "All-in pricing",
        "guarantee": "Seat1st Guarantee",
    },
]

# ── FETCH ENGINE ──────────────────────────────────────────────────────────────

# Sites that need JS rendering (single-page apps; prices loaded via XHR).
# These get a LONGER ScraperAPI timeout and NO direct fallback (pointless without JS).
RENDER_JS_SITES   = {"ticketmaster", "seatgeek", "gametime"}

# All other sites go through ScraperAPI plain (fast, no JS overhead).
# Set False to only proxy the JS sites.
PROXY_ALL_SITES   = True

MAX_RETRIES       = 2   # total attempts per site (not counting JS vs plain split)
SCRAPER_TIMEOUT   = 45  # seconds for ScraperAPI plain requests
JS_RENDER_TIMEOUT = 75  # seconds for JS-rendered ScraperAPI requests (slower)
DIRECT_TIMEOUT    = 18  # seconds for direct connection fallback


def fetch_html(url, site_id):
    has_keys = bool(SCRAPER_API_KEYS and SCRAPER_API_KEYS[0] not in ("", "YOUR_SCRAPER_API_KEY_HERE"))
    is_js    = site_id in RENDER_JS_SITES

    for attempt in range(1, MAX_RETRIES + 1):

        # ── Path A: ScraperAPI ─────────────────────────────────────────────
        if has_keys and (PROXY_ALL_SITES or is_js):
            key     = _next_api_key()
            render  = "true" if is_js else "false"
            timeout = JS_RENDER_TIMEOUT if is_js else SCRAPER_TIMEOUT
            proxy   = (
                f"http://api.scraperapi.com"
                f"?api_key={key}&url={url}&render={render}&country_code=us"
            )
            label = f"ScraperAPI[js={render}]"
            try:
                if USING_CURL_CFFI:
                    r = cffi_requests.get(proxy, timeout=timeout,
                                          impersonate=random.choice(IMPERSONATE_PROFILES))
                else:
                    r = std_requests.get(proxy, headers=_random_headers(), timeout=timeout)

                if r.status_code == 200:
                    print(f"  ✅ {site_id} via {label} (attempt {attempt})")
                    return r.text
                elif r.status_code == 404:
                    print(f"  🗑  {site_id} 404 — URL is dead, skipping retries")
                    return None  # No point retrying a missing page
                elif r.status_code in (429, 503):
                    wait = 3 * attempt + random.uniform(0, 2)
                    print(f"  ⏳ {site_id} {label} rate-limited — retry in {wait:.1f}s")
                    time.sleep(wait)
                    continue
                else:
                    print(f"  [!] {site_id} {label} HTTP {r.status_code}")
            except Exception as e:
                print(f"  [!] {site_id} {label} error: {e}")

        # ── Path B: Direct connection (non-JS sites only) ──────────────────
        if not is_js:
            try:
                hdrs = _random_headers()
                if USING_CURL_CFFI:
                    r = cffi_requests.get(url, headers=hdrs, timeout=DIRECT_TIMEOUT,
                                          impersonate=random.choice(IMPERSONATE_PROFILES))
                else:
                    r = std_requests.get(url, headers=hdrs, timeout=DIRECT_TIMEOUT)

                if r.status_code == 200:
                    print(f"  ✅ {site_id} via direct (attempt {attempt})")
                    return r.text
                elif r.status_code == 404:
                    print(f"  🗑  {site_id} 404 direct — URL dead")
                    return None
                elif r.status_code == 403:
                    print(f"  🚫 {site_id} direct 403 — hard bot block, no retry")
                    return None  # Hard block — retry won't help
                elif r.status_code in (429, 503):
                    wait = 3 * attempt + random.uniform(0, 2)
                    print(f"  ⏳ {site_id} direct rate-limited — retry in {wait:.1f}s")
                    time.sleep(wait)
                else:
                    print(f"  [!] {site_id} direct HTTP {r.status_code}")
            except Exception as e:
                print(f"  [!] {site_id} direct error: {e}")

    print(f"  ❌ {site_id} failed all {MAX_RETRIES} attempts")
    return None


# ── PRICE EXTRACTION HELPERS ──────────────────────────────────────────────────

def _parse_int(val):
    """Safely cast a price string/number to int, or return None."""
    try:
        return int(float(str(val).replace(",", "").replace("$", "").strip()))
    except Exception:
        return None


def _json_ld_price(html):
    """
    Parse JSON-LD structured data — the gold-standard price signal.
    Only returns values that pass _sane().
    """
    if not html:
        return None
    try:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup.find_all("script", type="application/ld+json"):
            try:
                data  = json.loads(tag.string or "")
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    offers = item.get("offers")
                    if not offers:
                        continue
                    candidates = []
                    if isinstance(offers, dict):
                        for key in ("lowPrice", "minPrice", "price"):
                            v = offers.get(key)
                            if v is None:
                                v = offers.get("priceSpecification", {}).get(key)
                            p = _sane(_parse_int(v))
                            if p:
                                candidates.append(p)
                    elif isinstance(offers, list):
                        for o in offers:
                            for key in ("price", "lowPrice", "minPrice"):
                                p = _sane(_parse_int(o.get(key)))
                                if p:
                                    candidates.append(p)
                    if candidates:
                        return min(candidates)
            except Exception:
                continue
    except Exception:
        pass
    return None


def _meta_price(html):
    """Extract price from Open Graph / standard meta tags."""
    if not html:
        return None
    m = re.search(
        r'<meta[^>]+(?:property|name)=["\']'
        r'(?:og:price:amount|product:price:amount|price:amount)["\']'
        r'[^>]+content=["\']([0-9.,]+)["\']',
        html, re.I
    )
    return _sane(_parse_int(m.group(1))) if m else None


def _json_field(html, *keys):
    """
    Search inline JSON/JS blobs for specific field names.
    Only matches high-confidence price keys passed explicitly — no generic "price" grabs.
    Returns the lowest sane value found across all keys.
    """
    if not html:
        return None
    candidates = []
    for key in keys:
        # Match  "keyName": 1234  or  "keyName":"1234"
        for m in re.finditer(
            rf'"{re.escape(key)}"\s*:\s*"?([\d][\d.,]{{0,8}})"?',
            html
        ):
            p = _sane(_parse_int(m.group(1)))
            if p:
                candidates.append(p)
    return min(candidates) if candidates else None


# ── PER-SITE SCRAPERS ─────────────────────────────────────────────────────────
# Rules:
#  1. Trust JSON-LD first (structured, official).
#  2. Trust meta tags second.
#  3. Trust specific high-signal JSON field names third.
#  4. NEVER fall back to "grab any dollar amount on the page" — that causes false prices.
#  5. All values run through _sane() — anything outside $100–$25k is discarded.

def scrape_stubhub(html):
    p = _json_ld_price(html) or _meta_price(html)
    if p: return p, None
    p = _json_field(html, "lowPrice", "minListingPrice", "listingPrice")
    return p, None

def scrape_vividseats(html):
    p = _json_ld_price(html) or _meta_price(html)
    if p: return p, None
    p = _json_field(html, "minPrice", "minTicketPrice", "lowestPrice")
    return p, None

def scrape_tickpick(html):
    p = _json_ld_price(html) or _meta_price(html)
    if p: return p, None
    p = _json_field(html, "minPrice", "lowestPrice", "cheapestPrice")
    return p, None

def scrape_ticketmaster(html):
    # Ticketmaster is a JS SPA — JSON-LD is usually present in SSR head.
    p = _json_ld_price(html) or _meta_price(html)
    if p: return p, None
    p = _json_field(html, "basePrice", "listPrice", "startingFromPrice", "lowPrice")
    return p, None

def scrape_seatgeek(html):
    # SeatGeek is a JS SPA — only JSON-LD in SSR is reliable.
    p = _json_ld_price(html) or _meta_price(html)
    if p: return p, None
    p = _json_field(html, "lowest_price", "lowestPrice", "average_price")
    return p, None

def scrape_gametime(html):
    # Gametime is a JS SPA.
    p = _json_ld_price(html) or _meta_price(html)
    if p: return p, None
    p = _json_field(html, "min_price", "minPrice", "startingAt", "lowestPrice")
    return p, None

def scrape_seatpick(html):
    p = _json_ld_price(html) or _meta_price(html)
    if p: return p, None
    p = _json_field(html, "lowestPrice", "min_price", "cheapestPrice")
    return p, None

def scrape_hellotickets(html):
    if not html:
        return None, None
    # Prefer structured data first
    p = _json_ld_price(html) or _meta_price(html)
    if p:
        return p, None
    # Euro price — must be specific currency-tagged pattern
    for pat in [
        r'"price"\s*:\s*"?([\d.]+)"?[^}]*"currency"\s*:\s*"EUR"',
        r'"amount"\s*:\s*"?([\d.]+)"?[^}]*"currency"\s*:\s*"EUR"',
    ]:
        m = re.search(pat, html, re.I)
        if m:
            eur = _parse_int(m.group(1))
            if eur and 100 <= eur <= 20000:
                usd = int(eur * 1.09)
                return _sane(usd), f"€{eur} (~${usd})"
    return None, None

def scrape_seat1st(html):
    p = _json_ld_price(html) or _meta_price(html)
    if p: return p, None
    p = _json_field(html, "minPrice", "lowestPrice", "cheapestPrice")
    return p, None


SCRAPERS = {
    "stubhub":      scrape_stubhub,
    "vividseats":   scrape_vividseats,
    "tickpick":     scrape_tickpick,
    "ticketmaster": scrape_ticketmaster,
    "seatgeek":     scrape_seatgeek,
    "gametime":     scrape_gametime,
    "seatpick":     scrape_seatpick,
    "hellotickets": scrape_hellotickets,
    "seat1st":      scrape_seat1st,
}

# ── SHARED STATE ──────────────────────────────────────────────────────────────

state = {
    "last_updated": None,
    "results":      [],
    "history":      [],
    "refreshing":   False,
}

REFRESH_INTERVAL = 120  # seconds between automatic refreshes


def do_refresh():
    state["refreshing"] = True
    threads_results = {}
    print(f"\n⚡ Starting live refresh — {len(SITES)} channels, "
          f"{len(SCRAPER_API_KEYS)} API key(s)...")

    def fetch_site(site):
        html = fetch_html(site["url"], site["id"])
        scraper = SCRAPERS.get(site["id"])
        price, display = scraper(html) if scraper else (None, None)
        # Log what we got for debugging
        if price:
            print(f"  💰 {site['id']} → ${price:,}")
        else:
            print(f"  ⚠️  {site['id']} → no price extracted")
        threads_results[site["id"]] = {
            **site,
            "price":     price,
            "display":   display or (f"${price:,}" if price else "Unavailable"),
            "available": price is not None,
            "error":     price is None,
        }

    threads = [threading.Thread(target=fetch_site, args=(s,), daemon=True) for s in SITES]
    for t in threads: t.start()
    for t in threads: t.join(timeout=90)  # hard cap per full refresh

    results = [threads_results[s["id"]] for s in SITES if s["id"] in threads_results]
    state["results"]      = results
    state["last_updated"] = datetime.now().isoformat()

    priced = [r for r in results if r["price"]]
    if priced:
        cheapest = min(priced, key=lambda x: x["price"])["price"]
        state["history"].append({"ts": state["last_updated"], "cheapest": cheapest})
        if len(state["history"]) > 60:
            state["history"] = state["history"][-60:]

    state["refreshing"] = False
    print(f"✅ [{datetime.now().strftime('%H:%M:%S')}] Done — "
          f"{len(priced)}/{len(SITES)} channels returned a verified price.")


def background_loop():
    while True:
        time.sleep(REFRESH_INTERVAL)
        do_refresh()


# ── ROUTES ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory("static", "index.html")

@app.route("/api/prices")
def prices():
    return jsonify({
        "last_updated":     state["last_updated"],
        "refreshing":       state["refreshing"],
        "results":          state["results"],
        "history":          state["history"],
        "refresh_interval": REFRESH_INTERVAL,
    })

@app.route("/api/refresh", methods=["POST"])
def manual_refresh():
    if not state["refreshing"]:
        threading.Thread(target=do_refresh, daemon=True).start()
    return jsonify({"ok": True})


if __name__ == "__main__":
    if not USING_CURL_CFFI:
        print("[⚠️  WARNING] curl_cffi not installed — TLS fingerprinting bypass limited.")
        print("             Fix: pip install curl-cffi")
    print(f"🔑 {len(SCRAPER_API_KEYS)} ScraperAPI key(s) — round-robin active.")
    print(f"💰 Price sanity filter: ${PRICE_MIN:,} – ${PRICE_MAX:,}")
    print(f"🌐 Tracking {len(SITES)} channels ({len(RENDER_JS_SITES)} JS-rendered).")
    print("Running initial scrape...")
    do_refresh()
    threading.Thread(target=background_loop, daemon=True).start()
    print("Open http://localhost:5000")
    app.run(debug=False, port=5000)