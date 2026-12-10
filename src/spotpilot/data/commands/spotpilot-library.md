---
description: Citeste libraria Spotify a utilizatorului (playlisturi, piese apreciate, top artisti/piese, ascultate recent)
---

Verifica mai intai `auth_status`. Daca nu esti conectat, ruleaza fluxul din `/spotpilot-connect`.

Apoi citeste din libraria utilizatorului folosind serverul MCP `spotpilot`:
1. `list_playlists(max_items=50)` — playlisturile existente;
2. `liked_tracks(max_items=25)` — cele mai recente piese apreciate;
3. `top_items(item_type="artists", time_range="medium_term", limit=10)` si `top_items(item_type="tracks", time_range="medium_term", limit=10)`;
4. `recently_played(limit=15)` — istoricul recent.

Prezinta un rezumat clar si structurat al librariei si gusturilor muzicale.
