---
description: Afiseaza starea conexiunii Spotify, contul conectat, permisiunile (scopes) si sursa tokenului
---

Apeleaza `auth_status` din serverul MCP `spotpilot` (si `whoami` daca `logged_in` este `true`).
Prezinta concis:
- daca esti conectat sau nu;
- numele contului (`display_name` / `user_id`), tara si tipul contului (`premium` / `free`);
- sursa tokenului (`keyring`, `env`, `dotenv`, `file`) — fara a afisa vreodata tokenul;
- redirect URI configurat si scopes active.
