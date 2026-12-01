"""
TikTok Shop UK carousel bot - free Gemini API + Telegram, runs 24/7 on GitHub Actions.

Just talk to it ("find me 3 beauty bits under 15 quid", "do one for the stanley cup",
"these hooks are mid", "what's selling in pets?"). Shortcuts: /go 5, /product, /hooks, /good, /bad, /rule,
/style, /forget, /db, /help.

Knowledge: a product database of UK TikTok Shop best sellers (FindNiche UK rankings across every category,
with real listing photos, price, 7-day and total sales), refreshed every 6 hours, plus trend articles.

Run modes:
  python shopbot.py                 listen forever
  python shopbot.py --window 20700  listen ~5h45m then exit (GitHub Actions; the next run takes over)
  python shopbot.py --daily 5       send 5 packs now
  python shopbot.py --refresh       rebuild the product database only
  python shopbot.py --dry           offline test
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import html
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "bot_state.json"
DB_FILE = ROOT / "products_db.json"
DEBUG_DIR = ROOT / "debug"
UK = ZoneInfo("Europe/London")

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "").strip()
MODEL_MAIN = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
MODEL_FAST = os.getenv("GEMINI_FAST_MODEL", "gemini-flash-lite-latest")
DAILY_COUNT = int(os.getenv("DAILY_COUNT", "5") or 0)
DAILY_HOUR = int(os.getenv("DAILY_HOUR", "8") or 8)
IN_ACTIONS = os.getenv("GITHUB_ACTIONS") == "true"
DRY = False

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept-Language": "en-GB,en;q=0.9"}

FN = "https://findniche.com/tiktok/"
FN_PAGES = {  # FindNiche UK rankings (top sellers by 7-day orders)
    "All": "trending-products-gb",
    "Beauty & Personal Care": "trending-beauty-and-personal-care-products-gb",
    "Home Supplies": "trending-home-supplies-products-gb",
    "Phones & Electronics": "trending-phones-and-electronics-products-gb",
    "Womenswear": "trending-womenswear-and-underwear-products-gb",
    "Menswear": "trending-menswear-and-underwear-products-gb",
    "Fashion Accessories": "trending-fashion-accessories-products-gb",
    "Health": "trending-health-products-gb",
    "Sports & Outdoor": "trending-sports-and-outdoor-products-gb",
    "Kitchenware": "trending-kitchenware-products-gb",
    "Household Appliances": "trending-household-appliances-products-gb",
    "Pet Supplies": "trending-pet-supplies-products-gb",
    "Toys & Hobbies": "trending-toys-and-hobbies-products-gb",
    "Baby & Maternity": "trending-baby-and-maternity-products-gb",
    "Food & Beverages": "trending-food-and-beverages-products-gb",
    "Computers & Office": "trending-computers-and-office-equipment-products-gb",
    "Automotive": "trending-automotive-and-motorcycle-products-gb",
    "Tools & Hardware": "trending-tools-and-hardware-products-gb",
    "Shoes": "trending-shoes-products-gb",
    "Luggage & Bags": "trending-luggage-and-bags-products-gb",
    "Textiles & Soft Furnishings": "trending-textiles-and-soft-furnishings-products-gb",
    "Furniture": "trending-furniture-products-gb",
    "Kids Fashion": "trending-kids-fashion-products-gb",
    "Jewellery": "trending-jewelry-accessories-and-derivatives-products-gb",
    "Home Improvement": "trending-home-improvement-products-gb",
}
FN_MAX_PAGES = int(os.getenv("FN_MAX_PAGES", "1"))  # pages 2+ need a FindNiche login
ARTICLE_SOURCES = [
    "https://cruva.com/blog/viral-tiktok-shop-products",
    "https://viralcatcher.com/trending",
    "https://www.fastmoss.com/blog/best-selling-tiktok-shop-products-uk-2026/",
]

# ---------------------------------------------------------------- the "training"
STYLE_GUIDE = """You write TikTok Photo Mode carousel copy for a UK affiliate creator. Audience: UK, 16-35, scrolling fast.
Method (Omer Sastim "sell the outcome"): slide 1 hook -> 2 agitate the problem -> 3 the shift -> 4 soft product reveal -> 5 low-pressure CTA.

HOOKS - the only thing that matters. A hook must stop a thumb in under a second.
- 3 to 8 words. Blunt. Sounds like a real person texting a mate, not a brand.
- Urgency comes from the PAIN or the CALL-OUT, never from fake scarcity ("selling out!", "last chance", "limited").
- CAPS on 1-2 words max for punch. No product name on slide 1.
- British English and UK life: meal deals, the heating, Greggs, the school run, the commute, Primark, the big shop, council tax, rain, Boots, Sunday reset, uni, payday.
- Hook formulas that work:
  * Call-out: "If your heating's on 24/7, stop."
  * Confession: "I refuse to put the heating on."
  * Accusation: "Your lipstick's on the cup, not your lips."
  * Rhetorical frustration: "Why is the sofa the COLDEST room?"
  * Nobody-told-me: "Nobody tells you this about cheap lashes."
  * POV: "POV: payday and the heating's still off."
  * Stop doing: "Stop buying lip balm every week."
  * Specific number: "Two jumpers. Still freezing."
- Good hooks (copy this energy):
  "I REFUSE to put the heating on again"
  "Two jumpers. Still freezing."
  "LUNCH just ate your lipstick"
  "Your lipstick's on the coffee cup, not your lips"
  "Reapplying AGAIN? Seriously?"
- Bad hooks (never write like this - generic, ad-speak, AI-sounding):
  "Your sofa is COLDER than it needs to be"
  "Your lip colour is GONE by lunch"
  "Meet the heated throw sitting top of the UK charts"
  "Say goodbye to cold evenings"
  "This product will change your life"

BODY SLIDES
- Slide 2 (agitate, 10-18 words): vivid, specific, slightly funny everyday pain. Short fragments allowed.
  Good: "Hands up your sleeves. Socks over your socks. Watching the meter like it's a horror film."
- Slide 3 (shift, 10-18 words): the idea of the fix, still no product name, no hype.
- Slide 4 (reveal, 10-18 words): name the product type, one real reason people buy it (from the evidence). Never invent numbers.
- Slide 5 (CTA, 3-10 words): low pressure. "Orange cart. Go look." / "It's in the orange cart."
- Max one emoji per slide, often none.

