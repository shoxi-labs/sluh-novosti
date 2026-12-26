"""Sluh novosti u brojkama: docs/brojke.html - statistika vijesti na portalu.

Računa se samo iz data/items.json i sources.json (bez brojanja posjetitelja i bez kolačića).
Pokreće je build.py.
"""
from __future__ import annotations

import collections
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "docs" / "brojke.html"
MF = "siječanj veljača ožujak travanj svibanj lipanj srpanj kolovoz rujan listopad studeni prosinac".split()
MN = "sij velj ožu tra svi lip srp kol ruj lis stu pro".split()
TEME = {"Znakovni jezik": r"znakovn|hzj|sign language", "Kohlearni implantat": r"kohlear|pužnic|cochlear|implant",
        "Slušna pomagala": r"slušn\w* (aparat|pomagal)|hearing aid", "Tumači i prevoditelji": r"tumač|prevoditelj|interpret",
        "Sport": r"sport|deflimp|prvenstv|turnir", "Škola i obrazovanje": r"škol|učeni|student|obrazovan|tečaj",
        "Prava i naknade": r"prav[ao]\b|naknad|zakon|iskaznic|doplat", "Djeca": r"djec|dijete|dječ"}


def render(items: list[dict], sources: list[dict], now: datetime) -> str:
    n = len(items)
    video = sum(1 for i in items if i.get("video"))
    tr = sum(1 for i in items if i.get("tr_title"))
    enabled = sum(1 for s in sources if s.get("enabled", True) is not False)
    used = len({i["source_id"] for i in items})
    d30 = (now - timedelta(days=30)).date().isoformat()
    used30 = len({i["source_id"] for i in items if i["date"][:10] >= d30})
    nh = sum(1 for i in items if i.get("region") == "hr")
    uh = len({i["source_id"] for i in items if i.get("region") == "hr"})
    vh = sum(1 for i in items if i.get("video") and i.get("region") == "hr")
    od = min((i["date"][:10] for i in items), default=now.date().isoformat())
    od = "%d.\u00a0%d.\u00a0%s." % (int(od[8:]), int(od[5:7]), od[:4])
    do = "%d.\u00a0%d.\u00a0%d." % (now.day, now.month, now.year)
    raz = od + " – " + do
    months, y, m = [], now.year, now.month
    for _ in range(12):
        months.append("%d-%02d" % (y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    months.reverse()
    G = lambda i: "hr" if i.get("region") == "hr" else "st"
    grp = {"hr": [i for i in items if G(i) == "hr"], "st": [i for i in items if G(i) == "st"]}
    mc = {g: collections.Counter(i["date"][:7] for i in grp[g]) for g in grp}
    mon = [{"l": MN[int(k[5:]) - 1] + (" '" + k[2:4] if k.endswith("-01") or j == 0 else ""),
            "f": MN[int(k[5:]) - 1] + " " + k[:4] + ".", "h": mc["hr"].get(k, 0), "s": mc["st"].get(k, 0),
            "v": mc["hr"].get(k, 0) + mc["st"].get(k, 0)} for j, k in enumerate(months)]
    names = {x["id"]: x["name"] for x in sources}
    org = lambda i: re.sub(r"\s*\([^)]*\)$", "", names.get(i["source_id"], i["source"]))
    rows = lambda pairs: [{"l": a, "v": b} for a, b in pairs]
    txt = lambda i: (i.get("tr_title") or i["title"]) + " " + (i.get("tr_excerpt") or i.get("excerpt", ""))
    data = {"mon": mon}
    for g, its in grp.items():
        cat = collections.Counter(i["category"] for i in its).most_common()
        bycat = {}
        for i in its:
            bycat.setdefault(i["category"], collections.Counter())[org(i)] += 1
        top = sorted(((k, sum(1 for i in its if re.search(p, txt(i), re.I))) for k, p in TEME.items()), key=lambda a: -a[1])
        data[g] = {"n": len(its), "cat": rows(cat), "src": rows(collections.Counter(org(i) for i in its).most_common(10)),
                   "top": rows(top), "pc": {c: rows(bycat[c].most_common()) for c, _ in cat}}
    pct = lambda a: str(round(100 * a / n)) if n else "0"
    rep = {"@N@": str(n), "@SA@": str(enabled), "@S30@": str(used30), "@S@": str(used), "@OD@": od, "@RAZ@": raz, "@NH@": str(nh), "@NS@": str(n - nh), "@UH@": str(uh), "@US@": str(used - uh), "@VH@": str(vh), "@VS@": str(video - vh), "@M12@": "",
           "@VP@": pct(video), "@V@": str(video), "@TP@": pct(tr), "@T@": str(tr),
           "@DATA@": json.dumps(data, ensure_ascii=False).replace("</", "<\\/")}
    out = TEMPLATE
    rep["@M12@"] = MF[int(months[0][5:]) - 1] + " " + months[0][:4] + ". – " + MF[int(months[-1][5:]) - 1] + " " + months[-1][:4] + "."
    for k in ["@NH@", "@NS@", "@UH@", "@US@", "@VH@", "@VS@", "@RAZ@", "@M12@", "@N@", "@SA@", "@S30@", "@S@", "@OD@", "@VP@", "@V@", "@TP@", "@T@", "@DATA@"]:
        out = out.replace(k, rep[k])
    return out


def write(items: list[dict], sources: list[dict], now: datetime) -> None:
    OUT.write_text(render(items, sources, now), encoding="utf-8")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="hr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sluh novosti u brojkama</title>
<meta name="description" content="Koliko vijesti o sluhu portal prenosi, o kojim temama i iz kojih izvora.">
<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" type="image/png" sizes="32x32" href="icons/favicon-32.png">
<link rel="icon" type="image/svg+xml" href="icons/icon.svg">
<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">
<meta name="theme-color" content="#0b5c8a">
<script>
(function () { try { var t = localStorage.getItem('tema'); if (t === 'light' || t === 'dark') document.documentElement.setAttribute('data-theme', t); } catch (e) {} })();
</script>
<style>
:root { --bg:#fbfaf7; --fg:#1d1d1f; --muted:#5b5b63; --line:#e3e0d8; --accent:#0b5c8a; --chip:#eef3f6; --bar:#0b5c8a; --grid:#e8e5de; color-scheme:light; }
:root { --bh:#0b5c8a; --bs:#c2560f; }
:root[data-theme="dark"] { --bh:#5aa9d6; --bs:#f0a05a; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bh:#5aa9d6; --bs:#f0a05a; } }
:root[data-theme="dark"] { --bg:#16181b; --fg:#ececec; --muted:#a6a6ad; --line:#2c2f34; --accent:#7cc1ea; --chip:#22282e; --bar:#5aa9d6; --grid:#2a2d31; color-scheme:dark; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg:#16181b; --fg:#ececec; --muted:#a6a6ad; --line:#2c2f34; --accent:#7cc1ea; --chip:#22282e; --bar:#5aa9d6; --grid:#2a2d31; color-scheme:dark; } }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--fg); font:18px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
.wrap { max-width:72rem; margin:0 auto; padding:1.5rem 1.1rem 3rem; }
.back { display:inline-flex; align-items:center; min-height:44px; padding:.4rem .9rem; border:1px solid var(--line); border-radius:10px; background:var(--chip); color:var(--accent); text-decoration:none; font-size:.95rem; }
h1 { margin:.8rem 0 .2rem; font-size:1.8rem; } .lead { margin:0 0 1.2rem; color:var(--muted); }
.tiles { display:grid; grid-template-columns:repeat(auto-fit, minmax(13rem, 1fr)); gap:.8rem; margin-bottom:1.5rem; }
.tile { padding:.9rem 1.1rem; border:1px solid var(--line); border-radius:12px; background:var(--chip); }
.tile small { font-size:1rem; font-weight:600; color:var(--muted); }
.tile b { display:block; font-size:2.2rem; line-height:1.1; } .tile span { color:var(--muted); font-size:.95rem; }
.cards { display:grid; grid-template-columns:1fr; gap:1.2rem; }
@media (min-width: 900px) { .cards { grid-template-columns:1fr 1fr; } .wide { grid-column:1 / -1; } }
.card { padding:1rem 1.1rem; border:1px solid var(--line); border-radius:12px; }
.card h2 { margin:0 0 .1rem; font-size:1.15rem; } .card .sub { margin:0 0 .8rem; color:var(--muted); font-size:.9rem; }
.cols { display:flex; align-items:flex-end; gap:4px; height:180px; border-bottom:1px solid var(--muted); position:relative; }
.cols .c { flex:1; display:flex; flex-direction:column; justify-content:flex-end; align-items:center; height:100%; position:relative; cursor:default; }
.cols .c i { display:block; width:70%; max-width:34px; background:var(--bar); border-radius:4px 4px 0 0; min-height:2px; }
.cols .c em { font-style:normal; font-size:.75rem; color:var(--fg); margin-bottom:2px; }
.xl { display:flex; gap:4px; } .xl span { flex:1; text-align:center; font-size:.72rem; color:var(--muted); }
.hb { display:grid; grid-template-columns:minmax(7rem, 40%) 1fr; gap:.35rem .6rem; align-items:center; font-size:.92rem; }
.hb .t { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.hb .b { display:flex; align-items:center; gap:.4rem; } .hb .b i { display:block; height:14px; background:var(--bar); border-radius:0 4px 4px 0; min-width:2px; }
.hb .b em { font-style:normal; font-size:.85rem; color:var(--fg); }
.hover:hover i, .hover:focus i { opacity:.75; }
#tip { position:fixed; pointer-events:none; background:var(--fg); color:var(--bg); padding:.3rem .6rem; border-radius:6px; font-size:.85rem; display:none; z-index:9; }
details { margin-top:.6rem; font-size:.88rem; } summary { cursor:pointer; color:var(--accent); min-height:32px; }
table { border-collapse:collapse; margin-top:.4rem; } td, th { padding:.15rem .7rem .15rem 0; text-align:left; } td+td { text-align:right; }
.period { margin:.2rem 0 1rem; padding:.6rem .8rem; border-left:4px solid var(--accent); background:var(--chip); border-radius:6px; }
.period small { color:var(--muted); }
.split { display:grid; grid-template-columns:1fr; gap:1.2rem 2.5rem; } @media (min-width: 900px) { .split { grid-template-columns:1fr 1fr; } }
.split h3, h3.grp { margin:0 0 .5rem; font-size:1.02rem; } h3.grp { font-size:1.12rem; color:var(--accent); margin:1.2rem 0 .7rem; padding-top:.8rem; border-top:1px solid var(--line); } h3.grp:first-of-type { border-top:0; padding-top:0; margin-top:.2rem; }
.legend { display:flex; gap:1.2rem; flex-wrap:wrap; margin:-.4rem 0 .7rem; font-size:.9rem; } .legend span { display:inline-flex; align-items:center; gap:.4rem; }
.legend i { width:14px; height:14px; border-radius:3px; display:inline-block; } .kh { background:var(--bh); } .ks { background:var(--bs); }
.cols .c i.sh { background:var(--bh); border-radius:0; } .cols .c i.ss { background:var(--bs); border-radius:4px 4px 0 0; margin-bottom:2px; }
.tile b.in { display:inline; font-size:1rem; color:var(--fg); }
.note { color:var(--muted); font-size:.85rem; margin:.6rem 0 0; }
@media (max-width: 600px) { .src .hb { grid-template-columns:1fr; gap:.1rem; } .src .hb .t { white-space:normal; margin-top:.4rem; } }
.pcgrid { display:grid; grid-template-columns:1fr; gap:1.4rem 2.5rem; }
@media (min-width: 900px) { .pcgrid { grid-template-columns:1fr 1fr; } }
.pcc h3 { margin:0; font-size:1.02rem; } .pcc .sub { margin:0 0 .5rem; }
.pcc .hb { grid-template-columns:minmax(7rem, 55%) 1fr; }
.pcc .hb .t { white-space:normal; line-height:1.25; padding:.15rem 0; }
@media (max-width: 600px) { .pcc .hb { grid-template-columns:1fr; gap:.1rem; } .pcc .hb .t { white-space:normal; margin-top:.4rem; } }
footer { margin-top:2rem; color:var(--muted); font-size:.92rem; }
</style></head><body><div class="wrap">
<a class="back" href="./">← Vijesti</a> <a class="back" href="karta-vijesti.html">Karta vijesti →</a>
<h1>Sluh novosti u brojkama</h1>
<p class="lead">Što portal prenosi: koliko vijesti, o čemu i odakle. Računa se iz vijesti koje su na portalu (najviše 2 godine unatrag) i osvježava se zajedno s vijestima.</p>
<p class="period">Razdoblje: <b>@RAZ@</b><br><small>Sve brojke vrijede za ovo razdoblje, osim grafikona po mjesecima (zadnjih 12 mjeseci).</small></p>
<div class="tiles">
<div class="tile"><b>@N@</b><span>vijesti na portalu: <b class="in">@NH@</b> iz Hrvatske, <b class="in">@NS@</b> stranih</span></div>
<div class="tile"><b>@S@ <small>od @SA@</small></b><span>izvora dalo je barem jednu vijest, od toga @S30@ u zadnjih 30 dana. Hrvatskih izvora @UH@, stranih @US@.</span></div>
<div class="tile"><b>@V@</b><span>videa (@VP@ %), većinom na znakovnom jeziku: @VH@ hrvatskih, @VS@ stranih</span></div>
<div class="tile"><b>@T@</b><span>stranih vijesti prevedenih na hrvatski (@TP@ %)</span></div>
</div>
<div class="cards">
<section class="card wide"><h2>Vijesti po mjesecima</h2><p class="sub">Zadnjih 12 mjeseci: @M12@</p><p class="legend"><span><i class="kh"></i>Hrvatska</span><span><i class="ks"></i>Strano (regija, Europa i svijet)</span></p><div id="mon"></div>
<p class="note">Rast od jeseni 2026. dijelom je zato što je portal tada dobio puno novih izvora, a ne samo zato što se više događalo.</p></section>
<section class="card wide"><h2>Po kategorijama</h2><p class="sub">Broj vijesti, @RAZ@</p><div class="split"><div><h3>Hrvatska</h3><div id="cat-hr"></div></div><div><h3>Strano (regija, Europa i svijet)</h3><div id="cat-st"></div></div></div></section>
<section class="card wide"><h2>Česte teme</h2><p class="sub">Vijesti u kojima se tema spominje (jedna vijest može imati više tema), @RAZ@</p><div class="split"><div><h3>Hrvatska</h3><div id="top-hr"></div></div><div><h3>Strano (regija, Europa i svijet)</h3><div id="top-st"></div></div></div></section>
<section class="card wide"><h2>Tko daje vijesti po kategorijama</h2><p class="sub">Svi izvori u svakoj kategoriji, od najviše vijesti prema najmanje, @RAZ@</p>
<h3 class="grp">Hrvatska</h3><div class="pcgrid" id="pc-hr"></div><h3 class="grp">Strano (regija, Europa i svijet)</h3><div class="pcgrid" id="pc-st"></div></section>
<section class="card wide"><h2>Najviše vijesti daju</h2><p class="sub">10 izvora s najviše vijesti (web i YouTube zajedno), @RAZ@</p><div class="split"><div><h3>Hrvatska</h3><div id="src-hr" class="src"></div></div><div><h3>Strano (regija, Europa i svijet)</h3><div id="src-st" class="src"></div></div></div></section>
</div>
<footer><p>Ova stranica ne broji posjetitelje i nema kolačića - brojke su samo o vijestima.</p></footer>
</div><div id="tip" role="tooltip"></div>
<script>
var D = @DATA@, tip = document.getElementById('tip');
function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
function hover(el, text) {
  el.tabIndex = 0;
  function show(ev) { tip.textContent = text; tip.style.display = 'block'; var r = el.getBoundingClientRect();
    tip.style.left = Math.min(window.innerWidth - tip.offsetWidth - 8, Math.max(8, r.left + r.width / 2 - tip.offsetWidth / 2)) + 'px'; tip.style.top = (r.top - tip.offsetHeight - 6) + 'px'; }
  el.addEventListener('mouseenter', show); el.addEventListener('focus', show);
  el.addEventListener('mouseleave', function () { tip.style.display = 'none'; }); el.addEventListener('blur', function () { tip.style.display = 'none'; });
}
function table(rows, h) { return '<details><summary>Prikaži kao tablicu</summary><table><tr><th>' + h + '</th><th>Vijesti</th></tr>' + rows.map(function (r) { return '<tr><td>' + esc(r.f || r.l) + '</td><td>' + r.v + '</td></tr>'; }).join('') + '</table></details>'; }
(function () {
  var box = document.getElementById('mon'), max = Math.max.apply(null, D.mon.map(function (r) { return r.v; }));
  var c = document.createElement('div'); c.className = 'cols';
  D.mon.forEach(function (r, k) { var d = document.createElement('div'); d.className = 'c hover';
    var lab = r.f + ': ' + r.v + ' vijesti (Hrvatska ' + r.h + ', strano ' + r.s + ')';
    d.innerHTML = (k === D.mon.length - 1 || r.v === max ? '<em>' + r.v + '</em>' : '') + (r.s ? '<i class="ss" style="height:calc(' + (100 * r.s / max) + '% - 2px)"></i>' : '') + '<i class="sh" style="height:' + (100 * r.h / max) + '%"></i>';
    d.setAttribute('aria-label', lab); hover(d, lab); c.appendChild(d); });
  box.appendChild(c);
  box.insertAdjacentHTML('beforeend', '<div class="xl">' + D.mon.map(function (r) { return '<span>' + esc(r.l) + '</span>'; }).join('') + '</div>' + '<details><summary>Prikaži kao tablicu</summary><table><tr><th>Mjesec</th><th>Hrvatska</th><th>Strano</th><th>Ukupno</th></tr>' + D.mon.map(function (r) { return '<tr><td>' + esc(r.f) + '</td><td>' + r.h + '</td><td>' + r.s + '</td><td>' + r.v + '</td></tr>'; }).join('') + '</table></details>');
})();
function hbars(id, rows, h) {
  var box = document.getElementById(id), max = Math.max.apply(null, rows.map(function (r) { return r.v; })), g = document.createElement('div'); g.className = 'hb';
  rows.forEach(function (r) { var t = document.createElement('div'); t.className = 't'; t.textContent = r.l; t.title = r.l;
    var b = document.createElement('div'); b.className = 'b hover'; b.innerHTML = '<i style="width:' + (85 * r.v / max) + '%"></i><em>' + r.v + '</em>';
    hover(b, r.l + ': ' + r.v + ' vijesti'); g.appendChild(t); g.appendChild(b); });
  box.appendChild(g); box.insertAdjacentHTML('beforeend', table(rows, h));
}
['hr', 'st'].forEach(function (g) {
hbars('cat-' + g, D[g].cat, 'Kategorija'); hbars('top-' + g, D[g].top, 'Tema'); hbars('src-' + g, D[g].src, 'Izvor');
var C = D[g].pc, box = document.getElementById('pc-' + g);
Object.keys(C).forEach(function (c, k) {
  var rows = C[c], n = rows.reduce(function (a, r) { return a + r.v; }, 0), d = document.createElement('div');
  d.className = 'pcc'; d.id = 'pc' + g + k;
  d.innerHTML = '<h3>' + esc(c) + '</h3><p class="sub">' + n + ' vijesti od ' + rows.length + ' izvora</p>';
  box.appendChild(d); hbars(d.id, rows, 'Izvor');
});
});
</script></body></html>
"""
