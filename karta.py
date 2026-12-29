"""Karta udruga: docs/karta.html iz karta_predlozak.html, data/udruge.json i data/zupanije.json
(zadnje vijesti po gradu iz data/items.json, preko karta_vijesti.points).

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
OBRIS = ROOT / "data" / "hrvatska-obris.json"   # koristi ga karta_vijesti.py
ZUPANIJE = ROOT / "data" / "zupanije.json"
ITEMS = ROOT / "data" / "items.json"
PREDLOZAK = ROOT / "karta_predlozak.html"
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


def render(items: list[dict], site_title: str = "Sluh novosti") -> str:
    import karta_vijesti   # ovdje, jer i karta_vijesti uvozi ovaj modul

    e = html.escape
    data = json.loads(UDRUGE.read_text(encoding="utf-8"))
    zupanije = json.loads(ZUPANIJE.read_text(encoding="utf-8"))["zupanije"]
    udruge = sorted(data["udruge"], key=lambda u: hr_key(u["grad"]))

    vijesti: dict[str, list[dict]] = {}
    for p in sorted(karta_vijesti.points(items), key=lambda p: p["d"], reverse=True):
        vijesti.setdefault(p["c"], []).append({k: p[k] for k in "tld"})

    ima = {u["zupanija"] for u in udruge}
    zup = "".join(
        f'<path class="z{" ima" if z["id"] in ima else ""}" data-z="{e(z["id"])}" d="'
        + " ".join("M" + " L".join("%s %s" % xy(lon, lat) for lon, lat in r) + "Z" for r in z["rings"])
        + f'"><title>{e(z["naziv"])}{"" if z["id"] == "GZ" else " županija"}</title></path>' for z in zupanije)

    dots, js = [], []
    for u in udruge:
        x, y = xy(u["lon"], u["lat"])
        tx, ty, anchor = {"r": (8, 3.5, "start"), "l": (-8, 3.5, "end"),
                          "t": (0, -9, "middle"), "b": (0, 16, "middle")}[u.get("label", "r")]
        dots.append(f'<g class="d{" gl" if u.get("glavni") else ""}" data-u="{e(u["id"])}" transform="translate({x} {y})">'
                    f'<circle class="hit" r="11"/><circle class="c" r="4.5"/>'
                    f'<text x="{tx}" y="{ty}" text-anchor="{anchor}">{e(u["grad"])}</text></g>')
        js.append({"id": u["id"], "g": u["grad"], "n": u["naziv"], "a": u["adresa"], "lat": u["lat"], "lon": u["lon"],
                   "z": u["zupanija"], "m": u.get("email", ""), "t": u.get("tel", ""), "mob": u.get("mob", ""),
                   "w": u.get("web", ""), "v": vijesti.get(u["grad"], [])[:2]})

    def j(v) -> str:
        return json.dumps(v, ensure_ascii=False).replace("</", "<\\/")

    out = PREDLOZAK.read_text(encoding="utf-8")
    for k, v in {"@SITE@": e(site_title), "@N@": str(len(udruge)), "@STANJE@": e(data["stanje"]), "@IZVOR@": e(data["izvor"]),
                 "@ZUP@": zup, "@DOTS@": "".join(dots), "@NAZ@": j({z["id"]: z["naziv"] for z in zupanije}),
                 "@U@": j(js)}.items():
        out = out.replace(k, v)
    return out


def write(items: list[dict] | None = None) -> None:
    if items is None:
        items = json.loads(ITEMS.read_text(encoding="utf-8"))
    OUT.write_text(render(items), encoding="utf-8")


if __name__ == "__main__":
    write()
