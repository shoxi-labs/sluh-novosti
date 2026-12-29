#!/usr/bin/env python3
"""Javi Cloudflare Workeru da pošalje obavijest o novim vijestima (Web Push).

Ključeve i popis prijava čuva Worker; ovaj program samo pošalje poruku i lozinku.
Pokreće ga GitHub Actions nakon build.py.

Okolina (GitHub → Settings → Secrets and variables → Actions):
  PUSH_WORKER_URL    npr. https://sluh-novosti.korisnik.workers.dev
  PUSH_ADMIN_TOKEN   ista lozinka kao ADMIN_TOKEN u Workeru

Upotreba:  python push/send.py          (šalje ako build.py ima nove vijesti)
           python push/send.py --test   (probna obavijest)
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEW_ITEMS = ROOT / ".new-items.json"
SITE_URL = "https://shoxi-labs.github.io/sluh-novosti/"


def message(items: list[dict]) -> dict:
    if len(items) == 1:
        it = items[0]
        return {"title": it["title"], "body": f"{it['source']} · Sluh novosti", "url": it["link"]}
    n = len(items)
    word = "nova vijest" if n % 10 == 1 and n % 100 != 11 else ("nove vijesti" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "novih vijesti")
    return {"title": f"Sluh novosti: {n} {word}", "body": " · ".join(i["title"] for i in items[:3]), "url": SITE_URL}


def notify(worker: str, token: str, msg: dict, list_name: str = "") -> dict:
    req = urllib.request.Request(
        f"{worker}/notify" + (f"?list={list_name}" if list_name else ""), data=json.dumps(msg).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}", "User-Agent": "SluhNovosti/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as err:
        raise SystemExit(f"Worker je odgovorio HTTP {err.code}")


def main() -> int:
    worker = os.environ.get("PUSH_WORKER_URL", "").rstrip("/")
    token = os.environ.get("PUSH_ADMIN_TOKEN", "")
    if not (worker and token):
        print("Obavijesti nisu postavljene (nema PUSH_WORKER_URL / PUSH_ADMIN_TOKEN) - preskačem.")
        return 0
    if "--test" in sys.argv:
        msg = {"title": "Sluh novosti", "body": "Probna obavijest - obavijesti rade.", "url": SITE_URL}
    else:
        items = json.loads(NEW_ITEMS.read_text(encoding="utf-8")) if NEW_ITEMS.exists() else []
        if not items:
            print("Nema novih vijesti - obavijest se ne šalje.")
            return 0
        msg = message(items)

    offset, sent, removed, total = 0, 0, 0, 0
    for _ in range(200):  # do 9000 pretplatnika
        res = notify(worker, token, {**msg, "offset": offset})
        sent += res["sent"]; removed += res["removed"]; total = res["total"]
        if res.get("next_offset") is None:
            break
        offset = res["next_offset"]
    print(f"Poslano: {sent} / {total}, uklonjeno neaktivnih: {removed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
