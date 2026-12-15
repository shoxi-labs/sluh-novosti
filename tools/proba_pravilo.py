"""Proba: koje vijesti iz izvora s filtrom bi uhvatilo pravilo za iskaznice / parkirališnu kartu / pogodnosti.
Samo ispisuje, ništa ne sprema."""
import re, sys
sys.path.insert(0, ".")
import build

INV = re.compile(r"invalid", re.I)
TEMA = re.compile(r"iskaznic|parkirališn|znak\w* pristupačnost|cestarin|popust|oslobođ|\bENC\b", re.I)
srcs = [s for s in build.load_json(build.ROOT / "sources.json", {})["sources"] if s.get("enabled", True) and s.get("filter")]
from urllib.parse import quote
for w in ["iskaznica", "parkirališna karta", "cestarina", "europska iskaznica", "znak pristupačnosti"]:
    srcs.append({"id": "TRAZI-in-portal:" + w, "feed": "https://in-portal.hr/feed/?s=" + quote(w), "filter": True})
hits = 0
for src in srcs:
    try:
        entries = build.read_source(src)
    except Exception as exc:
        print(f"[{src['id']}] greška: {exc}")
        continue
    if src["id"].startswith("TRAZI"):
        print(f"{src['id']}: {len(entries)} u feedu")
    for e in entries:
        text = f"{e['title']} {build.strip_html(e['summary'])} {e.get('body', '')}"
        t = TEMA.search(text)
        if INV.search(text) and t:
            hits += 1
            print(f"POGODAK | {src['id']} | {e['date'][:10]} | {t.group(0)} | {e['title'][:110]} | {e['link']}")
print(f"Ukupno pogodaka: {hits} (izvora s filtrom: {len(srcs)})")