BANNED words/phrases (instant fail): game-changer, game changer, elevate, unlock, transform, say goodbye, meet the,
look no further, must-have, holy grail, you won't believe, here's why, revolutionary, effortless, seamless,
level up, obsessed, chef's kiss, it's giving, hear me out, trust me, selling out, limited time, last chance, act now.

RULES
- No health, medical, weight-loss, hair-growth or skin-cure claims. Cosmetic/feel words only ("feels", "looks").
- Don't claim personal use ("I tried it") - write in second person or POV.
- Caption: 1-3 short lines that sound like an excited mate, starts with "#ad". Then 4 hashtags incl. #tiktokshopuk.
- Gemini image prompts: hyperrealistic, "shot on iPhone", UK setting details, portrait 9:16, no text, no people's faces,
  leave empty space in the top 15% and bottom 25% for captions. Slide 4 prompt tells Gemini to place the attached
  product photo unchanged (same packaging, colour, logo) into the scene with realistic scale, light and shadows."""

PACK_SCHEMA = {
    "type": "object",
    "properties": {
        "product": {"type": "string"},
        "angle": {"type": "string", "description": "one line: the pain/outcome this carousel sells"},
        "hooks": {"type": "array", "items": {"type": "string"}, "minItems": 5, "maxItems": 5,
                  "description": "5 different hook formulas, best first"},
        "slide2": {"type": "string"}, "slide3": {"type": "string"},
        "slide4": {"type": "string"}, "slide5": {"type": "string"},
        "caption": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}, "minItems": 4, "maxItems": 4},
        "prompt_slide1": {"type": "string"}, "prompt_slide2": {"type": "string"},
        "prompt_slide3": {"type": "string"}, "prompt_slide4": {"type": "string"},
        "watch_out": {"type": "string", "description": "claims to avoid / what to check before posting"},
    },
    "required": ["product", "angle", "hooks", "slide2", "slide3", "slide4", "slide5", "caption", "hashtags",
                 "prompt_slide1", "prompt_slide2", "prompt_slide3", "prompt_slide4", "watch_out"],
}
CRITIC_SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {"type": "array", "items": {"type": "integer"}, "description": "1-10 per hook, in order"},
        "better_hooks": {"type": "array", "items": {"type": "string"},
                         "description": "5 hooks: keep any scoring 8+, replace the rest with stronger ones; best first"},
        "slide2": {"type": "string", "description": "improved slide 2, or the same text if already strong"},
    },
    "required": ["scores", "better_hooks", "slide2"],
}
PICK_SCHEMA = {
    "type": "object",
    "properties": {"picks": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "why": {"type": "string",
                                                          "description": "why it's a good carousel right now"}},
        "required": ["id", "why"]}}},
    "required": ["picks"],
}
ARTICLE_SCHEMA = {
    "type": "object",
    "properties": {"products": {"type": "array", "items": {
        "type": "object",
        "properties": {"name": {"type": "string"}, "category": {"type": "string"},
                       "price": {"type": "string"}, "note": {"type": "string",
                                                             "description": "the evidence, with numbers only if stated"},
                       "source": {"type": "string"}},
        "required": ["name", "category", "price", "note", "source"]}}},
    "required": ["products"],
}
ROUTER_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["research", "product_pack", "more_hooks", "edit_last", "teach_good",
                                               "teach_bad", "add_rule", "show_style", "forget", "help", "chat"]},
        "count": {"type": "integer", "description": "how many products/packs, default 5"},
        "focus": {"type": "string", "description": "research filters in plain words: category, price cap, audience, season"},
        "product": {"type": "string", "description": "product name or link the message is about"},
        "pack_index": {"type": "integer", "description": "edit_last: which recent pack, 0 = newest, -1 = all recent"},
        "instruction": {"type": "string", "description": "what to change / the hook / the rule, in the user's words"},
        "also_rule": {"type": "string", "description": "lasting preference (always/never/I hate/from now on) as a short rule, else ''"},
        "reply": {"type": "string", "description": "for chat: the full answer, short, UK English, like a mate who knows TikTok Shop"},
    },
    "required": ["action", "count", "focus", "product", "pack_index", "instruction", "also_rule", "reply"],
}

BANNED = [b.strip().rstrip(".") for b in re.search(r"BANNED words/phrases \(instant fail\): (.*?)\n\nRULES",
                                                    STYLE_GUIDE, re.S).group(1).replace("\n", " ").split(",") if b.strip()]

# ---------------------------------------------------------------- state + git persistence
LOCK = threading.RLock()
_dirty = threading.Event()
SEND_LOCK = threading.Lock()


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def load_state() -> dict:
    s = load_json(STATE_FILE, {})
    for k, v in {"offset": 0, "history": [], "good": [], "bad": [], "rules": [], "last_packs": [],
                 "chat_log": [], "last_daily": ""}.items():
        s.setdefault(k, v)
    return s


def write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def save_state(s: dict) -> None:
    with LOCK:
        s["history"] = s["history"][-200:]
        s["chat_log"] = s["chat_log"][-14:]
        s["last_packs"] = s["last_packs"][-6:]
        for k in ("good", "bad", "rules"):
            s[k] = s[k][-40:]
        if not DRY:
            write_json(STATE_FILE, s)
        _dirty.set()


def git_sync(force: bool = False) -> None:
    """Commit + push state so learning survives and the next run picks up where this one stopped."""
    if not IN_ACTIONS or DRY or not (force or _dirty.is_set()):
        return
    with LOCK:
        _dirty.clear()
        files = [str(p.name) for p in (STATE_FILE, DB_FILE) if p.exists()]
        if DEBUG_DIR.exists():
            files.append("debug")
        cmds = [["git", "add", *files],
                ["git", "-c", "user.name=shopbot", "-c", "user.email=shopbot@users.noreply.github.com",
                 "commit", "-qm", "bot state"],
                ["git", "pull", "-q", "--rebase", "-X", "theirs"], ["git", "push", "-q"]]
        for c in cmds:
            r = subprocess.run(c, cwd=ROOT, capture_output=True, text=True)
            if r.returncode and c[1] == "commit":
                return  # nothing to commit


def git_loop() -> None:
    while True:
        time.sleep(90)
        try:
            git_sync()
        except Exception:  # noqa: BLE001
            pass


def learned_block(s: dict) -> str:
    out = []
    if s["rules"]:
        out.append("THE CREATOR'S OWN RULES (follow strictly, they override the guide):\n- " + "\n- ".join(s["rules"]))
    if s["good"]:
        out.append("Hooks the creator LOVED (match this energy):\n- " + "\n- ".join(s["good"][-20:]))
    if s["bad"]:
        out.append("Hooks the creator HATED (never write like these):\n- " + "\n- ".join(s["bad"][-20:]))
    return "\n\n".join(out)


# ---------------------------------------------------------------- Gemini
_rate = threading.Semaphore(3)  # max parallel Gemini calls (free tier friendly)


def gemini_json(prompt: str, schema: dict, temperature: float = 1.0, fast: bool = False) -> dict:
    if DRY:
        return fake_llm(prompt, schema)
    if not GEMINI_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "responseMimeType": "application/json",
                                 "responseJsonSchema": schema}}
    models = [MODEL_FAST, MODEL_MAIN] if fast else [MODEL_MAIN, MODEL_FAST]
    last_err = "no models"
    for attempt in range(3):
        for model in models:
            try:
                with _rate:
                    r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                      json=body, headers={"x-goog-api-key": GEMINI_KEY}, timeout=120)
                if r.status_code != 200:
                    last_err = f"{model}: HTTP {r.status_code} {r.text[:160]}"
                    continue
                parts = r.json()["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
                return json.loads(text[text.find("{"): text.rfind("}") + 1])
            except Exception as e:  # noqa: BLE001
                last_err = f"{model}: {e}"
        time.sleep(6 * (attempt + 1))
    raise RuntimeError(f"Gemini busy ({last_err[:200]})")


# ---------------------------------------------------------------- web
_http = requests.Session()
_http.headers.update(UA)


def get(url: str, timeout: int = 15) -> str:
    if DRY:
        return ""
    try:
        r = _http.get(url, timeout=timeout)
        return r.text if r.status_code == 200 else ""
    except Exception:  # noqa: BLE001
        return ""


def strip_html(t: str) -> str:
    t = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", t)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    return html.unescape(re.sub(r"\s+", " ", t)).strip()


def web_search(query: str, n: int = 6, timelimit: str | None = "m") -> list[dict]:
    if DRY:
        return []
    try:
        from ddgs import DDGS
        with DDGS() as d:
            return list(d.text(query, region="uk-en", max_results=n, timelimit=timelimit) or [])
    except Exception:  # noqa: BLE001
        return []


def image_search(query: str, n: int = 6) -> list[str]:
    if DRY:
        return []
    try:
        from ddgs import DDGS
        with DDGS() as d:
            res = list(d.images(query, region="uk-en", max_results=n) or [])
    except Exception:  # noqa: BLE001
        return []
    bad = re.compile(r"tiktok\.com|pinterest|instagram|facebook|youtube|ytimg|reddit|shutterstock|alamy|istock|gettyimages")
    return [x["image"] for x in res if x.get("image") and not bad.search(x.get("image", "") + x.get("url", ""))]


def parse_num(t: str) -> float:
    t = (t or "").replace(",", "").replace("£", "").strip()
    m = re.match(r"([\d.]+)\s*([KkMmBb]?)", t)
    if not m:
        return 0.0
    try:
        return float(m.group(1)) * {"k": 1e3, "m": 1e6, "b": 1e9}.get(m.group(2).lower(), 1)
    except ValueError:
        return 0.0


def parse_findniche(page: str, category: str) -> list[dict]:
    rows = []
    for tr in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", page):
        img = re.search(r'(?i)(?:src|data-src)="(https://[^"]+(?:tiktokcdn|ibyteimg|tiktokcdn-eu)[^"]+)"', tr)
        cells = [strip_html(c) for c in re.findall(r"(?is)<td[^>]*>(.*?)</td>", tr)]
        cells = [c for c in cells if c]
        if len(cells) < 4:
            continue
        price = next((c for c in cells if c.startswith("£")), "")
        nums = [c for c in cells if re.fullmatch(r"£?[\d.,]+\s*[KkMmBb]?", c) and not c.startswith("£")]
        money = [c for c in cells if c.startswith("£")]
        name = max(cells, key=len)
        if len(name) < 6 or not price:
            continue
        rows.append({
            "name": name[:180], "category": category, "price": price,
            "total_sales": parse_num(nums[1]) if len(nums) > 2 else parse_num(nums[0]) if nums else 0,
            "sales_7d": parse_num(nums[-1]) if nums else 0,
            "gmv": money[-1] if len(money) > 1 else "",
            "image": html.unescape(img.group(1)) if img else "",
            "source": "FindNiche UK ranking",
        })
    # rank cell is a small integer -> drop it from the numbers we used
    for r in rows:
        if r["total_sales"] and r["total_sales"] < r["sales_7d"]:
            r["total_sales"], r["sales_7d"] = r["sales_7d"], r["total_sales"]
    return rows


def crawl_findniche(debug: dict) -> list[dict]:
    jobs = []
    for cat, slug in FN_PAGES.items():
        for p in range(1, FN_MAX_PAGES + 1):
            jobs.append((cat, p, FN + slug + ("" if p == 1 else f"?page={p}")))
    with ThreadPoolExecutor(8) as ex:
        pages = list(ex.map(lambda j: get(j[2]), jobs))
    out, seen_page = [], {}
    for (cat, p, url), page in zip(jobs, pages):
        rows = parse_findniche(page, cat) if page else []
        sig = tuple(r["name"] for r in rows[:3])
        if p > 1 and sig and sig == seen_page.get(cat):
            rows = []  # pagination ignored by the site -> same page again
        if p == 1:
            seen_page[cat] = sig
        debug[url] = {"bytes": len(page), "rows": len(rows)}
        if p == 1 and cat in ("All", "Beauty & Personal Care") and page:
            DEBUG_DIR.mkdir(exist_ok=True)
            (DEBUG_DIR / f"sample_{cat[:4]}.html").write_text(page[:200000], encoding="utf-8")
        out += rows
    return out


def crawl_articles() -> list[dict]:
    month = dt.date.today().strftime("%B %Y")
    texts = []
    urls = list(ARTICLE_SOURCES)
    for q in (f"TikTok Shop UK trending products {month}", "TikTok Shop UK best sellers this week"):
        for x in web_search(q, 5):
            texts.append(f"SEARCH: {x.get('title')} | {x.get('href')} | {x.get('body')}")
            if len(urls) < 8 and not re.search(r"tiktok\.com|youtube|instagram|reddit", x.get("href", "")):
                urls.append(x["href"])
    with ThreadPoolExecutor(6) as ex:
        for u, t in zip(urls, ex.map(get, urls)):
            if t:
                texts.append(f"PAGE {u}:\n{strip_html(t)[:6000]}")
    if not texts:
        return []
    prompt = (f"Today is {dt.date.today():%d %B %Y}. Extract every specific product that is selling or trending on "
              f"TikTok Shop UK (or viral in the UK) from the evidence. Brand + product name. Never invent numbers.\n\n"
              + "\n\n".join(texts)[:50000])
    try:
        return gemini_json(prompt, ARTICLE_SCHEMA, 0.2).get("products", [])
    except Exception:  # noqa: BLE001
        return []


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()[:80]


def refresh_db(force: bool = False) -> dict:
    db = load_json(DB_FILE, {"updated": "", "products": {}})
    if not force and db.get("updated"):
        age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(db["updated"])
        if age < dt.timedelta(hours=6):
            return db
    debug: dict = {}
    t0 = time.time()
    fn = crawl_findniche(debug)
    arts = crawl_articles()
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    prods = db.get("products", {})
    for r in fn:
        k = norm(r["name"])
        old = prods.get(k, {})
        snaps = old.get("snaps", [])
        if not snaps or snaps[-1][0][:10] != now[:10]:
            snaps.append([now, r["sales_7d"]])
        cats = sorted(set(old.get("categories", [])) | ({r["category"]} - {"All"}))
        prods[k] = {**old, **{x: r[x] for x in ("name", "price", "total_sales", "sales_7d", "gmv", "source")},
                    "image": r["image"] or old.get("image", ""), "categories": cats, "snaps": snaps[-10:],
                    "first_seen": old.get("first_seen", now), "last_seen": now}
    for a in arts:
        k = norm(a["name"])
        match = difflib.get_close_matches(k, list(prods), n=1, cutoff=0.75)
        k = match[0] if match else k
        old = prods.get(k, {"name": a["name"], "categories": [a.get("category", "")], "price": a.get("price", ""),
                            "first_seen": now, "source": a.get("source", ""), "image": ""})
        old["note"] = a.get("note", "")
        old["note_source"] = a.get("source", "")
        old["last_seen"] = now
        prods[k] = old
    # drop things not seen for 21 days
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=21)).isoformat()
    prods = {k: v for k, v in prods.items() if v.get("last_seen", now) >= cutoff}
    db = {"updated": now, "products": prods,
          "stats": {"findniche_rows": len(fn), "articles": len(arts), "total": len(prods),
                    "seconds": round(time.time() - t0)}}
    if not DRY:
        write_json(DB_FILE, db)
        DEBUG_DIR.mkdir(exist_ok=True)
        write_json(DEBUG_DIR / "crawl.json", debug)
        _dirty.set()
    return db


def growth(p: dict) -> float:
    s = p.get("snaps", [])
    if len(s) < 2 or not s[0][1]:
        return 0.0
    return (s[-1][1] - s[0][1]) / max(s[0][1], 1)


def db_rows(db: dict) -> list[dict]:
    rows = list(db.get("products", {}).values())
    rows.sort(key=lambda p: p.get("sales_7d", 0), reverse=True)
    return rows


def fmt_k(n) -> str:
    n = float(n or 0)
    return f"{n/1e6:.1f}M" if n >= 1e6 else f"{n/1e3:.1f}K" if n >= 1e3 else f"{int(n)}"


def db_digest(db: dict, limit: int = 120) -> str:
    lines = []
    for i, p in enumerate(db_rows(db)[:limit]):
        g = growth(p)
        lines.append(f"{i}|{p['name'][:90]}|{'/'.join(p.get('categories', []))[:40]}|{p.get('price','')}|"
                     f"7d:{fmt_k(p.get('sales_7d'))}|total:{fmt_k(p.get('total_sales'))}"
                     + (f"|trend:{g:+.0%}" if g else "") + (f"|note:{p['note'][:80]}" if p.get("note") else ""))
    return "\n".join(lines)


def db_find(db: dict, query: str) -> dict | None:
    names = {norm(p["name"]): p for p in db.get("products", {}).values()}
    q = norm(query)
    hits = [p for k, p in names.items() if q and q in k]
    if hits:
        return max(hits, key=lambda p: p.get("sales_7d", 0))
    m = difflib.get_close_matches(q, list(names), n=1, cutoff=0.55)
    return names[m[0]] if m else None


# ---------------------------------------------------------------- images: photos + listing card
def fetch_image(url: str) -> bytes | None:
    if not url or DRY:
        return None
    try:
        r = _http.get(url, timeout=15)
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image") and len(r.content) > 8000:
            return r.content
    except Exception:  # noqa: BLE001
        pass
    return None


def product_photos(prod: dict, want: int = 2) -> list[bytes]:
    out = []
    main = fetch_image(prod.get("image", ""))
    if main:
        out.append(main)
    if len(out) < want:
        for u in image_search(f"{prod['name'][:80]} product", 8):
            b = fetch_image(u)
            if b:
                out.append(b)
            if len(out) >= want:
                break
    return out


def _font(size: int, bold: bool = False):
    from PIL import ImageFont
    for f in (["DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"] if bold else ["DejaVuSans.ttf", "LiberationSans-Regular.ttf"]):
        for d in ("/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/truetype/liberation/", ""):
            try:
                return ImageFont.truetype(d + f, size)
            except Exception:  # noqa: BLE001
                continue
    return ImageFont.load_default(size=size)


def listing_card(prod: dict, photo: bytes | None) -> bytes | None:
    """A TikTok Shop listing-style card (made from real data, not a screenshot)."""
    try:
        from PIL import Image, ImageDraw, ImageOps
    except Exception:  # noqa: BLE001
        return None
    W, H = 1080, 1920
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    if photo:
        try:
            ph = ImageOps.fit(Image.open(io.BytesIO(photo)).convert("RGB"), (W, W))
            img.paste(ph, (0, 0))
        except Exception:  # noqa: BLE001
            pass
    y = W + 40
    price = prod.get("price") or ""
    if price:
        d.text((48, y), price, font=_font(96, True), fill="#FE2C55")
        y += 120
    sold = prod.get("total_sales") or 0
    if sold:
        d.text((48, y), f"{fmt_k(sold)} sold", font=_font(40), fill="#8A8B91")
        y += 70
    name = prod.get("name", "")
    f = _font(50, True)
    words, line, lines = name.split(), "", []
    for w in words:
        if d.textlength(line + " " + w, font=f) > W - 96:
            lines.append(line.strip())
            line = ""
        line += " " + w
    lines.append(line.strip())
    for ln in lines[:3]:
        d.text((48, y), ln, font=f, fill="#161823")
        y += 66
    d.rounded_rectangle((48, y + 30, 360, y + 90), 14, fill="#FFF1F3")
    d.text((70, y + 42), "TikTok Shop", font=_font(32, True), fill="#FE2C55")
    by = H - 200
    d.line((0, by - 30, W, by - 30), fill="#EEEEEE", width=3)
    d.rounded_rectangle((48, by, 520, by + 120), 60, outline="#D0D0D5", width=4)
    d.text((140, by + 36), "Add to cart", font=_font(44, True), fill="#161823")
    d.rounded_rectangle((560, by, W - 48, by + 120), 60, fill="#FE2C55")
    d.text((680, by + 36), "Buy now", font=_font(44, True), fill="white")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


# ---------------------------------------------------------------- packs
def check_pack(p: dict) -> list[str]:
    problems = []
    first = (p.get("product") or "").split()[0].lower() if p.get("product") else ""
    for i, h in enumerate(p.get("hooks", []), 1):
        if len(h.split()) > 9:
            problems.append(f"hook {i} has {len(h.split())} words (max 8)")
        if len(first) > 3 and first in h.lower():
            problems.append(f"hook {i} names the product")
    blob = json.dumps({k: p.get(k) for k in ("hooks", "slide2", "slide3", "slide4", "slide5", "caption")}).lower()
    problems += [f"uses banned phrase '{b}'" for b in BANNED if b.lower() in blob]
    if not p.get("caption", "").lower().startswith("#ad"):
        problems.append("caption must start with #ad")
    return problems


def facts(prod: dict) -> str:
    bits = [f"Price: {prod.get('price') or 'unknown - do not state one'}"]
    if prod.get("sales_7d"):
        bits.append(f"Sold in the last 7 days on TikTok Shop UK: {fmt_k(prod['sales_7d'])}")
    if prod.get("total_sales"):
        bits.append(f"Total sold: {fmt_k(prod['total_sales'])}")
    if prod.get("categories"):
        bits.append("Category: " + ", ".join(prod["categories"]))
    if prod.get("note"):
        bits.append(f"Trend note: {prod['note']}")
    if prod.get("why"):
        bits.append(f"Why it's a good pick now: {prod['why']}")
    if prod.get("page"):
        bits.append(f"Extra context: {prod['page'][:3000]}")
    return "\n".join(bits)


def make_pack(prod: dict, s: dict) -> dict:
    prompt = f"""{STYLE_GUIDE}

