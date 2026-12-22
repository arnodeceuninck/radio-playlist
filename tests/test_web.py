import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ.update(
    DATABASE_URL=f"sqlite:///{tempfile.mkdtemp()}/test.db",
    WEB_AUTH_SECRET='s' * 32,
    RADIOS='be.qmusic,be.mnm',
    SPOTIPY_CLIENT_ID='x', SPOTIPY_CLIENT_SECRET='x', SPOTIPY_CLIENT_USERNAME='x', SPOTIPY_REDIRECT_URI='http://localhost',
)
os.environ.pop('SPOTIFY_CACHE', None)

import spotipy
from Database import Playlist, Radio, RadioSong, RejectedMatch, Song, session
from PlaylistBuilders.SpotifyPlaylistBuilder import SpotifyPlaylistBuilder
from web import app as web
from web.spotify import SpotifyUnavailable, parse_track_id

WRONG, RIGHT, OTHER = 'W' * 22, 'R' * 22, 'O' * 22
AUTH = {'X-Auth-Secret': 's' * 32}


def track(id, name, artist):
    return {'id': id, 'name': name, 'artists': [{'name': artist}], 'album': {'images': []}}


TRACKS = {
    WRONG: track(WRONG, 'Viva La Vida', 'Julien Cohen'),
    RIGHT: track(RIGHT, 'Viva La Vida', 'Coldplay'),
    OTHER: track(OTHER, 'Animal', 'KATSEYE'),
}


class FakeApi:
    limited = False

    def __init__(self):
        self.playlist = [OTHER, WRONG, OTHER, WRONG]

    def check(self):
        if self.limited:
            raise spotipy.SpotifyException(429, -1, 'slow down', headers={'Retry-After': '7200'})

    def playlist_items(self, id, limit, offset):
        self.check()
        return {'items': [{'track': TRACKS[t]} for t in self.playlist[offset:offset + limit]], 'next': None}

    def track(self, id):
        self.check()
        if id not in TRACKS:
            raise spotipy.SpotifyException(404, -1, 'not found')
        return TRACKS[id]

    def playlist_add_items(self, id, uris, position):
        self.check()
        self.playlist.insert(position, uris[0].split(':')[-1])

    def playlist_remove_all_occurrences_of_items(self, id, uris):
        self.check()
        self.playlist = [t for t in self.playlist if t != uris[0].split(':')[-1]]


@pytest.fixture
def api():
    for model in (RejectedMatch, RadioSong, Song, Radio, Playlist):
        session.query(model).delete()
    radio = Radio(id=8, name='be.qmusic')
    viva = Song(id=1, title='Viva la vida', artist='COLDPLAY', spotify_id=WRONG)
    animal = Song(id=2, title='Animal', artist='KATSEYE', spotify_id=OTHER)
    session.add_all([radio, viva, animal, Playlist(name='Qmusic - Live Radio', spotify_id='P' * 22)])
    session.flush()
    session.add_all([RadioSong(radio_id=8, song_id=s, start_time=datetime(2026, 12, 22, 15, m)) for m, s in enumerate([2, 1, 2, 1])])
    session.commit()
    web.spotify = web.SpotifyClient()
    web.spotify._api = FakeApi()
    web.spotify.embed_info = lambda id: {**TRACKS[id], 'artists': []}
    return web.spotify._api


@pytest.fixture
def client(api):
    return web.app.test_client()


def plays(client):
    return client.get('/api/plays?radio=be.qmusic&fresh', headers=AUTH).get_json()


def test_needs_login(client):
    for path in ('/', '/api/radios', '/api/plays?radio=be.qmusic', '/static/index.html'):
        assert client.get(path).status_code == 403
    assert client.post('/api/songs/1/forget', json={}).status_code == 403
    assert client.post('/api/songs/1/forget', data='{}', headers=AUTH).status_code == 415
    assert client.get('/health').status_code == 200


def test_shows_heard_and_picked(client):
    data = plays(client)
    row = data['plays'][0]
    assert row['heard'] == {'title': 'Viva la vida', 'artist': 'COLDPLAY'}
    assert (row['track']['name'], row['track']['artist']) == ('Viva La Vida', 'Julien Cohen')
    assert [p['suspicious'] for p in data['plays']] == [True, False, True, False]
    assert all(p['in_playlist'] for p in data['plays'])


def test_loads_missing_names_in_background(client, api):
    api.limited = True
    session.query(web.SpotifyTrack).delete()
    session.commit()
    assert plays(client)['loading_names']
    for _ in range(50):
        data = plays(client)
        if not data['loading_names']:
            break
        time.sleep(0.05)
    assert [p['track']['name'] for p in data['plays'][:2]] == ['Viva La Vida', 'Animal']


