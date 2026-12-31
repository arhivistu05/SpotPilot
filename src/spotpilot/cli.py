"""CLI JSON pentru Spotpilot (`spotpilot <comanda>`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import auth, dashboard, install as installer, library, playlists, sync, vision
from .client import SpotifyAPIError, SpotifyClient
from .config import DEFAULT_REDIRECT_URI, load_tokens
from .harnesses import DEFAULT_SOURCE, TARGETS
from .playlists import NeedsConfirmationError
from .vision import VisionError


def _out(data: Any) -> int:
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def _err(kind: str, message: str, *, code: int = 1, extra: dict[str, Any] | None = None) -> int:
    payload: dict[str, Any] = {"error": kind, "message": message}
    if extra:
        payload.update(extra)
    print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spotpilot",
        description="Spotpilot: Spotify CLI, MCP server & plugin pentru agenti AI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # Auth
    sub.add_parser("auth-status", help="Verifica starea conexiunii la Spotify")

    for login_name in ("login", "connect"):
        p_login = sub.add_parser(login_name, help="Conecteaza contul Spotify prin browser (OAuth 2.0 PKCE)")
        p_login.add_argument("--client-id", help="Spotify Developer App Client ID")
        p_login.add_argument("--redirect-uri", default=None, help=f"Redirect URI (implicit {DEFAULT_REDIRECT_URI})")
        p_login.add_argument("--method", choices=("auto", "playwright", "manual"), default="auto")
        p_login.add_argument("--timeout", type=int, default=300)
        p_login.add_argument("--show-dialog", action="store_true", help="Forteaza dialogul de confirmare/schimbare cont")
        p_login.add_argument("--callback-input", help="URL de callback sau cod (pentru --method manual)")

    for disc_name in ("disconnect", "logout"):
        p_disc = sub.add_parser(disc_name, help="Deconecteaza contul Spotify si sterge tokenurile locale")
        p_disc.add_argument("--forget-browser", action="store_true", help="Sterge si profilul izolat de browser")

    # Profile & Library
    sub.add_parser("whoami", help="Afiseaza profilul Spotify conectat")

    p_pls = sub.add_parser("playlists", help="Listeaza playlisturile din libraria ta")
    p_pls.add_argument("--limit", type=int, default=100)
    p_pls.add_argument("--owned-only", action="store_true")

    p_pl = sub.add_parser("playlist", help="Detalii si piese pentru un playlist")
    p_pl.add_argument("playlist_id")
    p_pl.add_argument("--no-items", action="store_true")
    p_pl.add_argument("--limit", type=int, default=100)
    p_pl.add_argument("--market")

    p_liked = sub.add_parser("liked", help="Piesele apreciate (Liked Songs)")
    p_liked.add_argument("--limit", type=int, default=50)
    p_liked.add_argument("--market")

    p_alb = sub.add_parser("albums", help="Albumele salvate in librarie")
    p_alb.add_argument("--limit", type=int, default=50)
    p_alb.add_argument("--market")

    p_art = sub.add_parser("artists", help="Artistii urmariti")
    p_art.add_argument("--limit", type=int, default=50)

    p_top = sub.add_parser("top", help="Top piese sau artisti")
    p_top.add_argument("--type", choices=("tracks", "artists"), default="tracks")
    p_top.add_argument("--range", choices=("short_term", "medium_term", "long_term"), default="medium_term")
    p_top.add_argument("--limit", type=int, default=20)

    p_rec = sub.add_parser("recent", help="Piesele ascultate recent")
    p_rec.add_argument("--limit", type=int, default=25)

    sub.add_parser("now-playing", help="Piesa care canta acum pe Spotify")

    p_sync = sub.add_parser("sync", help="Sincronizeaza redarile recente in ~/.spotpilot/history.json")
    p_sync.add_argument("--limit", type=int, default=50)

    p_si = sub.add_parser("sync-install", help="Configureaza sincronizare automata in fundal (Task Scheduler)")
    p_si.add_argument("--interval", type=int, default=30, help="Interval in minute (implicit 30)")

    sub.add_parser("sync-uninstall", help="Dezactiveaza sincronizarea automata")
    sub.add_parser("sync-status", help="Verifica task-ul de sincronizare automata")

    p_imp = sub.add_parser("import-history", help="Importa istoricul oficial Spotify (ZIP / folder / JSON)")
    p_imp.add_argument("path", help="Cale catre fisierul ZIP, folder sau JSON Spotify")

    p_chk = sub.add_parser("check-library", help="Verifica daca URI-urile sunt salvate in librarie")
    p_chk.add_argument("uris", nargs="+")

    # Search & Catalog
    p_search = sub.add_parser("search", help="Cauta pe Spotify")
    p_search.add_argument("query")
    p_search.add_argument("--types", default="track", help="Lista separata prin virgula: track,album,artist,playlist")
    p_search.add_argument("--limit", type=int, default=10)
    p_search.add_argument("--market")

    p_tr = sub.add_parser("track", help="Detalii pentru o piesa")
    p_tr.add_argument("track_id")
    p_tr.add_argument("--market")

    p_al = sub.add_parser("album", help="Detalii pentru un album")
    p_al.add_argument("album_id")
    p_al.add_argument("--no-tracks", action="store_true")
    p_al.add_argument("--market")

    p_ar = sub.add_parser("artist", help="Detalii pentru un artist")
    p_ar.add_argument("artist_id")
    p_ar.add_argument("--no-albums", action="store_true")
    p_ar.add_argument("--limit", type=int, default=20)

    # Vision / Cover recognition
    p_cov = sub.add_parser("identify-cover", help="Identifica unul sau mai multe albume dupa poza copertei")
    p_cov.add_argument("image_source", help="Cale locala, file://, http(s):// sau data:image URI")
    p_cov.add_argument("--query", dest="query_hint", help="Text/titlu/indicii (separa albume multiple cu ';')")
    p_cov.add_argument("--queries", nargs="*", dest="query_hints", help="Lista de indicii pentru poze cu mai multe albume")
    p_cov.add_argument("--artist", dest="artist_hint", help="Artist banuit sau vizibil pe coperta")
    p_cov.add_argument("--single-cover", action="store_true", help="Dezactiveaza segmentarea multi-album")
    p_cov.add_argument("--max-regions", type=int, default=9)
    p_cov.add_argument("--include-library", action="store_true", help="Include si albumele din libraria userului")
    p_cov.add_argument("--no-spotify", action="store_true")
    p_cov.add_argument("--no-itunes", action="store_true")
    p_cov.add_argument("--no-deezer", action="store_true")
    p_cov.add_argument("--no-musicbrainz", action="store_true")
    p_cov.add_argument("--no-metal-archives", action="store_true")
    p_cov.add_argument("--max-candidates", type=int, default=40)
    p_cov.add_argument("--top", type=int, default=5)

    p_cmp = sub.add_parser("compare-covers", help="Compara vizual doua imagini de coperta")
    p_cmp.add_argument("image_a")
    p_cmp.add_argument("image_b")

    # Dashboard PNG/HTML
    p_dash = sub.add_parser("dashboard", help="Genereaza un dashboard dinamic PNG din datele Spotify API")
    p_dash.add_argument("--period", default="recent", help="recent | 4_weeks | 6_months | all_time")
    p_dash.add_argument("--start-date", default=None, help="Data inceput YYYY-MM-DD")
    p_dash.add_argument("--end-date", default=None, help="Data sfarsit YYYY-MM-DD")
    p_dash.add_argument("--title", default=None)
    p_dash.add_argument("--accent-title", default=None)
    p_dash.add_argument("--subtitle", default=None)
    p_dash.add_argument("--list", dest="primary_list", choices=("albums", "artists", "tracks", "playlists"), default="albums")
    p_dash.add_argument("--spotlight", dest="spotlight_type", choices=("track", "artist", "album"), default="track")
    p_dash.add_argument("--chart-style", choices=("donut", "pie"), default="donut")
    p_dash.add_argument("--top", dest="top_n", type=int, default=5)
    p_dash.add_argument("--theme", choices=("violet", "emerald", "crimson", "amber"), default="violet")
    p_dash.add_argument("--playlist-id", default=None)
    p_dash.add_argument("--artist", dest="artist_filter", default=None)
    p_dash.add_argument("--no-genres", action="store_true")
    p_dash.add_argument("--no-spotlight", action="store_true")
    p_dash.add_argument("--daily-chart", dest="show_daily_chart", action="store_true")
    p_dash.add_argument("--no-user-footer", action="store_true")
    p_dash.add_argument("--format", dest="output_format", choices=("png", "html", "both"), default="png")
    p_dash.add_argument("--out", dest="out_path", default=None)
    p_dash.add_argument("--open", dest="open_browser", action="store_true")

    # Writes
    p_cp = sub.add_parser("create-playlist", help="Creeaza un playlist nou pe Spotify")
    p_cp.add_argument("name")
    p_cp.add_argument("--description", default="")
    p_cp.add_argument("--public", action="store_true")
    p_cp.add_argument("--collaborative", action="store_true")
    p_cp.add_argument("--uris", nargs="*", default=[])
    p_cp.add_argument("--yes", action="store_true", help="Confirma crearea playlistului")

    p_add = sub.add_parser("add-tracks", help="Adauga piese intr-un playlist")
    p_add.add_argument("playlist_id")
    p_add.add_argument("uris", nargs="+")
    p_add.add_argument("--position", type=int, default=None)
    p_add.add_argument("--yes", action="store_true", help="Confirma adaugarea")

    p_rem = sub.add_parser("remove-tracks", help="Sterge piese dintr-un playlist")
    p_rem.add_argument("playlist_id")
    p_rem.add_argument("uris", nargs="+")
    p_rem.add_argument("--snapshot-id")
    p_rem.add_argument("--yes", action="store_true", help="Confirma stergerea")

    p_upd = sub.add_parser("update-playlist", help="Actualizeaza metadatele unui playlist")
    p_upd.add_argument("playlist_id")
    p_upd.add_argument("--name")
    p_upd.add_argument("--description")
    vis = p_upd.add_mutually_exclusive_group()
    vis.add_argument("--public", action="store_true", default=None)
    vis.add_argument("--private", action="store_true", default=False)
    p_upd.add_argument("--yes", action="store_true", help="Confirma actualizarea")

    # Install / Harness
    p_inst = sub.add_parser("install", help="Instaleaza serverul MCP si pluginul in agenti")
    p_inst.add_argument("--targets", nargs="*", choices=TARGETS)
    p_inst.add_argument("--scope", default="global")
    p_inst.add_argument("--source", default=DEFAULT_SOURCE)
    p_inst.add_argument("--no-mcp", action="store_true")
    p_inst.add_argument("--no-skills", action="store_true")

    p_uninst = sub.add_parser("uninstall", help="Dezinstaleaza Spotpilot din agenti")
    p_uninst.add_argument("--targets", nargs="*", choices=TARGETS)
    p_uninst.add_argument("--scope", default="all")

    p_update = sub.add_parser("update", help="Actualizeaza instalarea Spotpilot")
    p_update.add_argument("--targets", nargs="*", choices=TARGETS)
    p_update.add_argument("--scope", default="global")
    p_update.add_argument("--source", default=DEFAULT_SOURCE)

    sub.add_parser("doctor", help="Verifica instalarea, configuratia si sesiunea Spotify")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.command

    try:
        if cmd == "auth-status":
            return _out(auth.status())
        if cmd in ("login", "connect"):
            return _out(
                auth.authenticate(
                    method=args.method,
                    client_id=args.client_id,
                    redirect_uri=args.redirect_uri,
                    timeout_s=args.timeout,
                    show_dialog=args.show_dialog,
                    callback_input=args.callback_input,
                )
            )
        if cmd in ("disconnect", "logout"):
            return _out(auth.disconnect(forget_browser=args.forget_browser))
        if cmd == "install":
            steps = installer.install(
                targets=args.targets,
                scope=args.scope,
                source=args.source,
                include_mcp=not args.no_mcp,
                include_skills=not args.no_skills,
            )
            return _out({"steps": [s.to_dict() for s in steps]})
        if cmd == "uninstall":
            steps = installer.uninstall(targets=args.targets, scope=args.scope)
            return _out({"steps": [s.to_dict() for s in steps]})
        if cmd == "update":
            steps = installer.update(targets=args.targets, scope=args.scope, source=args.source)
            return _out({"steps": [s.to_dict() for s in steps]})
        if cmd == "doctor":
            steps = installer.doctor()
            return _out({"steps": [s.to_dict() for s in steps]})
        if cmd == "sync-install":
            return _out(sync.install_sync_task(interval_minutes=args.interval))
        if cmd == "sync-uninstall":
            return _out(sync.uninstall_sync_task())
        if cmd == "sync-status":
            return _out(sync.sync_task_status())
        if cmd == "import-history":
            return _out(sync.import_streaming_history(args.path))
        if cmd == "compare-covers":
            return _out(vision.compare_images(args.image_a, args.image_b))
        if cmd == "identify-cover":
            cov_kwargs = dict(
                query_hint=args.query_hint,
                query_hints=args.query_hints,
                artist_hint=args.artist_hint,
                multi_cover=not args.single_cover,
                max_regions=args.max_regions,
                include_library=args.include_library,
                include_spotify_search=not args.no_spotify,
                include_itunes=not args.no_itunes,
                include_deezer=not args.no_deezer,
                include_musicbrainz=not args.no_musicbrainz,
                include_metal_archives=not args.no_metal_archives,
                max_candidates=args.max_candidates,
                top_k=args.top,
            )
            if load_tokens() is not None and (args.include_library or not args.no_spotify):
                with SpotifyClient() as client:
                    return _out(vision.identify_cover(client, args.image_source, **cov_kwargs))
            cov_kwargs["include_library"] = False
            cov_kwargs["include_spotify_search"] = False
            return _out(vision.identify_cover(None, args.image_source, **cov_kwargs))

        with SpotifyClient() as client:
            if cmd == "whoami":
                return _out(library.whoami(client))
            if cmd == "playlists":
                items = library.list_playlists(client, max_items=args.limit, owned_only=args.owned_only)
                return _out({"count": len(items), "items": items})
            if cmd == "playlist":
                return _out(
                    library.get_playlist(
                        client,
                        args.playlist_id,
                        include_items=not args.no_items,
                        max_items=args.limit,
                        market=args.market,
                    )
                )
            if cmd == "liked":
                items = library.liked_tracks(client, max_items=args.limit, market=args.market)
                return _out({"count": len(items), "items": items})
            if cmd == "albums":
                items = library.saved_albums(client, max_items=args.limit, market=args.market)
                return _out({"count": len(items), "items": items})
            if cmd == "artists":
                items = library.followed_artists(client, max_items=args.limit)
                return _out({"count": len(items), "items": items})
            if cmd == "top":
                items = library.top_items(client, item_type=args.type, time_range=args.range, limit=args.limit)
                return _out({"count": len(items), "items": items})
            if cmd == "recent":
                items = library.recently_played(client, limit=args.limit)
                return _out({"count": len(items), "items": items})
            if cmd == "now-playing":
                return _out(library.now_playing(client))
            if cmd == "sync":
                return _out(sync.sync_recent_plays(client, limit=args.limit))
            if cmd == "check-library":
                items = library.check_library(client, args.uris)
                return _out({"count": len(items), "items": items})
            if cmd == "search":
                types = tuple(t.strip() for t in args.types.split(",") if t.strip())
                return _out(library.search(client, args.query, types=types, limit=args.limit, market=args.market))
            if cmd == "track":
                return _out(library.get_track(client, args.track_id, market=args.market))
            if cmd == "album":
                return _out(library.get_album(client, args.album_id, include_tracks=not args.no_tracks, market=args.market))
            if cmd == "artist":
                return _out(library.get_artist(client, args.artist_id, include_albums=not args.no_albums, album_limit=args.limit))
            if cmd == "dashboard":
                return _out(
                    dashboard.generate_dashboard(
                        client,
                        period=args.period,
                        start_date=args.start_date,
                        end_date=args.end_date,
                        title=args.title,
                        accent_title=args.accent_title,
                        subtitle=args.subtitle,
                        primary_list=args.primary_list,
                        spotlight_type=args.spotlight_type,
                        chart_style=args.chart_style,
                        top_n=args.top_n,
                        theme=args.theme,
                        playlist_id=args.playlist_id,
                        artist_filter=args.artist_filter,
                        show_genres=not args.no_genres,
                        show_spotlight=not args.no_spotlight,
                        show_daily_chart=args.show_daily_chart,
                        show_user_footer=not args.no_user_footer,
                        output_format=args.output_format,
                        out_path=args.out_path,
                        open_browser=args.open_browser,
                    )
                )
            if cmd == "create-playlist":
                return _out(
                    playlists.create_playlist(
                        client,
                        name=args.name,
                        description=args.description,
                        public=args.public,
                        collaborative=args.collaborative,
                        uris=args.uris,
                        confirm=args.yes,
                    )
                )
            if cmd == "add-tracks":
                return _out(
                    playlists.add_tracks(
                        client,
                        playlist_id=args.playlist_id,
                        uris=args.uris,
                        position=args.position,
                        confirm=args.yes,
                    )
                )
            if cmd == "remove-tracks":
                return _out(
                    playlists.remove_tracks(
                        client,
                        playlist_id=args.playlist_id,
                        uris=args.uris,
                        snapshot_id=args.snapshot_id,
                        confirm=args.yes,
                    )
                )
            if cmd == "update-playlist":
                pub = True if args.public else (False if args.private else None)
                return _out(
                    playlists.update_playlist(
                        client,
                        playlist_id=args.playlist_id,
                        name=args.name,
                        description=args.description,
                        public=pub,
                        confirm=args.yes,
                    )
                )

    except NeedsConfirmationError as exc:
        return _err(
            "needs_confirmation",
            str(exc),
            code=2,
            extra={"needs_confirmation": True, "action": exc.action, "preview": exc.preview},
        )
    except (auth.AuthError, SpotifyAPIError, VisionError, ValueError, RuntimeError) as exc:
        return _err(type(exc).__name__, str(exc), code=1)

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
