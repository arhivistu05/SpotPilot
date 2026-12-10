---
description: Creeaza un playlist Spotify personalizat pe baza librariei utilizatorului si a cautarilor pe Spotify
---

1. Verifica `auth_status`. Daca nu esti conectat, ruleaza fluxul `/spotpilot-connect`.
2. Analizeaza gusturile utilizatorului daca cererea nu e deja o lista exacta de piese: apeleaza `top_items`, `liked_tracks`, `recently_played` si `list_playlists` ca sa eviti duplicate evidente sau sa potrivesti vibe-ul.
3. Cauta fiecare piesa dorita cu `search_spotify` pentru a obtine URI-uri reale (`spotify:track:...`). Nu inventa niciodata ID-uri sau URI-uri.
4. Prezinta utilizatorului propunerea exacta:
   - Numele playlistului, descrierea, vizibilitatea (`privat` implicit, sau `public` daca a cerut);
   - Lista numerotata de piese (`Artist — Titlu`).
5. Asteapta confirmarea explicita a utilizatorului inainte de a apela `create_playlist(..., confirm=true)`.
