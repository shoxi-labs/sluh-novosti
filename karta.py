"""Karta udruga: docs/karta.html iz data/udruge.json i data/hrvatska-obris.json.

Karta je obični SVG u stranici (bez vanjskih karata, kolačića i praćenja).
Pokreće je build.py; može i sama:  python3 karta.py
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UDRUGE = ROOT / "data" / "udruge.json"
OBRIS = ROOT / "data" / "hrvatska-obris.json"
OUT = ROOT / "docs" / "karta.html"

# Jednostavna projekcija: geografska dužina skraćena za kosinus srednje širine Hrvatske
LON0, LAT0, K = 13.3, 46.65, 100.0
COS = math.cos(math.radians(44.5))


def xy(lon: float, lat: float) -> tuple[float, float]:
    return round((lon - LON0) * COS * K, 1), round((LAT0 - lat) * K, 1)


HR_ABC = "a b c č ć d dž đ e f g h i j k l lj m n nj o p r s š t u v z ž".split()


def hr_key(text: str) -> list[int]:
    """Redoslijed po hrvatskoj abecedi (Č iza C, Š iza S, Ž na kraju)."""
    t, out = text.lower(), []
    while t:
        for n in (2, 1):
            if t[:n] in HR_ABC:
                out.append(HR_ABC.index(t[:n]) + 1); t = t[n:]; break
        else:
            out.append(0); t = t[1:]
    return out


def render(site_title: str = "Sluh novosti") -> str:
    e = html.escape
    data = json.loads(UDRUGE.read_text(encoding="utf-8"))
    rings = json.loads(OBRIS.read_text(encoding="utf-8"))["rings"]
    udruge = sorted(data["udruge"], key=lambda u: hr_key(u["grad"]))

    path = " ".join("M" + " L".join("%s %s" % xy(lon, lat) for lon, lat in r) + " Z" for r in rings)
    pts = [xy(lon, lat) for r in rings for lon, lat in r]
    w = max(p[0] for p in pts) + 10
    h = max(p[1] for p in pts) + 10

    marks = []
    for u in udruge:
        x, y = xy(u["lon"], u["lat"])
        side = u.get("label", "r")
        tx, ty, anchor = {"r": (x + 7, y + 3.5, "start"), "l": (x - 7, y + 3.5, "end"),
                          "t": (x, y - 7, "middle"), "b": (x, y + 13, "middle")}[side]
        marks.append(
            f'<a href="#u-{e(u["id"])}" aria-label="{e(u["grad"])}: {e(u["naziv"])}">'
            f'<title>{e(u["naziv"])}</title>'
            f'<circle cx="{x}" cy="{y}" r="5"/>'
            f'<text x="{tx}" y="{ty}" text-anchor="{anchor}">{e(u["grad"])}</text></a>')

    items = []
    for u in udruge:
        web = (f'<br><a href="{e(u["web"])}" rel="noopener">{e(u["web"].split("//")[-1].strip("/"))}</a>'
               if u.get("web") else "")
        items.append(f'<li id="u-{e(u["id"])}"><b>{e(u["grad"])}</b><br>{e(u["naziv"])}'
                     f'<br><span class="adr">{e(u["adresa"])}</span>{web}</li>')

    return f"""<!DOCTYPE html>
