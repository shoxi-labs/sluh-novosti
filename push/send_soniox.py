#!/usr/bin/env python3
"""Pošalje obavijest pretplatnicima stranice „Novo u Sonioxu” (zaseban popis u istom Workeru).

Pokreće ga ručno workflow soniox-obavijest.yml, tek kad vlasnik odobri objavu.
Okolina: PUSH_WORKER_URL, PUSH_ADMIN_TOKEN, BODY_HR, BODY_EN
"""
import json
import os
import urllib.request

from send import notify

HR = "https://shoxi-labs.github.io/soniox-novosti/"
EN = "https://shoxi-labs.github.io/en/soniox-news/"


def main() -> None:
    worker = os.environ["PUSH_WORKER_URL"].rstrip("/")
    token = os.environ["PUSH_ADMIN_TOKEN"]
    hr, en = os.environ["BODY_HR"].strip(), os.environ["BODY_EN"].strip()
    if not (hr and en):
        raise SystemExit("Treba tekst na oba jezika.")
    # Stari Worker ne poznaje popise i poslao bi obavijest svim pretplatnicima Sluh novosti.
    req = urllib.request.Request(f"{worker}/key?list=soniox", headers={"User-Agent": "SluhNovosti/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        if json.loads(r.read()).get("list") != "soniox":
            raise SystemExit("Worker još nema popis „soniox” - prvo zalijepiti novi push/worker.js u Cloudflare.")

    msg = {"title": "Novo u Sonioxu", "body": hr, "url": HR,
           "en": {"title": "New in Soniox", "body": en, "url": EN}}
    offset, sent, removed, total = 0, 0, 0, 0
    for _ in range(200):
        res = notify(worker, token, {**msg, "offset": offset}, "soniox")
        sent += res["sent"]; removed += res["removed"]; total = res["total"]
        if res.get("next_offset") is None:
            break
        offset = res["next_offset"]
    print(f"Poslano: {sent} / {total}, uklonjeno neaktivnih: {removed}")


if __name__ == "__main__":
    main()
