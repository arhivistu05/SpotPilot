---
description: Cauta piese, albume, artisti sau playlisturi pe Spotify
---

Verifica `auth_status`. Daca nu esti conectat, ghideaza utilizatorul prin `/spotpilot-connect`.

Apeleaza `search_spotify(query=..., types=..., limit=10)` cu termenii ceruti de utilizator.
Afiseaza rezultatele clar (titlu, artist, album, durata, link `open.spotify.com` si URI `spotify:...`) si intreaba daca vrea sa le adauge intr-un playlist sau in librarie.