def test_replace(client, api):
    r = client.post('/api/songs/1/match', headers=AUTH, json={
        'url': f'https://open.spotify.com/intl-nl/track/{RIGHT}?si=abc', 'radio': 'be.qmusic', 'replace': True})
    assert r.get_json() == {'replaced': 2, 'warning': None}
    assert api.playlist == [OTHER, RIGHT, OTHER, RIGHT]
    row = plays(client)['plays'][0]
    assert row['track']['artist'] == 'Coldplay' and row['next']['id'] == RIGHT and not row['suspicious']


def test_only_next_time(client, api):
    client.post('/api/songs/1/match', headers=AUTH, json={'url': RIGHT, 'radio': 'be.qmusic', 'replace': False})
    assert WRONG in api.playlist
    row = plays(client)['plays'][0]
    assert row['track']['id'] == WRONG and row['next']['id'] == RIGHT


def test_saves_while_rate_limited(client, api):
    api.limited = True
    r = client.post('/api/songs/1/match', headers=AUTH, json={'url': RIGHT, 'radio': 'be.qmusic', 'replace': True})
    assert r.status_code == 200 and '2.0 hours' in r.get_json()['warning']
    data = plays(client)
    assert 'rate limiting' in data['warning'] and len(data['plays']) == 4
    assert data['plays'][0]['track']['id'] == WRONG and data['plays'][0]['next']['id'] == RIGHT
    # Trying again later still finds the wrong one in the playlist
    api.limited, web.spotify._blocked_until = False, 0
    r = client.post('/api/songs/1/match', headers=AUTH, json={'url': RIGHT, 'radio': 'be.qmusic', 'replace': True})
    assert r.get_json()['replaced'] == 2 and WRONG not in api.playlist


def test_bad_links(client):
    for url in ('', 'hello', f'https://open.spotify.com/album/{RIGHT}', 'x' * 23, 'N' * 22):
        assert client.post('/api/songs/1/match', headers=AUTH, json={'url': url}).status_code == 400
    assert parse_track_id(f'spotify:track:{RIGHT}') == RIGHT


def test_forget_and_look_up_again(client, api):
    client.post('/api/songs/1/forget', headers=AUTH, json={'reject': True})
    row = plays(client)['plays'][0]
    assert row['track']['id'] == WRONG and row['next'] is None

    # The playlist builder now skips the rejected version
    builder = SpotifyPlaylistBuilder('Qmusic - Live Radio')
    builder.SPOTIFY_REQUEST_MIN_INTERVAL_S = 0
    builder.SPOTIFY_MAX_REQUESTS_PER_WINDOW = 100
    added = []

    class Api:
        def search(self, q, type, limit):
            assert limit == 4
            return {'tracks': {'items': [TRACKS[WRONG], TRACKS[RIGHT]]}}

        def playlist_add_items(self, id, uris):
            added.extend(uris)

        def playlist_change_details(self, *args, **kwargs):
            pass

    builder.spotify = Api()
    session.expire_all()
    play = RadioSong(radio_id=8, song_id=1, start_time=datetime(2026, 12, 22, 16))
    session.add(play)
    session.commit()
    builder.add_song(play)
    assert added == [f'spotify:track:{RIGHT}']
    assert play.spotify_id == RIGHT and play.song.spotify_id == RIGHT


def test_startup_makes_no_requests(api):
    builder = SpotifyPlaylistBuilder()
    assert not builder._spotify_request_times
    assert builder.switch_playlist('Qmusic - Live Radio').playlist.spotify_id == 'P' * 22


def test_keeps_away_while_rate_limited(monkeypatch):
    """With the real client, to check that the wait time isn't lost on the way."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    from web import spotify as module
    requests_seen = []

    class Limited(BaseHTTPRequestHandler):
        def do_GET(self):
            requests_seen.append(self.path)
            self.send_response(429)
            self.send_header('Retry-After', '39600')
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(('127.0.0.1', 0), Limited)
    Thread(target=server.serve_forever, daemon=True).start()

    class Auth:
        def __init__(self, **kwargs):
            self.cache_handler = self

        def get_cached_token(self):
            return 'token'

        def validate_token(self, token):
            return token

        def get_access_token(self, as_dict=False):
            return 'token'

    monkeypatch.setattr(module, 'SpotifyOAuth', Auth)
    monkeypatch.setattr(spotipy.Spotify, '_get_id', lambda self, type, id: id)
    client = module.SpotifyClient()
    real = spotipy.Spotify.__init__

    def init(self, *args, **kwargs):
        real(self, *args, **kwargs)
        self.prefix = f'http://127.0.0.1:{server.server_port}/'

    monkeypatch.setattr(spotipy.Spotify, '__init__', init)
    for _ in range(3):
        with pytest.raises(SpotifyUnavailable, match='11.0 hours'):
            client.playlist_tracks('P' * 22)
    assert len(requests_seen) == 1
    server.shutdown()
