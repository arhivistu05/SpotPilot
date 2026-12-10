---
description: Verifica conexiunea la Spotify si, daca lipseste, conecteaza contul prin browser (OAuth 2.0 PKCE)
---

Verifica mai intai starea cu `auth_status` din serverul MCP `spotpilot` (sau `spotpilot auth-status`).

- Daca `logged_in` este `true`: spune cui apartine contul (`user`, `product`, `country`) si ca Spotpilot este conectat.
- Daca `client_id_configured` este `false` si utilizatorul nu a furnizat un `client_id`: explica-i pe scurt cum sa creeze o aplicatie in Spotify Developer Dashboard (`https://developer.spotify.com/dashboard`) cu Redirect URI `http://127.0.0.1:8888/callback` (Spotify cere `127.0.0.1`, nu `localhost`) si cere-i `Client ID`-ul (sau seteaza `SPOTPILOT_CLIENT_ID`).
- Daca `client_id` este disponibil: apeleaza `spotify_login(method="auto")` (sau cu `client_id` primit). Se va deschide fereastra de browser pentru autorizare Spotify. Spune-i utilizatorului sa aprobe accesul in browser.
- Nu afisa niciodata `access_token` sau `refresh_token`.
