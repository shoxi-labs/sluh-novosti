# Sluh novosti

Vijesti za gluhe, nagluhe, gluhoslijepe i njihove obitelji, automatski skupljene iz javnih RSS izvora.

Stranica prikazuje samo **naslov, kratak sažetak, datum, izvor i poveznicu**. Cijeli tekst ostaje na stranici izvora, a slike se ne preuzimaju. Nema kolačića ni praćenja.

## Kako radi

1. GitHub Actions (`.github/workflows/update.yml`) svaki sat pokrene `build.py` (pokreće ga Cloudflare Worker, vidi `push/README.md`; GitHubovo zakazivanje je rezerva).
2. `build.py` pročita izvore iz `sources.json`. Izvore koji pišu i o drugim temama (`"filter": true`) propušta samo kad vijest sadrži riječi iz `keywords.json`.
3. Vijesti se čuvaju u `data/items.json`, do 2 godine unatrag i najviše 400 njih, pa ostaju i kad nestanu iz feeda izvora.
4. Nastaju `docs/index.html` (stranica) i `docs/feed.xml` (vlastiti RSS), a GitHub Pages ih objavljuje.

Potreban je samo Python 3.9+, bez dodatnih knjižnica.

## Postavljanje (jednom)

1. **Settings → Pages**: *Source* = Deploy from a branch, *Branch* = `main`, mapa `/docs`.
2. **Settings → Actions → General → Workflow permissions**: *Read and write permissions*.
3. **Actions → Osvježi vijesti → Run workflow**: prvo osvježavanje odmah.

GitHub Pages je besplatan za **javne** repozitorije. Za privatne treba plaćeni GitHub Pro.

## Dodavanje izvora

U `sources.json` dodaj blok:

```json
{
  "id": "kratko-ime",
  "name": "Puno ime izvora",
  "category": "Udruge",
  "region": "hr",
  "site": "https://stranica.hr/",
  "feed": "https://stranica.hr/feed/",
  "filter": false,
  "enabled": true
}
```

- WordPress stranice gotovo uvijek imaju feed na `/feed/`.
- `"filter": true` za izvore koji pišu i o drugim temama (npr. pravobraniteljica, mediji).
- `"enabled": false` privremeno isključuje izvor.
- Kategorija postaje gumb za filtriranje na stranici (redoslijed u `CATEGORY_ORDER` u `build.py`).
- `"region": "hr"` - vijest ulazi pod gumb **Hrvatska** (prvi iza „Sve”); `"eu"` za europske i svjetske izvore.

Ključne riječi su u `keywords.json` (regularni izrazi, pokrivaju padeže: `\bnagluh` hvata nagluhi, nagluhih, nagluhoj…).

## Lokalno isprobavanje

```bash
python3 build.py
```

Pa otvori `docs/index.html` u pregledniku.

## Izvori i autorska prava

Prikazuju se samo naslovi i vrlo kratki izvadci s poveznicom na izvor. Na zahtjev izvora njegove se vijesti uklanjaju (`"enabled": false` i brisanje iz `data/items.json`).

## Aplikacija (PWA) i tema

- Stranicu se može dodati na početni zaslon mobitela (`docs/manifest.webmanifest`, ikone u `docs/icons/`). Na Androidu se pokaže gumb **Dodaj na početni zaslon**, a na iPhoneu uputa (Dijeli → Dodaj na početni zaslon).
- `docs/sw.js` pamti zadnje učitane vijesti, pa stranica radi i bez interneta. Uvijek prvo pokuša mrežu.
- Gumb **Tamno / Svijetlo** gore desno. Zadano prati postavku mobitela ili računala, a izbor se pamti samo u pregledniku (localStorage, nije kolačić).
- Ikona: `docs/icons/icon.svg`. PNG verzije treba ponovno napraviti ako se ikona promijeni.

## Obavijesti

Gumb **🔔 Obavijesti** (bez e-maila, samo „Dopusti obavijesti”). Postavljanje i opis: [`push/README.md`](push/README.md).

## Karta udruga

`docs/karta.html` (gumb **Karta udruga HSGN-a** u bočnoj traci) složi `karta.py` iz `karta_predlozak.html`, `data/udruge.json`
(članice HSGN-a i njihovi kontakti prema https://hsgn.hr/clanice/) i `data/zupanije.json` (granice županija, Natural Earth).
Na kartici udruge su i dvije zadnje vijesti iz tog grada. Karta je obični SVG bez vanjskih karata i praćenja;
„Najbliža meni” računa udaljenost u pregledniku i lokaciju nikamo ne šalje. Za novu udrugu dodajte zapis u `data/udruge.json`
(značenje polja piše u `_napomena`) i pokrenite `python3 build.py` ili `python3 karta.py`.
