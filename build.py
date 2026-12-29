#!/usr/bin/env python3
"""Sluh novosti: skuplja vijesti iz RSS/Atom izvora i slaže statičnu stranicu.

Pokretanje:  python3 build.py
Ulaz:   sources.json, keywords.json, data/items.json (dosad skupljene vijesti)
Izlaz:  data/items.json, docs/index.html, docs/feed.xml, docs/karta.html (karta.py)

Bez vanjskih knjižnica (samo standardni Python 3.9+).
"""
from __future__ import annotations

import email.utils
import hashlib
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import karta
import karta_vijesti
import brojke

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "items.json"
DOCS = ROOT / "docs"

SITE_TITLE = "Sluh novosti"
SITE_SUBTITLE = "Vijesti za gluhe, nagluhe, gluhoslijepe i njihove obitelji"
SITE_URL = "https://shoxi-labs.github.io/sluh-novosti/"
# Obrazac "Javite se": poruke šalje Web3Forms na e-mail vlasnika (adresa se na stranici ne vidi).
# Ključ nije tajna - njime se poruke mogu samo poslati, ne i čitati.
WEB3FORMS_KEY = "ee25ac18-e898-4596-97db-908cd84966c2"

# Obavijesti (Web Push) - vidi push/README.md. Prazno = gumb za obavijesti se ne prikazuje.
PUSH_WORKER_URL = "https://sluh-novosti.shoxilabs-dev.workers.dev"      # npr. "https://sluh-novosti.korisnik.workers.dev"
KNOWN = ROOT / "data" / "izvori-poznati.json"  # izvori koji su već bar jednom pročitani
HEALTH = ROOT / "data" / "izvori-stanje.json"  # od kada koji izvor ne radi (za check_sources.py)
LAST_POST = ROOT / "data" / "izvori-zadnje.json"  # dan najnovije objave svakog izvora (mjesečni pregled, check_sources.py)
LAST_READ = ROOT / "data" / "izvori-citano.json"  # kad su zadnji put čitani izvori s "every_hours" (ne čitaju se svaki sat)
NEW_ITEMS = ROOT / ".new-items.json"  # nove vijesti ovog osvježavanja, za push/send.py

MAX_AGE_DAYS = 730      # starije vijesti se ne prikazuju
MAX_ITEMS = 1000        # koliko vijesti se najviše čuva
EXCERPT_CHARS = 140     # duljina izvatka (kratko - samo sažetak, cijeli tekst je na izvoru)
TIMEOUT = 25
USER_AGENT = "SluhNovosti/1.0 (+RSS agregator, nekomercijalni)"

# Naslovi koji nisu vijesti (npr. pokvarene ili ubačene stranice)
JUNK_TITLE = re.compile(r"compress\.zlib|\.css\b|\.php\b|^\s*$", re.I)

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "media": "http://search.yahoo.com/mrss/",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "dc": "http://purl.org/dc/elements/1.1/",
}


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def _aia_context(host: str):
    """Poslužitelj ne šalje međucertifikat (npr. zagreb.hr). Kao i preglednik: preuzmi ga s adrese
    zapisane u certifikatu (AIA "CA Issuers") i dodaj ga - provjera certifikata ostaje uključena."""
    import ssl
    leaf = ssl.PEM_cert_to_DER_cert(ssl.get_server_certificate((host, 443), timeout=TIMEOUT))
    m = re.search(rb"http://[\x21-\x7e]+?\.(?:crt|cer|der)", leaf)
    if not m:
        raise ValueError("certifikat nema adresu međucertifikata")
    with urllib.request.urlopen(m.group(0).decode(), timeout=TIMEOUT) as r:
        issuer = r.read()
    ctx = ssl.create_default_context()
    if issuer.lstrip().startswith(b"-----BEGIN"):
        ctx.load_verify_locations(cadata=issuer.decode())
    else:
        ctx.load_verify_locations(cadata=issuer)
    return ctx


def fetch(url: str) -> bytes:
    import ssl
    from urllib.parse import quote, urlparse
    url = quote(url, safe="%/:=&?~#+!$,;'@()*[]")  # poveznice sa slovima č, ć, đ, š, ž (npr. zagreb.hr)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read()
    except urllib.error.URLError as exc:
        if not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=_aia_context(urlparse(url).hostname)) as r:
        return r.read()


def strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text or "")
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\[&?#?\w*;?\]|\[…\]|\[\.\.\.\]", " ", text)  # WordPress "[…]"
    return re.sub(r"\s+", " ", text).strip()


def excerpt(text: str, limit: int = EXCERPT_CHARS) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:--")
    return cut + " …"


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        d = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        d = None
    if d is None:
        try:
            d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def text_of(el, path: str) -> str:
    found = el.find(path, NS)
    return (found.text or "").strip() if found is not None and found.text else ""


def parse_feed(raw: bytes) -> list[dict]:
    root = ET.fromstring(raw)
    out = []
    if root.tag.endswith("rss") or root.find("channel") is not None:
        for it in root.iter("item"):
            source_name = text_of(it, "source")
            out.append({
                "title": strip_html(text_of(it, "title")),
                "link": text_of(it, "link"),
                "date": text_of(it, "pubDate") or text_of(it, "dc:date"),
                "summary": text_of(it, "description") or text_of(it, "content:encoded"),
                "full": text_of(it, "content:encoded"),  # cijeli tekst, samo za filtar "include_full"
                "cats": [strip_html(c.text or "") for c in it.findall("category")],  # rubrike, samo za "exclude_category"
                "origin": source_name,
            })
    else:  # Atom
        for e in root.iter(f"{{{NS['atom']}}}entry"):
            link = ""
            for l in e.findall("atom:link", NS):
                if l.get("rel", "alternate") == "alternate":
                    link = l.get("href", "")
                    break
            out.append({
                "title": strip_html(text_of(e, "atom:title")),
                "link": link,
                "date": text_of(e, "atom:published") or text_of(e, "atom:updated"),
                # YouTube opis videa je u media:group/media:description (treba ga filter)
                "summary": text_of(e, "atom:summary") or text_of(e, "atom:content") or text_of(e, "media:group/media:description"),
                "origin": "",
            })
    return out


def discover_feeds(site: str) -> list[str]:
    """Pronađi RSS/Atom poveznice na naslovnoj stranici (<link rel="alternate" ...>)."""
    from urllib.parse import urljoin
    page = fetch(site).decode("utf-8", "replace")
    found = []
    for tag in re.findall(r"<link\b[^>]*>", page, re.I):
        if re.search(r"application/(rss|atom)\+xml", tag, re.I) and not re.search(r"comments", tag, re.I):
            m = re.search(r'href=["\']([^"\']+)', tag, re.I)
            if m:
                found.append(urljoin(site, html.unescape(m.group(1))))
    return found


HTML_DATE = re.compile(r"\b(\d{1,2})\.\s?(\d{1,2})\.\s?(20\d\d)\b")
EN_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
EN_DATE = re.compile(r"\b(?:(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(20\d\d)"
                     r"|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d))\b", re.I)


HR_MONTHS = {m: i + 1 for i, m in enumerate(["siječ", "velj", "ožuj", "trav", "svib", "lip", "srp", "kolov", "ruj", "listop", "stud", "prosin"])}
HR_DATE = re.compile(r"\b(\d{1,2})\.\s*(siječ|velj|ožuj|trav|svib|lip|srp|kolov|ruj|listop|stud|prosin)[a-zčćšž]*\.?\s+(20\d\d)", re.I)


FR_MONTHS = {m: i + 1 for i, m in enumerate(["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
                                             "septembre", "octobre", "novembre", "décembre"])}
FR_DATE = re.compile(r"\b(\d{1,2})(?:er)?\s+(" + "|".join(FR_MONTHS) + r")\s+(20\d\d)\b", re.I)


SR_MONTHS = {m: i + 1 for i, m in enumerate(["januar", "februar", "mart", "april", "maj", "jun", "jul", "avgust",
                                             "septemb", "oktob", "novemb", "decemb"])}
SR_DATE = re.compile(r"\b(?:(\d{1,2})\.?\s+)?(" + "|".join(SR_MONTHS) + r")[a-z]*\.?\s+(20\d\d)\b", re.I)


def date_in_text(e: dict) -> str:
    """Datum ispisan na početku članka ("4. oktobar 2024", "januar 2025"), za stranice koje su stare vijesti objavile
    odjednom pa im je datum u RSS-u pogrešan ("text_date" u sources.json). Uzima se samo ako je stariji od onog u RSS-u."""
    posted = parse_date(e["date"])
    m = SR_DATE.search(strip_html(e["summary"])[len(e["title"]):][:120])
    if not m:
        return e["date"]
    try:
        d = datetime(int(m.group(3)), SR_MONTHS[m.group(2).lower()], int(m.group(1) or 1), 12, tzinfo=timezone.utc)
    except ValueError:
        return e["date"]
    return d.isoformat() if not posted or d < posted else e["date"]


def find_date(s: str) -> tuple[int, str]:
    """Prvi datum u tekstu (05.12.2026., 5. prosinca 2026., 5 December 2026, December 5, 2026) koji nije u
    budućnosti (to je obično rok, a ne datum objave): (mjesto u tekstu, ISO datum) ili (-1, "")."""
    found = []
    for m in HTML_DATE.finditer(s):
        if re.search(r"[-–]\s?$", s[max(0, m.start() - 2):m.start()]):
            continue  # "12.-13.9.2026." je raspon (događaj), a ne datum objave
        found.append((m.start(), int(m.group(3)), int(m.group(2)), int(m.group(1))))
    for m in HR_DATE.finditer(s):
        found.append((m.start(), int(m.group(3)), HR_MONTHS[m.group(2).lower()], int(m.group(1))))
    for m in FR_DATE.finditer(s):
        found.append((m.start(), int(m.group(3)), FR_MONTHS[m.group(2).lower()], int(m.group(1))))
    for m in EN_DATE.finditer(s):
        if m.group(1):
            found.append((m.start(), int(m.group(3)), EN_MONTHS[m.group(2).lower()[:3]], int(m.group(1))))
        else:
            found.append((m.start(), int(m.group(6)), EN_MONTHS[m.group(4).lower()[:3]], int(m.group(5))))
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for pos, y, mo, d in sorted(found):
        iso = f"{y}-{mo:02d}-{d:02d}"
        if 1 <= mo <= 12 and 1 <= d <= 31 and iso <= today:
            return pos, f"{iso}T12:00:00+00:00"
    return -1, ""


def parse_html_list(raw: bytes, page_url: str, link_re: str, need_date: bool = False,
                    heading: bool = False) -> list[dict]:
    """Za stranice bez RSS-a: vijesti su poveznice čija adresa odgovara izrazu link_re.
    Datum se traži u tekstu oko poveznice (npr. 05.12.2026.). Krhko - ako stranica promijeni izgled,
    izvor javi grešku (prazan popis) i check_sources.py otvori zapis."""
    from urllib.parse import urljoin
    text = raw.decode("utf-8", "replace")
    pat = re.compile(link_re)
    out, seen = [], set()
    anchors = list(re.finditer(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', text, re.I | re.S))
    for k, m in enumerate(anchors):
        link = urljoin(page_url, html.unescape(m.group(1)))
        inner = strip_html(m.group(2))
        dpos, date = find_date(inner)  # datum zna biti i unutar poveznice - naslov je tekst prije njega
        title = inner[:dpos] if dpos >= 15 else EN_DATE.sub(" ", HTML_DATE.sub(
            lambda d: d.group(0) if re.search(r"[-–]\s?$", inner[max(0, d.start() - 2):d.start()]) else " ", inner))
        title = re.sub(r"\s+", " ", title).strip(" -|·")
        head = re.search(r"<h[1-6][^>]*>(.*?)</h[1-6]>", m.group(2), re.I | re.S)
        if head and heading:  # poveznica je cijela kartica - naslov je u <h3> unutar nje
            title = re.sub(r"\s+", " ", strip_html(head.group(1))).strip()
        start = anchors[k - 1].end() if k else max(0, m.start() - 400)
        if len(title) < 15 and k + 1 < len(anchors) and anchors[k + 1].group(1) == m.group(1):
            continue  # npr. slika s poveznicom - naslov je u sljedećoj poveznici na isti članak
        if pat.search(link) and len(title) < 15:  # npr. "Pročitaj više" - naslov je u obližnjem <h2>/<h3>
            hs = re.findall(r"<h[1-6][^>]*>(.*?)</h[1-6]>", text[start:m.end() + 300], re.I | re.S)
            title = strip_html(hs[-1]) if hs else title
        if not pat.search(link) or len(title) < 15 or link in seen:
            continue
        seen.add(link)
        end = anchors[k + 1].start() if k + 1 < len(anchors) else m.end() + 400
        date = date or find_date(strip_html(text[start:end]))[1]
        if need_date and not date:  # npr. izbornik stranice - poveznice bez datuma nisu vijesti
            continue
        out.append({"title": title, "link": link, "date": date, "summary": "", "origin": ""})
    return out


def article_text(raw: bytes) -> str:
    """Samo tekst članka (bez izbornika i podnožja) - za provjeru ključnih riječi."""
    page = raw.decode("utf-8", "replace")
    # Vlada RH (vlada.gov.hr): samo tekst članka, bez izbornika i "Povezanih vijesti" (koje spominju druge teme)
    m = (re.search(r'<div class="article-content".*?(?=<div class="(?:doc-list-wrapper|gallery-wrapper|similar-news))', page, re.S | re.I)
         or re.search(r'<article\b.*?</article>', page, re.S | re.I)
         or re.search(r'<main\b.*?</main>', page, re.S | re.I)
         or re.search(r'<div[^>]+class="[^"]*(?:entry-content|post-content|elementor-widget-theme-post-content)[^"]*".*?</div>\s*</div>', page, re.S | re.I)
         # stranice ministarstava (gov.hr): članak je u article_left, a desno je stupac article_right
         or re.search(r'<div class="article_left".*?(?=<div class="article_right")', page, re.S | re.I)
         # Grad Zagreb (zagreb.hr): tekst je u <div id="opis">, iza njega su tipke za dijeljenje
         or re.search(r'<div id="opis".*?(?=<div class="actions_container)', page, re.S | re.I))
    return strip_html(m.group(0)) if m else ""


SCHNECKE_TOPIC = re.compile(r"gehörlos|\btaub|schwerhörig|hörgerät|hörhilf|hörverb|hörimplant|hörbehind|hörverlust|hörakust|hörschäd"
                            r"|hörbeeintr|hörminder|hörlösung|cochlea|\bCI\b|gebärden|tinnitus|\bHNO\b", re.I)
SCHNECKE_MAKERS = re.compile(r"med-?el\b|\bcochlear\b|sonova|oticon|advanced bionics|phonak|amplifon|\bGN\b|starkey|signia|widex", re.I)


def read_schnecke(src: dict) -> list[dict]:
    """Schnecke-Online (časopis o umjetnoj pužnici, bez RSS-a). Dvije vrste vijesti:
    1. stranice "Meldungen ... <godina>" s više kratkih vijesti, svaka završava s "Quelle: ..., 27.11.26"
    2. pojedini članci s datumom u adresi (/politik/260728_...).
    Rubrika Technik i vijesti proizvođača preskaču se."""
    from urllib.parse import quote
    home = fetch(src["site"]).decode("utf-8", "replace")
    links = [u for u in dict.fromkeys(re.findall(r'href="(https://www\.schnecke-online\.de/themen/[^"#?]+)"', home)) if "/technik/" not in u]
    out = []
    for url in [u for u in links if re.search(r"/meldungen-[^/]*20\d\d$", u)][:4]:
        page = fetch(url).decode("utf-8", "replace")
        page = page[max(page.find('class="eTiger-fulltext'), 0):]
        parts = re.split(r"<(h[23])[^>]*>(.*?)</h[23]>", page, flags=re.S | re.I)[4:]  # bez uvodnog naslova stranice
        title = body = ""
        for tag, head, text in zip(parts[0::3], parts[1::3], parts[2::3]):
            if not title or tag.lower() == "h2":  # novi naslov; <h3> usred vijesti je samo podnaslov
                title, body = re.sub(r"\s+", " ", strip_html(head)).strip(), ""
            body += " " + strip_html(re.sub(r"(?s)<em>.*?</em>", " ", text))  # bez potpisa slika
            q = re.search(r"Quellen?:(.{0,200}?)(\d{1,2})\.\s?(\d{1,2})\.\s?(?:20)?(\d\d)\b", body, re.S)
            if not q:
                continue
            news = re.sub(r"\s+", " ", body[:q.start()]).strip()
            if SCHNECKE_TOPIC.search(title + " " + news) and not SCHNECKE_MAKERS.search(q.group(1)):
                slug = re.sub(r"\W+", "-", title.lower()).strip("-")[:60]
                out.append({"title": title, "summary": news, "origin": "",
                            "link": f"{url}?meldung={quote(slug)}#:~:text={quote(title, safe='').replace('-', '%2D')}",
                            "date": f"20{q.group(4)}-{int(q.group(3)):02d}-{int(q.group(2)):02d}T12:00:00+00:00"})
            title = body = ""
    dated = [(u, m) for u in links if (m := re.search(r"/(?:20)?(\d\d)(\d\d)(\d\d)[_-]", u))]
    for url, m in dated[:5]:
        page = fetch(url).decode("utf-8", "replace")
        page = page[max(page.find('class="eTiger-fulltext'), 0):]
        head = re.search(r"<h[12][^>]*>(.*?)</h[12]>", page, re.S | re.I)
        if head:
            text = " ".join(strip_html(t) for t in re.findall(r"<(?:h3|p)[^>]*>(.*?)</(?:h3|p)>", page[head.end():], re.S | re.I)[:4])
            out.append({"title": re.sub(r"\s+", " ", strip_html(head.group(1))).strip(), "summary": re.sub(r"\s+", " ", text).strip(),
                        "origin": "", "link": url, "date": f"20{m.group(1)}-{m.group(2)}-{m.group(3)}T12:00:00+00:00"})
    return out


HALMED_TOPIC = re.compile(r"cochlear|kohlear|slušn|pužnic|med-?el\b|advanced bionics|sonova|phonak|oticon|demant|\bGN hearing|resound|widex|signia"
                          r"|starkey|bonebridge|vibrant soundbridge|hearing aid|zvučn\w* proceso|gluh|nagluh", re.I)


def read_halmed(src: dict, months: int = 2) -> list[dict]:
    """HALMED: sigurnosne obavijesti o medicinskim proizvodima. Svaki mjesec jedna stranica s tablicom
    (datum | proizvođač | naziv s poveznicom na PDF), a važnije obavijesti imaju i svoju stranicu.
    Propušta samo slušne aparate i umjetne pužnice - zato je popis obično prazan."""
    from urllib.parse import urljoin
    index = fetch(src["site"]).decode("utf-8", "replace")
    links = {urljoin(src["site"], html.unescape(u)): re.sub(r"\s+", " ", strip_html(t)).strip() for u, t in reversed(
        re.findall(r'(?s)<a[^>]*href="([^"]*/20\d\d/Sigurnosn[^"/]+/\d+)"[^>]*>(.*?)</a>', index))}
    tables = sorted((u for u in links if re.search(r"medicinskim-proizvodima-[^/]+-godine/\d+$", u)),
                    key=lambda u: int(u.rsplit("/", 1)[1]), reverse=True)
    out, rows = [], 0
    for url in tables[:months]:
        for row in re.findall(r"(?s)<tr.*?</tr>", fetch(url).decode("utf-8", "replace")):
            cells = re.findall(r"(?s)<td[^>]*>(.*?)</td>", row)
            if len(cells) < 3:
                continue
            rows += 1
            day, maker, name = (re.sub(r"\s+", " ", strip_html(c)).strip() for c in cells[:3])
            pdf = re.search(r'href="([^"]+)"', cells[2])
            if HALMED_TOPIC.search(maker + " " + name):
                out.append({"title": f"{name} ({maker})", "origin": "", "date": find_date(day)[1],
                            "link": urljoin(url, html.unescape(pdf.group(1))) if pdf else url,
                            "summary": f"Proizvođač: {maker}. HALMED je obavijest zaprimio {day} Cijela obavijest je na poveznici (PDF)."})
    if not rows:  # promijenjen izgled stranice - neka se javi kao kvar
        raise ValueError("HALMED: tablica sa sigurnosnim obavijestima nije pronađena")
    for url, title in links.items():
        if url not in tables and HALMED_TOPIC.search(title):  # zasebna obavijest
            body = article_text(fetch(url))
            out.append({"title": title, "link": url, "date": find_date(body)[1], "summary": "", "origin": ""})
    return out


def read_source(src: dict) -> list[dict]:
    """Pročitaj feed izvora; ako ne radi, potraži pravi feed na naslovnoj stranici."""
    if src.get("wp_api"):  # WordPress s pokvarenim RSS-om - objave preko WordPressova sučelja
        posts = json.loads(fetch(src["wp_api"]))
        return [{"title": html.unescape(strip_html(p["title"]["rendered"])), "link": p["link"],
                 "date": p["date_gmt"] + "+00:00", "summary": p.get("excerpt", {}).get("rendered", ""), "origin": ""}
                for p in posts]
    if src.get("hrt_page"):  # HRT radio: stranica rubrike bez živog RSS-a - popis članaka je u __NEXT_DATA__
        page = fetch(src["hrt_page"]).decode("utf-8", "replace")
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
        if not m:
            raise ValueError("na stranici nema popisa članaka (__NEXT_DATA__)")
        out, stack = [], [json.loads(m.group(1))]
        while stack:  # članci su objekti s naslovom, adresom i datumom objave
            o = stack.pop()
            if isinstance(o, dict):
                if o.get("displayText") and o.get("url") and o.get("originalPublishedUtc"):
                    out.append({"title": html.unescape(o["displayText"]).strip(), "link": o["url"],
                                "date": re.sub(r"\.\d+Z$", "+00:00", o["originalPublishedUtc"]).replace("Z", "+00:00"),
                                "summary": o.get("leadIn") or "", "origin": ""})
                stack.extend(o.values())
            elif isinstance(o, list):
                stack.extend(o)
        return list({e["link"]: e for e in out}.values())
    if src.get("youtube"):  # YouTube kanal: javni RSS kanala (naslov i poveznica)
        url = src["youtube"]
        if "/feeds/" not in url:  # adresa kanala (@ime) - pronađi ID kanala
            page = fetch(url).decode("utf-8", "replace")
            m = re.search(r'"(?:externalId|channelId)":"(UC[\w-]{22})"', page) or re.search(r'channel_id=(UC[\w-]{22})', page)
            if not m:
                raise ValueError("ID YouTube kanala nije pronađen")
            url = f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}"
        entries = parse_feed(fetch(url))
        for e in entries[:3]:
            log(f"[{src['id']}] primjer: {e['date'][:10] or 'bez datuma'} | {e['title'][:70]} | {e['link']}")
        return entries
    if src.get("reader") == "schnecke":
        return read_schnecke(src)
    if src.get("reader") == "halmed":
        return read_halmed(src)
    if src.get("html_links"):  # stranica bez RSS-a
        raw = fetch(src["site"])
        entries = parse_html_list(raw, src["site"], src["html_links"], src.get("html_need_date", False),
                                  src.get("html_heading", False))
        if not entries:  # pomoć pri popravku: koje poveznice stranica ima
            hrefs = re.findall(r'href=["\']([^"\'#]+)', raw.decode("utf-8", "replace"))
            log(f"[{src['id']}] nijedna poveznica ne odgovara; ima ih {len(hrefs)}, npr.: " + " ".join(list(dict.fromkeys(hrefs))[20:60]))
        if src.get("html_fetch_text"):  # stranica daje samo naslove - za filter pročitaj i tekst vijesti
            entries = entries[:src.get("html_fetch_max", 15)]  # samo najnovije - ne otvarati cijelu arhivu svaki put
            for e in entries:
                try:
                    raw_page = fetch(e["link"])
                    e["body"] = article_text(raw_page)
                    page = raw_page.decode("utf-8", "replace")
                    if len(e["title"]) > 100:  # poveznica je cijela kartica (naslov + opis) - naslov sa stranice vijesti
                        tm = (re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', page)
                              or re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S | re.I))
                        if tm:
                            e["title"] = re.split(r"\s+[|–—-]\s+", html.unescape(strip_html(tm.group(1))).strip())[0]
                    if not e["date"]:  # datum nije uz poveznicu - potraži ga na stranici vijesti
                        meta = re.search(r'(?:article:published_time"\s+content|<time[^>]+datetime|"datePublished":)\s*"(20\d\d-\d\d-\d\d)', page)
                        e["date"] = (f"{meta.group(1)}T12:00:00+00:00" if meta
                                     else find_date(e["body"])[1] or find_date(strip_html(page))[1])
                except Exception as exc:
                    log(f"[{src['id']}] tekst vijesti nije pročitan: {e['link']} ({exc})")
            undated = [e for e in entries if not e["date"]]
            if undated:
                log(f"[{src['id']}] bez datuma ({len(undated)}), npr.: {undated[0]['link']}")
            entries = [e for e in entries if e["date"]]  # bez datuma ne znamo je li vijest nova
        for e in entries[:3]:
            log(f"[{src['id']}] primjer: {e['date'][:10] or 'bez datuma'} | {e['title'][:80]}")
        return entries
    try:
        return parse_feed(fetch(src["feed"]))
    except Exception as first_error:
        if not src.get("site"):
            raise
        for url in discover_feeds(src["site"]):
            if url == src["feed"]:
                continue
            try:
                entries = parse_feed(fetch(url))
                log(f"[{src['id']}] feed nađen na stranici: {url} (upiši ga u sources.json)")
                return entries
            except Exception:
                continue
        raise first_error


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid|mc_\w+|ref|feature|si)$", re.I)