{learned_block(s)}

PRODUCT: {prod.get('name')}
FACTS (the only facts you may use - you may quote these numbers):
{facts(prod)}

Today is {dt.date.today():%d %B %Y} - use the season.
Write ONE carousel pack. 5 hooks using 5 DIFFERENT formulas, best first."""
    pack = gemini_json(prompt, PACK_SCHEMA)
    problems = check_pack(pack)
    if problems:
        try:
            pack = gemini_json(prompt + "\n\nYour previous attempt:\n" + json.dumps(pack, ensure_ascii=False)
                               + "\n\nIt broke these rules - rewrite the whole pack fixing them:\n- "
                               + "\n- ".join(problems), PACK_SCHEMA)
        except Exception:  # noqa: BLE001
            pass
    # second opinion: a ruthless critic scores and replaces weak hooks
    try:
        crit = gemini_json(f"""You are a ruthless UK TikTok growth editor. Score each hook 1-10 for: stops a UK 16-30 thumb
in under a second, sounds human not AI, urgent through pain/call-out (not fake scarcity), 3-8 words.
{learned_block(s)}
Banned: {', '.join(BANNED)}. No product name in hooks.
Product: {prod.get('name')}
Hooks: {json.dumps(pack.get('hooks', []), ensure_ascii=False)}
Slide 2: {pack.get('slide2')}""", CRITIC_SCHEMA, temperature=0.8)
        better = [h for h in crit.get("better_hooks", []) if h and len(h.split()) <= 9
                  and not any(b.lower() in h.lower() for b in BANNED)]
        if len(better) >= 3:
            pack["hooks"] = better[:5]
        if crit.get("slide2"):
            pack["slide2"] = crit["slide2"]
    except Exception:  # noqa: BLE001
        pass
    pack["_meta"] = {k: prod.get(k, "") for k in ("price", "sales_7d", "total_sales", "note", "why", "source", "image")}
    pack["_meta"]["name"] = prod.get("name", "")
    with LOCK:
        s["last_packs"].append(pack)
    return pack


def more_hooks(name: str, s: dict) -> list[str]:
    schema = {"type": "object", "properties": {"hooks": {"type": "array", "items": {"type": "string"},
                                                          "minItems": 10, "maxItems": 10}}, "required": ["hooks"]}
    hooks = gemini_json(f"""{STYLE_GUIDE}\n\n{learned_block(s)}\n\nWrite 10 slide-1 hooks for: {name}.
