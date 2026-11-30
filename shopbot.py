"""
TikTok Shop UK hook bot - runs on the free Gemini API, talks to you through Telegram.

Commands (send them to your bot):
  /go 5            research what's trending on TikTok Shop UK right now, send 5 product packs
  /product <name or link>   make a pack for a product you picked
  /hooks <name>    10 fresh hooks for a product
  /good <hook>     teach it: "this is the kind of hook I like"
  /bad <hook>      teach it: "never write like this"
  /rule <text>     add a permanent style rule (e.g. /rule more Gen Z slang)
  /style           show what it has learned
  /forget          wipe learned feedback and rules
  /help

Each pack = 5 ranked hooks, slides 2-5, caption + hashtags, and copy-ready Gemini image prompts.

Run modes:
  python shopbot.py              listen forever (laptop / any always-on machine)
  python shopbot.py --window 540 listen for 540 s then exit (GitHub Actions)
  python shopbot.py --daily 5    send 5 packs now without a command (scheduled drop)
  python shopbot.py --dry        offline test: fake AI + prints to screen
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "bot_state.json"

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "").strip()
MODELS = [m for m in (os.getenv("GEMINI_MODEL", "gemini-flash-latest"),
                      os.getenv("GEMINI_FALLBACK_MODEL", "gemini-flash-lite-latest")) if m]
DRY = False

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept-Language": "en-GB,en;q=0.9"}

# Pages that publish UK TikTok Shop rankings. Fetched every research run; search results are added on top.
TREND_SOURCES = [
    "https://findniche.com/tiktok/trending-products-gb",
    "https://cruva.com/blog/viral-tiktok-shop-products",
    "https://viralcatcher.com/trending",
    "https://www.sellthetrend.com/reports/top-selling-tiktok-shop",
    "https://www.fastmoss.com/blog/best-selling-tiktok-shop-products-uk-2026/",
]
TREND_QUERIES = [
    "TikTok Shop UK trending products this week",
    "TikTok Shop UK best sellers this month",
    "TikTok made me buy it UK viral product",
    "TikTok Shop UK top selling products {month}",
]

# ---------------------------------------------------------------- the "training"
STYLE_GUIDE = """
You write TikTok Photo Mode carousel copy for a UK affiliate creator. Audience: UK, 16-35, scrolling fast.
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
  product photo unchanged (same packaging, colour, logo) into the scene with realistic scale, light and shadows.
