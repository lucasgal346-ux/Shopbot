"""One-off: inspect FindNiche static-pages API."""
import json, subprocess, requests
s = requests.Session(); s.headers["User-Agent"] = "Mozilla/5.0 Chrome/131"
out = {}
for slug in ("trending-products-gb", "trending-beauty-and-personal-care-products-gb"):
    r = s.get(f"https://findniche.com/api/static-pages/tiktok/{slug}", timeout=30)
    try:
        d = r.json()
    except Exception:
        out[slug] = {"status": r.status_code, "text": r.text[:500]}; continue
    c = d.get("content", d) if isinstance(d, dict) else d
    prods = (c.get("products") if isinstance(c, dict) else None) or []
    out[slug] = {"status": r.status_code, "top_keys": list(d)[:30] if isinstance(d, dict) else str(type(d)),
                 "content_keys": list(c)[:40] if isinstance(c, dict) else None, "n_products": len(prods),
                 "first": prods[:2], "other": {k: (str(v)[:300]) for k, v in (c.items() if isinstance(c, dict) else []) if k != "products"}}
open("debug/api.json", "w").write(json.dumps(out, indent=1, ensure_ascii=False)[:60000])
for c in (["git","add","debug"],["git","-c","user.name=shopbot","-c","user.email=shopbot@users.noreply.github.com","commit","-qm","probe"],["git","pull","-q","--rebase"],["git","push","-q"]):
    subprocess.run(c)
