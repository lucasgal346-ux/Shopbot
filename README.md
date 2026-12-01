# TikTok Shop hook bot

Your existing Telegram bot, upgraded. Send it a command from your phone and it researches TikTok Shop UK trends, then writes the hooks, slides, caption and Gemini image prompts. It uses the free Gemini API, so it costs £0 and uses none of your Claude usage.

## Just talk to it
Type normally, misspellings and all:
- *find me 3 beauty bits under 15 quid*
- *what's trending for christmas gifts for men*
- *do one for the stanley cup*
- *these hooks are mid, make them more savage*
- *slide 2 on the throw one is weak*
- *never say cosy again* (saved as a permanent rule)
- *when should I post?*

It remembers your last 6 packs, so you can ask for changes.

## Shortcuts (optional)
| Send | What happens |
|---|---|
| `/go 5` | Finds 5 trending UK products and sends a full pack for each |
| `/product heated throw` (or paste a link) | A pack for a product you picked |
| just type a product name | Same as `/product` |
| `/hooks heated throw` | 10 fresh hooks |
| `/good <hook>` / `/bad <hook>` | Trains it on what you like and hate |
| `/rule more slang, shorter slide 2` | Adds a permanent style rule |
| `/style` / `/forget` | Shows or wipes what it has learned |

It also sends 5 packs automatically every morning at about 8am. Set the repo variable `DAILY_COUNT` to change the number, or `0` to turn it off.

## Set up from your phone (about 10 min, one time)
1. Sign up at **github.com** and create a **new repository** called `shopbot`. Make it **Public**: public repos get unlimited free run time, and your keys stay hidden in Secrets.
2. Tap **Add file → Upload files** and upload `shopbot.py`, `requirements.txt`, `bot_state.json` and `README.md`.
3. Tap **Add file → Create new file**. Name it `.github/workflows/bot.yml` exactly, paste in the contents of `bot.yml`, then tap **Commit**.
4. Go to **Settings → Secrets and variables → Actions → New repository secret** and add these 3 (same values as the laptop `.env`):
   - `GEMINI_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
5. Open the **Actions** tab, enable workflows if it asks, open **shopbot**, then tap **Run workflow** with count `2` to test it.
6. Message your bot `/help`.

## Good to know
- **Always on:** each GitHub run listens for about 5h45m. A watchdog restarts it every 15 minutes if it isn't running, so it's online 24/7 apart from a short handover gap every ~6 hours.
- **Product knowledge:** it keeps a database of UK TikTok Shop best sellers across about 25 categories (FindNiche UK rankings: real listing photos, price, 7-day and total sales), plus trend articles. It refreshes every 6 hours and tracks which products are rising. Send `/db` to see what it knows.
- **Each pack comes with:** the product's listing photo, an extra product photo when one can be found, and a TikTok Shop-style listing card made from the real price and sales numbers. TikTok blocks bots from screenshotting its real listings, so for the actual screenshot use the app.
- **Only your chat ID can use it.** Commission isn't public, so check it in the TikTok Shop app.
- **Manual runs:** put a number in `run.txt` to get that many packs now, or `refresh` to rebuild the product list.
