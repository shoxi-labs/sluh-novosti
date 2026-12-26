# Sluh novosti - upute za Claude

## Osvježavanje portala
- Portal se osvježava **svaki sat**: Cloudflare Worker (vidi `push/README.md`) pokreće workflow `update.yml` u 23 minute iza punog sata (događaj `workflow_dispatch`).
- `cron: "17 */2 * * *"` u `.github/workflows/update.yml` je samo **rezerva** (svaka 2 sata) - ne zaključivati iz njega koliko se često portal osvježava.
- Tekst u uvodu („osvježava se svaki sat”) je točan.