Use at least 6 different formulas. Each 3-8 words. Best first.""", schema).get("hooks", [])
    return [h for h in hooks if not any(b.lower() in h.lower() for b in BANNED)]


def edit_pack(pack: dict, instruction: str, s: dict) -> dict:
    new = gemini_json(f"""{STYLE_GUIDE}

{learned_block(s)}

Here is a carousel pack you wrote:
{json.dumps({k: v for k, v in pack.items() if k != '_meta'}, ensure_ascii=False)}

The creator says: "{instruction}"
Rewrite the pack applying that. Change what they asked for; keep the rest unless it also breaks the rules.""", PACK_SCHEMA)
    new["_meta"] = pack.get("_meta", {})
    return new


# ---------------------------------------------------------------- Telegram
def e(t) -> str:
    return html.escape(str(t or ""), quote=False)


def tg(method: str, files=None, **data):
    if DRY:
        if method == "sendMessage":
            print("\n" + "=" * 70 + "\n" + re.sub(r"</?(b|i|code)>", "", data.get("text", "")))
        elif method in ("sendMediaGroup", "sendPhoto"):
            print(f"[{method}: {len(files or {})} image(s)]")
        return {"ok": True, "result": []}
    url = f"https://api.telegram.org/bot{TG_TOKEN}/{method}"
    if files:
        data = {k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in data.items()}
        r = requests.post(url, data=data, files=files, timeout=120)
    else:
        r = requests.post(url, json=data, timeout=70)
    try:
        return r.json()
    except Exception:  # noqa: BLE001
        return {"ok": False}


def typing(chat, action: str = "typing") -> None:
    tg("sendChatAction", chat_id=chat or TG_CHAT, action=action)


def send(text: str, chat=None) -> None:
    chat = chat or TG_CHAT
    parts, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) + 2 > 3900:
            parts.append(cur)
            cur = ""
        cur += ("\n\n" if cur else "") + block
    parts.append(cur)
    for part in parts:
        res = tg("sendMessage", chat_id=chat, text=part, parse_mode="HTML", disable_web_page_preview=True)
        if not res.get("ok"):
            tg("sendMessage", chat_id=chat, text=re.sub(r"<[^>]+>", "", html.unescape(part)),
               disable_web_page_preview=True)


def send_images(images: list[tuple[str, bytes]], chat=None, caption: str = "") -> None:
    images = [(n, b) for n, b in images if b][:10]
    if not images:
        return
    chat = chat or TG_CHAT
    if len(images) == 1:
        tg("sendPhoto", files={"photo": ("p.jpg", images[0][1])}, chat_id=chat, caption=caption[:1000])
        return
    media, files = [], {}
    for i, (n, b) in enumerate(images):
        files[f"f{i}"] = (f"{n}.jpg", b)
        media.append({"type": "photo", "media": f"attach://f{i}", **({"caption": caption[:1000]} if i == 0 and caption else {})})
    tg("sendMediaGroup", files=files, chat_id=chat, media=media)


def format_pack(p: dict, idx: int | None = None) -> str:
    m = p.get("_meta", {})
    head = f"<b>{'#'+str(idx)+' ' if idx else ''}{e(m.get('name') or p.get('product'))}</b>"
    if m.get("price"):
        head += f"  ·  {e(m['price'])}"
    lines = [head]
    stats = []
    if m.get("sales_7d"):
        stats.append(f"{fmt_k(m['sales_7d'])} sold this week")
    if m.get("total_sales"):
        stats.append(f"{fmt_k(m['total_sales'])} total")
    if stats:
        lines.append("📈 " + " · ".join(stats) + " (TikTok Shop UK)")
    if m.get("why"):
        lines.append(f"💡 {e(m['why'])}")
    if m.get("note"):
        lines.append(f"📰 {e(m['note'])}")
    lines.append(f"🎯 <i>{e(p.get('angle'))}</i>\n")
    lines.append("<b>HOOK (slide 1) - pick one</b>")
    lines += [f"{i}. <code>{e(h)}</code>" for i, h in enumerate(p.get("hooks", []), 1)]
    lines.append("")
    for n in (2, 3, 4, 5):
        lines.append(f"<b>Slide {n}</b>\n<code>{e(p.get(f'slide{n}'))}</code>")
    lines.append(f"\n<b>Caption</b>\n<code>{e(p.get('caption'))}\n{e(' '.join(p.get('hashtags', [])))}</code>")
    lines.append("\n<b>🎨 Gemini prompts</b> (tap to copy)")
    for n in (1, 2, 3):
        lines.append(f"Slide {n}:\n<code>{e(p.get(f'prompt_slide{n}'))}</code>")
    lines.append(f"Slide 4 (attach the product photo above):\n<code>{e(p.get('prompt_slide4'))}</code>")
    lines.append(f"\n⚠️ {e(p.get('watch_out'))}")
    lines.append("Before posting: check commission in the app · #ad first · AI-generated label on.")
    return "\n".join(lines)


def deliver(prod: dict, s: dict, chat=None, idx: int | None = None) -> None:
    """Pack text + product photos + listing card, generated in parallel."""
    with ThreadPoolExecutor(2) as ex:
        fp = ex.submit(make_pack, prod, s)
        fi = ex.submit(product_photos, prod, 2)
        photos = fi.result()
        pack = fp.result()
    card = listing_card(prod, photos[0] if photos else None)
    imgs = [("photo", b) for b in photos] + [("listing", card)]
    with SEND_LOCK:  # keep each product's photos and text together
        send_images(imgs, chat, caption=f"{prod.get('name','')[:150]}\n📸 product photos + listing card")
        send(format_pack(pack, idx), chat)
    with LOCK:
        s["history"].append({"name": prod.get("name"), "date": str(dt.date.today())})
    save_state(s)


# ---------------------------------------------------------------- jobs
def pick_products(n: int, s: dict, focus: str, db: dict) -> list[dict]:
    rows = db_rows(db)
    if not rows:
        return []
    recent = {norm(h["name"]) for h in s["history"][-60:]}
    digest = db_digest(db, 160)
    prompt = f"""Today is {dt.date.today():%d %B %Y}. Pick the {n} best products for a UK TikTok Shop AFFILIATE to make