def item_id(link: str, title: str) -> str:
    """Oznaka vijesti iz poveznice. Parametri adrese ostaju (YouTube ?v=..., ?item=...), osim onih za praćenje."""
    base, _, query = re.sub(r"#.*$", "", link.strip().lower()).partition("?")
    params = [p for p in query.split("&") if p and not TRACKING.match(p.split("=")[0])]
    key = (base + ("?" + "&".join(params) if params else "")) if base else title.lower()
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def legacy_item_id(link: str, title: str) -> str:
    """Stara oznaka (bez cijelog dijela adrese iza ?) - da postojeće vijesti ne postanu ponovno "nove"."""
    key = re.sub(r"[?#].*$", "", link.strip().lower()) or title.lower()
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def norm_title(t: str) -> str:
    return re.sub(r"\W+", " ", t.lower()).strip()


def write_health(status: list[dict], sources: list[dict], now: datetime, skipped=()) -> None:
    """Pamti od kada koji izvor ne radi. Mijenja se samo kad se stanje promijeni, da ne nastaje commit svaka 2 sata."""
    old = load_json(HEALTH, {})
    names = {s["id"]: s["name"] for s in sources}
    sites = {s["id"]: s.get("site", "") for s in sources}
    new = {sid: old[sid] for sid in skipped if sid in old}  # ovaj put nije čitan - ostaje zadnje poznato stanje
    for st in status:
        if st["ok"]:
            continue
        prev = old.get(st["id"], {})
        new[st["id"]] = {"name": names[st["id"]], "site": sites[st["id"]],
                         "fail_since": prev.get("fail_since", now.isoformat(timespec="minutes")),
                         "error": prev.get("error", st["error"])}
    HEALTH.parent.mkdir(exist_ok=True)
    HEALTH.write_text(json.dumps(new, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


DEEPL_MAX_PER_RUN = 150  # najviše vijesti po osvježavanju (prvi put ih je ~100, poslije nekoliko dnevno)


def translate_items(items: list[dict], sources: list[dict]) -> None:
    """Strojni prijevod naslova i sažetka stranih vijesti na hrvatski (DeepL), samo jednom po vijesti.
    Ključ je u GitHub Secrets (DEEPL_API_KEY); bez ključa portal radi kao prije, samo bez prijevoda."""
    import os
    key = os.environ.get("DEEPL_API_KEY", "").strip()
    # jezik izvora piše u sources.json ("translate": "EN" / "SL"); DeepL ga ne pogađa sam,
    # jer kratke naslove zna krivo prepoznati (npr. engleski kao francuski ili wolof)
    src_lang = {s["id"]: (s["translate"] if isinstance(s["translate"], str) else "EN").upper()
                for s in sources if s.get("translate")}
    for it in items:  # oznaka jezika uvijek prema izvoru (i za već prevedene vijesti)
        lang = src_lang.get(it.get("source_id"))
        if lang and it.get("tr_lang") not in (None, "HR", lang):
            it["tr_lang"] = lang
    todo = [i for i in items if i.get("source_id") in src_lang and not i.get("tr_title")][:DEEPL_MAX_PER_RUN]
    if not key or not todo:
        return
    host = "api-free.deepl.com" if key.endswith(":fx") else "api.deepl.com"
    done = 0
    for lang in sorted({src_lang[i["source_id"]] for i in todo}):
      group = [i for i in todo if src_lang[i["source_id"]] == lang]
      for n in range(0, len(group), 25):  # 25 vijesti = 50 tekstova, najviše po jednom upitu
        part = group[n:n + 25]
        texts = []
        for it in part:
            texts += [it["title"], it.get("excerpt") or ""]
        req = urllib.request.Request(
            f"https://{host}/v2/translate", method="POST",
            data=json.dumps({"text": texts, "target_lang": "HR", "source_lang": lang}).encode(),
            headers={"Authorization": "DeepL-Auth-Key " + key, "Content-Type": "application/json",
                     "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                out = json.load(r)["translations"]
        except Exception as exc:  # npr. potrošen mjesečni limit - prijevod pričeka sljedeće osvježavanje
            log(f"[prijevod] greška: {exc}")
            return
        for k, it in enumerate(part):
            t, e = out[2 * k], out[2 * k + 1]
            if t["text"].strip() == it["title"].strip() and e["text"].strip() == (it.get("excerpt") or "").strip():
                it["tr_title"], it["tr_lang"] = it["title"], "HR"  # prijevod je isti kao izvornik - bez tipke
                continue
            it["tr_title"], it["tr_excerpt"], it["tr_lang"] = t["text"], e["text"], lang
            done += 1
    log(f"[prijevod] prevedeno vijesti: {done}")


def main() -> int:
    sources = [s for s in load_json(ROOT / "sources.json", {})["sources"] if s.get("enabled", True)]
    kw = load_json(ROOT / "keywords.json", {"include": [], "exclude": []})
    include = [re.compile(p, re.I) for p in kw["include"]]
    strict = [re.compile(p, re.I) for p in kw.get("strict", kw["include"])]
    exclude = [re.compile(p, re.I) for p in kw.get("exclude", [])]

    # "Gluh..." velikim slovom usred rečenice je prezime (Gluhov, Gluhak...), ne riječ o gluhima:
    # prije provjere se izbaci. Na početku naslova ili rečenice ("Gluhi sportaši...") ostaje.
    # Oblici pridjeva (Gluhih, Gluhe, Gluhoća, Gluhoslijepi...) ostaju, npr. "Udruga Gluhih".
    surname = re.compile(r"([\w,;)\]])([ \t]+)Gluh(?!(?:a|e|i|o|u|og|oga|om|ome|oj|ih|im|ima)\b|oć|oslijep|onijem)\w*")
    def relevant(text: str, mode, extra=()) -> bool:
        text = surname.sub(r"\1\2", text)
        words = (strict if mode == "strict" else include) + [re.compile(p, re.I) for p in extra]
        return any(p.search(text) for p in words) and not any(p.search(text) for p in exclude)

    items: dict[str, dict] = {i["id"]: i for i in load_json(DATA, [])}
    # ime izvora uz vijest: "display" spaja više načina čitanja istog izvora (npr. tražilice) pod jednim imenom
    shown_name = {s["id"]: s.get("display", s["name"]) for s in sources}
    src_category = {s["id"]: s["category"] for s in sources}
    for it in items.values():
        it["source"] = shown_name.get(it["source_id"], it["source"])
        it["category"] = src_category.get(it["source_id"], it["category"])  # kategorija je uvijek ona iz sources.json
    # Obavijest se ne šalje za vijesti novododanog izvora (inače bi stiglo puno starih vijesti odjednom).
    # "Poznat" je izvor koji je već bar jednom pročitan - ne samo onaj koji već ima vijest na portalu,
    # jer novinski portali rijetko pišu o sluhu pa bi njihova prva vijest uvijek ostala bez obavijesti.
    known_list = load_json(KNOWN, None)
    known_sources = set(known_list) if known_list is not None else {s["id"] for s in sources}
    fresh: list[dict] = []
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=MAX_AGE_DAYS)
    status = []
    last_post = load_json(LAST_POST, {})

    last_read = load_json(LAST_READ, {})
    skipped = set()
    for src in sources:
        if src.get("every_hours"):  # rjeđe čitanje, da se ista stranica ne opterećuje svaki sat
            prev_read = parse_date(last_read.get(src["id"]))
            if prev_read and now - prev_read < timedelta(hours=src["every_hours"], minutes=-20):  # 20 min: osvježavanje zna malo uraniti
                skipped.add(src["id"])
                continue
            last_read[src["id"]] = now.isoformat(timespec="minutes")
        try:
            entries = read_source(src)
        except Exception as exc:  # izvor je nedostupan - ostale vijesti ostaju
            log(f"[{src['id']}] greška: {exc}")
            status.append({"id": src["id"], "ok": False, "new": 0, "error": str(exc)[:300]})
            continue
        # stranica se otvara, ali bez ijedne objave = vjerojatno promijenjena adresa ili izgled stranice
        # (izvori koji su pretraga smiju biti prazni - tada jednostavno nema pogodaka)
        is_search = "-pretraga" in src["id"] or src.get("may_be_empty") or bool(
            re.search(r"[?&](s|q|search|query)=|pretraga|search", src.get("site", "") + " " + src.get("feed", ""), re.I))
        if not entries and not is_search:
            log(f"[{src['id']}] greška: nijedna objava")
            status.append({"id": src["id"], "ok": False, "new": 0,
                           "error": "Stranica se otvara, ali na njoj nije pronađena nijedna objava (možda je promijenjena adresa ili izgled stranice)."})
            continue
        if src.get("full_summary"):  # u RSS-u je umjesto uvoda samo "Vidi više" - uvod se uzima iz cijelog teksta
            for e in entries:
                e["summary"] = e.get("full") or ""
        if src.get("text_date"):
            for e in entries:
                e["date"] = date_in_text(e)
        newest = max((d for d in (parse_date(e["date"]) for e in entries) if d and d <= now + timedelta(days=1)), default=None)
        if newest:  # najnovija objava u feedu (prije filtra) - za mjesečni pregled izvora koji dugo ništa ne objavljuju
            last_post[src["id"]] = max(last_post.get(src["id"], ""), newest.date().isoformat())
        new = 0
        for e in entries:
            if not e["title"] or not e["link"] or JUNK_TITLE.search(e["title"]):
                continue
            summary = strip_html(e["summary"])
            if src.get("skip_cyrillic") and re.search("[\u0400-\u04FF]", e["title"]):
                continue  # samo vijesti na latinici
            if any(re.search(p, e["title"], re.I) for p in src.get("exclude_keywords", ())):
                continue  # npr. natječaji i obavijesti ustanove koje nisu vijesti
            if any(re.search(p, f"{e['title']} {summary[:400]}", re.I) for p in src.get("exclude_text", ())):
                continue  # npr. zahvale donatorima - vidi se tek iz početka teksta
            if any(re.search(p, c, re.I) for p in src.get("exclude_category", ()) for c in e.get("cats", ())):
                continue  # rubrike koje ne prenosimo (npr. sponzorirani članci)
            # izvor o svim invaliditetima: tema se traži u naslovu i uvodu ("include_text") ili u cijelom tekstu ("include_full")
            if (src.get("include_text") or src.get("include_full")) and not (
                    any(re.search(p, f"{e['title']} {summary}", re.I) for p in src.get("include_text", ()))
                    or any(re.search(p, strip_html(e.get("full", "")), re.I) for p in src.get("include_full", ()))):
                continue
            if src.get("max_text") and len(e.get("body", "")) > src["max_text"]:
                continue  # predug članak (npr. sažetak cijele sjednice Vlade) - tema je obično samo usputna
            if src.get("filter") and not relevant(f"{e['title']}\n{summary}\n{e.get('body', '')}", src["filter"], src.get("extra_keywords", ())):
                if src.get("youtube"):
                    log(f"[{src['id']}] preskočen video (nije o gluhima): {e['title'][:70]}")
                continue
            title = e["title"]
            source_name = src.get("display", src["name"])
            iid = item_id(e["link"], title)
            old_id = legacy_item_id(e["link"], title)
            if iid not in items and old_id in items and items[old_id]["link"] == e["link"]:
                items[iid] = dict(items.pop(old_id), id=iid)  # ista vijest, nova oznaka
            d = parse_date(e["date"]) or (parse_date(items[iid]["date"]) if iid in items else None) or now
            if d < cutoff:
                continue
            is_new = iid not in items
            prev = items.get(iid, {})
            items[iid] = {
                "id": iid,
                "title": title,
                "link": e["link"],
                "date": d.isoformat(),
                "excerpt": excerpt(summary),
                "source": source_name,
                "source_id": src["id"],
                "category": src["category"],
                "region": src.get("region", "hr"),
                "video": bool(src.get("youtube")),
                "first_seen": prev.get("first_seen", now.isoformat()),
            }
            if prev.get("tr_title") and prev.get("title") == title and prev.get("excerpt") == items[iid]["excerpt"]:
                for k in ("tr_title", "tr_excerpt", "tr_lang"):  # prijevod ostaje dok se tekst ne promijeni
                    if k in prev:
                        items[iid][k] = prev[k]
            if is_new:
                new += 1
                # za obavijest: samo nove vijesti iz izvora koji je već bio praćen, i ne starije od 3 dana
                if src["id"] in known_sources and d > now - timedelta(days=3):
                    fresh.append(items[iid])
        log(f"[{src['id']}] {len(entries)} u feedu, {new} novih")
        status.append({"id": src["id"], "ok": True, "new": new})  # prazna pretraga nije kvar, samo nema pogodaka

    # isti naslov s više mjesta (npr. udruga i medij) - zadrži prvi
    seen_titles, unique = set(), []
    for it in sorted(items.values(), key=lambda i: i["date"], reverse=True):
        nt = norm_title(it["title"])
        if nt in seen_titles or it["date"] < cutoff.isoformat():
            continue
        seen_titles.add(nt)
        unique.append(it)
    unique = unique[:MAX_ITEMS]
    translate_items(unique, sources)

    DATA.parent.mkdir(exist_ok=True)
    DATA.write_text(json.dumps(unique, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    DOCS.mkdir(exist_ok=True)
    (DOCS / "index.html").write_text(render_html(unique, sources, now), encoding="utf-8")
    karta.write(unique)
    karta_vijesti.write(unique, now.date().isoformat())
    brojke.write(unique, sources, now)
    (DOCS / "feed.xml").write_text(render_feed(unique[:50], now), encoding="utf-8")
    sw = DOCS / "sw.js"
    if sw.exists():
        text = sw.read_text(encoding="utf-8")
        text = re.sub(r"const PUSH_WORKER_URL = '[^']*';", f"const PUSH_WORKER_URL = '{PUSH_WORKER_URL}';", text)
        sw.write_text(text, encoding="utf-8")
    kept = {i["id"] for i in unique}
    fresh = [i for i in fresh if i["id"] in kept]
    fresh.sort(key=lambda i: i["date"], reverse=True)
    NEW_ITEMS.write_text(json.dumps(fresh, ensure_ascii=False), encoding="utf-8")
    write_health(status, sources, now, skipped)
    ids = {s["id"] for s in sources}
    LAST_POST.write_text(json.dumps({k: v for k, v in last_post.items() if k in ids}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    LAST_READ.write_text(json.dumps({k: v for k, v in last_read.items() if k in ids}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    known = sorted(known_sources | {st["id"] for st in status if st["ok"]})
    KNOWN.write_text(json.dumps(known, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(f"Ukupno vijesti: {len(unique)}, novih za obavijest: {len(fresh)}")
    return 0 if any(s["ok"] for s in status) else 1


# Redoslijed gumbâ iza "Sve"; kategorije kojih nema ovdje idu iza, po abecedi
CATEGORY_ORDER = ["Udruge", "Prava i institucije", "Obrazovanje", "Kultura", "Sport", "Mediji", "Europa i svijet", "Regija"]
# Kategorije koje stoje gore, između "Hrvatska" i "Sve"
TOP_CATEGORIES = ["Europa i svijet", "Regija"]
# Ikone uz kategorije (na mobitelu mreža kvadratića); nepoznata kategorija dobije 📌
# Zastave kao mala slika (Windows ne prikazuje emoji zastava)
FLAG_SVGS = {"Hrvatska": '<svg viewBox="0 0 30 20" class="flag"><rect width="30" height="20" fill="#171796"/><rect width="30" height="13.33" fill="#fff"/><rect width="30" height="6.67" fill="#f00"/><path d="M11.5 5h7v5.5a3.5 3.5 0 0 1-7 0z" fill="#fff" stroke="#f00" stroke-width=".4"/><g fill="#f00"><rect x="11.5" y="5.0" width="1.75" height="1.75"/><rect x="15.0" y="5.0" width="1.75" height="1.75"/><rect x="13.25" y="6.75" width="1.75" height="1.75"/><rect x="16.75" y="6.75" width="1.75" height="1.75"/><rect x="11.5" y="8.5" width="1.75" height="1.75"/><rect x="15.0" y="8.5" width="1.75" height="1.75"/><rect x="13.25" y="10.25" width="1.75" height="1.75"/><rect x="16.75" y="10.25" width="1.75" height="1.75"/></g></svg>'}
CATEGORY_ICONS = {"Hrvatska": "🇭🇷", "Europa i svijet": "🌍", "Sve": "📋", "Udruge": "🤝", "Prava i institucije": "⚖️",
                  "Obrazovanje": "🎓", "Kultura": "🎭", "Sport": "⚽", "Mediji": "📰", "Regija": "🏘️", "Video HR": "▶️"}

AGE_TEXT = {1: "posljednjih godinu dana", 2: "posljednje dvije godine", 3: "posljednje tri godine"}.get(
    MAX_AGE_DAYS // 365, f"posljednjih {MAX_AGE_DAYS} dana")

MONTHS = ["siječnja", "veljače", "ožujka", "travnja", "svibnja", "lipnja", "srpnja",
          "kolovoza", "rujna", "listopada", "studenoga", "prosinca"]


def hr_date(iso: str) -> str:
    d = datetime.fromisoformat(iso).astimezone(timezone(timedelta(hours=1)))
    return f"{d.day}. {MONTHS[d.month - 1]} {d.year}."


def render_html(items: list[dict], sources: list[dict], now: datetime) -> str:
    e = html.escape
    present = {i["category"] for i in items} | {s["category"] for s in sources}
    cats = [c for c in CATEGORY_ORDER if c in present] + sorted(present - set(CATEGORY_ORDER))
    def chip(attr: str, label: str, count: int) -> str:
        icon = FLAG_SVGS.get(label) or CATEGORY_ICONS.get(label, "📌")
        return (f'<button type="button" {attr}><span class="ic" aria-hidden="true">{icon}</span>'
                f'<span class="t">{e(label)}</span> <span class="n">{count}</span></button>')
    hr_count = sum(1 for i in items if i.get("region", "hr") == "hr")
    hr_default = hr_count > 0  # Hrvatska je prva i odabrana kad se stranica otvori
    chips = chip('data-region="hr" aria-pressed="true"', "Hrvatska", hr_count) if hr_default else ""
    def cat_chip(c: str) -> str:
        return chip(f'data-cat="{e(c)}"', c, sum(1 for i in items if i["category"] == c))
    # "Europa i svijet" stoji između Hrvatske i Sve, ostale kategorije idu iza Sve
    top = [c for c in TOP_CATEGORIES if c in cats]
    chips += "".join(cat_chip(c) for c in top)
    hr_video = sum(1 for i in items if i.get("video") and i.get("region", "hr") == "hr")
    if hr_video:  # hrvatski videi (YouTube kanali) - dodatni pogled, video ostaje i u svojoj kategoriji
        chips += chip('data-region="hr" data-video="1"', "Video HR", hr_video)
    chips += chip(f'data-cat="" aria-pressed="{"false" if hr_default else "true"}"', "Sve", len(items))
    chips += "".join(cat_chip(c) for c in cats if c not in top)
    rows = []
    SHARE_ICON = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
                  'stroke-linejoin="round" aria-hidden="true"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/>'
                  '<circle cx="18" cy="19" r="3"/><path d="M8.6 13.5l6.8 4M15.4 6.5l-6.8 4"/></svg>')
    translate_ids = {s["id"] for s in sources if s.get("translate")}  # strani jezik (engleski, slovenski)
    LANG_FROM = {"EN": "s engleskog", "SL": "sa slovenskog", "DE": "s njemačkog", "FR": "s francuskog", "IT": "s talijanskog", "NL": "s nizozemskog"}
    def has_tr(it: dict) -> bool:
        return it.get("source_id") in translate_ids and bool(it.get("tr_title")) and it.get("tr_lang") != "HR"
    def tr_attrs(it: dict) -> str:
        if not has_tr(it):
            return ""
        # prijevod se prikazuje odmah; izvornik je u data-or-* (tipka "Prikaži izvornik")
        return (f' data-tr-t="{e(it["tr_title"])}" data-tr-e="{e(it.get("tr_excerpt", ""))}"'
                f' data-or-t="{e(it["title"])}" data-or-e="{e(it.get("excerpt", ""))}"'
                f' data-or-lang="{e(it.get("tr_lang", "").lower())}"')
    def translate_link(it: dict) -> str:
        if it.get("source_id") not in translate_ids or (it.get("tr_lang") == "HR"):
            return ""
        gurl = "https://translate.google.com/translate?sl=auto&tl=hr&hl=hr&u=" + urllib.parse.quote(it["link"], safe="")
        full = "" if it.get("video") else f'<a class="trfull" href="{e(gurl)}" target="_blank" rel="noopener nofollow"' + '>Cijeli članak na hrvatskom ↗</a>'
        if has_tr(it):  # prijevod je spreman - tipka zamijeni naslov i sažetak na mjestu
            return f'<p class="tr"><button type="button" class="trb" aria-pressed="true">↩ Prikaži izvornik</button>{full}</p>'
        if it.get("video"):
            return ""
        return f'<p class="tr"><a href="{e(gurl)}" target="_blank" rel="noopener nofollow">🌐 Prevedi na hrvatski</a></p>'
    for it in items:
        rows.append(
            f'<article data-cat="{e(it["category"])}" data-region="{e(it.get("region", "hr"))}"'
            + f' data-src="{e(re.sub(r"\s*\([^)]*\)$", "", it["source"]))}"'
            + (' data-video="1"' if it.get("video") else "")
            + (" hidden" if hr_default and it.get("region", "hr") != "hr" else "") + tr_attrs(it) + ">"
            '<div class="mrow">'
            f'<p class="meta"><span class="cat">{e(it["category"])}</span> '
            + ('<span class="cat">▶ Video</span> ' if it.get("video") else "")
            + f'<time datetime="{e(it["date"])}">{hr_date(it["date"])}</time> · {e(it["source"])}'
            + '</p><button type="button" class="share" aria-label="Podijeli" title="Podijeli">' + SHARE_ICON + '</button></div>'
            + (f'<h2><a href="{e(it["link"])}" rel="noopener" lang="hr">{e(it["tr_title"])}</a></h2>'
               f'<span class="trnote">🌐 Strojni prijevod {e(LANG_FROM.get(it.get("tr_lang", ""), "sa stranog jezika"))}</span>'
               f'<p class="ex" lang="hr">{e(it.get("tr_excerpt", ""))}</p>' if has_tr(it) else
               f'<h2><a href="{e(it["link"])}" rel="noopener">{e(it["title"])}</a></h2>'
               + (f'<p class="ex">{e(it["excerpt"])}</p>' if it["excerpt"] else ""))
            + translate_link(it)
            + "</article>"
        )
    def hr_sort_key(name: str) -> list:  # abeceda: c < č < ć, d < dž < đ, s < š, z < ž (velika i mala slova jednako)
        order = {"č": "c~1", "ć": "c~2", "đ": "d~2", "š": "s~1", "ž": "z~1"}
        t = re.sub(r"dž", "d~1", name.casefold())
        return [order.get(ch, ch) for ch in t if ch.isalnum() or ch in "~ "]
    src_cats = [c for c in CATEGORY_ORDER if any(s["category"] == c for s in sources)]
    src_cats += sorted({s["category"] for s in sources} - set(src_cats))
    def src_items(c: str) -> str:  # svaki izvor jednom, iako ga čitamo na više načina
        names = sorted(dict.fromkeys(s.get("display", s["name"]) for s in sources if s["category"] == c), key=hr_sort_key)
        site = {n: next(s["site"] for s in sources if s.get("display", s["name"]) == n) for n in names}
        return "".join(f'<li><a href="{e(site[n])}" rel="noopener">{e(n)}</a></li>' for n in names)
    src_list = "".join(
        f'<div class="src-group"><h3>{e(c)}</h3><ul>' + src_items(c) + "</ul></div>"
        for c in src_cats)
    updated = now.astimezone(timezone(timedelta(hours=1))).strftime("%d. %m. %Y. u %H:%M")
    return f"""<!DOCTYPE html>
<html lang="hr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{SITE_TITLE} - {SITE_SUBTITLE}</title>
<meta name="description" content="{SITE_SUBTITLE}. Agregator vijesti o sluhu: gluhi, nagluhi i gluhoslijepi, znakovni jezik i slušna pomagala - vijesti udruga, ustanova i medija na jednom mjestu.">
<link rel="alternate" type="application/rss+xml" title="{SITE_TITLE}" href="feed.xml">
<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" type="image/png" sizes="32x32" href="icons/favicon-32.png">
<link rel="icon" type="image/svg+xml" href="icons/icon.svg">
<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">
<link rel="canonical" href="{SITE_URL}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{SITE_TITLE}">
<meta property="og:locale" content="hr_HR">
<meta property="og:title" content="{SITE_TITLE} - {SITE_SUBTITLE}">
<meta property="og:description" content="Sve vijesti o sluhu na jednom mjestu: udruge i savezi, prava, videi na znakovnom jeziku i strane vijesti prevedene na hrvatski.">
<meta property="og:url" content="{SITE_URL}">
<meta property="og:image" content="{SITE_URL}icons/og-image.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="Logo Sluh novosti i natpis: Vijesti za gluhe, nagluhe, gluhoslijepe i njihove obitelji">
<meta name="twitter:card" content="summary_large_image">
<script type="application/ld+json">{{"@context":"https://schema.org","@type":"WebSite","name":"{SITE_TITLE}","url":"{SITE_URL}","inLanguage":"hr","description":"{SITE_SUBTITLE}. Vijesti udruga, ustanova i medija o sluhu na jednom mjestu."}}</script>
<meta name="theme-color" content="#0b5c8a">
<meta name="apple-mobile-web-app-title" content="Sluh novosti">
<script>
/* Tema prije crtanja stranice (bez bljeska). Izbor se pamti samo u pregledniku (localStorage), ne šalje se nikamo. */
(function () {{ try {{ var t = localStorage.getItem('tema'); if (t === 'light' || t === 'dark') document.documentElement.setAttribute('data-theme', t); }} catch (e) {{}} }})();
/* Veličina slova (isto se pamti samo u pregledniku) */
(function () {{ try {{ var z = parseFloat(localStorage.getItem('slova')); if (z >= 80 && z <= 160) document.documentElement.style.fontSize = z + '%'; }} catch (e) {{}} }})();
</script>
<style>
:root {{ --bg:#fbfaf7; --fg:#1d1d1f; --muted:#5b5b63; --line:#e3e0d8; --accent:#0b5c8a; --chip:#eef3f6; --hint-bg:#fff4cc; --hint-line:#b7791f; color-scheme:light; }}
:root[data-theme="dark"] {{ --bg:#16181b; --fg:#ececec; --muted:#a6a6ad; --line:#2c2f34; --accent:#7cc1ea; --chip:#22282e; --hint-bg:#3a3218; --hint-line:#e0b54a; color-scheme:dark; }}
@media (prefers-color-scheme: dark) {{
  :root:not([data-theme="light"]) {{ --bg:#16181b; --fg:#ececec; --muted:#a6a6ad; --line:#2c2f34; --accent:#7cc1ea; --chip:#22282e; --hint-bg:#3a3218; --hint-line:#e0b54a; color-scheme:dark; }}
}}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--fg); font:1.125rem/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
.wrap {{ max-width:80rem; margin:0 auto; padding:1.5rem 1.1rem 3rem; }}
header {{ display:flex; flex-wrap:wrap; align-items:flex-start; justify-content:space-between; gap:.8rem 1.5rem; }}
header h1 {{ margin:0; font-size:2rem; letter-spacing:-.01em; }}
.tools {{ display:flex; gap:.5rem; flex-wrap:wrap; }}
.tools button {{ font:inherit; font-size:.92rem; min-height:44px; padding:.4rem .85rem; border:1px solid var(--line);
  border-radius:10px; background:var(--chip); color:var(--fg); cursor:pointer; display:inline-flex; align-items:center; gap:.4rem; }}
.tools button svg {{ width:20px; height:20px; }}
.size {{ display:inline-flex; }}
.size button {{ min-width:48px; justify-content:center; font-weight:700; }}
.size button:first-child {{ border-radius:10px 0 0 10px; }}
.size button:last-child {{ border-radius:0 10px 10px 0; border-left:0; }}
.size button:disabled {{ opacity:.4; cursor:default; }}
.tools button[hidden] {{ display:none; }}
#push[aria-pressed="true"] {{ border-color:var(--accent); color:var(--accent); font-weight:600; }}
.intro {{ margin:1rem 0 0; padding:.9rem 1.1rem; border-left:4px solid var(--accent); background:var(--chip); border-radius:0 10px 10px 0; font-size:.95rem; }}
.intro p {{ margin:.25rem 0; }}
.intro-x, .intro-open, header .sub-s {{ display:none; }}
@media (max-width: 600px) {{
  header .sub-l {{ display:none; }}
  header .sub-s {{ display:inline; white-space:nowrap; font-size:min(1.05rem, 4.7vw); }}
  .intro {{ position:relative; padding-right:3rem; }}
  .intro-x {{ display:block; position:absolute; top:.35rem; right:.35rem; width:44px; height:44px; border:0; border-radius:50%; background:none; color:var(--muted); font:inherit; font-size:1.3rem; cursor:pointer; }}
  .intro-x:hover, .intro-x:focus-visible {{ color:var(--fg); background:var(--bg); }}
  .intro-off .intro {{ display:none; }}
  .intro-off .intro-open {{ display:inline-flex; align-items:center; gap:.4rem; margin:1rem 0 0; min-height:44px; padding:.35rem .8rem; border:1px solid var(--line); border-radius:10px; background:var(--chip); color:var(--accent); font:inherit; font-weight:600; font-size:.95rem; cursor:pointer; }}
}}
.intro details {{ margin-top:.3rem; }}
.intro summary {{ cursor:pointer; color:var(--accent); font-weight:600; min-height:44px; display:inline-flex; align-items:center; gap:.5rem;
  margin-top:.3rem; padding:.3rem .9rem; border:1px solid var(--accent); border-radius:10px; list-style:none; }}
.intro summary::-webkit-details-marker {{ display:none; }}
.intro summary::after {{ content:"▾"; }}
.intro details[open] summary::after {{ content:"▴"; }}
.intro details[open] summary {{ margin-bottom:.4rem; }}
.intro ul {{ margin:.1rem 0 .3rem; padding-left:1.2rem; }}
.intro li {{ margin:.25rem 0; }}
.intro a {{ color:var(--accent); font-weight:600; }}
.ios-hint {{ margin:.8rem 0 0; padding:.7rem .9rem; border-radius:10px; background:var(--chip); font-size:.95rem; }}
#srcbar {{ grid-column:1 / -1; display:flex; align-items:center; flex-wrap:wrap; gap:.4rem .8rem; margin:0 0 1rem; }}
#srcbar[hidden] {{ display:none; }}
#srcbar label {{ font-weight:700; font-size:.95rem; }}
#srcbar select {{ font:inherit; flex:1 1 16rem; max-width:32rem; min-width:0; min-height:44px; padding:.4rem 2.6rem .4rem .7rem; border-radius:10px; border:1px solid var(--line); color:var(--fg); -webkit-appearance:none; appearance:none; cursor:pointer; background:var(--bg) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23888' stroke-width='2.5' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M6 9l6 6 6-6'/%3E%3C/svg%3E") no-repeat right .9rem center / 1rem; }}
#srcbar small {{ color:var(--muted); font-size:.9rem; }}
#ios-hint {{ border:2px solid var(--hint-line); background:var(--hint-bg); color:var(--fg); }}
#ios-hint p {{ margin:.2rem 0; color:inherit; }}
#ios-hint ol {{ margin:.3rem 0 .4rem; padding-left:1.3rem; }}
#ios-hint li {{ margin:.3rem 0; }}
#ih-play {{ margin:.3rem 0 .5rem; font:inherit; font-weight:700; padding:.5rem 1rem; min-height:44px; border-radius:999px;
  border:2px solid var(--hint-line); background:var(--bg); color:var(--fg); cursor:pointer; display:inline-flex; align-items:center; gap:.45rem; }}
#ih-play svg {{ width:18px; height:18px; }}
#ih-anim {{ margin:.4rem 0 .6rem; text-align:center; }}
#ih-anim[hidden] {{ display:none; }}
#ih-anim svg.phone {{ width:210px; max-width:70%; height:auto; display:block; margin:0 auto; filter:drop-shadow(0 4px 10px rgba(0,0,0,.25)); }}
.ih-ctl {{ display:flex; justify-content:center; gap:.5rem; margin-top:.6rem; flex-wrap:wrap; }}
.ih-ctl button {{ font:inherit; font-size:.9rem; font-weight:600; padding:.35rem .8rem; min-height:40px; border-radius:999px;
  border:1px solid var(--hint-line); background:var(--bg); color:var(--fg); cursor:pointer; }}
#ih-safari li.now {{ background:var(--bg); border-left:4px solid var(--hint-line); margin-left:-.6rem; padding:.2rem .4rem .2rem .45rem; border-radius:0 8px 8px 0; }}
#ih-play[hidden] {{ display:none; }}
#ios-hint .ih-more {{ font-size:.85rem; color:var(--muted); }}
#ios-hint ol[hidden], #ios-hint p[hidden] {{ display:none; }}
#ih-close {{ margin-top:.5rem; font:inherit; font-weight:600; padding:.4rem 1rem; border-radius:999px; border:1px solid var(--line);
  background:var(--bg); color:var(--accent); cursor:pointer; }}
.ios-hint[hidden] {{ display:none; }}
header p {{ margin:.3rem 0 0; color:var(--muted); }}
.layout {{ display:grid; grid-template-columns:minmax(0, 1fr); gap:0 3rem; margin-top:1.4rem; }}
aside {{ min-width:0; }}
aside h2 {{ display:none; margin:0 0 .6rem; font-size:.85rem; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }}
nav {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(5.2rem, 1fr)); gap:.45rem; margin:0 0 .6rem; }}
nav .n {{ font-size:.8em; opacity:.7; margin-left:.15rem; }}
nav .ic {{ font-size:1.5rem; line-height:1; }}
nav .flag {{ display:block; width:1.5em; height:1em; border-radius:2px; box-shadow:0 0 0 1px rgba(0,0,0,.25); }}
@media (min-width: 1000px) {{
  .layout {{ grid-template-columns:14rem minmax(0, 1fr); }}
  aside {{ position:sticky; top:1rem; align-self:start; padding-top:1.1rem; }}
  aside h2 {{ display:block; }}
  nav {{ display:flex; flex-direction:column; flex-wrap:nowrap; gap:.3rem; }}
}}
nav button {{ font:inherit; font-size:.8rem; line-height:1.2; padding:.55rem .2rem .45rem; min-height:44px; border:1px solid var(--line);
  border-radius:12px; background:var(--chip); color:var(--fg); cursor:pointer;
  display:flex; flex-direction:column; align-items:center; justify-content:flex-start; gap:.3rem; text-align:center;
  overflow-wrap:anywhere; hyphens:auto; }}
@media (min-width: 1000px) {{
  nav button {{ border-radius:10px; text-align:left; flex-direction:row; justify-content:flex-start; gap:.55rem;
    padding:.45rem .9rem; font-size:.95rem; }}
  nav .ic {{ font-size:1.1rem; }}
  nav .t {{ flex:1; }}
  nav button[data-cat=""] {{ margin-bottom:.5rem; }}
}}
nav button[aria-pressed="true"] {{ background:var(--accent); border-color:var(--accent); color:var(--bg); font-weight:600; }}
main {{ display:grid; grid-template-columns:minmax(0, 1fr); column-gap:2.5rem; align-content:start; }}
@media (min-width: 900px) {{ main {{ grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); }} }}
article {{ padding:1.1rem 0; border-bottom:1px solid var(--line); overflow-wrap:break-word; }}
article[hidden] {{ display:none; }}
article h2 {{ margin:.2rem 0 .3rem; font-size:1.2rem; line-height:1.35; }}
article a {{ color:var(--accent); text-decoration:none; }}
article a:hover, article a:focus {{ text-decoration:underline; }}
article p {{ margin:.2rem 0; }}
.meta {{ color:var(--muted); font-size:.9rem; }}
.mrow {{ display:flex; align-items:flex-start; gap:.5rem; }}
.mrow .meta {{ flex:1; min-width:0; }}
.tr {{ margin-top:.45rem !important; font-size:.92rem; }}
.tr a {{ font-weight:600; text-decoration:underline; text-underline-offset:3px; }}
.tr {{ display:flex; flex-wrap:wrap; align-items:center; gap:.4rem .8rem; }}
.trb {{ font:inherit; font-size:.9rem; font-weight:600; color:var(--accent); background:var(--chip); border:1px solid var(--line);
  border-radius:999px; padding:.35rem .85rem; cursor:pointer; -webkit-tap-highlight-color:transparent; }}
.trb[aria-pressed="true"] {{ color:var(--muted); font-weight:500; }}  /* prijevod je prikazan - tiha tipka */
.trb:focus-visible {{ outline:2px solid var(--accent); outline-offset:2px; }}
.trnote {{ display:block; margin:-.15rem 0 .25rem; font-size:.82rem; color:var(--muted); }}
.trnote[hidden], .trfull[hidden], .trbar[hidden] {{ display:none; }}
.topbar {{ grid-column:1 / -1; }}
@media (min-width: 1000px) {{
  /* Računalo: Izvor i traka prijevoda u istom retku */
  .topbar {{ display:flex; align-items:center; gap:.6rem 1.2rem; flex-wrap:wrap; }}
  .topbar:has(> :not([hidden])) {{ margin:0 0 .9rem; }}
  .topbar #srcbar {{ flex:1 1 22rem; margin:0; }}
  .topbar #srcbar {{ min-width:0; flex-wrap:nowrap; }}
  .topbar #srcbar select {{ max-width:none; width:100%; min-width:12rem; }}
  .topbar .trbar {{ flex:0 1 auto; margin:0; }}
  .topbar .trbar {{ order:-1; }}
  .topbar:has(.trbar:not([hidden])) #src-info {{ display:none; }}
}}
.trbar {{ grid-column:1 / -1; align-self:start; display:flex; flex-wrap:wrap; align-items:center; gap:.3rem .7rem; margin:0 0 .9rem; padding:.55rem .8rem;
  border:1px solid var(--line); border-radius:12px; font-size:.88rem; color:var(--muted); }}
.trbar button {{ font:inherit; font-weight:600; color:var(--accent); background:none; border:0; padding:0; cursor:pointer;
  text-decoration:underline; text-underline-offset:3px; -webkit-tap-highlight-color:transparent; }}
.share {{ flex:none; width:32px; height:32px; margin-top:-.15rem; padding:0; border:1px solid var(--line); border-radius:50%;
  background:var(--chip); color:var(--accent); cursor:pointer; display:flex; align-items:center; justify-content:center;
  -webkit-tap-highlight-color:transparent; }}
.share:focus-visible {{ outline:2px solid var(--accent); outline-offset:2px; }}
.share svg {{ width:15px; height:15px; }}
.share.ok {{ color:#2a9d5c; border-color:#2a9d5c; }}
.cat {{ display:inline-block; padding:0 .5rem; border-radius:4px; background:var(--chip); font-weight:600; }}
footer {{ margin-top:2.5rem; padding-top:1.2rem; border-top:2px solid var(--line); color:var(--muted); font-size:.92rem; }}
footer a {{ color:var(--accent); }}
html {{ scroll-behavior:smooth; }}
@media (prefers-reduced-motion: reduce) {{ html {{ scroll-behavior:auto; }} }}
.to-sources {{ display:inline-flex; align-items:center; gap:.4rem; min-height:44px; margin:.2rem 0 .6rem; padding:.4rem .9rem;
  border:1px dashed var(--line); border-radius:10px; color:var(--accent); text-decoration:none; font-size:.95rem; }}
.to-sources:hover, .to-sources:focus {{ border-style:solid; border-color:var(--accent); }}
@media (min-width: 1000px) {{ .to-sources {{ display:flex; justify-content:space-between; margin-top:.8rem; }} }}
.to-sources .sm {{ display:none; }}
@media (max-width: 999px) {{
  .linkrow {{ display:grid; grid-template-columns:repeat(4, minmax(0, 1fr)); gap:.35rem; margin:.2rem 0 .8rem; }}
  .linkrow .to-sources {{ margin:0; justify-content:center; text-align:center; line-height:1.15; padding:.3rem .4rem; }}
  .linkrow .to-sources .ar {{ display:none; }}
}}
@media (max-width: 600px) {{
  .linkrow {{ gap:.3rem; }}
  .linkrow .to-sources {{ font-size:.82rem; padding:.25rem .3rem; }}
  .to-sources .lg {{ display:none; }}
  .to-sources .sm {{ display:inline; }}
  #srcbar {{ flex-wrap:nowrap; }}
  #srcbar select {{ flex:1 1 auto; min-height:40px; padding-top:.1rem; padding-bottom:.1rem; }}
  #srcbar small {{ display:none; }}
}}
.contact-box {{ scroll-margin-top:1rem; max-width:40rem; margin:2.2rem 0 1.8rem; padding:1.2rem 1.3rem 1.3rem;
  background:var(--chip); border:1px solid var(--line); border-top:4px solid var(--accent); border-radius:12px; }}
.guide summary {{ cursor:pointer; list-style:none; display:flex; align-items:center; justify-content:space-between; gap:1rem; min-height:44px; }}
.guide summary::-webkit-details-marker {{ display:none; }}
.guide summary::after {{ content:"Prikaži ▾"; flex:none; font-size:.9rem; font-weight:600; color:var(--accent); }}
.guide[open] summary::after {{ content:"Sakrij ▴"; }}
.guide summary h2 {{ margin:0; }}
.guide[open] summary {{ margin-bottom:.6rem; }}
.guide p, .guide li {{ color:var(--fg); }}
.guide ol {{ padding-left:1.3rem; }}
.guide li {{ margin:.4rem 0; }}
.guide ul {{ margin:.4rem 0; padding-left:1.2rem; }}
.guide code {{ font-size:.9em; padding:0 .25rem; border-radius:4px; background:var(--bg); overflow-wrap:anywhere; }}
.guide .note {{ margin:.6rem 0 0; font-size:.88rem; color:var(--muted); }}
.contact-box h2 {{ margin:0 0 .3rem; font-size:1.25rem; color:var(--fg); }}
.contact-box > p {{ margin:0 0 .9rem; color:var(--fg); }}
.contact {{ display:grid; gap:.8rem; }}
.contact label {{ display:grid; gap:.3rem; color:var(--fg); font-size:.95rem; }}
.contact input, .contact textarea {{ font:inherit; font-size:1rem; padding:.6rem .75rem; min-height:44px; border:1px solid var(--line);
  border-radius:10px; background:var(--bg); color:var(--fg); width:100%; }}
.contact textarea {{ resize:vertical; }}
.contact input:focus, .contact textarea:focus {{ outline:2px solid var(--accent); outline-offset:1px; }}
.contact button {{ justify-self:start; font:inherit; font-weight:600; min-height:44px; padding:.5rem 1.3rem; border:0; border-radius:10px;
  background:var(--accent); color:var(--bg); cursor:pointer; }}
.contact .note {{ margin:0; font-size:.85rem; }}
.contact .hp {{ display:none; }}
.src-title {{ scroll-margin-top:1rem; margin:1.8rem 0 .6rem; padding-top:1.4rem; border-top:2px solid var(--line); font-size:1.1rem; color:var(--fg); }}
.sources {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(15rem, 1fr)); gap:.4rem 2rem; }}
.src-group h3 {{ margin:.6rem 0 .3rem; font-size:.8rem; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }}
.src-group ul {{ margin:0; padding-left:1.1rem; }}
.src-group li {{ margin:.15rem 0; }}
.search {{ display:flex; align-items:center; gap:.5rem; max-width:40rem; margin:1.2rem 0 0; padding:0 .4rem 0 .8rem;
  border:1px solid var(--line); border-radius:10px; background:var(--chip); }}
.search:focus-within {{ outline:2px solid var(--accent); outline-offset:1px; }}
.search svg {{ width:20px; height:20px; flex:none; color:var(--muted); }}
.search input {{ flex:1; min-width:0; font:inherit; font-size:1rem; min-height:44px; padding:.5rem 0; border:0; background:transparent; color:var(--fg); outline:none; }}
.search input::-webkit-search-cancel-button {{ display:none; }}
.search button {{ font:inherit; font-size:1.3rem; line-height:1; min-width:44px; min-height:44px; border:0; background:transparent; color:var(--muted); cursor:pointer; }}
.search button[hidden] {{ display:none; }}
.found {{ margin:.5rem 0 0; color:var(--muted); font-size:.95rem; }}
.found[hidden] {{ display:none; }}
.empty {{ color:var(--muted); padding:2rem 0; grid-column:1 / -1; }}
.empty[hidden] {{ display:none; }}
#gore {{ position:fixed; right:1rem; bottom:calc(1rem + env(safe-area-inset-bottom)); z-index:20; width:52px; height:52px;
  border-radius:50%; border:1px solid var(--line); background:var(--accent); color:var(--bg); font-size:1.6rem; line-height:1;
  box-shadow:0 2px 8px rgba(0,0,0,.25); cursor:pointer; }}
#gore[hidden] {{ display:none; }}
@media (min-width: 1000px) {{ #gore {{ display:none; }} }}
.more {{ grid-column:1 / -1; text-align:center; margin:1.2rem 0 2rem; }}
.more[hidden] {{ display:none; }}
.more-count {{ color:var(--muted); margin:0 0 .6rem; font-size:.95rem; }}
#more {{ font:inherit; font-weight:600; font-size:1.05rem; padding:.8rem 1.6rem; min-height:48px; border-radius:999px; border:2px solid var(--accent); background:var(--bg); color:var(--accent); cursor:pointer; }}
#more:hover {{ background:var(--accent); color:#fff; }}
</style>
</head>
<body>
<div class="wrap">
<header>
<div>
<h1>{SITE_TITLE}</h1>
<p><span class="sub-l">{SITE_SUBTITLE}</span><span class="sub-s" aria-hidden="true">Za gluhe, nagluhe, gluhoslijepe i obitelji</span></p>
</div>
<div class="tools">
<button type="button" id="push" hidden aria-pressed="false">
<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0"/></svg>
<span id="push-label">Obavijesti</span></button>
<button type="button" id="theme" aria-label="Promijeni temu">
<svg class="i-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>
<svg class="i-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
<span id="theme-label">Tamno</span></button>
<span class="size" role="group" aria-label="Veličina slova">
<button type="button" id="font-down" aria-label="Manja slova" title="Manja slova">A−</button>
<button type="button" id="font-up" aria-label="Veća slova" title="Veća slova"><span style="font-size:1.25em">A+</span></button>
</span>
<button type="button" id="install" hidden>
<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12M7 10l5 5 5-5M5 21h14"/></svg>Dodaj na početni zaslon</button>
</div>
<div class="ios-hint" id="ios-hint" role="region" aria-label="Kako dodati na početni zaslon" hidden>
<p class="ih-t"><b>Kako dodati na početni zaslon</b></p>
<button type="button" id="ih-play" aria-expanded="false" aria-controls="ih-anim"><svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg><span>Pogledaj kako - animacija</span></button>
<div id="ih-anim" hidden>
<svg class="phone" viewBox="0 0 200 410" role="img" aria-label="Animacija: Dijeli, Dodaj na početni zaslon, Dodaj">
<defs><clipPath id="ih-sheetclip"><rect x="8" y="110" width="184" height="292" rx="14"/></clipPath><clipPath id="scr"><rect x="8" y="8" width="184" height="394" rx="26"/></clipPath>
<linearGradient id="wall" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#5b7fd6"/><stop offset="1" stop-color="#c76bb0"/></linearGradient></defs>
<rect x="0" y="0" width="200" height="410" rx="32" fill="#1c1c1e"/>
<g clip-path="url(#scr)">
 <!-- Safari -->
 <g id="a-page"><rect x="8" y="8" width="184" height="394" fill="#fbfaf7"/>
  <rect x="8" y="8" width="184" height="30" fill="#f2f2f2"/>
  <rect x="18" y="44" width="164" height="34" rx="6" fill="#0b5c8a"/><text x="100" y="66" text-anchor="middle" font-size="13" font-weight="700" fill="#fff" font-family="system-ui,sans-serif">Sluh novosti</text>
  <rect x="18" y="88" width="164" height="44" rx="6" fill="#eef3f6"/><rect x="18" y="140" width="164" height="54" rx="6" fill="#eef3f6"/><rect x="18" y="202" width="164" height="54" rx="6" fill="#eef3f6"/><rect x="18" y="264" width="164" height="54" rx="6" fill="#eef3f6"/>
  <g><rect x="8" y="330" width="184" height="72" fill="#f2f2f2"/>
   <rect x="22" y="338" width="156" height="22" rx="11" fill="#e3e3e8"/><text x="100" y="353" text-anchor="middle" font-size="9" fill="#555" font-family="system-ui,sans-serif">shoxi-labs.github.io</text>
   <g fill="none" stroke="#0a7aff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
    <path d="M34 372l-6 6 6 6"/><path d="M62 372l6 6-6 6"/>
    <g transform="translate(91 367)"><path d="M9 11V0M5.5 3.5L9 0l3.5 3.5"/><path d="M5 6H3v12h12V6h-2"/></g>
    <path d="M128 372h12v14h-12z"/><rect x="156" y="371" width="12" height="12" rx="2"/></g></g>
 </g>
 <!-- Dijeli -->
 <g id="a-sheet"><rect x="8" y="8" width="184" height="394" fill="#000" opacity=".25"/>
  <g id="a-sheet-in"><rect x="8" y="110" width="184" height="310" rx="14" fill="#f2f2f7"/>
   <g clip-path="url(#ih-sheetclip)"><g id="a-list">
    <image href="icons/icon-192.png" x="18" y="122" width="26" height="26"/><text x="52" y="139" font-size="10" font-weight="700" fill="#111" font-family="system-ui,sans-serif">Sluh novosti</text>
    <g fill="#ccd"><circle cx="34" cy="178" r="14" fill="#34c759"/><circle cx="76" cy="178" r="14" fill="#0a84ff"/><circle cx="118" cy="178" r="14" fill="#ff9f0a"/><circle cx="160" cy="178" r="14" fill="#8e8e93"/></g>
    <g font-family="system-ui,sans-serif" font-size="10" fill="#111">
     <rect x="16" y="206" width="168" height="168" rx="10" fill="#fff"/>
     <text x="26" y="226">Kopiraj</text><line x1="26" y1="234" x2="184" y2="234" stroke="#e5e5ea"/>
     <text x="26" y="254">Dodaj u popis za čitanje</text><line x1="26" y1="262" x2="184" y2="262" stroke="#e5e5ea"/>
     <text x="26" y="282">Dodaj u Favorite</text><line x1="26" y1="290" x2="184" y2="290" stroke="#e5e5ea"/>
     <text x="26" y="310">Pronađi na stranici</text><line x1="26" y1="318" x2="184" y2="318" stroke="#e5e5ea"/>
     <rect id="a-row" x="16" y="319" width="168" height="27" fill="#fff4cc" opacity="0"/>
     <text x="26" y="337" font-weight="700">Dodaj na početni zaslon</text>
     <rect x="166" y="327" width="12" height="12" rx="3" fill="none" stroke="#111" stroke-width="1.4"/><path d="M172 330v6M169 333h6" stroke="#111" stroke-width="1.4"/>
     <line x1="26" y1="346" x2="184" y2="346" stroke="#e5e5ea"/>
     <text x="26" y="366">Označi</text></g>
   </g></g></g></g>
 <!-- Dodaj -->
 <g id="a-add"><rect x="8" y="8" width="184" height="394" fill="#f2f2f7"/>
  <g font-family="system-ui,sans-serif" font-size="10"><text x="18" y="50" fill="#0a7aff">Odustani</text>
   
   <rect id="a-addbtn" x="152" y="38" width="34" height="18" rx="9" fill="#fff4cc" opacity="0"/><text x="182" y="50" text-anchor="end" font-weight="700" fill="#0a7aff">Dodaj</text>
   <rect x="16" y="70" width="168" height="64" rx="10" fill="#fff"/><image href="icons/icon-192.png" x="26" y="80" width="44" height="44"/>
   <text x="80" y="98" fill="#111" font-size="11">Sluh novosti</text><line x1="80" y1="104" x2="176" y2="104" stroke="#e5e5ea"/>
   <text x="80" y="118" fill="#8e8e93" font-size="8">shoxi-labs.github.io</text></g></g>
 <!-- Početni zaslon -->
 <g id="a-home"><rect x="8" y="8" width="184" height="394" fill="url(#wall)"/>
  <g id="a-grid"></g>
  <g id="a-new"><image href="icons/icon-192.png" x="-17" y="-17" width="34" height="34"/></g>
  <text id="a-newlbl" font-size="7" fill="#fff" text-anchor="middle" font-family="system-ui,sans-serif">Sluh novosti</text></g>
 <!-- prst -->
 <g id="a-tap"><circle r="11" fill="#fff" fill-opacity=".55" stroke="#333" stroke-width="2"/><circle id="a-ring" r="11" fill="none" stroke="#fff" stroke-width="3" opacity="0"/></g>
</g>
</svg>
<div class="ih-ctl"><button type="button" id="ih-prev">‹ Korak</button><button type="button" id="ih-pause">Pauza</button><button type="button" id="ih-next">Korak ›</button></div>
</div>
<ol id="ih-safari">
<li>Dodirnite <b>Dijeli</b> <svg viewBox="0 0 24 24" width="17" height="17" style="vertical-align:-3px" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 15V3M8 7l4-4 4 4"/><path d="M6 11H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-1"/></svg> - u Safariju je na dnu ekrana. Ako ga ne vidite, prvo dodirnite <b>⋯</b> (tri točke).</li>
<li>Pomaknite popis prema dolje i odaberite <b>Dodaj na početni zaslon</b>.</li>
<li>Dodirnite <b>Dodaj</b>. Ikona Sluh novosti pojavi se na početnom zaslonu.</li>
</ol>
<ol id="ih-chrome" hidden>
<li>Dodirnite <b>Dijeli</b> <svg viewBox="0 0 24 24" width="17" height="17" style="vertical-align:-3px" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 15V3M8 7l4-4 4 4"/><path d="M6 11H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-1"/></svg> gore desno, u adresnoj traci.</li>
<li>Odaberite <b>Dodaj na početni zaslon</b> (ako ga nema, prvo <b>Više</b>).</li>
<li>Dodirnite <b>Dodaj</b>.</li>
</ol>
<p id="ih-inapp" hidden>Stranica je otvorena unutar druge aplikacije (npr. Facebooka), a odande se ne može dodati na početni zaslon.
Dodirnite <b>⋯</b> gore ili dolje desno i odaberite <b>Otvori u Safariju</b> (ili <b>Otvori u pregledniku</b>), pa ponovno dodirnite <b>Dodaj na početni zaslon</b>.</p>
<p class="ih-more">Ako ste stranicu otvorili iz poruke (WhatsApp, Viber…) i ne vidite <b>Dodaj na početni zaslon</b>, otvorite je u Safariju: dodirnite ikonu kompasa ili <b>Otvori u Safariju</b>.</p>
<button type="button" id="ih-close">U redu</button>
</div>
</header>
<section class="intro" id="intro" aria-label="O portalu">
<button type="button" class="intro-x" id="intro-x" aria-label="Sakrij uvod" title="Sakrij uvod">✕</button>
<p><b>Vijesti s drugih stranica, na jednom mjestu</b> - samo o sluhu: o gluhima, nagluhima i gluhoslijepima, o znakovnom jeziku i slušnim pomagalima. Cijeli tekst je uvijek na stranici izvora.
<b>Ima i videa:</b> pratimo YouTube kanale udruga, mnogi su na znakovnom jeziku. Prepoznaju se po oznaci <b>▶ Video</b>.
Vijesti iz {AGE_TEXT}, najnovije prve; osvježava se svaki sat.</p>
<details>
<summary><span aria-hidden="true">ℹ️</span> Kako portal radi</summary>
<ul>
<li><b>Izvori:</b> vijesti se skupljaju automatski sa stranica i YouTube kanala udruga, institucija i medija. Od izvora koji pišu i o drugim temama uzimamo samo vijesti o sluhu.
Prikazuju se samo naslov i kratak sažetak; cijeli tekst je na stranici izvora. <a href="#izvori">Popis svih izvora&nbsp;↓</a></li>
<li><b>Inkluzivni dodatak:</b> vijesti o inkluzivnom dodatku (izmjene, povećanja, isplate) pojavljuju se među ostalim vijestima, u kategorijama Prava i institucije i Mediji. Od Grada Zagreba prenosimo i vijesti o gradskoj naknadi korisnicima doplatka za pomoć i njegu i osobne invalidnine.</li>
<li><b>Iskaznice i parkirališna karta:</b> prenosimo i vijesti o <a href="https://mosi.akd.hr/hr/eu-iskaznica" rel="noopener">Europskoj</a> i <a href="https://mosi.akd.hr/hr/nacionalna-iskaznica" rel="noopener">Nacionalnoj iskaznici za osobe s invaliditetom</a>, <a href="https://mosi.akd.hr/hr/parkiralisna-karta" rel="noopener">Europskoj parkirališnoj karti</a> i pogodnostima za osobe s invaliditetom (npr. cestarine), u kategoriji Prava i institucije.</li>
<li><b>Starost vijesti:</b> udruge koje rijetko objavljuju mogu imati i najnoviju vijest staru nekoliko mjeseci.</li>
<li><b>Što portal ne može pratiti:</b> objave na Facebooku i Instagramu, poruke u WhatsApp i Viber grupama, e-mail novosti
i stranice bez popisa objava (RSS). Facebook ne dopušta automatsko preuzimanje objava, ni s javnih stranica udruga.
Ako vaša udruga objavljuje samo na Facebooku, objavite vijesti i na web stranici (može i besplatnoj, npr. WordPress.com ili Blogger)
i <a href="#kontakt">javite nam adresu</a>, pa ćemo je dodati. <a href="#rss-upute">Upute kako se uključiti&nbsp;↓</a></li>
<li><b>Obavijesti:</b> dodirnite <b>Obavijesti</b> i dopustite ih u pregledniku. Na iPhoneu i iPadu obavijesti rade samo kad stranicu prvo dodate na početni zaslon (<b>Dijeli</b> → <b>Dodaj na početni zaslon</b>) i otvorite je s te ikone.</li>
<li><b>Podijeli:</b> ikona <svg viewBox="0 0 24 24" width="15" height="15" style="vertical-align:-2px" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-label="Podijeli" role="img"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="M8.6 13.5l6.8 4M15.4 6.5l-6.8 4"/></svg> desno uz datum svake vijesti šalje naslov i poveznicu na članak (WhatsApp, Viber, e-mail…). Na računalu se poveznica kopira.</li>
<li><b>Prijevod:</b> vijesti na stranom jeziku (engleski, slovenski) odmah su prevedene na hrvatski - naslov i sažetak, uz oznaku <b><span aria-hidden="true">🌐</span> Strojni prijevod</b>. Tipka <b>Prikaži izvornik</b> vraća izvorni tekst, a <b>Prevedi na hrvatski</b> opet prijevod. Iznad popisa možete sve strane vijesti odjednom prebaciti u izvornik (<b>Prikaži sve izvornike</b>) - izbor se pamti. <b>Cijeli članak na hrvatskom</b> otvara cijeli tekst u Google Prevoditelju. Kod YouTube videa prevode se samo naslov i opis, ne i sam video. Traženje nalazi i riječi iz prijevoda.</li>
<li>Ako želite da vaš izvor dodamo ili uklonimo, <a href="#kontakt">javite se</a>.</li>
<li><b>Tko izrađuje portal:</b> Sluh novosti izrađuje i održava <a href="https://shoxi-labs.github.io/">Shoxi Labs</a> iz Hrvatske. Portal je neovisan: nije službena stranica nijedne udruge, saveza ni ustanove. Nema oglasa. Vijesti pišu izvori, a portal ih samo skuplja.</li>
</ul>
</details>
</section>
<button type="button" class="intro-open" id="intro-open" aria-controls="intro"><span aria-hidden="true">ℹ️</span> O portalu <span aria-hidden="true">▾</span></button>
<script>
/* Mobitel: uvod je zadano zatvoren; ako ga netko otvori, to se pamti samo u pregledniku (localStorage). */
(function () {{
  var r = document.documentElement, x = document.getElementById('intro-x'), o = document.getElementById('intro-open');
  var otv = false; try {{ otv = localStorage.getItem('uvod') === 'otvoren'; }} catch (e) {{}}
  if (!otv) r.classList.add('intro-off');
  x.addEventListener('click', function () {{ r.classList.add('intro-off'); try {{ localStorage.setItem('uvod', 'skriven'); }} catch (e) {{}} o.focus(); }});
  o.addEventListener('click', function () {{ r.classList.remove('intro-off'); try {{ localStorage.setItem('uvod', 'otvoren'); }} catch (e) {{}} x.focus(); }});
}})();
</script>
<p class="ios-hint" id="push-msg" hidden></p>
<div class="search" role="search">
<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
<input type="search" id="q" placeholder="Traži vijesti, npr. gluhi" aria-label="Traži vijesti" autocomplete="off" enterkeyhint="search">
<button type="button" id="q-clear" aria-label="Obriši traženje" hidden>×</button>
</div>
<p class="found" id="found" role="status" aria-live="polite" hidden></p>
<div class="layout">
<aside><h2>Kategorije</h2><nav aria-label="Kategorije">{chips}</nav>
<div class="linkrow">
<a class="to-sources" href="#izvori">Izvori <span aria-hidden="true">↓</span></a>
<a class="to-sources" href="karta-vijesti.html">Karta vijesti <span class="ar" aria-hidden="true">→</span></a>
<a class="to-sources" href="brojke.html">Brojke <span class="ar" aria-hidden="true">→</span></a>
<a class="to-sources" href="karta.html" aria-label="Karta udruga HSGN-a"><span class="lg">Karta udruga HSGN-a</span><span class="sm" aria-hidden="true">Udruge HSGN</span> <span class="ar" aria-hidden="true">→</span></a>
</div></aside>
<main>
<div class="topbar">
<div id="srcbar" hidden><label for="src-sel">Izvor</label><select id="src-sel"></select><small id="src-info"></small></div>
<p class="trbar" id="trbar" hidden><span id="trbar-t">🌐 Strane vijesti su strojno prevedene</span> <button type="button" id="trbar-b">Prikaži sve izvornike</button></p>
</div>
{"".join(rows).replace(chr(8211), "-")}<p class="empty" id="empty"{"" if not rows else " hidden"}>U ovoj kategoriji još nema vijesti.</p><div class="more" id="more-box" hidden><p class="more-count" id="more-count"></p><button type="button" id="more">Pogledaj više vijesti</button></div>
</main>
</div>
<footer>
<p>Vijesti se skupljaju automatski iz javnih izvora. Prikazuju se samo naslov i kratak sažetak; cijeli tekst je na stranici izvora.
Ako želite da vaš izvor uklonimo ili dodamo, <a href="#kontakt">javite se</a>.</p>
<p><b>Mediji:</b> novinski portali objavljuju RSS samo za svoje najnovije članke (zadnjih nekoliko sati do dan-dva), pa se ovdje pojavljuju
članci o sluhu objavljeni otkad ih pratimo. Takvi članci izlaze rijetko, pa ova kategorija raste polako.
S nekih portala (Telegram, ICV, DubrovnikNet) uzimamo i rezultate njihove tražilice, pa se vide i stariji članci.</p>
<h2 class="src-title" id="izvori">Izvori</h2>
<div class="sources">{src_list}</div>
<details class="contact-box guide" id="rss-upute">
<summary><h2>📡 Za udruge i sve zainteresirane: kako da vaše vijesti budu ovdje</h2></summary>
<p>Portal vijesti preuzima automatski, preko <b>RSS-a</b>: to je popis najnovijih objava koji vaša web stranica sama izrađuje.
Ništa ne morate slati - kad objavite vijest na svojoj stranici, ovdje se pojavi za najviše 2 sata.</p>
<ol>
<li><b>Objavljujte vijesti na svojoj web stranici</b> (ne samo na Facebooku), u dijelu Novosti, Vijesti ili Blog.</li>
<li><b>Provjerite imate li RSS.</b> Većina sustava za web stranice ga ima sama od sebe:
<ul>
<li><b>WordPress</b> (i WordPress.com): adresa stranice + <code>/feed/</code>, npr. <code>https://vasaudruga.hr/feed/</code></li>
<li><b>Blogger</b>: adresa + <code>/feeds/posts/default</code></li>
<li><b>Wix</b>: ako imate Wix Blog, adresa + <code>/blog-feed.xml</code></li>
<li><b>Squarespace</b>: adresa stranice s vijestima + <code>?format=rss</code></li>
<li><b>Joomla</b>: adresa stranice s vijestima + <code>?format=feed&amp;type=rss</code></li>
<li><b>Drupal</b>: adresa + <code>/rss.xml</code></li>
</ul>
Ako se na toj adresi otvori tekst s naslovima vaših vijesti (često izgleda „tehnički”), RSS radi.</li>
<li><b>Javite nam adresu stranice</b> preko obrasca ispod. Ako RSS ne radi ili ne znate koji sustav imate, svejedno nam javite - pogledat ćemo i stranicu bez RSS-a.</li>
</ol>
<p class="note">Nemate web stranicu? Besplatno je možete otvoriti, npr. na WordPress.com ili Bloggeru - obje imaju RSS.
Ako vaša stranica piše i o drugim temama, prenosimo samo vijesti o sluhu i gluhoći. Prikazujemo samo naslov i kratak sažetak s poveznicom na vašu stranicu, pa posjetitelji čitaju cijelu vijest kod vas.</p>
</details>
<section class="contact-box" id="kontakt" aria-labelledby="kontakt-naslov">
<h2 id="kontakt-naslov">✉️ Javite se</h2>
<p>Želite li da vaš izvor dodamo ili uklonimo, ili ste uočili grešku? Napišite nam.</p>
<p>Radije pišete e-mailom? <a href="mailto:shoxilabs.dev@gmail.com?subject=Sluh%20novosti">shoxilabs.dev@gmail.com</a></p>
<form class="contact" action="https://api.web3forms.com/submit" method="POST">
<input type="hidden" name="access_key" value="{WEB3FORMS_KEY}">
<input type="hidden" name="subject" value="Sluh novosti - poruka s portala">
<input type="hidden" name="from_name" value="Sluh novosti">
<input type="hidden" name="redirect" value="{SITE_URL}hvala.html">
<input type="checkbox" name="botcheck" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">
<label>Ime ili udruga <input name="name" required maxlength="120" autocomplete="name"></label>
<label>Vaš e-mail (da vam možemo odgovoriti) <input type="email" name="email" required maxlength="200" autocomplete="email"></label>
<label>Poruka <textarea name="message" required rows="5" maxlength="4000" placeholder="npr. adresa stranice vaše udruge"></textarea></label>
<button type="submit">Pošalji</button>
<p class="note">Poruku dostavlja usluga Web3Forms. Ime, e-mail i poruku koristimo samo da vam odgovorimo.</p>
</form>
</section>
<p>Zadnje osvježavanje: {updated} · <a href="feed.xml">RSS</a> · Ova stranica nema kolačića i ne prati vas; broji se samo broj posjeta, bez podataka o posjetiteljima.
Za obavijesti se pamti samo adresa za dostavu koju daje vaš preglednik (bez imena i e-maila); isključivanjem se briše.
Prijevodi naslova i sažetaka pripremaju se unaprijed (DeepL), pa vaš preglednik pri prevođenju ništa ne šalje; „Cijeli članak na hrvatskom” otvara Google Prevoditelj, i to samo kad ga sami kliknete.</p>
<p>Izrađuje <a href="https://shoxi-labs.github.io/">Shoxi Labs</a> · © {datetime.now(timezone.utc).year}</p>
</footer>
</div>
<script>
(function () {{
  /* Svijetlo / tamno */
  var root = document.documentElement, themeBtn = document.getElementById('theme'), label = document.getElementById('theme-label');
  var dark = function () {{
    var t = root.getAttribute('data-theme');
    return t ? t === 'dark' : window.matchMedia('(prefers-color-scheme: dark)').matches;
  }};
  var showTheme = function () {{
    var d = dark();
    label.textContent = d ? 'Svijetlo' : 'Tamno';
    themeBtn.querySelector('.i-sun').style.display = d ? '' : 'none';
    themeBtn.querySelector('.i-moon').style.display = d ? 'none' : '';
    themeBtn.setAttribute('aria-label', d ? 'Uključi svijetlu temu' : 'Uključi tamnu temu');
  }};
  themeBtn.addEventListener('click', function () {{
    var t = dark() ? 'light' : 'dark';
    root.setAttribute('data-theme', t);
    try {{ localStorage.setItem('tema', t); }} catch (e) {{}}
    showTheme();
  }});
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', showTheme);

  /* Veličina slova: 87,5 % do 150 % */
  var SIZES = [87.5, 100, 112.5, 125, 137.5, 150];
  var fDown = document.getElementById('font-down'), fUp = document.getElementById('font-up');
  var cur = function () {{ var z = parseFloat(root.style.fontSize); return isNaN(z) ? 100 : z; }};
  var showSize = function () {{ fDown.disabled = cur() <= SIZES[0]; fUp.disabled = cur() >= SIZES[SIZES.length - 1]; }};
  var setSize = function (dir) {{
    var z = cur(), i = 0;
    for (var k = 1; k < SIZES.length; k++) if (Math.abs(SIZES[k] - z) < Math.abs(SIZES[i] - z)) i = k;
    var n = SIZES[Math.max(0, Math.min(SIZES.length - 1, i + dir))];
    root.style.fontSize = n === 100 ? '' : n + '%';
    try {{ if (n === 100) localStorage.removeItem('slova'); else localStorage.setItem('slova', String(n)); }} catch (e) {{}}
    showSize();
  }};
  fDown.addEventListener('click', function () {{ setSize(-1); }});
  fUp.addEventListener('click', function () {{ setSize(1); }});
  showSize();
  showTheme();

  /* Instalacija (PWA) */
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js');
  var standalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone;
  var installBtn = document.getElementById('install'), deferred = null;
  window.addEventListener('beforeinstallprompt', function (ev) {{
    ev.preventDefault(); deferred = ev; installBtn.hidden = false;
  }});
  installBtn.addEventListener('click', function () {{
    if (deferred) {{ deferred.prompt(); deferred.userChoice.then(function () {{ deferred = null; installBtn.hidden = true; }}); }}
    else {{
      var ua = navigator.userAgent, hint = document.getElementById('ios-hint');
      var inApp = /FBAN|FBAV|FB_IAB|Instagram|Messenger|LinkedInApp|Line[/]/.test(ua), other = /CriOS|FxiOS|EdgiOS/.test(ua);
      document.getElementById('ih-inapp').hidden = !inApp;
      document.getElementById('ih-safari').hidden = inApp || other;
      document.getElementById('ih-chrome').hidden = inApp || !other;
      document.getElementById('ih-play').hidden = inApp || other; if ((inApp || other) && window.ihAnimReset) ihAnimReset();
      hint.hidden = false; hint.scrollIntoView({{ block: 'nearest', behavior: 'smooth' }});
    }}
  }});
  document.getElementById('ih-close').addEventListener('click', function () {{ if (window.ihAnimReset) ihAnimReset(); document.getElementById('ios-hint').hidden = true; }});
(function () {{
  var play = document.getElementById('ih-play'), box = document.getElementById('ih-anim');
  if (!play || !box) return;
  var $ = function (id) {{ return document.getElementById(id); }};
  var steps = document.querySelectorAll('#ih-safari li');
  var page = $('a-page'), sheet = $('a-sheet'), sheetIn = $('a-sheet-in'), list = $('a-list'), row = $('a-row'),
      add = $('a-add'), addBtn = $('a-addbtn'), home = $('a-home'), nw = $('a-new'), lbl = $('a-newlbl'), tap = $('a-tap'), ring = $('a-ring');
  /* ikone na početnom zaslonu */
  var cols = ['#ff9f0a','#34c759','#0a84ff','#ff375f','#5e5ce6','#64d2ff','#ffd60a','#30d158','#bf5af2','#ff453a','#8e8e93'], g = '';
  for (var i = 0; i < 12; i++) {{ if (i === 11) continue;
    var x = 22 + (i % 4) * 42, y = 40 + Math.floor(i / 4) * 54;
    g += '<rect x="' + x + '" y="' + y + '" width="34" height="34" rx="8" fill="' + cols[i] + '"/>'; }}
  $('a-grid').innerHTML = g;
  var NX = 22 + 3 * 42 + 17, NY = 40 + 2 * 54 + 17; lbl.setAttribute('x', NX); lbl.setAttribute('y', NY + 27);
  var T = 13, START = [0, 3.2, 8], t = 0, last = 0, running = false, plays = 0, raf = 0;
  /* put prsta: [vrijeme, x, y, dodir] */
  var path = [[0,150,250],[1.4,100,375,1],[2.6,100,375],[3.6,140,300],[5.6,110,273,1],[7,110,273],[8.4,140,140],[9.6,170,47,1],[10.8,170,47]];
  function lerp(a, b, k) {{ return a + (b - a) * k; }}
  function ease(k) {{ return k < 0 ? 0 : k > 1 ? 1 : k * k * (3 - 2 * k); }}
  function finger(t) {{
    for (var i = 0; i < path.length - 1; i++) if (t < path[i + 1][0]) {{
      var a = path[i], b = path[i + 1], k = ease((t - a[0]) / (b[0] - a[0]));
      return [lerp(a[1], b[1], k), lerp(a[2], b[2], k)];
    }} var z = path[path.length - 1]; return [z[1], z[2]];
  }}
  function tapAt(t) {{ var r = 0; path.forEach(function (p) {{ if (p[3] && t >= p[0] && t < p[0] + .6) r = (t - p[0]) / .6; }}); return r; }}
  function show(el, on) {{ el.style.display = on ? '' : 'none'; }}
  function draw(t) {{
    var s = t < START[1] ? 0 : t < START[2] ? 1 : 2;
    steps.forEach(function (li, i) {{ li.classList.toggle('now', i === s); }});
    show(page, t < 8.2); show(sheet, t >= 2.1 && t < 8.2); show(add, t >= 7.8 && t < 10.4); show(home, t >= 10.2);
    sheetIn.setAttribute('transform', 'translate(0 ' + (1 - ease((t - 2.1) / .7)) * 300 + ')');
    list.setAttribute('transform', 'translate(0 ' + (-60 * ease((t - 3.4) / 1.2)) + ')');
    row.setAttribute('opacity', t >= 5.6 && t < 8 ? 1 : 0);
    addBtn.setAttribute('opacity', t >= 9.6 && t < 10.4 ? 1 : 0);
    var k = ease((t - 10.6) / .5), sc = .2 + .8 * k + .15 * Math.sin(Math.PI * k);
    nw.setAttribute('transform', 'translate(' + NX + ' ' + NY + ') scale(' + (t < 10.6 ? 0 : sc) + ')'); lbl.setAttribute('opacity', k);
    var f = finger(t), r = tapAt(t); tap.setAttribute('transform', 'translate(' + f[0] + ' ' + f[1] + ')');
    tap.setAttribute('opacity', t >= 10.3 ? 0 : 1); ring.setAttribute('r', 11 + 14 * r); ring.setAttribute('opacity', r ? 1 - r : 0);
  }}
  function frame(now) {{
    if (!running) return;
    t += Math.min(.1, (now - last) / 1000); last = now;
    if (t >= T) {{ plays++; if (plays >= 2) {{ t = T - .01; draw(t); stop(); return; }} t = 0; }}
    draw(t); raf = requestAnimationFrame(frame);
  }}
  function start() {{ running = true; last = performance.now(); $('ih-pause').textContent = 'Pauza'; raf = requestAnimationFrame(frame); }}
  function stop() {{ running = false; cancelAnimationFrame(raf); $('ih-pause').textContent = t >= T - .1 ? 'Ponovi' : 'Nastavi'; }}
  var still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  /* bez animacija: svaki korak kao mirna slika */
  var STILL = [1.5, 5.7, 9.7, 12.9];
  function jump(dir) {{
    var s = still ? STILL.indexOf(STILL.reduce(function (a, b) {{ return Math.abs(b - t) < Math.abs(a - t) ? b : a; }})) : (t < START[1] ? 0 : t < START[2] ? 1 : t < 10.4 ? 2 : 3);
    s = Math.max(0, Math.min(3, s + dir));
    t = still ? STILL[s] : (s === 3 ? 10.4 : START[s]); plays = 0; draw(t);
    if (!still && running) last = performance.now();
  }}
  window.ihAnimReset = function () {{ if (!box.hidden) play.click(); }};
  play.addEventListener('click', function () {{
    var open = box.hidden; box.hidden = !open; play.setAttribute('aria-expanded', open);
    play.querySelector('span').textContent = open ? 'Sakrij animaciju' : 'Pogledaj kako - animacija';
    play.querySelector('path').setAttribute('d', open ? 'M6.4 5 5 6.4 10.6 12 5 17.6 6.4 19 12 13.4 17.6 19 19 17.6 13.4 12 19 6.4 17.6 5 12 10.6z' : 'M8 5v14l11-7z');
    if (open) {{ t = still ? STILL[0] : 0; plays = 0; draw(t); if (!still) start(); else $('ih-pause').hidden = true; }}
    else {{ stop(); steps.forEach(function (li) {{ li.classList.remove('now'); }}); }}
  }});
  $('ih-pause').addEventListener('click', function () {{ if (running) stop(); else {{ if (t >= T - .1) {{ t = 0; plays = 0; }} start(); }} }});
  $('ih-prev').addEventListener('click', function () {{ jump(-1); }});
  $('ih-next').addEventListener('click', function () {{ jump(1); }});
}})();
  window.addEventListener('appinstalled', function () {{ installBtn.hidden = true; }});
  /* iPad se od iPadOS 13 predstavlja kao Mac - prepozna se po dodiru */
  var appleMobile = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (!standalone && appleMobile) installBtn.hidden = false;

  /* Obavijesti (Web Push) - bez e-maila i prijave: preglednik pita "Dopusti obavijesti?" */
  var PUSH_URL = {json.dumps(PUSH_WORKER_URL)};
  var pushBtn = document.getElementById('push'), pushLabel = document.getElementById('push-label'), pushMsg = document.getElementById('push-msg');
  var say = function (t) {{ pushMsg.textContent = t; pushMsg.hidden = !t; }};
  var keyBytes = function (b64) {{
    var s = (b64 + '===='.slice(b64.length % 4)).replace(/-/g, '+').replace(/_/g, '/'), raw = atob(s), out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }};
  var setPush = function (on) {{
    pushBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
    pushLabel.textContent = on ? 'Obavijesti uključene' : 'Obavijesti';
  }};
  var post = function (path, sub) {{
    return fetch(PUSH_URL + path, {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: JSON.stringify({{ endpoint: sub.endpoint }}) }});
  }};
  var isIOS = appleMobile;
  if (PUSH_URL && 'serviceWorker' in navigator && (('PushManager' in window) || isIOS)) {{
    pushBtn.hidden = false;
    if ('PushManager' in window) navigator.serviceWorker.ready.then(function (reg) {{
      return reg.pushManager.getSubscription();
    }}).then(function (sub) {{ setPush(!!sub); }});
    pushBtn.addEventListener('click', function () {{
      say('');
      if (!('PushManager' in window)) {{
        say(isIOS && !standalone ? 'Na iPhoneu obavijesti rade kad stranicu dodate na početni zaslon (Dijeli → Dodaj na početni zaslon) i otvorite je odande.'
                                : 'Ovaj preglednik ne podržava obavijesti.');
        return;
      }}
      navigator.serviceWorker.ready.then(function (reg) {{
        return reg.pushManager.getSubscription().then(function (sub) {{
          if (sub) {{ // isključi
            return post('/unsubscribe', sub).catch(function () {{}}).then(function () {{ return sub.unsubscribe(); }})
              .then(function () {{ setPush(false); say('Obavijesti su isključene.'); }});
          }}
          return Notification.requestPermission().then(function (perm) {{
            if (perm !== 'granted') {{ say('Obavijesti nisu dopuštene. Možete ih dopustiti u postavkama preglednika.'); return; }}
            return fetch(PUSH_URL + '/key').then(function (r) {{ return r.json(); }})
              .then(function (k) {{ return reg.pushManager.subscribe({{ userVisibleOnly: true, applicationServerKey: keyBytes(k.key) }}); }})
              .then(function (s) {{ return post('/subscribe', s).then(function (r) {{ if (!r.ok) throw new Error(); }}); }})
              .then(function () {{ setPush(true); say('Obavijesti su uključene. Javit ćemo vam kad stignu nove vijesti.'); }});
          }});
        }});
      }}).catch(function () {{ say('Uključivanje obavijesti nije uspjelo. Pokušajte ponovno kasnije.'); }});
    }});
  }}

  /* Poveznica na upute otvara skriveni dio */
  var openHash = function () {{ var el = location.hash && document.getElementById(location.hash.slice(1)); if (el && el.tagName === 'DETAILS') el.open = true; }};
  window.addEventListener('hashchange', openHash); openHash();
  document.querySelectorAll('a[href="#rss-upute"]').forEach(function (a) {{ a.addEventListener('click', function () {{ document.getElementById('rss-upute').open = true; }}); }});

  /* Filter i traženje */
  var buttons = document.querySelectorAll('nav button');
  var articles = document.querySelectorAll('article');
  var q = document.getElementById('q'), qClear = document.getElementById('q-clear'), found = document.getElementById('found');
  var emptyEl = document.getElementById('empty'), emptyText = emptyEl.textContent;
  /* Filter po izvoru: u svim kategorijama osim Hrvatske i Sve (padajući popis iznad vijesti) */
  var srcBar = document.getElementById('srcbar'), srcSel = document.getElementById('src-sel'), srcInfo = document.getElementById('src-info'), srcVal = '';
  /* mala slova i bez kvačica (č→c, đ→d...), da "cesto" nađe i "često" */
  var fold = function (t) {{ return t.toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').replace(/đ/g, 'd'); }};
  /* bez teksta poveznice "Prevedi na hrvatski", da traženje "hrvatski" ne nađe sve strane vijesti */
  var own = function (a) {{ var m = a.querySelector('.meta'), h = a.querySelector('h2'), x = a.querySelector('.ex');
    if (a.hasAttribute('data-or-t')) return (m ? m.textContent : '') + ' ' + a.getAttribute('data-or-t') + ' ' + a.getAttribute('data-or-e');
    return (m ? m.textContent : '') + ' ' + (h ? h.textContent : '') + ' ' + (x ? x.textContent : ''); }};
  var texts = Array.prototype.map.call(articles, function (a) {{ return fold(own(a)); }});
  /* hrvatski prijevod stranih vijesti - traženje "gluhi" nađe i "deaf" */
  var trTexts = Array.prototype.map.call(articles, function (a) {{ return fold((a.getAttribute('data-tr-t') || '') + ' ' + (a.getAttribute('data-tr-e') || '')); }});
  var active = document.querySelector('nav button[aria-pressed="true"]') || buttons[0];
  /* Pogledaj više: u kategoriji prvo 30 najnovijih (Hrvatska 40), svaki dodir još toliko; pretraga pokazuje sve */
  var moreBox = document.getElementById('more-box'), moreBtn = document.getElementById('more'), moreCount = document.getElementById('more-count');
  var stepFor = function (b) {{ return b.getAttribute('data-region') === 'hr' && !b.hasAttribute('data-video') ? 40 : 30; }};
  var limit = 0;
  var apply = function () {{
    var words = fold(q.value).split(/\\s+/).filter(Boolean), shown = 0, viaTr = false, extra = 0;
    if (!limit) limit = stepFor(active);
    var cat = active.getAttribute('data-cat'), region = active.getAttribute('data-region'), video = active.hasAttribute('data-video');
    var useSrc = !words.length && !srcBar.hidden && srcVal;
    buttons.forEach(function (x) {{ x.setAttribute('aria-pressed', !words.length && x === active ? 'true' : 'false'); }});
    articles.forEach(function (a, i) {{
      var inOwn = words.every(function (w) {{ return texts[i].indexOf(w) !== -1; }});
      var inTr = !inOwn && trTexts[i].length > 1 && words.every(function (w) {{ return (texts[i] + ' ' + trTexts[i]).indexOf(w) !== -1; }});
      if (words.length && inTr) viaTr = true;
      a.hidden = words.length
        ? !(inOwn || inTr)   /* traži u svim kategorijama */
        : (region ? (a.getAttribute('data-region') !== region || (video && !a.hasAttribute('data-video')))
                  : (!!cat && a.getAttribute('data-cat') !== cat));
      if (useSrc && !a.hidden && a.getAttribute('data-src') !== srcVal) a.hidden = true;
      if (!a.hidden) {{ shown++; if (!words.length && shown > limit) {{ a.hidden = true; extra++; }} }}
    }});
    if (window.trBar) window.trBar();
    qClear.hidden = !q.value;
    if (srcBar.dataset.ok) srcBar.hidden = !!words.length;
    found.hidden = !words.length;
    found.textContent = words.length ? (shown ? 'Pronađeno: ' + shown + ' (u svim kategorijama' + (viaTr ? ', i u prijevodima' : '') + ')' : '') : '';
    emptyEl.textContent = words.length ? 'Nema vijesti za "' + q.value.trim() + '".' : emptyText;
    emptyEl.hidden = shown > 0;
    moreBox.hidden = !extra;
    if (extra) {{ moreCount.textContent = 'Prikazano ' + (shown - extra) + ' od ' + shown + ' vijesti';
      moreBtn.textContent = 'Pogledaj više vijesti (još ' + Math.min(stepFor(active), extra) + ')'; }}
  }};
  var buildSrc = function () {{
    var region = active.getAttribute('data-region'), cat = active.getAttribute('data-cat');
    srcVal = ''; srcBar.hidden = true; delete srcBar.dataset.ok;
    if ((region === 'hr' && !active.hasAttribute('data-video')) || cat === '') return;
    var cnt = {{}}, tot = 0;
    articles.forEach(function (a) {{
      var inCat = region ? (a.getAttribute('data-region') === region && (!active.hasAttribute('data-video') || a.hasAttribute('data-video')))
                         : a.getAttribute('data-cat') === cat;
      if (inCat) {{ var s = a.getAttribute('data-src'); cnt[s] = (cnt[s] || 0) + 1; tot++; }}
    }});
    var list = Object.keys(cnt).sort(function (x, y) {{ return cnt[y] - cnt[x] || x.localeCompare(y, 'hr'); }});
    if (list.length < 2) return;
    srcSel.innerHTML = '';
    srcSel.add(new Option('Svi izvori (' + tot + ')', ''));
    list.forEach(function (s) {{ srcSel.add(new Option(s + ' (' + cnt[s] + ')', s)); }});
    srcInfo.textContent = list.length + ' izvora u kategoriji ' + active.querySelector('.t').textContent;
    srcBar.dataset.ok = '1'; srcBar.hidden = false;
  }};
  srcSel.addEventListener('change', function () {{ srcVal = srcSel.value; limit = 0; apply(); }});
  buttons.forEach(function (b) {{
    b.addEventListener('click', function () {{ active = b; q.value = ''; limit = 0; buildSrc(); apply(); }});
  }});
  q.addEventListener('input', apply);
  moreBtn.addEventListener('click', function () {{
    var vis = function () {{ return Array.prototype.filter.call(articles, function (x) {{ return !x.hidden; }}); }};
    var before = vis().length;
    limit += stepFor(active); apply();
    var next = vis()[before], l = next && next.querySelector('h2 a');
    if (l) l.focus({{ preventScroll: true }});
  }});
  q.addEventListener('keydown', function (ev) {{ if (ev.key === 'Escape') {{ q.value = ''; apply(); }} }});
  qClear.addEventListener('click', function () {{ q.value = ''; apply(); q.focus(); }});
  apply();  /* od početka samo prvih 30 (Hrvatska 40) */

  /* Strane vijesti prikazane su prevedene; tipka vrati izvornik, drugi dodir opet prijevod */
  var setTr = function (art, on) {{
    var b = art.querySelector('.trb'), h = art.querySelector('h2 a'), x = art.querySelector('.ex'), full = art.querySelector('.trfull');
    if (!b || !h) return;
    h.textContent = art.getAttribute(on ? 'data-tr-t' : 'data-or-t');
    if (x) x.textContent = art.getAttribute(on ? 'data-tr-e' : 'data-or-e');
    var note = art.querySelector('.trnote');
    if (on && !note) {{ note = document.createElement('span'); note.className = 'trnote';
      note.textContent = '🌐 Strojni prijevod ' + art.getAttribute('data-tr-l'); h.parentNode.insertAdjacentElement('afterend', note); }}
    if (note) note.hidden = !on;
    h.lang = on ? 'hr' : art.getAttribute('data-or-lang'); if (x) x.lang = h.lang;
    if (full) full.hidden = !on;
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
    b.textContent = on ? '↩ Prikaži izvornik' : '🌐 Prevedi na hrvatski';
  }};
  document.querySelector('main').addEventListener('click', function (ev) {{
    var b = ev.target.closest('.trb'); if (!b) return;
    setTr(b.closest('article'), b.getAttribute('aria-pressed') !== 'true');
  }});
  /* Redak iznad popisa, samo kad se vide strane vijesti: sve prevedeno ili sve u izvorniku.
     Izbor se pamti samo u pregledniku (localStorage), ne šalje se nikamo. */
  var trArts = Array.prototype.filter.call(articles, function (a) {{ return a.hasAttribute('data-tr-t'); }});
  var bar = document.getElementById('trbar'), barT = document.getElementById('trbar-t'), barB = document.getElementById('trbar-b');
  var orig = false; try {{ orig = localStorage.getItem('izvornik') === '1'; }} catch (e) {{}}
  var setAll = function () {{
    trArts.forEach(function (a) {{ setTr(a, !orig); }});
    barT.textContent = orig ? 'Strane vijesti prikazane su u izvorniku' : '🌐 Strane vijesti su strojno prevedene';
    barB.textContent = orig ? '🌐 Prikaži sve prevedeno' : 'Prikaži sve izvornike';
  }};
  window.trBar = function () {{ bar.hidden = !trArts.some(function (a) {{ return !a.hidden; }}); }};
  barB.addEventListener('click', function () {{
    orig = !orig; setAll();
    try {{ if (orig) localStorage.setItem('izvornik', '1'); else localStorage.removeItem('izvornik'); }} catch (e) {{}}
  }});
  if (orig) setAll();
  window.trBar();

  /* Podijeli: naslov i poveznica na članak. Na mobitelu izbornik za dijeljenje, na računalu kopiranje. */
  var ICON_OK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12l5 5 9-10"/></svg>';
  var copyText = function (t) {{
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(t);
    var ta = document.createElement('textarea'); ta.value = t; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try {{ document.execCommand('copy'); }} finally {{ document.body.removeChild(ta); }}
    return Promise.resolve();
  }};
  document.querySelector('main').addEventListener('click', function (ev) {{
    var b = ev.target.closest('.share'); if (!b) return;
    var a = b.closest('article').querySelector('h2 a');
    var title = a.textContent.trim(), url = a.href, msg = title + '\\n' + url;
    if (navigator.share && window.matchMedia('(pointer: coarse)').matches) {{
      navigator.share({{ text: msg }}).catch(function () {{}});
      return;
    }}
    copyText(msg).then(function () {{
      var old = b.innerHTML; b.innerHTML = ICON_OK; b.classList.add('ok');
      b.setAttribute('aria-label', 'Poveznica kopirana'); b.title = 'Poveznica kopirana';
      setTimeout(function () {{ b.innerHTML = old; b.classList.remove('ok'); b.setAttribute('aria-label', 'Podijeli'); b.title = 'Podijeli'; }}, 2000);
    }}, function () {{ window.prompt('Kopirajte poveznicu:', url); }});
  }});
}})();
</script>
<button type="button" id="gore" hidden aria-label="Na vrh stranice" title="Na vrh stranice">↑</button>
<script>
/* Gumb "na vrh" na mobitelu - pojavi se nakon dužeg pomicanja prema dolje */
(function () {{
  var b = document.getElementById('gore');
  var check = function () {{ b.hidden = window.scrollY < 2 * window.innerHeight; }};
  window.addEventListener('scroll', check, {{ passive: true }});
  b.addEventListener('click', function () {{
    var smooth = !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({{ top: 0, behavior: smooth ? 'smooth' : 'auto' }});
  }});
  check();
}})();
</script>
<!-- Cloudflare Web Analytics: samo broj posjeta, bez kolačića; statistiku vidi samo vlasnik -->
<script defer src="https://static.cloudflareinsights.com/beacon.min.js" data-cf-beacon='{{"token": "94a921f4c98a4f0ab8cf91ca3a76f69c"}}'></script>
</body>
</html>
"""


def render_feed(items: list[dict], now: datetime) -> str:
    e = html.escape
    entries = "".join(
        "<item>"
        f"<title>{e(i['title'])}</title><link>{e(i['link'])}</link>"
        f"<guid isPermaLink=\"false\">{i['id']}</guid>"
        f"<pubDate>{email.utils.format_datetime(datetime.fromisoformat(i['date']))}</pubDate>"
        f"<category>{e(i['category'])}</category>"
        f"<description>{e((i['source'] + ': ' + i['excerpt']) if i['excerpt'] else i['source'])}</description>"
        "</item>"
        for i in items
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<rss version="2.0"><channel>'
        f"<title>{SITE_TITLE}</title><link>{e(SITE_URL or 'index.html')}</link>"
        f"<description>{SITE_SUBTITLE}</description><language>hr</language>"
        f"<lastBuildDate>{email.utils.format_datetime(now)}</lastBuildDate>"
        f"{entries}</channel></rss>\n"
    )


if __name__ == "__main__":
    sys.exit(main())