"""

PACK_SCHEMA = {
    "type": "object",
    "properties": {
        "product": {"type": "string"},
        "angle": {"type": "string", "description": "one line: the pain/outcome this carousel sells"},
        "hooks": {"type": "array", "items": {"type": "string"}, "minItems": 5, "maxItems": 5,
                  "description": "5 different hook formulas, best first"},
        "slide2": {"type": "string"},
        "slide3": {"type": "string"},
        "slide4": {"type": "string"},
        "slide5": {"type": "string"},
        "caption": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}, "minItems": 4, "maxItems": 4},
        "prompt_slide1": {"type": "string"},
        "prompt_slide2": {"type": "string"},
        "prompt_slide3": {"type": "string"},
        "prompt_slide4": {"type": "string"},
        "watch_out": {"type": "string", "description": "claims to avoid / what to check before posting"},
    },
    "required": ["product", "angle", "hooks", "slide2", "slide3", "slide4", "slide5", "caption", "hashtags",
                 "prompt_slide1", "prompt_slide2", "prompt_slide3", "prompt_slide4", "watch_out"],
}

RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {"products": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "brand + product, as shoppers would search it"},
            "category": {"type": "string"},
            "price": {"type": "string", "description": "GBP price if a source states it, else ''"},
            "why_trending": {"type": "string", "description": "the concrete evidence, with numbers only if a source states them"},
            "source": {"type": "string", "description": "URL of the source that supports it"},
            "on_camera": {"type": "string", "description": "why it shows well in a photo carousel"},
        },
        "required": ["name", "category", "price", "why_trending", "source", "on_camera"]}}},
    "required": ["products"],
}

BANNED = [w.strip() for w in re.search(r"BANNED words/phrases \(instant fail\): (.*?)\n\nRULES", STYLE_GUIDE, re.S)
          .group(1).replace("\n", " ").split(",") if w.strip()]
BANNED = [b.rstrip(".") for b in BANNED]


# ---------------------------------------------------------------- state
def load_state() -> dict:
    try:
        s = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        s = {}
    s.setdefault("offset", 0)
    s.setdefault("history", [])     # [{"name":..,"date":..}]
    s.setdefault("good", [])
    s.setdefault("bad", [])
    s.setdefault("rules", [])
    s.setdefault("last_packs", [])
    s.setdefault("chat_log", [])
    return s


def save_state(s: dict) -> None:
    s["history"] = s["history"][-200:]
    s["chat_log"] = s.get("chat_log", [])[-12:]
    for k in ("good", "bad", "rules"):
        s[k] = s[k][-40:]
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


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
_last = 0.0


def gemini_json(prompt: str, schema: dict, temperature: float = 1.0) -> dict:
    global _last
    if DRY:
        return fake_llm(prompt, schema)
    if not GEMINI_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "responseMimeType": "application/json",
                                 "responseJsonSchema": schema}}
    last_err = "no models"
    for attempt in range(2):
        for model in MODELS:
            wait = _last + 4 - time.time()      # free tier: keep well under the per-minute limit
            if wait > 0:
                time.sleep(wait)
            _last = time.time()
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  json=body, headers={"x-goog-api-key": GEMINI_KEY}, timeout=90)
                if r.status_code != 200:
                    last_err = f"{model}: HTTP {r.status_code} {r.text[:160]}"
                    continue
                parts = r.json()["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts)
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
                return json.loads(text[text.find("{"): text.rfind("}") + 1])
            except Exception as e:  # noqa: BLE001
                last_err = f"{model}: {e}"
        time.sleep(20)
    raise RuntimeError(f"Gemini busy or failing ({last_err})")


# ---------------------------------------------------------------- web
def fetch_text(url: str, limit: int = 7000) -> str:
    if DRY:
        return f"[dry] page text for {url}"
    try:
        r = requests.get(url, headers=UA, timeout=12)
        if r.status_code != 200:
            return ""
        t = r.text
        t = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", t)
        t = re.sub(r"(?s)<[^>]+>", " ", t)
        t = html.unescape(re.sub(r"\s+", " ", t))
        return t[:limit]
    except Exception:  # noqa: BLE001
        return ""


def web_search(query: str, n: int = 6, timelimit: str | None = "m") -> list[dict]:
    if DRY:
        return [{"title": f"[dry] {query}", "href": "https://example.com", "body": "dry result"}]
    try:
        from ddgs import DDGS
        with DDGS() as d:
            return list(d.text(query, region="uk-en", max_results=n, timelimit=timelimit) or [])
    except Exception:  # noqa: BLE001
        return []


def gather_trend_evidence(focus: str = "") -> str:
    from concurrent.futures import ThreadPoolExecutor
    month = dt.date.today().strftime("%B %Y")
    chunks: list[str] = []
    seen: set[str] = set()
    with ThreadPoolExecutor(8) as ex:
        queries = list(TREND_QUERIES)
        if focus:
            queries += [f"TikTok Shop UK trending {focus}", f"viral {focus} TikTok UK {month}"]
        searches = list(ex.map(lambda q: web_search(q.format(month=month)), queries))
        urls = list(TREND_SOURCES)
        for res in searches:
            for x in res:
                chunks.append(f"SEARCH: {x.get('title','')} | {x.get('href','')} | {x.get('body','')}")
                h = x.get("href", "")
                if h and len(urls) < 11 and not re.search(r"tiktok\.com|youtube|instagram|pinterest|reddit", h):
                    urls.append(h)
        urls = [u for u in urls if not (u in seen or seen.add(u))]
        for url, text in zip(urls, ex.map(fetch_text, urls)):
            if len(text) > 300:
                chunks.append(f"PAGE {url}:\n{text}")
    return "\n\n".join(chunks)[:60000]


# ---------------------------------------------------------------- core jobs
def research(n: int, s: dict, focus: str = "") -> list[dict]:
    evidence = gather_trend_evidence(focus)
    recent = [h["name"] for h in s["history"][-60:]]
    prompt = f"""Today is {dt.date.today():%d %B %Y}. You are a TikTok Shop UK trend analyst.