photo carousels about RIGHT NOW from this live UK TikTok Shop best-seller list
(id|name|category|price|sold last 7 days|total sold|trend|notes).
CREATOR'S REQUEST (obey: category, price cap, audience, vibe): {focus or 'none - your judgement'}
CREATOR'S RULES: {'; '.join(s['rules']) or 'none'}
Prefer: high 7-day sales or rising trend, a benefit you can SEE in a photo, fits the season, mass appeal, mixed categories
unless asked. Avoid: medicines, supplements with health claims, vapes, weapons, adult, and recently covered:
{', '.join(list(recent)[:40]) or 'none'}.

LIST:
{digest}"""
    picks = gemini_json(prompt, PICK_SCHEMA, temperature=0.3).get("picks", [])
    top = rows[:160]
    out = []
    for pk in picks:
        if 0 <= pk.get("id", -1) < len(top):
            out.append({**top[pk["id"]], "why": pk.get("why", "")})
    return out[:n]


def run_go(n: int, s: dict, chat=None, focus: str = "") -> None:
    n = max(1, min(n, 10))
    db = refresh_db()
    send(f"🔎 Picking {n} from {len(db.get('products', {}))} live UK TikTok Shop best sellers"
         f"{' (' + e(focus) + ')' if focus else ''}...", chat)
    typing(chat)
    prods = pick_products(n, s, focus, db)
    if not prods:
        send("Couldn't pick products right now - try again in a minute.", chat)
        return
    send("Found: " + ", ".join(e(p["name"][:60]) for p in prods) + "\nPacks coming in as they're ready ⚡", chat)
    with ThreadPoolExecutor(3) as ex:
        futs = [ex.submit(deliver, p, s, chat, i) for i, p in enumerate(prods, 1)]
        for f, p in zip(futs, prods):
            try:
                f.result()
            except Exception as x:  # noqa: BLE001
                send(f"❌ {e(p.get('name'))}: {e(x)}", chat)
    send("✅ Done. Tell me what you love or hate and I'll learn it.", chat)


def product_context(query: str, db: dict) -> dict:
    hit = None if re.match(r"https?://", query) else db_find(db, query)
    if hit:
        return dict(hit)
    if re.match(r"https?://", query):
        page = get(query)
        title = re.search(r"(?is)<title>(.*?)</title>", page)
        img = re.search(r'(?i)<meta[^>]+property="og:image"[^>]+content="([^"]+)"', page)
        return {"name": strip_html(title.group(1))[:120] if title else query, "page": strip_html(page)[:3000],
                "image": img.group(1) if img else "", "source": query}
    res = web_search(f"{query} TikTok Shop UK", 6, None) + web_search(f"{query} review UK price", 4, None)
    snippets = "\n".join(f"- {x.get('title','')}: {x.get('body','')}" for x in res)[:4000]
    return {"name": query, "page": snippets}


def route(text: str, s: dict, db: dict) -> dict:
    recent = [f"[{i}] {p.get('product')} - hook: {(p.get('hooks') or [''])[0]}"
              for i, p in enumerate(reversed(s.get("last_packs", [])))]
    prompt = f"""You are the brain of a Telegram bot that helps a UK TikTok Shop affiliate make photo carousels.
