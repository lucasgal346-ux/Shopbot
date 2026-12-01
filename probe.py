"""One-off: find the API FindNiche's ranking pages use for pagination."""
import re, subprocess, requests
from concurrent.futures import ThreadPoolExecutor
B = "https://findniche.com"
s = requests.Session(); s.headers["User-Agent"] = "Mozilla/5.0 Chrome/131"
h = s.get(B + "/tiktok/trending-products-gb", timeout=20).text
js = set(re.findall(r'(/_nuxt/[\w.-]+\.js)', h))
main = [s.get(B + j, timeout=20).text for j in list(js)]
for t in main:
    js |= {"/_nuxt/" + x for x in re.findall(r'"([\w.-]+\.js)"', t)}
def g(j):
    try: return j, s.get(B + j, timeout=20).text
    except Exception: return j, ""
out = [f"{len(js)} chunks"]
with ThreadPoolExecutor(10) as ex:
    for j, t in ex.map(g, sorted(js)):
        for m in re.finditer(r'.{0,160}(?:/api/|api\.|trending|pageSize|page_size|pageNum|ranking).{0,200}', t):
            seg = m.group(0)
            if re.search(r'api|page|rank|country|region', seg, re.I) and 'tiktok' in t.lower():
                out.append(f"--- {j}: {seg}")
open("debug/probe.txt", "w").write("\n".join(out[:400]))
for c in (["git","add","debug"],["git","-c","user.name=shopbot","-c","user.email=shopbot@users.noreply.github.com","commit","-qm","probe"],["git","pull","-q","--rebase"],["git","push","-q"]):
    subprocess.run(c)