From the evidence below, pick the {n + 3} best products for a UK TikTok Shop AFFILIATE to make photo carousels about RIGHT NOW.
Prefer: rising or currently top-selling in the UK, under about £40, a benefit you can SEE in a photo, seasonal fit for this time of year,
mass appeal. Mix categories (not all skincare).
CREATOR'S REQUEST - obey it (category, price cap, audience, vibe): {focus or 'none, use your judgement'} Exclude: medicines, supplements making health claims, vapes, weapons, adult items,
anything already covered recently: {recent or 'none'}.
Only use products named in the evidence. Never invent prices or numbers - leave price '' if unknown.

EVIDENCE:
{evidence}"""
    data = gemini_json(prompt, RESEARCH_SCHEMA, temperature=0.4)
    return data.get("products", [])[:n]


def product_context(query: str) -> dict:
    if re.match(r"https?://", query):
        text = fetch_text(query, 4000)
        return {"name": query, "why_trending": "creator picked it", "source": query, "page": text[:4000],
                "category": "", "price": "", "on_camera": ""}
    res = web_search(f"{query} TikTok Shop UK", 6, None) + web_search(f"{query} review UK", 4, None)
    snippets = "\n".join(f"- {x.get('title','')}: {x.get('body','')}" for x in res)[:5000]
    return {"name": query, "why_trending": "creator picked it", "source": "", "page": snippets,
            "category": "", "price": "", "on_camera": ""}


def check_pack(p: dict) -> list[str]:
    problems = []
    for i, h in enumerate(p.get("hooks", []), 1):
        wc = len(h.split())
        if wc > 9:
            problems.append(f"hook {i} has {wc} words (max 8)")
        if p.get("product") and p["product"].split()[0].lower() in h.lower() and len(p["product"].split()[0]) > 3:
            problems.append(f"hook {i} names the product")
    blob = json.dumps({k: p.get(k) for k in ("hooks", "slide2", "slide3", "slide4", "slide5", "caption")}).lower()
    problems += [f"uses banned phrase '{b}'" for b in BANNED if b.lower() in blob]
    if not p.get("caption", "").lower().startswith("#ad"):
        problems.append("caption must start with #ad")
    return problems


def make_pack(prod: dict, s: dict) -> dict:
    prompt = f"""{STYLE_GUIDE}

{learned_block(s)}

PRODUCT: {prod.get('name')}
Category: {prod.get('category','')}   Price: {prod.get('price') or 'unknown - do not state one'}
Why it's trending (evidence, the only facts you may use): {prod.get('why_trending','')}
Source: {prod.get('source','')}
Extra context: {prod.get('page','')[:3000]}

Write ONE carousel pack. 5 hooks using 5 DIFFERENT formulas, best first."""
    pack = gemini_json(prompt, PACK_SCHEMA)
    problems = check_pack(pack)
    if problems:
        fix = (prompt + "\n\nYour previous attempt:\n" + json.dumps(pack, ensure_ascii=False)
               + "\n\nIt broke these rules - rewrite the whole pack fixing them, keeping it punchy:\n- "
               + "\n- ".join(problems))
        try:
            pack = gemini_json(fix, PACK_SCHEMA)
        except Exception:  # noqa: BLE001
            pass
    pack["_meta"] = {k: prod.get(k, "") for k in ("price", "why_trending", "source", "category")}
    s.setdefault("last_packs", []).append(pack)
    s["last_packs"] = s["last_packs"][-6:]
    return pack


def more_hooks(name: str, s: dict) -> list[str]:
    schema = {"type": "object", "properties": {"hooks": {"type": "array", "items": {"type": "string"},
                                                          "minItems": 10, "maxItems": 10}}, "required": ["hooks"]}
    prompt = f"""{STYLE_GUIDE}\n\n{learned_block(s)}\n\nWrite 10 slide-1 hooks for: {name}.