Actions: research (pick trending products + make packs), product_pack (pack for a named product), more_hooks,
edit_last (change recent packs), teach_good / teach_bad (liked/hated hooks), add_rule, show_style, forget, help,
chat (answer anything else - questions about what's selling, prices, sales numbers, strategy, posting times -
put the full answer in 'reply'; use the LIVE DATA below for product questions and quote its numbers).
Understand casual, misspelt, slangy messages. Examples:
"find me 3 beauty bits under 15 quid" -> research, count 3, focus "beauty under £15"
"do one for the stanley cup" -> product_pack, product "Stanley cup"
"these hooks are mid make them more savage" -> edit_last, pack_index -1, instruction "make hooks more savage"
"love 'Two jumpers. Still freezing.'" -> teach_good
"never use the word cosy again" -> add_rule
"what's selling in pets" / "how many has the lip kit sold" -> chat, answer from LIVE DATA
If unclear, choose chat and ask one short question.

Recent packs (0 = newest): {'; '.join(recent) or 'none'}
Recent conversation:
{chr(10).join(s.get('chat_log', [])[-8:]) or 'none'}

LIVE DATA - UK TikTok Shop best sellers (id|name|category|price|7-day sold|total sold|trend|notes), updated {db.get('updated','?')}:
{db_digest(db, 90)}

