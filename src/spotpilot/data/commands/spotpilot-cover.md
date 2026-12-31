---
description: Identifica unul sau mai multe albume dintr-o poza de coperta cautand pe tot internetul (Spotify, iTunes, Deezer, MusicBrainz, Metal Archives)
---

Cand utilizatorul ataseaza sau indica o poza cu una sau mai multe coperte de album (colaj, grila, poza cu mai multe viniluri/CD-uri):

1. Extrage orice text sau indicii vizuale vizibile pentru fiecare coperta din imagine si paseaza-le ca `query_hints=[...]` (sau `query_hint="..."` separate prin `;`) catre `identify_cover(image_source=...)` (CLI: `spotpilot identify-cover <cale_sau_url> --queries "..." "..."`).
2. `identify_cover` segmenteaza automat toate copertele din imagine (`regions[]`) si cauta global pe internet in **Spotify**, **iTunes**, **Deezer**, **MusicBrainz / Cover Art Archive** si **Metal Archives** (fara sa depinda de libraria userului; adauga `include_library=true` doar daca vrei sa verifici si libraria locala).
3. Prezinta rezultatele pentru fiecare regiune detectata (`region_index`, `best_match`, `similarity`, `match_level`, `source`, linkurile/URI-urile Spotify). Daca `source_status.metal_archives` raporteaza `blocked_by_cloudflare`, mentioneaza onest acest lucru si foloseste rezultatele din celelalte surse.
4. Daca utilizatorul vrea piese de pe albumele identificate intr-un playlist, foloseste `get_album` si fluxul din `/spotpilot-playlist`.