Use at least 6 different formulas. Each 3-8 words. Best first."""
    hooks = gemini_json(prompt, schema).get("hooks", [])
    return [h for h in hooks if not any(b.lower() in h.lower() for b in BANNED)]


# ---------------------------------------------------------------- Telegram
def e(t) -> str:
    return html.escape(str(t or ""), quote=False)


def format_pack(p: dict, idx: int | None = None) -> str:
    m = p.get("_meta", {})
    head = f"<b>{'#'+str(idx)+' ' if idx else ''}{e(p.get('product'))}</b>"
    if m.get("price"):
        head += f"  ·  {e(m['price'])}"
    lines = [head]
    if m.get("why_trending") and m["why_trending"] != "creator picked it":
        lines.append(f"📈 {e(m['why_trending'])}")
    if m.get("source"):
        lines.append(f"🔗 {e(m['source'])}")
    lines.append(f"🎯 <i>{e(p.get('angle'))}</i>\n")
    lines.append("<b>HOOK (slide 1) - pick one</b>")
    lines += [f"{i}. <code>{e(h)}</code>" for i, h in enumerate(p.get("hooks", []), 1)]
    lines.append("")
    for n in (2, 3, 4, 5):
        lines.append(f"<b>Slide {n}</b>\n<code>{e(p.get(f'slide{n}'))}</code>")
    lines.append(f"\n<b>Caption</b>\n<code>{e(p.get('caption'))}\n{e(' '.join(p.get('hashtags', [])))}</code>")
    lines.append("\n<b>🎨 Gemini prompts</b> (tap to copy)")
    lines.append(f"Slide 1:\n<code>{e(p.get('prompt_slide1'))}</code>")
    lines.append(f"Slide 2:\n<code>{e(p.get('prompt_slide2'))}</code>")
    lines.append(f"Slide 3:\n<code>{e(p.get('prompt_slide3'))}</code>")
    lines.append(f"Slide 4 (attach a screenshot of the product from the listing):\n<code>{e(p.get('prompt_slide4'))}</code>")
    lines.append(f"\n⚠️ {e(p.get('watch_out'))}")
    lines.append("Before posting: check commission in the app · #ad first · switch on the AI-generated label.")
    return "\n".join(lines)


def tg(method: str, **data):
    if DRY:
        if method == "sendMessage":
            print("\n" + "=" * 70 + "\n" + re.sub(r"</?(b|i|code)>", "", data.get("text", "")))
        return {"ok": True, "result": []}
    r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/{method}", json=data, timeout=70)
    return r.json()


def send(text: str, chat: str | int | None = None) -> None:
    chat = chat or TG_CHAT
    # Telegram limit is 4096 chars - split on blank lines
    parts, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) + 2 > 3900:
            parts.append(cur)
            cur = ""
        cur += ("\n\n" if cur else "") + block
    parts.append(cur)
    for part in parts:
        res = tg("sendMessage", chat_id=chat, text=part, parse_mode="HTML", disable_web_page_preview=True)
        if not res.get("ok"):   # bad HTML -> send plain
            tg("sendMessage", chat_id=chat, text=re.sub(r"<[^>]+>", "", html.unescape(part)),
               disable_web_page_preview=True)


# ---------------------------------------------------------------- commands
HELP = ("Just talk to me normally, e.g. <i>find 3 beauty bits under 15 quid</i>, <i>do one for the stanley cup</i>, "
        "<i>these hooks are mid, make them more savage</i>, <i>never say cosy again</i>, <i>when should I post?</i>\n\n"
        "<b>Shortcuts</b>\n"
        "/go 5 - find trending UK products, send 5 packs\n"
        "/product &lt;name or link&gt; - pack for a product you chose\n"
        "/hooks &lt;name&gt; - 10 fresh hooks\n"
        "/good &lt;hook&gt; - teach: more like this\n"
        "/bad &lt;hook&gt; - teach: never like this\n"
        "/rule &lt;text&gt; - permanent style rule\n"
        "/style - what it has learned\n"
        "/forget - wipe learning")


def run_go(n: int, s: dict, chat=None, focus: str = "") -> None:
    n = max(1, min(n, 10))
    send(f"🔎 Researching TikTok Shop UK trends for {n} products{' ('+e(focus)+')' if focus else ''}... (1-3 min)", chat)
    prods = research(n, s, focus)
    if not prods:
        send("Couldn't find enough trend data right now. Try again in a few minutes.", chat)
        return
    send("Found: " + ", ".join(e(p["name"]) for p in prods) + "\nWriting packs...", chat)
    for i, prod in enumerate(prods, 1):
        try:
            send(format_pack(make_pack(prod, s), i), chat)
            s["history"].append({"name": prod["name"], "date": str(dt.date.today())})
            save_state(s)
        except Exception as ex:  # noqa: BLE001
            send(f"❌ {e(prod.get('name'))}: {e(ex)}", chat)
    send("✅ Done. Reply /good or /bad with any hook to train me.", chat)


ROUTER_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["research", "product_pack", "more_hooks", "edit_last", "teach_good",
                                               "teach_bad", "add_rule", "show_style", "forget", "help", "chat"]},
        "count": {"type": "integer", "description": "how many products/packs, default 5"},
        "focus": {"type": "string", "description": "research filters in plain words: category, price cap, audience, season"},
        "product": {"type": "string", "description": "product name or link the message is about"},
        "pack_index": {"type": "integer", "description": "for edit_last: which recent pack, 0 = most recent, -1 = all recent"},
        "instruction": {"type": "string", "description": "what to change / the hook / the rule, in the user's words"},
        "also_rule": {"type": "string", "description": "if the message states a lasting preference (always/never/I hate/from now on), restate it as a short rule; else ''"},
        "reply": {"type": "string", "description": "for chat: the actual answer, short, UK English, like a mate who knows TikTok Shop"},
    },
    "required": ["action", "count", "focus", "product", "pack_index", "instruction", "also_rule", "reply"],
}


def route(text: str, s: dict) -> dict:
    recent = [f"[{i}] {p.get('product')} - hook: {(p.get('hooks') or [''])[0]}"
              for i, p in enumerate(reversed(s.get("last_packs", [])))]
    convo = "\n".join(s.get("chat_log", [])[-8:])
    prompt = f"""You are the brain of a Telegram bot that helps a UK TikTok Shop affiliate make photo carousels.
