"""Zajedničko za kartu vijesti (karta_vijesti.py): koordinate gradova i obris Hrvatske.

Karta udruga HSGN-a je od 30. 12. 2026. zasebna stranica https://shoxi-labs.github.io/karta-udruga-hsgn/
(repozitorij shoxi-labs/shoxi-labs.github.io, mapa karta-udruga-hsgn; ondje su i kontakti udruga).
"""
from __future__ import annotations

import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UDRUGE = ROOT / "data" / "udruge.json"
OBRIS = ROOT / "data" / "hrvatska-obris.json"

# Jednostavna projekcija: geografska dužina skraćena za kosinus srednje širine Hrvatske
LON0, LAT0, K = 13.3, 46.65, 100.0
COS = math.cos(math.radians(44.5))


def xy(lon: float, lat: float) -> tuple[float, float]:
    return round((lon - LON0) * COS * K, 1), round((LAT0 - lat) * K, 1)
