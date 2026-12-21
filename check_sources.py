"""Upozorenje kad izvor prestane raditi.

Čita data/izvori-stanje.json (piše ga build.py) i na GitHubu:
- otvori zapis (issue) "Izvor ne radi: ..." kad izvor ne radi DAYS dana zaredom,
- zatvori ga sam kad izvor opet proradi.
GitHub o novom zapisu šalje e-mail osobi kojoj je zapis dodijeljen (ALERT_ASSIGNEE, korisničko ime na GitHubu).
TEST_ALERT=1: otvori i odmah zatvori probni zapis (provjera stiže li e-mail).
Pokreće ga GitHub Actions (update.yml), uz GITHUB_TOKEN i GITHUB_REPOSITORY.
"""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

DAYS = 3
LABEL = "izvor-ne-radi"
HEALTH = Path(__file__).resolve().parent / "data" / "izvori-stanje.json"
# Mjesečni pregled: prvog u mjesecu zapis s izvorima koji QUIET_DAYS dana nisu ništa objavili
# (npr. udruga je promijenila stranicu, a stara se i dalje otvara). MONTHLY_REPORT=1: odmah (proba).
QUIET_DAYS = 60
REPORT_LABEL = "pregled-izvora"
LAST_POST = Path(__file__).resolve().parent / "data" / "izvori-zadnje.json"
SOURCES = Path(__file__).resolve().parent / "sources.json"
API = "https://api.github.com/repos/" + os.environ.get("GITHUB_REPOSITORY", "")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
ASSIGNEE = os.environ.get("ALERT_ASSIGNEE", "").strip()


def open_issue(title: str, body: str, label: str = LABEL) -> dict:
    data = {"title": title, "body": body, "labels": [label]}
    if ASSIGNEE:
        data["assignees"] = [ASSIGNEE]  # dodijeljeni dobije e-mail i kad ne prati repozitorij
    return gh("POST", "/issues", data)