The bot can: research trending products (research), write a full pack for a named product (product_pack),
write extra hooks (more_hooks), change/redo recent packs (edit_last), learn from liked/hated hooks (teach_good/teach_bad),
save style rules (add_rule), show/wipe learned style (show_style/forget), or just talk (chat: answer questions about TikTok,
posting times, strategy, what a word means, etc. - put the full answer in 'reply').
Understand casual, misspelt, slangy messages. Examples:
"find me 3 beauty bits under 15 quid" -> research, count 3, focus "beauty under £15"
"whats trending for christmas gifts for men" -> research, focus "Christmas gifts for men"
"do one for the stanley cup" -> product_pack, product "Stanley cup"
"these hooks are mid make them more savage" -> edit_last, pack_index -1, instruction "make hooks more savage"
"slide 2 on the throw one is weak" -> edit_last (index of the throw pack), instruction "rewrite slide 2, stronger"
"love 'Two jumpers. Still freezing.'" -> teach_good, instruction = that hook
"never use the word cosy again" -> add_rule, instruction "never use the word 'cosy'"
"stop saying orange cart, from now on say basket" with a redo -> edit_last + also_rule
"more hooks for lip oil" -> more_hooks
"when should i post" -> chat with a helpful reply
If unclear, choose chat and ask one short question in reply.

Recent packs (0 = newest):
{chr(10).join(recent) or 'none'}

Recent conversation:
{convo or 'none'}

MESSAGE: {text}"""
    return gemini_json(prompt, ROUTER_SCHEMA, temperature=0.2)


def edit_pack(pack: dict, instruction: str, s: dict) -> dict:
    meta = pack.get("_meta", {})
    prompt = f"""{STYLE_GUIDE}