<html lang="hr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Karta udruga HSGN-a - {e(site_title)}</title>
<meta name="description" content="Karta udruga gluhih i nagluhih u Hrvatskoj (članice Hrvatskog saveza gluhih i nagluhih), s adresama.">
<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" type="image/png" sizes="32x32" href="icons/favicon-32.png">
<link rel="icon" type="image/svg+xml" href="icons/icon.svg">
<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">
<meta name="theme-color" content="#0b5c8a">
<script>
(function () {{ try {{ var t = localStorage.getItem('tema'); if (t === 'light' || t === 'dark') document.documentElement.setAttribute('data-theme', t); }} catch (e) {{}} }})();
</script>
<style>
:root {{ --bg:#fbfaf7; --fg:#1d1d1f; --muted:#5b5b63; --line:#e3e0d8; --accent:#0b5c8a; --chip:#eef3f6; --land:#e6edf1; color-scheme:light; }}
:root[data-theme="dark"] {{ --bg:#16181b; --fg:#ececec; --muted:#a6a6ad; --line:#2c2f34; --accent:#7cc1ea; --chip:#22282e; --land:#232a31; color-scheme:dark; }}
@media (prefers-color-scheme: dark) {{
  :root:not([data-theme="light"]) {{ --bg:#16181b; --fg:#ececec; --muted:#a6a6ad; --line:#2c2f34; --accent:#7cc1ea; --chip:#22282e; --land:#232a31; color-scheme:dark; }}
}}
* {{ box-sizing:border-box; }}
html {{ scroll-behavior:smooth; }}
@media (prefers-reduced-motion: reduce) {{ html {{ scroll-behavior:auto; }} }}
body {{ margin:0; background:var(--bg); color:var(--fg); font:18px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
.wrap {{ max-width:80rem; margin:0 auto; padding:1.5rem 1.1rem 3rem; }}
.back {{ display:inline-flex; align-items:center; min-height:44px; padding:.4rem .9rem; border:1px solid var(--line);
  border-radius:10px; background:var(--chip); color:var(--accent); text-decoration:none; font-size:.95rem; }}
h1 {{ margin:.8rem 0 .2rem; font-size:1.8rem; }}
.lead {{ margin:0 0 1rem; color:var(--muted); max-width:62rem; }}
.grid {{ display:grid; grid-template-columns:1fr; gap:1.5rem 3rem; }}
@media (min-width: 1000px) {{ .grid {{ grid-template-columns:minmax(0, 1.25fr) 1fr; align-items:start; }}
  .map {{ position:sticky; top:1rem; }} }}
svg {{ width:100%; height:auto; display:block; }}
.land {{ fill:var(--land); stroke:var(--muted); stroke-width:.8; stroke-linejoin:round; }}
svg a circle {{ fill:var(--accent); stroke:var(--bg); stroke-width:1.5; }}
svg a text {{ fill:var(--fg); font-size:10px; font-weight:600; paint-order:stroke; stroke:var(--bg); stroke-width:3px; stroke-linejoin:round; }}
svg a:hover circle, svg a:focus circle {{ r:7; }}
svg a:focus {{ outline:none; }}
svg a:focus text {{ text-decoration:underline; }}
ul {{ list-style:none; margin:0; padding:0; display:grid; grid-template-columns:repeat(auto-fill, minmax(17rem, 1fr)); gap:.6rem; }}
li {{ padding:.7rem .9rem; border:1px solid var(--line); border-radius:10px; font-size:.95rem; scroll-margin-top:1rem; }}
li:target {{ border-color:var(--accent); box-shadow:0 0 0 2px var(--accent); }}
.adr {{ color:var(--muted); }}
a {{ color:var(--accent); }}
.igra {{ display:flex; align-items:center; gap:.9rem; margin-top:1rem; padding:.6rem; border:1px solid var(--line); border-radius:10px;
  background:var(--chip); color:var(--fg); text-decoration:none; font-size:.95rem; line-height:1.4; }}
.igra:hover {{ border-color:var(--accent); }}
.igra:focus-visible {{ outline:3px solid var(--accent); outline-offset:2px; }}
.igra img {{ flex:none; width:clamp(6rem, 22%, 8rem); height:auto; aspect-ratio:4 / 3; object-fit:cover; border-radius:7px; }}
.igra b {{ color:var(--accent); }}
footer {{ margin-top:2rem; color:var(--muted); font-size:.92rem; }}
</style>
</head>
<body>
<div class="wrap">
<a class="back" href="./">← Vijesti</a>
<h1>Karta udruga HSGN-a</h1>
<p class="lead">{len(udruge)} udruga članica Hrvatskog saveza gluhih i nagluhih. Dodirnite točku na karti za naziv i adresu udruge.
Telefone, e-mail adrese i osobe za kontakt pogledajte na <a href="{e(data["izvor"])}" rel="noopener">popisu članica HSGN-a</a>.</p>
<div class="grid">
<div class="map">
<svg viewBox="-60 -10 {w + 70} {h + 10}" role="group" aria-label="Karta Hrvatske s udrugama">
<path class="land" d="{path}"/>
{"".join(marks)}
</svg>
<a class="igra" href="/igra-znakova/"><img src="/igra-znakova.jpg" alt="" width="1280" height="640" loading="lazy">
<span><b>Igra znakova →</b><br>Za zabavu: iste udruge kao animirani 3D uvod u stilu fantastičnih serija. Može i bez zvuka. Nije službeni sadržaj HSGN-a.</span></a>
</div>
<ul>
{"".join(items)}
</ul>
</div>
<footer>
<p>Popis prema <a href="{e(data["izvor"])}" rel="noopener">hsgn.hr/clanice</a> (stanje {e(data["stanje"])}). Točke su u središtu grada, ne na točnoj adresi.
Obris karte: Natural Earth. Ako se nešto promijenilo ili vaša udruga nedostaje, javite se.</p>
<p>Ova stranica nema kolačića ni praćenja.</p>
</footer>
</div>
</body>
</html>
"""


def write() -> None:
    OUT.write_text(render(), encoding="utf-8")


if __name__ == "__main__":
    write()
