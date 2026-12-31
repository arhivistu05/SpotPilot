"""Teste pentru sync_recent_plays, import_streaming_history si now_playing."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from spotpilot import library, sync
from spotpilot.client import SpotifyClient
from spotpilot.config import TokenData
from tests.fake_spotify import FakeSpotifyServer


def test_import_streaming_history_zip_and_json(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SPOTPILOT_HOME", str(tmp_path / "home"))
    ext_rows = [
        {
            "ts": "2026-12-21T18:00:00Z",
            "ms_played": 210000,
            "master_metadata_track_name": "Arise",
            "master_metadata_album_artist_name": "Sepultura",
            "master_metadata_album_album_name": "Arise",
            "spotify_track_uri": "spotify:track:5RKNHGP5Nv526dJ5LmgcjX",
        },
        {"ts": "2026-12-21T18:05:00Z", "ms_played": 3000, "master_metadata_track_name": "Skipped"},
    ]
    acct_rows = [
        {"endTime": "2026-12-25 14:30", "msPlayed": 195000, "trackName": "Symbolic", "artistName": "Death"},
    ]
    zpath = tmp_path / "my_spotify_data.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("Spotify Extended Streaming History/Streaming_History_Audio_2026.json", json.dumps(ext_rows))
        zf.writestr("StreamingHistory_music_0.json", json.dumps(acct_rows))

    res = sync.import_streaming_history(str(zpath))
    assert res["files_read"] == 2
    assert res["parsed_plays"] == 2
    assert res["added"] == 2
    assert res["total_history"] == 2

    # Idempotent: al doilea import nu dubleaza nimic
    res2 = sync.import_streaming_history(str(zpath))
    assert res2["added"] == 0
    assert res2["total_history"] == 2


def test_sync_recent_plays_appends_to_history(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SPOTPILOT_HOME", str(tmp_path / "home"))
    with FakeSpotifyServer() as srv:
        tokens = TokenData(access_token=srv.access_token, refresh_token=srv.refresh_token, source="file")
        with SpotifyClient(tokens=tokens, api_base_url=srv.api_base_url, accounts_base_url=srv.base_url) as c:
            res = sync.sync_recent_plays(c, limit=50)
            assert res["synced"] is True
            assert res["added"] == 1
            res2 = sync.sync_recent_plays(c, limit=50)
            assert res2["added"] == 0