{learned_block(s)}

Here is a carousel pack you wrote:
{json.dumps({k: v for k, v in pack.items() if k != '_meta'}, ensure_ascii=False)}

The creator says: "{instruction}"
Rewrite the pack applying that. Change what they asked for; keep the rest unless it also breaks the rules."""
    new = gemini_json(prompt, PACK_SCHEMA)
    new["_meta"] = meta
    return new


def handle(text: str, chat, s: dict) -> None:
    text = text.strip()
    cmd, _, arg = text.partition(" ")
    cmd = cmd.lower().split("@")[0]
    arg = arg.strip()
    shortcuts = {"/go": "research", "/product": "product_pack", "/hooks": "more_hooks", "/good": "teach_good",
                 "/bad": "teach_bad", "/rule": "add_rule", "/style": "show_style", "/forget": "forget",
                 "/start": "help", "/help": "help"}
    if cmd in shortcuts:
        r = {"action": shortcuts[cmd], "count": int(arg) if arg.isdigit() else 5,
             "focus": "" if arg.isdigit() else arg, "product": arg, "instruction": arg,
             "pack_index": 0, "also_rule": "", "reply": ""}
        if r["action"] in ("product_pack", "more_hooks", "teach_good", "teach_bad", "add_rule") and not arg:
            r = route(text, s)
    else:
        r = route(text, s)
    s["chat_log"].append(f"user: {text[:200]}")
    act = r.get("action")
    rule = (r.get("also_rule") or "").strip()
    if rule:
        s["rules"].append(rule)
        send(f"📌 Saved for next time: {e(rule)}", chat)

    if act == "help":
        send(HELP, chat)
    elif act == "research":
        run_go(r.get("count") or 5, s, chat, r.get("focus") or "")
    elif act == "product_pack" and r.get("product"):
        send(f"✍️ Writing a pack for {e(r['product'])}...", chat)
        send(format_pack(make_pack(product_context(r["product"]), s)), chat)
        s["history"].append({"name": r["product"], "date": str(dt.date.today())})
    elif act == "more_hooks":
        name = r.get("product") or (s["last_packs"][-1]["product"] if s["last_packs"] else "")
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
            targets = list(range(len(packs))) if idx == -1 else [len(packs) - 1 - max(0, min(idx, len(packs) - 1))]
            for t in targets[-5:]:
                packs[t] = edit_pack(packs[t], r.get("instruction") or text, s)
                send(format_pack(packs[t]), chat)
    elif act == "teach_good":
        s["good"].append(r.get("instruction") or text)
        send("👍 Learned. More like that.", chat)
    elif act == "teach_bad":
        s["bad"].append(r.get("instruction") or text)
        send("👎 Learned. Never like that again.", chat)
    elif act == "add_rule":
        if not rule:
            s["rules"].append(r.get("instruction") or text)
            send(f"📌 Rule added: {e(r.get('instruction') or text)}", chat)
    elif act == "show_style":
        send(e(learned_block(s)) or "Nothing learned yet. Just tell me what you like or hate.", chat)
    elif act == "forget":
        s["good"], s["bad"], s["rules"] = [], [], []
        send("🧹 Wiped learned style.", chat)
    else:
        reply = r.get("reply") or "Not sure what you mean - tell me a product, or say 'find 5 trending'."
        send(e(reply), chat)
        s["chat_log"].append(f"bot: {reply[:200]}")
    save_state(s)


def listen(window: int | None) -> None:
    s = load_state()
    end = time.time() + window if window else None
    tg("deleteWebhook")
    while end is None or time.time() < end - 5:
        timeout = 50 if end is None else int(max(1, min(50, end - time.time() - 5)))
        try:
            res = tg("getUpdates", offset=s["offset"], timeout=timeout, allowed_updates=["message"])
        except Exception:  # noqa: BLE001
            time.sleep(5)
            continue
        for u in res.get("result", []):
            s["offset"] = u["update_id"] + 1
            save_state(s)                       # never process the same message twice
            msg = u.get("message") or {}
            chat = str((msg.get("chat") or {}).get("id", ""))
            if TG_CHAT and chat != TG_CHAT:
                continue                        # only you can use the bot
            if msg.get("text"):
                try:
                    handle(msg["text"], chat, s)
                except Exception as ex:  # noqa: BLE001
                    send(f"❌ {e(ex)}", chat)


# ---------------------------------------------------------------- offline test
def fake_llm(prompt: str, schema: dict) -> dict:
    if "pack_index" in schema.get("properties", {}):
        msg = prompt.rsplit("MESSAGE:", 1)[1].lower()
        base = {"count": 3, "focus": "", "product": "", "pack_index": 0, "instruction": msg.strip(), "also_rule": "", "reply": ""}
        if "mid" in msg:
            return {**base, "action": "edit_last", "pack_index": -1, "also_rule": "hooks must be savage"}
        if "post" in msg:
            return {**base, "action": "chat", "reply": "Evenings 6-9pm UK tend to do well - test and check your analytics."}
        return {**base, "action": "research", "focus": "beauty under £15"}
    if "products" in schema.get("properties", {}):
        return {"products": [{"name": "RABAE Heated Throw", "category": "Home", "price": "",
                              "why_trending": "Led the UK board at £4.41m this month (Cruva)",
                              "source": "https://cruva.com/blog/viral-tiktok-shop-products",
                              "on_camera": "cosy sofa shot"}] * 3}
    if "hooks" in schema.get("properties", {}) and len(schema["properties"]) == 1:
        return {"hooks": ["Two jumpers. Still freezing.", "Say goodbye to cold nights"] + ["I REFUSE to put the heating on"] * 8}
    return {"product": "RABAE Heated Throw", "angle": "warm sofa nights without the heating",
            "hooks": ["I REFUSE to put the heating on again", "Two jumpers. Still freezing.",
                      "Why is the sofa the COLDEST room?", "POV: payday and the heating's off",
                      "Stop paying to heat the whole house"],
            "slide2": "Hands up your sleeves. Socks over socks. Watching the meter like a horror film.",
            "slide3": "Plug it in, pull it over you, and the sofa stops being the cold bit.",
            "slide4": "This heated throw is topping UK TikTok Shop right now. Soft, cosy, zero faff.",
            "slide5": "Orange cart. Go look.", "caption": "#ad the sofa finally fights back 🛋️",
            "hashtags": ["#heatedthrow", "#cosyseason", "#ukhome", "#tiktokshopuk"],
            "prompt_slide1": "Hyperrealistic photo, shot on iPhone, dim UK living room...",
            "prompt_slide2": "Close-up of hands pulled into jumper sleeves...",
            "prompt_slide3": "Rainy window at night, warm lamp glow...",
            "prompt_slide4": "Place this exact product, unchanged, draped over a grey sofa...",
            "watch_out": "Don't promise energy-bill savings with numbers."}


def main() -> None:
    global DRY
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", type=int, help="listen for N seconds then exit")
    ap.add_argument("--daily", type=int, help="send N packs now (scheduled drop)")
    ap.add_argument("--dry", action="store_true", help="offline test")
    a = ap.parse_args()
    DRY = a.dry
    if DRY:
        s = {"offset": 0, "history": [], "good": ["Two jumpers. Still freezing."],
                                         "bad": [], "rules": ["more slang"]}
        global save_state
        save_state = lambda _s: None  # noqa: E731
        s["chat_log"] = []
        s["last_packs"] = []
        handle("find me 3 beauty bits under 15 quid", "x", s)
        handle("these hooks are mid make them more savage", "x", s)
        handle("when should i post", "x", s)
        handle("/hooks heated throw", "x", s)
        return
    missing = [k for k, v in {"GEMINI_API_KEY": GEMINI_KEY, "TELEGRAM_BOT_TOKEN": TG_TOKEN,
                               "TELEGRAM_CHAT_ID": TG_CHAT}.items() if not v]
    if missing:
        sys.exit("Missing: " + ", ".join(missing))
    if a.daily:
        s = load_state()
        run_go(a.daily, s)
        save_state(s)
    else:
        listen(a.window)


if __name__ == "__main__":
    main()
