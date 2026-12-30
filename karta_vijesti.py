"""Karta vijesti: docs/karta-vijesti.html - hrvatske vijesti po gradovima na karti.

Grad se određuje prema lokalnoj udruzi koja je objavila vijest (SRC) ili prema gradu
spomenutom u naslovu ili sažetku (PAT). Karta je obični SVG (isti obris kao karta.py),
bez vanjskih karata, kolačića i praćenja. Pokreće je build.py.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import karta

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "docs" / "karta-vijesti.html"

EXTRA = {"Vukovar": (19.0, 45.35), "Koprivnica": (16.83, 46.16), "Velika Gorica": (16.07, 45.71), "Gospić": (15.37, 44.55)}
SRC = {"sginzg": "Zagreb", "uginbpz": "Slavonski Brod", "uoos-vsz": "Vinkovci", "uoos-bjelovar": "Bjelovar", "ugso-osijek": "Osijek", "ugng": "Nova Gradiška",
       "ugniz": "Pula", "ugno-pozega": "Požega", "ugn-dubrovnik": "Dubrovnik"}
PAT = {"Zagreb": r"zagreb\w*", "Split": r"\bsplit(u|a|om)?\b", "Rijeka": r"\brijek\w*|\brijeci\b", "Osijek": r"osije[kč]\w*",
       "Zadar": r"\bzad(a|r)\w*", "Pula": r"\bpul(a|i|e|u)\b", "Varaždin": r"varažd\w*", "Bjelovar": r"bjelovar\w*", "Karlovac": r"karlov\w*",
       "Slavonski Brod": r"slavonsk\w* brod\w*", "Šibenik": r"šibenik\w*", "Dubrovnik": r"dubrovn\w*", "Sisak": r"\bsis(ak|ku|ka)\b",
       "Vukovar": r"vukovar\w*", "Čakovec": r"čakov\w*", "Koprivnica": r"kopriv\w*", "Požega": r"požeg\w*", "Virovitica": r"virovit\w*",
       "Vinkovci": r"vinkovc\w*", "Krapina": r"krapin\w*", "Daruvar": r"daruvar\w*", "Našice": r"našic\w*", "Ilok": r"\bilok\w*",
       "Nova Gradiška": r"nov\w* gradišk\w*", "Velika Gorica": r"velik\w* goric\w*", "Gospić": r"gospić\w*"}


def points(items: list[dict]) -> list[dict]:
    out = []
    for i in items:
        if i.get("region") != "hr":
            continue
        t = (i["title"] + " " + i.get("excerpt", "")).lower()
        cs = {c for c, p in PAT.items() if re.search(p, t)}
        if i.get("source_id") in SRC:
            cs.add(SRC[i["source_id"]])
        for c in sorted(cs):
            out.append({"c": c, "t": i["title"], "l": i["link"], "d": i["date"][:10], "s": i["source"], "k": i["category"]})
    return out


def render(items: list[dict], today: str) -> str:
    ud = json.loads(karta.UDRUGE.read_text(encoding="utf-8"))["udruge"]
    rings = json.loads(karta.OBRIS.read_text(encoding="utf-8"))["rings"]
    coords = {u["grad"]: (u["lon"], u["lat"]) for u in ud}
    coords.update(EXTRA)
    pts = [p for p in points(items) if p["c"] in coords]
    xy = {c: karta.xy(*coords[c]) for c in {p["c"] for p in pts}}
    path = " ".join("M" + " L".join("%s %s" % karta.xy(lon, lat) for lon, lat in r) + " Z" for r in rings)
    allp = [karta.xy(lon, lat) for r in rings for lon, lat in r]
    w, h = max(p[0] for p in allp) + 90, max(p[1] for p in allp) + 20
    data = json.dumps({"p": pts, "xy": xy, "now": today}, ensure_ascii=False).replace("</", "<\\/")
    return (TEMPLATE.replace("@PATH@", path).replace("@DATA@", data)
            .replace("@W@", str(round(w, 1))).replace("@H@", str(round(h, 1))))


def write(items: list[dict], today: str) -> None:
    OUT.write_text(render(items, today), encoding="utf-8")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="hr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Karta vijesti - Sluh novosti</title>
<meta name="description" content="Karta vijesti o sluhu po hrvatskim gradovima: što se događa u udrugama i gradovima.">
<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" type="image/png" sizes="32x32" href="icons/favicon-32.png">
<link rel="icon" type="image/svg+xml" href="icons/icon.svg">
<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">
<meta name="theme-color" content="#0b5c8a">
<script>
(function () { try { var t = localStorage.getItem('tema'); if (t === 'light' || t === 'dark') document.documentElement.setAttribute('data-theme', t); } catch (e) {} })();
</script>
<style>
:root { --bg:#fbfaf7; --fg:#1d1d1f; --muted:#5b5b63; --line:#e3e0d8; --accent:#0b5c8a; --chip:#eef3f6; --land:#e6edf1; color-scheme:light; }
:root[data-theme="dark"] { --bg:#16181b; --fg:#ececec; --muted:#a6a6ad; --line:#2c2f34; --accent:#7cc1ea; --chip:#22282e; --land:#232a31; color-scheme:dark; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg:#16181b; --fg:#ececec; --muted:#a6a6ad; --line:#2c2f34; --accent:#7cc1ea; --chip:#22282e; --land:#232a31; color-scheme:dark; } }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--fg); font:18px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
.wrap { max-width:80rem; margin:0 auto; padding:1.5rem 1.1rem 3rem; }
.back { display:inline-flex; align-items:center; min-height:44px; padding:.4rem .9rem; border:1px solid var(--line); border-radius:10px; background:var(--chip); color:var(--accent); text-decoration:none; font-size:.95rem; }
h1 { margin:.8rem 0 .2rem; font-size:1.8rem; }
.lead { margin:0 0 .8rem; color:var(--muted); max-width:62rem; }
.per { display:flex; gap:.4rem; flex-wrap:wrap; margin:0 0 1rem; }
.per button { font:inherit; font-size:.95rem; font-weight:600; min-height:44px; padding:.3rem 1rem; border-radius:999px; border:1px solid var(--line); background:var(--chip); color:var(--fg); cursor:pointer; }
.per button[aria-pressed="true"] { background:var(--accent); border-color:var(--accent); color:var(--bg); }
.grid { display:grid; grid-template-columns:1fr; gap:1.5rem 3rem; }
@media (min-width: 1000px) { .grid { grid-template-columns:minmax(0, 1.25fr) 1fr; align-items:start; } .map { position:sticky; top:1rem; } }
svg { width:100%; height:auto; display:block; }
.land { fill:var(--land); stroke:var(--muted); stroke-width:.8; stroke-linejoin:round; }
.dot { cursor:pointer; }
.dot circle { fill:var(--accent); fill-opacity:.85; stroke:var(--bg); stroke-width:1.5; }
.dot .n { fill:var(--bg); font-size:9px; font-weight:800; text-anchor:middle; pointer-events:none; }
.lab { pointer-events:none; fill:var(--fg); font-size:10px; font-weight:600; paint-order:stroke; stroke:var(--bg); stroke-width:3px; stroke-linejoin:round; }
.dot .g { fill:var(--fg); font-size:10px; font-weight:600; paint-order:stroke; stroke:var(--bg); stroke-width:3px; stroke-linejoin:round; }
.dot.sel circle { fill:#d97706; fill-opacity:1; }
.dot:focus { outline:none; } .dot:focus circle { stroke:var(--fg); stroke-width:2.5; }
.panel h2 { margin:0 0 .6rem; font-size:1.3rem; }
.panel .hint { color:var(--muted); }
.panel ul { list-style:none; margin:0; padding:0; display:grid; gap:.6rem; }
.panel li { padding:.7rem .9rem; border:1px solid var(--line); border-top:3px solid var(--accent); border-radius:10px; background:var(--chip); }
.panel li a { color:var(--fg); font-weight:700; text-decoration:none; } .panel li a:hover { text-decoration:underline; }
.meta { font-size:.85rem; color:var(--muted); margin-top:.2rem; }
.cat { display:inline-block; padding:0 .45rem; border-radius:4px; background:var(--bg); font-weight:600; }
.top { display:flex; flex-wrap:wrap; gap:.4rem; margin:.4rem 0 0; }
.top button { font:inherit; font-size:.9rem; min-height:40px; padding:.2rem .8rem; border-radius:999px; border:1px solid var(--line); background:var(--chip); color:var(--accent); cursor:pointer; }
footer { margin-top:2rem; color:var(--muted); font-size:.92rem; }
</style></head><body><div class="wrap">
<a class="back" href="./">← Vijesti</a> <a class="back" href="/karta-udruga-hsgn/">Karta udruga →</a>
<h1>Karta vijesti</h1>
<p class="lead">Gdje se nešto događa: vijesti o sluhu iz hrvatskih gradova. Dodirnite točku za vijesti iz tog grada. Broj u točki je broj vijesti.</p>
<div class="per" role="group" aria-label="Razdoblje">
<button type="button" data-d="30">Zadnjih 30 dana</button><button type="button" data-d="90">3 mjeseca</button><button type="button" data-d="0" aria-pressed="true">Sve</button></div>
<div class="grid">
<div class="map"><svg viewBox="-60 -10 @W@ @H@" role="group" aria-label="Karta Hrvatske s vijestima po gradovima"><path class="land" d="@PATH@"/><g id="dots"></g></svg></div>
<section class="panel" aria-live="polite" id="panel"></section>
</div>
<footer><p>Grad je određen prema udruzi koja je vijest objavila ili prema gradu spomenutom u vijesti, pa se ponekad može promašiti. Vijesti bez grada (npr. nacionalne) nisu na karti, ali su sve na naslovnoj stranici.</p>
<p>Ova stranica nema kolačića ni praćenja.</p></footer>
</div>
<script>
var D = @DATA@, days = 0, sel = null;
var G = document.getElementById('dots'), P = document.getElementById('panel'), NS = 'http://www.w3.org/2000/svg';
function esc(s) { return s.replace(/[&<>"]/g, function (c) { return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
function fmt(d) { var p = d.split('-'); return +p[2] + '. ' + +p[1] + '. ' + p[0] + '.'; }
function rij(n) { return n % 10 === 1 && n % 100 !== 11 ? 'vijest' : 'vijesti'; }
function list() {
  var lim = days ? new Date(new Date(D.now) - days * 864e5).toISOString().slice(0, 10) : '';
  var by = {}; D.p.forEach(function (p) { if (p.d >= lim) (by[p.c] = by[p.c] || []).push(p); });
  return by;
}
function draw() {
  var by = list(), cs = Object.keys(by).sort(function (a, b) { return by[a].length - by[b].length; });
  G.innerHTML = '';
  var SIDE = {'Vukovar':'r','Vinkovci':'b','Slavonski Brod':'l','Osijek':'t','Bjelovar':'t','Virovitica':'r','Varaždin':'r','Zagreb':'l','Karlovac':'l','Rijeka':'t','Pula':'l','Zadar':'l','Dubrovnik':'l'};
  var labels = '';
  cs.forEach(function (c) {
    var NUDGE = {'Osijek':[-6,-7],'Vukovar':[10,0],'Vinkovci':[-4,9]}, d = NUDGE[c] || [0,0];
    var n = by[c].length, x = D.xy[c][0] + d[0], y = D.xy[c][1] + d[1], r = 5 + 2 * Math.sqrt(n), s = SIDE[c] || 'r';
    var g = document.createElementNS(NS, 'g'); g.setAttribute('class', 'dot' + (c === sel ? ' sel' : ''));
    g.setAttribute('tabindex', '0'); g.setAttribute('role', 'button'); g.setAttribute('aria-label', c + ': ' + n + ' ' + rij(n));
    g.innerHTML = '<circle cx="' + x + '" cy="' + y + '" r="' + r + '"/><text class="n" x="' + x + '" y="' + (y + 3.2) + '">' + n + '</text>';
    g.addEventListener('click', function () { pick(c); });
    g.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); pick(c); } });
    G.appendChild(g);
    var t = {r: [x + r + 3, y + 3.5, 'start'], l: [x - r - 3, y + 3.5, 'end'], t: [x, y - r - 3, 'middle'], b: [x, y + r + 10, 'middle']}[s];
    labels += '<text class="lab" x="' + t[0] + '" y="' + t[1] + '" text-anchor="' + t[2] + '">' + esc(c) + '</text>';
  });
  var L = document.createElementNS(NS, 'g'); L.innerHTML = labels; L.setAttribute('aria-hidden', 'true'); G.appendChild(L);
  panel(by);
}
function panel(by) {
  if (!sel || !by[sel]) {
    var top = Object.keys(by).sort(function (a, b) { return by[b].length - by[a].length; });
    P.innerHTML = '<h2>Odaberite grad</h2><p class="hint">Dodirnite točku na karti ili grad ovdje:</p><div class="top">'
      + top.map(function (c) { return '<button type="button" data-c="' + esc(c) + '">' + esc(c) + ' (' + by[c].length + ')</button>'; }).join('') + '</div>';
    P.querySelectorAll('[data-c]').forEach(function (b) { b.addEventListener('click', function () { pick(b.dataset.c); }); });
    return;
  }
  var v = by[sel].slice().sort(function (a, b) { return a.d < b.d ? 1 : -1; });
  P.innerHTML = '<h2>' + esc(sel) + ' · ' + v.length + ' ' + rij(v.length) + '</h2><ul>' + v.map(function (p) {
    return '<li><a href="' + esc(p.l) + '" rel="noopener">' + esc(p.t) + '</a><div class="meta"><span class="cat">' + esc(p.k) + '</span> ' + fmt(p.d) + ' · ' + esc(p.s) + '</div></li>';
  }).join('') + '</ul>';
}
function pick(c) { sel = c; draw(); if (window.innerWidth < 1000) P.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
document.querySelectorAll('.per button').forEach(function (b) { b.addEventListener('click', function () {
  days = +b.dataset.d; document.querySelectorAll('.per button').forEach(function (x) { x.setAttribute('aria-pressed', x === b); }); draw(); }); });
draw();
</script></body></html>
"""
