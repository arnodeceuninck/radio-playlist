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
from Database import Playlist, Radio, RadioSong, RejectedMatch, Song, Station, session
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
    for model in (RejectedMatch, RadioSong, Playlist, Song, Radio, Station):
        session.query(model).delete()
    radio = Radio(id=8, name='be.qmusic')
    viva = Song(id=1, title='Viva la vida', artist='COLDPLAY', spotify_id=WRONG)
    animal = Song(id=2, title='Animal', artist='KATSEYE', spotify_id=OTHER)
    session.add_all([radio, viva, animal, Playlist(name='Qmusic - Live Radio', spotify_id='P' * 22)])
    session.flush()
    web.seed_stations(session)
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
    return client.get('/admin/api/plays?radio=be.qmusic&fresh', headers=AUTH).get_json()


def test_only_admin_needs_login(client):
    for path in ('/admin', '/admin/', '/admin/songs', '/admin/api/radios/available', '/admin/api/plays?radio=be.qmusic'):
        assert client.get(path).status_code == 403
        assert client.get(path, headers={'X-Auth-Secret': 'x' * 32}).status_code == 403
        assert client.get(path, headers=AUTH).status_code in (200, 302)
    for path in ('/admin/api/songs/1/forget', '/admin/api/radios', '/admin/api/radios/be.qmusic/off'):
        assert client.post(path, json={}).status_code == 403
        assert client.post(path, data='{}', headers=AUTH).status_code == 415
    for path in ('/', '/style.css', '/common.js', '/archivo.woff2', '/api/radios', '/health'):
        assert client.get(path).status_code == 200
    # Other spellings of the path don't get to the admin part either
    for path in ('/Admin/', '/x/../admin/songs', '/admin%2fsongs', '/songs.html', '/static/songs.html'):
        assert client.get(path).status_code in (403, 404, 308)


def test_overview(client):
    session.query(Playlist).update({'updated_at': datetime(2026, 12, 22, 15, 4), 'last_song_id': 2})
    web.save_track(TRACKS[OTHER], session)
    session.commit()
    mnm, qmusic = client.get('/api/radios').get_json()
    assert (mnm['name'], mnm['playlist_url'], mnm['updated_at']) == ('MNM', None, None)
    assert qmusic['playlist_url'] == 'https://open.spotify.com/playlist/' + 'P' * 22
    assert qmusic['updated_at'].startswith('2026-12-22T15:04:00') and len(qmusic['updated_at']) > 19
    assert qmusic['last_song'] == {'title': 'Animal', 'artist': 'KATSEYE', 'image': None}
    assert [web.readable(t) for t in ('RUN AWAY WITH ME', 'Animal', 'ABBA', None)] == ['Run Away With Me', 'Animal', 'ABBA', None]
    # Turned off, but the playlist is still there
    session.add(Playlist(name='JOE - Live Radio', spotify_id='J' * 22, updated_at=datetime(2026, 9, 6)))
    session.add(Playlist(name='TST - Live', spotify_id='T' * 22))
    session.commit()
    radios = client.get('/api/radios').get_json()
    assert [(r['name'], r['running']) for r in radios] == [('MNM', True), ('Qmusic', True), ('JOE', False)]
    assert radios[2]['playlist_url'].endswith('J' * 22)
    available = [r['id'] for r in client.get('/admin/api/radios/available', headers=AUTH).get_json()]
    assert 'be.joe' not in available and 'be.r1' in available
    client.post('/admin/api/radios', headers=AUTH, json={'radio': 'be.joe'})
    assert client.get('/api/radios').get_json()[0]['running']


def names(client):
    return [radio['name'] for radio in client.get('/api/radios').get_json()]


def test_overview_starts_with_the_stations(client, monkeypatch):
    song = session.get(Song, 2)
    song.spotify_id, song.title = None, '</script><b>'
    session.query(Playlist).one().last_song_id = 2
    session.commit()
    page = client.get('/').text
    assert 'const START = [' in page and '<!-- stations -->' not in page
    assert '</script><b>' not in page and 'rel="preload" as="image"' not in page

    song.spotify_id = OTHER
    web.save_track({**TRACKS[OTHER], 'album': {'images': [{'url': 'https://covers.test/a"b'}]}}, session)
    session.commit()
    assert '<link rel="preload" as="image" href="https://covers.test/a&#34;b">' in client.get('/').text

    def broken():
        raise RuntimeError
    monkeypatch.setattr(web, 'list_radios', broken)
    page = client.get('/')
    assert page.status_code == 200 and 'START = [' not in page.text


def test_looks_up_covers_without_visitors(client, monkeypatch):
    session.query(Playlist).one().last_song_id = 2
    session.query(web.SpotifyTrack).delete()
    session.commit()
    monkeypatch.setattr(web, 'LOOK_FOR_COVERS_S', 3600)
    web.names_failed.clear()
    assert web.serve() is web.app
    for _ in range(50):
        time.sleep(0.05)
        session.rollback()
        if session.get(web.SpotifyTrack, OTHER):
            break
    assert session.get(web.SpotifyTrack, OTHER).name == 'Animal'


