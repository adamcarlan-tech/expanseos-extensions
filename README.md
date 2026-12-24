# ExpanseOS extensions

The curated list of browser extensions that the ExpanseOS browser offers in its Extensions window.
Every extension here has been tested in ExpanseOS before it is listed.

`index.json` lists each extension with its version, the permissions the browser grants, and the SHA-256 of its ZIP.
The browser refuses any download whose hash differs. The files are built with `Scripts/extensions-index.py`
in the ExpanseOS repository.

Each extension is unmodified and belongs to its authors:

| Extension | Author | License | Source |
|---|---|---|---|
| uBlock Origin Lite | Raymond Hill | GPL-3.0 | https://github.com/uBlockOrigin/uBOL-home |
| AdGuard AdBlocker | Adguard Software Ltd | LGPL-3.0 | https://github.com/AdguardTeam/AdguardBrowserExtension |
| Ghostery | Ghostery GmbH | GPL-3.0 | https://github.com/ghostery/ghostery-extension |
| DuckDuckGo Privacy Essentials | DuckDuckGo | Apache-2.0 | https://github.com/duckduckgo/duckduckgo-privacy-extension |
| Bitwarden | Bitwarden Inc. | GPL-3.0 | https://github.com/bitwarden/clients |
| Proton Pass | Proton AG | GPL-3.0 | https://github.com/ProtonMail/WebClients |
| Dark Reader | Alexander Shutau | MIT | https://github.com/darkreader/darkreader |
| Consent-O-Matic | CAVI, Aarhus University | MIT | https://github.com/cavi-au/Consent-O-Matic |
| Video Speed Controller | Ilya Grigorik | MIT | https://github.com/igrigorik/videospeed |
| Obsidian Web Clipper | Obsidian | MIT | https://github.com/obsidianmd/obsidian-clipper |
| Refined GitHub | Refined GitHub | MIT | https://github.com/refined-github/refined-github |

## Daily check

`.github/workflows/update-catalog.yml` runs `tools/update.py` every day (and on demand). It refreshes each extension's
rating from the Firefox Add-ons API and looks for a newer release in the extension's official GitHub repository, as listed
in `upstream.json`. Each new version gets its own pull request on `catalog-update/<id>-<version>`; rating changes share
one on `catalog-ratings`. It never pushes to `main`. A new version is rebuilt into its ZIP with a new SHA-256, keeps the
permissions the browser already grants (anything more it asks for is listed for review), and is marked as needing a test in
ExpanseOS before the pull request is merged.

## Downloaded from Firefox Add-ons

These closed-source extensions are not hosted here. ExpanseOS downloads them straight from Firefox Add-ons and checks the SHA-256 that Firefox Add-ons publishes.

| Extension | Author | Listing |
|---|---|---|
| NordPass | Nord Security | https://addons.mozilla.org/firefox/addon/nordpass-password-management/ |