def gh(method: str, path: str, body=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def marker(sid: str) -> str:
    return f"<!-- izvor:{sid} -->"


def main() -> int:
    if not TOKEN or not os.environ.get("GITHUB_REPOSITORY"):
        print("Nema GITHUB_TOKEN / GITHUB_REPOSITORY - preskačem.")
        return 0
    health = json.loads(HEALTH.read_text(encoding="utf-8")) if HEALTH.exists() else {}
    now = datetime.now(timezone.utc)
    try:
        gh("POST", "/labels", {"name": LABEL, "color": "d93f0b", "description": "Izvor vijesti ne radi"})
    except Exception:
        pass  # oznaka već postoji
    if os.environ.get("TEST_ALERT") == "1":
        iss = open_issue("Probno upozorenje: provjera izvora",
                         "Ovo je samo proba - ako ste dobili e-mail, upozorenja o izvorima koji ne rade stižu. Zapis se zatvara sam.")
        gh("PATCH", f"/issues/{iss['number']}", {"state": "closed", "state_reason": "completed"})
        print(f"Probni zapis #{iss['number']} otvoren i zatvoren.")
    open_issues = gh("GET", f"/issues?state=open&labels={LABEL}&per_page=100") or []
    by_source = {}  # id izvora -> otvoreni zapis (id je skriven u tekstu zapisa)
    for iss in open_issues:
        m = re.search(r"<!-- izvor:(\S+) -->", iss.get("body") or "")
        if m:
            by_source[m.group(1)] = iss

    # izvor opet radi -> zatvori zapis
    for sid, iss in by_source.items():
        if sid not in health:
            gh("POST", f"/issues/{iss['number']}/comments", {"body": "Izvor opet radi, zapis se zatvara sam."})
            gh("PATCH", f"/issues/{iss['number']}", {"state": "closed", "state_reason": "completed"})
            print(f"Zatvoren #{iss['number']} ({sid}) - izvor opet radi.")

    # izvor ne radi DAYS dana -> otvori zapis
    for sid, h in sorted(health.items()):
        since = datetime.fromisoformat(h["fail_since"])
        if sid in by_source or now - since < timedelta(days=DAYS):
            continue
        body = (f"{marker(sid)}\n"
                f"Izvor **{h['name']}** ({h['site']}) ne radi od {since:%d. %m. %Y.} (više od {DAYS} dana), "
                f"pa s njega ne stižu nove vijesti.\n\n"
                f"**Greška:** `{h['error']}`\n\n"
                "Što napraviti:\n"
                "- Otvorite stranicu izvora. Ako je samo privremeno nedostupna, ne treba ništa - zapis se zatvori sam kad izvor proradi.\n"
                "- Ako je stranica premještena ili ugašena, javite to Claudeu: izvor se može popraviti (nova adresa) "
                "ili isključiti u `sources.json` (`\"enabled\": false`).\n")
        iss = open_issue(f"Izvor ne radi: {h['name']}", body)
        print(f"Otvoren #{iss['number']} ({sid}).")
    print(f"Izvora koji ne rade: {len(health)}")
    monthly_report(now, health)
    return 0


def monthly_report(now: datetime, health: dict) -> None:
    """Prvog u mjesecu (ili uz MONTHLY_REPORT=1) zapis s izvorima koji dugo nisu ništa objavili."""
    forced = os.environ.get("MONTHLY_REPORT") == "1"
    if now.day != 1 and not forced:
        return
    month = f"{now:%m/%Y}"
    title = f"Mjesečni pregled izvora: {month}"
    try:
        gh("POST", "/labels", {"name": REPORT_LABEL, "color": "0b5c8a", "description": "Mjesečni pregled izvora"})
    except Exception:
        pass
    old = gh("GET", f"/issues?state=all&labels={REPORT_LABEL}&per_page=100") or []
    if any(i["title"] == title for i in old) and not forced:
        return  # ovaj mjesec već poslan
    cfg = json.loads(SOURCES.read_text(encoding="utf-8"))
    sources = [s for s in (cfg["sources"] if isinstance(cfg, dict) else cfg) if s.get("enabled", True)]
    last = json.loads(LAST_POST.read_text(encoding="utf-8")) if LAST_POST.exists() else {}
    quiet, never = [], []
    for s in sources:
        if s["id"] in health or "-pretraga" in s["id"] or re.search(r"[?&](s|q|search|query)=", s.get("feed", "")):
            continue  # izvori koji ne rade imaju svoj zapis; tražilice smiju dugo biti bez pogodaka
        if s["id"] not in last:
            never.append(s)
            continue
        day = datetime.fromisoformat(last[s["id"]]).replace(tzinfo=timezone.utc)
        if (now - day).days >= QUIET_DAYS:
            quiet.append((day, s))
    quiet.sort(key=lambda x: x[0])
    lines = [f"Izvori bez nove objave više od {QUIET_DAYS} dana (stranica se otvara, ali nema ničega novog):", ""]
    lines += [f"- **{s['name']}** - zadnja objava {d:%d. %m. %Y.} - {s.get('site', '')}" for d, s in quiet] or ["- nema takvih izvora"]
    if never:
        lines += ["", "Izvori za koje još nema podatka o zadnjoj objavi (novi izvor ili feed bez datuma):", ""]
        lines += [f"- {s['name']} - {s.get('site', '')}" for s in never]
    lines += ["", "Što napraviti: otvorite stranicu izvora. Ako udruga samo rijetko objavljuje, ne treba ništa. "
              "Ako ima novu stranicu ili su vijesti na drugoj adresi, javite to Claudeu da se izvor popravi.",
              "", "Zapis za prošli mjesec zatvara se sam."]
    for i in old:
        if i["state"] == "open":
            gh("PATCH", f"/issues/{i['number']}", {"state": "closed", "state_reason": "completed"})
    iss = open_issue(title, "\n".join(lines), REPORT_LABEL)
    print(f"Mjesečni pregled #{iss['number']}: {len(quiet)} tihih izvora.")


if __name__ == "__main__":
    sys.exit(main())
