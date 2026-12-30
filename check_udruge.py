"""Tjedna provjera kontakata na karti udruga HSGN-a.

Usporedi popis članica na https://hsgn.hr/clanice/ s kartom https://shoxi-labs.github.io/karta-udruga-hsgn/
(naziv, adresa, e-mail, telefoni, web, dodane i maknute udruge). Kartu nikad ne mijenja sama:
- kad nađe razliku, na GitHubu otvori zapis, pa vlasniku stigne e-mail (kao check_sources.py),
- kad se karta i popis opet slažu, zapis zatvori.
Pokreće je update.yml (svaki sat, preko Cloudflare Workera), a radi samo ponedjeljkom ujutro.
CHECK_UDRUGE=1: odmah. Proba bez GitHuba:  python3 check_udruge.py --ispis
"""
import html
import json
import os
import re
import sys
from datetime import datetime, timezone

import check_sources as gh_api
from build import fetch

HSGN = "https://hsgn.hr/clanice/"
KARTA = "https://shoxi-labs.github.io/karta-udruga-hsgn/index.html"
LABEL = "karta-udruga"
TITLE = "Karta udruga: provjeriti kontakte"
SATI = range(6, 9)       # UTC, ponedjeljkom; više pokušaja ako stranica trenutačno ne radi
NAJMANJE = 15            # manje pročitanih udruga = HSGN je promijenio izgled popisa
# Poznate greške na hsgn.hr koje ne treba ponovno javljati (domena sgingz.hr ne postoji).
ZANEMARI = {"ured@sgingz.hr"}


def znamenke(text: str) -> str:
    return re.sub(r"\D", "", text)


def rijeci(text: str) -> list[str]:
    """Riječi bez velikih slova i crtica, bilo kojim redom (HSGN piše „županije Splitsko-dalmatinske”)."""
    return sorted(re.findall(r"\w+", text.lower()))


def host(url: str) -> str:
    return re.sub(r"^(https?://)?(www\.)?", "", url.strip().lower()).split("/")[0]


def citaj_hsgn(page: str) -> dict[str, dict]:
    """Poštanski broj + grad -> podaci. Imena osoba se ne čitaju."""
    page = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "\n", page)).replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text)
    out = {}
    starts = list(re.finditer(r"(?<!\d)\d{1,2}\. (?=(?:UDRUGA|DRUŠTVO|SAVEZ|ORGANIZACIJA|KLUB)\b)", text))
    for i, m in enumerate(starts):
        blok = text[m.end():starts[i + 1].start() if i + 1 < len(starts) else m.end() + 600]
        blok = blok.split("KONTAKT INFO")[0]
        a = re.search(r"(\d\d) ?(\d{3}) ([^\d,]+), (.*?),? (?=(?:tel|mob|fax|e.?mail)\b)", blok, re.I)
        if not a:
            continue
        tel = re.split(r"e.?mail", blok[a.end():], flags=re.I)[0]
        mail = re.search(r"[\w.+-]+@[\w.-]+\.\w+", blok)
        web = re.search(r"Web stranica: *(\S+)", blok, re.I)
        grad = a.group(3).strip()
        out[grad.lower()] = {
            "grad": grad.title(), "naziv": blok[:a.start()].strip(),
            "adresa": f"{a.group(4).strip()}, {a.group(1)}{a.group(2)} {grad.title()}",
            "email": mail.group(0).lower() if mail else "",
            "tel": sorted(t.strip() for t in re.findall(r"\d[\d /-]{6,}\d", tel)),
            "web": web.group(1) if web else ""}
    return out


def citaj_kartu(page: str) -> dict[str, dict]:
    m = re.search(r"var U=(\[.*?\n\])", page, re.S)
    return {u["g"].lower(): u for u in json.loads(m.group(1))}


def razlike(hsgn: dict, karta: dict) -> list[str]:
    out = []
    for g in sorted(hsgn.keys() - karta.keys()):
        out.append(f"**{hsgn[g]['grad']}**: nova udruga na popisu HSGN-a - {hsgn[g]['naziv']}, {hsgn[g]['adresa']}")
    for g in sorted(karta.keys() - hsgn.keys()):
        out.append(f"**{karta[g]['g']}**: udruge više nema na popisu HSGN-a")
    for g in sorted(hsgn.keys() & karta.keys()):
        h, k = hsgn[g], karta[g]

        def javi(sto: str, novo: str, staro: str) -> None:
            out.append(f"**{k['g']}**, {sto}: HSGN piše `{novo or 'ništa'}`, na karti je `{staro or 'ništa'}`")

        if rijeci(h["naziv"]) != rijeci(k["n"]):
            javi("naziv", h["naziv"], k["n"])
        if rijeci(h["adresa"]) != rijeci(k["a"]):
            javi("adresa", h["adresa"], k["a"])
        if h["email"] != k["m"].lower() and h["email"] not in ZANEMARI:
            javi("e-mail", h["email"], k["m"])
        brojevi = [t for t in (k["t"], k["mob"]) if t]
        if sorted(map(znamenke, h["tel"])) != sorted(map(znamenke, brojevi)):
            javi("telefon", ", ".join(h["tel"]), ", ".join(brojevi))
        if h["web"] and host(h["web"]) != host(k["w"]):   # karta smije imati web kojeg HSGN ne navodi
            javi("web", h["web"], k["w"])
    return out


def main() -> int:
    ispis = "--ispis" in sys.argv
    now = datetime.now(timezone.utc)
    if not (ispis or os.environ.get("CHECK_UDRUGE") == "1" or (now.weekday() == 0 and now.hour in SATI)):
        return 0
    hsgn = citaj_hsgn(fetch(HSGN).decode("utf-8", "replace"))
    karta = citaj_kartu(fetch(KARTA).decode("utf-8"))
    if len(hsgn) < NAJMANJE:
        nadeno = [f"S popisa HSGN-a pročitano je samo {len(hsgn)} udruga. Vjerojatno je promijenjen izgled stranice, pa provjeru treba prilagoditi."]
    else:
        nadeno = razlike(hsgn, karta)
    print(f"Karta udruga: HSGN {len(hsgn)}, karta {len(karta)}, razlika {len(nadeno)}.")
    for r in nadeno:
        print(" -", r)
    if ispis:
        return 0

    otvoreni = gh_api.gh("GET", f"/issues?state=open&labels={LABEL}&per_page=100") or []
    if not nadeno:
        for i in otvoreni:
            gh_api.gh("PATCH", f"/issues/{i['number']}", {"state": "closed", "state_reason": "completed"})
        return 0
    body = "\n".join([f"Popis na {HSGN} i karta udruga više nisu isti:", "", *(f"- {r}" for r in nadeno), "",
                      "Karta nije promijenjena. Javite Claudeu da je uskladi ili da razliku zanemari.",
                      "Zapis se zatvara sam kad se karta i popis opet slažu."])
    if any(i["body"] == body for i in otvoreni):
        return 0   # isto je već javljeno
    try:
        gh_api.gh("POST", "/labels", {"name": LABEL, "color": "0b5c8a", "description": "Kontakti na karti udruga"})
    except Exception:
        pass   # oznaka već postoji
    for i in otvoreni:
        gh_api.gh("PATCH", f"/issues/{i['number']}", {"state": "closed", "state_reason": "completed"})
    print("Otvoren zapis #%s." % gh_api.open_issue(TITLE, body, LABEL)["number"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
