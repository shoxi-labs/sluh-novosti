# Obavijesti (Web Push)

Posjetitelj dodirne **🔔 Obavijesti**, preglednik pita *„Dopusti obavijesti?”* i to je sve: bez e-maila, imena i računa.
Kad GitHub Actions skupi nove vijesti, mobitel ili računalo pokaže obavijest, a dodir otvara vijest.

- **Android / računalo** (Chrome, Edge, Firefox, Samsung Internet): radi odmah na stranici.
- **iPhone / iPad** (iOS 16.4+): samo kad je stranica dodana na početni zaslon i otvorena odande.

## Dijelovi

| Datoteka | Što radi |
|---|---|
| `push/worker.js` | Cloudflare Worker: pamti prijave (samo adresu za dostavu koju daje preglednik), sam stvori i čuva ključeve, šalje obavijesti |
| `push/send.py` | GitHub Actions nakon osvježavanja javi Workeru „pošalji” (s lozinkom) |
| `docs/sw.js` | Na mobitelu primi obavijest i pokaže zadnju vijest |
| `build.py` → `PUSH_WORKER_URL` | Adresa Workera; dok je prazna, gumb se ne prikazuje |
| `push/send_soniox.py` | Obavijest za stranicu [Novo u Sonioxu](https://shoxi-labs.github.io/soniox-novosti/): isti Worker, zaseban popis (`?list=soniox`), workflow `soniox-obavijest.yml`, samo ručno |

## Postavljanje (jednom, oko 15 minuta)

### 1. Cloudflare (besplatno)
1. Napravi račun na https://dash.cloudflare.com/sign-up
2. **Storage & Databases → Workers KV → Create**, ime: `sluh-novosti`
3. **Compute (Workers) → Workers & Pages → Create → Start with Hello World**, ime: `sluh-novosti` → **Deploy**
4. **Edit code**: obriši sve, zalijepi cijeli `push/worker.js` → **Deploy**
5. U Workeru **Settings → Bindings → Add → KV namespace**: *Variable name* `SUBS`, odaberi `sluh-novosti` → Save
6. **Settings → Variables and Secrets → Add**:
   - Type *Text*, name `ALLOWED_ORIGIN`, value `https://shoxi-labs.github.io`
   - Type *Secret*, name `ADMIN_TOKEN`, value: **lozinka po izboru** (dugačka, npr. 30+ znakova; zapamti je za korak 2)
7. Prepiši adresu Workera (npr. `https://sluh-novosti.<nesto>.workers.dev`)

### 2. GitHub
**Settings → Secrets and variables → Actions → New repository secret**:
- `PUSH_WORKER_URL` = adresa Workera
- `PUSH_ADMIN_TOKEN` = ista lozinka kao `ADMIN_TOKEN`

### 3. Stranica
U `build.py` upiši `PUSH_WORKER_URL = "https://…workers.dev"` (nije tajna) i spremi. Tada se pojavi gumb 🔔.

### 4. Proba
1. Otvori stranicu, dodirni **Obavijesti** → *Dopusti*.
2. **Actions → Osvježi vijesti → Run workflow**, označi **Pošalji probnu obavijest** → Run.

## Ograničenja besplatnog plana
Workers: 100 000 zahtjeva dnevno; KV: 1 000 upisa dnevno (svaka prijava ili odjava je jedan upis). Za hobi portal to je više nego dovoljno.

## Osvježavanje svaki sat (preko Workera)
GitHubovo zakazano pokretanje zna kasniti i satima, pa osvježavanje svaki sat pokreće Worker:
1. GitHub → **Settings (profil) → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**:
   ime `sluh-novosti-osvjezavanje`, *Resource owner* `shoxi-labs`, *Only select repositories* → `sluh-novosti`,
   *Repository permissions* → **Actions: Read and write** (ništa drugo), trajanje npr. 1 godina.
2. Cloudflare Worker → **Settings → Variables and Secrets → Add**: *Secret*, ime `GH_TOKEN`, vrijednost = taj ključ.
3. Worker → **Edit code**: zalijepi novi `push/worker.js` → **Deploy**.
4. Worker → **Settings → Trigger Events → Add → Cron Triggers**: `23 * * * *` → Add.

Kad ključ istekne, osvježavanje se vraća na GitHubovo zakazivanje (svaka 2 sata, s kašnjenjima) dok se ne napravi novi.
