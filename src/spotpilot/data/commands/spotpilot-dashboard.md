---
description: Genereaza un dashboard dinamic SpotPilot in format PNG pe baza datelor reale din Spotify API
---

1. Verifica `auth_status`. Daca nu esti conectat, ruleaza fluxul `/spotpilot-connect`.
2. Adapteaza parametrii instrumentului MCP `generate_dashboard` (sau CLI `spotpilot dashboard`) dupa cerinta utilizatorului:
   - `period`: `recent` (saptamana / ultimele redari), `4_weeks`, `6_months` sau `all_time`;
   - `primary_list`: `albums`, `artists`, `tracks` sau `playlists`;
   - `spotlight_type`: `track`, `artist` sau `album`;
   - `top_n`: implicit `5` (intre `3` si `10`);
   - `theme`: `violet` (implicit), `emerald`, `crimson` sau `amber`;
   - `playlist_id` / `artist_filter`: daca utilizatorul cere statistici pentru un anumit playlist sau artist;
   - `output_format`: `png` (implicit), `html` sau `both`.
3. Afiseaza calea PNG-ului generat (`png_path`) si rezuma transparent cifrele reale (minute, redari, top albume/artisti/piese, genuri) fara a inventa statistici lipsa.