MESSAGE: {text}"""
    return gemini_json(prompt, ROUTER_SCHEMA, temperature=0.2, fast=True)


HELP = ("Just talk to me normally, e.g. <i>find me 3 beauty bits under 15 quid</i>, <i>do one for the stanley cup</i>, "
        "<i>these hooks are mid</i>, <i>never say cosy again</i>, <i>what's selling in pets?</i>\n\n"
        "<b>Shortcuts</b>\n/go 5 · /product &lt;name&gt; · /hooks &lt;name&gt; · /good · /bad · /rule · /style · "
        "/forget · /db (what I know)")


def handle(text: str, chat, s: dict) -> None:
    text = text.strip()
    typing(chat)
    db = load_json(DB_FILE, {"products": {}})
    cmd, _, arg = text.partition(" ")
    cmd = cmd.lower().split("@")[0]
    arg = arg.strip()
    shortcuts = {"/go": "research", "/product": "product_pack", "/hooks": "more_hooks", "/good": "teach_good",
                 "/bad": "teach_bad", "/rule": "add_rule", "/style": "show_style", "/forget": "forget",
                 "/start": "help", "/help": "help"}
    if cmd == "/db":
        rows = db_rows(db)
        send(f"<b>I know {len(rows)} UK TikTok Shop products</b> (updated {e(db.get('updated','never'))})\n\nTop 15 this week:\n"
             + "\n".join(f"{i}. {e(p['name'][:70])} · {e(p.get('price',''))} · {fmt_k(p.get('sales_7d'))}/wk"
                         for i, p in enumerate(rows[:15], 1)), chat)
        return
    if cmd in shortcuts and (arg or shortcuts[cmd] in ("research", "show_style", "forget", "help")):
        r = {"action": shortcuts[cmd], "count": int(arg) if arg.isdigit() else 5,
             "focus": "" if arg.isdigit() else arg, "product": arg, "instruction": arg,
             "pack_index": 0, "also_rule": "", "reply": ""}
    else:
        r = route(text, s, db)
    with LOCK:
        s["chat_log"].append(f"user: {text[:200]}")
    act, rule = r.get("action"), (r.get("also_rule") or "").strip()
    if rule:
        with LOCK:
            s["rules"].append(rule)
        send(f"📌 Saved for next time: {e(rule)}", chat)
    if act == "help":
        send(HELP, chat)
    elif act == "research":
        run_go(r.get("count") or 5, s, chat, r.get("focus") or "")
    elif act == "product_pack" and r.get("product"):
        send(f"✍️ On it: {e(r['product'])}", chat)
        deliver(product_context(r["product"], db), s, chat)
    elif act == "more_hooks":
        name = r.get("product") or (s["last_packs"][-1].get("product") if s["last_packs"] else "")
        if not name:
            send("Which product?", chat)
        else:
            hooks = more_hooks(name + (f" ({r['instruction']})" if r.get("instruction") else ""), s)
            send(f"<b>Hooks for {e(name)}</b>\n" + "\n".join(f"{i}. <code>{e(h)}</code>" for i, h in enumerate(hooks, 1)), chat)
    elif act == "edit_last":
        packs = s.get("last_packs", [])
        if not packs:
            send("No recent packs to change yet - ask me for some first.", chat)
        else:
            idx = r.get("pack_index", 0)
            targets = list(range(len(packs)))[-5:] if idx == -1 else [len(packs) - 1 - max(0, min(idx, len(packs) - 1))]
            with ThreadPoolExecutor(3) as ex:
                new = list(ex.map(lambda t: edit_pack(packs[t], r.get("instruction") or text, s), targets))
            for t, p in zip(targets, new):
                packs[t] = p
                send(format_pack(p), chat)
    elif act == "teach_good":
        with LOCK:
            s["good"].append(r.get("instruction") or text)
        send("👍 Learned. More like that.", chat)
    elif act == "teach_bad":
        with LOCK:
            s["bad"].append(r.get("instruction") or text)
        send("👎 Learned. Never like that again.", chat)
    elif act == "add_rule":
        if not rule:
            with LOCK:
                s["rules"].append(r.get("instruction") or text)
            send(f"📌 Rule added: {e(r.get('instruction') or text)}", chat)
    elif act == "show_style":
        send(e(learned_block(s)) or "Nothing learned yet. Just tell me what you like or hate.", chat)
    elif act == "forget":
        with LOCK:
            s["good"], s["bad"], s["rules"] = [], [], []
        send("🧹 Wiped learned style.", chat)
    else:
        reply = r.get("reply") or "Not sure what you mean - tell me a product, or say 'find 5 trending'."
        send(e(reply), chat)
        with LOCK:
            s["chat_log"].append(f"bot: {reply[:200]}")
    save_state(s)


def safe_handle(text: str, chat, s: dict) -> None:
    try:
        handle(text, chat, s)
    except Exception as x:  # noqa: BLE001
        send(f"❌ {e(x)}", chat)


def background(s: dict) -> None:
    """Keeps the product database fresh and does the daily drop."""
    while True:
        try:
            refresh_db()
            now = dt.datetime.now(UK)
            if DAILY_COUNT and now.hour >= DAILY_HOUR and s.get("last_daily") != str(now.date()):
                with LOCK:
                    s["last_daily"] = str(now.date())
                save_state(s)
                send(f"☀️ Morning drop: {DAILY_COUNT} fresh picks")
                run_go(DAILY_COUNT, s)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(300)


def listen(window: int | None) -> None:
    s = load_state()
    end = time.time() + window if window else None
    tg("deleteWebhook")
    threading.Thread(target=background, args=(s,), daemon=True).start()
    threading.Thread(target=git_loop, daemon=True).start()
    workers = ThreadPoolExecutor(3)  # several requests at once - chat stays snappy during a big /go
    try:
        while end is None or time.time() < end - 15:
            timeout = 50 if end is None else int(max(1, min(50, end - time.time() - 15)))
            try:
                res = tg("getUpdates", offset=s["offset"], timeout=timeout, allowed_updates=["message"])
            except Exception:  # noqa: BLE001
                time.sleep(3)
                continue
            for u in res.get("result", []):
                with LOCK:
                    s["offset"] = u["update_id"] + 1
                save_state(s)
                msg = u.get("message") or {}
                chat = str((msg.get("chat") or {}).get("id", ""))
                if TG_CHAT and chat != TG_CHAT:
                    continue
                if msg.get("text"):
                    workers.submit(safe_handle, msg["text"], chat, s)
    finally:
        workers.shutdown(wait=True)  # finish anything in progress before handing over
        save_state(s)
        git_sync(force=True)


# ---------------------------------------------------------------- offline test
def fake_llm(prompt: str, schema: dict) -> dict:
    props = schema.get("properties", {})
    if "pack_index" in props:
        msg = prompt.rsplit("MESSAGE:", 1)[1].lower()
        base = {"count": 2, "focus": "", "product": "", "pack_index": 0, "instruction": msg.strip(), "also_rule": "", "reply": ""}
        if "mid" in msg:
            return {**base, "action": "edit_last", "pack_index": 0, "also_rule": "hooks must be savage"}
        if "selling" in msg:
            return {**base, "action": "chat", "reply": "Lip kits are flying - 41.4K sold this week."}
        return {**base, "action": "research", "focus": "beauty under £15"}
    if "picks" in props:
        return {"picks": [{"id": 0, "why": "top seller this week"}, {"id": 1, "why": "rising"}]}
    if "better_hooks" in props:
        return {"scores": [9, 6, 8, 5, 7], "better_hooks": ["Your lip kit costs HOW much?", "Two jumpers. Still freezing.",
                                                            "Stop paying £20 for lipstick"], "slide2": "Better slide 2."}
    if "products" in props:
        return {"products": [{"name": "RABAE Heated Throw", "category": "Home", "price": "",
                              "note": "Led the UK board at £4.41m", "source": "https://cruva.com"}]}
    if len(props) == 1:
        return {"hooks": ["Two jumpers. Still freezing."] * 10}
    return {"product": "Lip Kit", "angle": "cheap full lip look", "hooks": ["a", "b", "c", "d", "e"],
            "slide2": "s2", "slide3": "s3", "slide4": "s4", "slide5": "Orange cart. Go look.",
            "caption": "#ad lips sorted", "hashtags": ["#a", "#b", "#c", "#tiktokshopuk"],
            "prompt_slide1": "p1", "prompt_slide2": "p2", "prompt_slide3": "p3", "prompt_slide4": "p4",
            "watch_out": "no claims"}


def main() -> None:
    global DRY
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", type=int)
    ap.add_argument("--daily", type=int)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    DRY = a.dry
    if DRY:
        s = {**load_state(), "offset": 0, "history": [], "last_packs": [], "chat_log": []}
        sample = (ROOT / "debug" / "sample_All .html")
        print("parser test rows:", len(parse_findniche(sample.read_text(), "All")) if sample.exists() else "no sample")
        global DB_FILE
        DB_FILE = Path("/tmp/fake_db.json")
        write_json(DB_FILE, {"updated": dt.datetime.now(dt.timezone.utc).isoformat(), "products": {
            "lip kit": {"name": "Lip Kits (3 Items) - Made by Mitchell", "price": "£7.5", "sales_7d": 41420,
                        "total_sales": 41420, "categories": ["Beauty & Personal Care"], "image": ""},
            "lash": {"name": "Glow For It Lash Serum", "price": "£26.99", "sales_7d": 18930, "total_sales": 206420,
                     "categories": ["Beauty & Personal Care"], "image": ""}}})
        Path("/tmp/card.jpg").write_bytes(listing_card({"name": "Lip Kits (Includes 3 Items) - Made by Mitchell Makeup",
                                                        "price": "£7.50", "total_sales": 41420}, None))
        for msg in ("find me 2 beauty bits under 15 quid", "these hooks are mid", "what's selling", "/db"):
            handle(msg, "x", s)
        return
    if a.refresh:
        db = refresh_db(force=True)
        print(json.dumps(db.get("stats"), indent=1))
        _dirty.set()
        git_sync(force=True)
        return
    missing = [k for k, v in {"GEMINI_API_KEY": GEMINI_KEY, "TELEGRAM_BOT_TOKEN": TG_TOKEN,
                               "TELEGRAM_CHAT_ID": TG_CHAT}.items() if not v]
    if missing:
        sys.exit("Missing: " + ", ".join(missing))
    if a.daily:
        s = load_state()
        run_go(a.daily, s)
        save_state(s)
        git_sync(force=True)
    else:
        listen(a.window)


if __name__ == "__main__":
    main()
