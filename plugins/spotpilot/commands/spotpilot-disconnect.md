---
description: Deconecteaza contul Spotify din Spotpilot si sterge tokenurile locale
---

Apeleaza `spotify_disconnect` din serverul MCP `spotpilot` (sau CLI `spotpilot disconnect`).

- Daca utilizatorul cere explicit sa uite si sesiunea izolata de browser (sau sa stearga profilul Playwright), paseaza `forget_browser=true` (`--forget-browser`).
- Confirma utilizatorului ce locuri de stocare locale au fost curatate (`keyring`, `config.json`, `browser-profile`) si aminteste-i ca se poate reconecta oricand cu `/spotpilot-connect`.