def test_add_and_remove_radios(client, monkeypatch):
    def post(path, **data):
        return client.post('/admin/api/radios' + path, headers=AUTH, json=data)

    monkeypatch.setattr(web, 'look_up_radio', lambda id: {'nl.radio538': 'Radio 538', 'be.other': 'MNM'}.get(id))
    assert names(client) == ['MNM', 'Qmusic']
    assert post('/be.mnm/off').status_code == 200
    assert names(client) == ['Qmusic']
    assert 'be.mnm' in [r['id'] for r in client.get('/admin/api/radios/available', headers=AUTH).get_json()]
    assert post('', radio='be.mnm').get_json() == {'name': 'MNM'}
    assert post('', radio='be.joe').get_json() == {'name': 'JOE'}
    assert post('', radio='https://onlineradiobox.com/nl/radio538/playlist/?lang=en').get_json() == {'name': 'Radio 538'}
    assert names(client) == ['JOE', 'MNM', 'Qmusic', 'Radio 538']
    assert post('', radio='be.other').status_code == 409
    for bad in ('be.nothere', '', 'hello', None, 'https://example.com/be/joe', 'be.../x'):
        assert post('', radio=bad).status_code == 400
    assert post('/be.unknown/off').status_code == 404


def test_builder_follows_the_radios(api, monkeypatch):
    import main
    polled = []

    class Builder:
        add_song = print

        def switch_playlist(self, name):
            polled.append(name)

    monkeypatch.setattr(main.time, 'sleep', lambda s: None)
    monkeypatch.setattr(main.OnlineRadioBoxSongChangeDetector, 'handle_new_songs', lambda self: None)
    builder = main.MultiRadioPlaylistBuilder(Builder())
    builder.poll()
    assert polled == ['MNM - Live Radio', 'Qmusic - Live Radio']
    client, polled[:] = web.app.test_client(), []
    client.post('/admin/api/radios/be.mnm/off', headers=AUTH, json={})
    client.post('/admin/api/radios', headers=AUTH, json={'radio': 'be.joe'})
    builder.poll()
    assert polled == ['JOE - Live Radio', 'Qmusic - Live Radio']
    session.query(Station).update({'enabled': False})
    session.commit()
    polled.clear()
    builder.poll()
    assert polled == []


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
    r = client.post('/admin/api/songs/1/match', headers=AUTH, json={
        'url': f'https://open.spotify.com/intl-nl/track/{RIGHT}?si=abc', 'radio': 'be.qmusic', 'replace': True})
    assert r.get_json() == {'replaced': 2, 'warning': None}
    assert api.playlist == [OTHER, RIGHT, OTHER, RIGHT]
    row = plays(client)['plays'][0]
    assert row['track']['artist'] == 'Coldplay' and row['next']['id'] == RIGHT and not row['suspicious']


def test_only_next_time(client, api):
    client.post('/admin/api/songs/1/match', headers=AUTH, json={'url': RIGHT, 'radio': 'be.qmusic', 'replace': False})
    assert WRONG in api.playlist
    row = plays(client)['plays'][0]
    assert row['track']['id'] == WRONG and row['next']['id'] == RIGHT


def test_saves_while_rate_limited(client, api):
    api.limited = True
    r = client.post('/admin/api/songs/1/match', headers=AUTH, json={'url': RIGHT, 'radio': 'be.qmusic', 'replace': True})
    assert r.status_code == 200 and '2.0 hours' in r.get_json()['warning']
    data = plays(client)
    assert 'rate limiting' in data['warning'] and len(data['plays']) == 4
    assert data['plays'][0]['track']['id'] == WRONG and data['plays'][0]['next']['id'] == RIGHT
    # Trying again later still finds the wrong one in the playlist
    api.limited, web.spotify._blocked_until = False, 0
    r = client.post('/admin/api/songs/1/match', headers=AUTH, json={'url': RIGHT, 'radio': 'be.qmusic', 'replace': True})
    assert r.get_json()['replaced'] == 2 and WRONG not in api.playlist


def test_bad_links(client):
    for url in ('', 'hello', f'https://open.spotify.com/album/{RIGHT}', 'x' * 23, 'N' * 22):
        assert client.post('/admin/api/songs/1/match', headers=AUTH, json={'url': url}).status_code == 400
    assert parse_track_id(f'spotify:track:{RIGHT}') == RIGHT


def test_forget_and_look_up_again(client, api):
    client.post('/admin/api/songs/1/forget', headers=AUTH, json={'reject': True})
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
    assert builder.playlist.last_song_id == 1 and builder.playlist.updated_at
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
