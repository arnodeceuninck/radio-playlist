"""Web interface: a public overview of the radios, and an admin part to manage them and correct songs.

There is no login in here. A proxy has to handle that and pass WEB_AUTH_SECRET along with each
request to /admin, see docker-compose.web.yml.
"""
import hmac
import json
import logging
import os
import re
import time
from difflib import SequenceMatcher
from threading import Lock, Thread

import requests
from bs4 import BeautifulSoup
from markupsafe import escape
from dotenv import load_dotenv
from flask import Flask, abort, jsonify, redirect, request, send_from_directory
from sqlalchemy import create_engine
from sqlalchemy.orm import joinedload, scoped_session, sessionmaker

load_dotenv()

from Database import Playlist, Radio, RadioSong, RejectedMatch, Song, SpotifyTrack, Station, session as startup_session
from Database.Util import save_track
from cache_loader import load_cache_from_env
from radios import KNOWN_RADIOS, enabled_radios, seed_stations
from web.spotify import SpotifyClient, SpotifyUnavailable, UnknownTrack, parse_track_id

RECENT_PLAYS = 120
LOOK_FOR_COVERS_S = 20
TRY_NAMES_AGAIN_S = 600
SUSPICIOUS_BELOW = 0.6

logging.basicConfig(format='%(asctime)s - %(levelname)s - %(message)s', level=logging.INFO)
seed_stations(startup_session)
startup_session.close()
load_cache_from_env()

AUTH_SECRET = os.environ['WEB_AUTH_SECRET']
if len(AUTH_SECRET) < 32:
    raise RuntimeError("WEB_AUTH_SECRET must have at least 32 characters")

# The playlist builder shares one session for its whole life, here each request gets its own
db = scoped_session(sessionmaker(bind=create_engine(os.environ['DATABASE_URL'], pool_pre_ping=True)))
spotify = SpotifyClient()
app = Flask(__name__, static_folder=None)
# Everything else needs a login
PUBLIC = {'health', 'overview_page', 'shared_file', 'radios'}
PAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')


@app.before_request
def check_access():
    if request.endpoint in PUBLIC:
        return
    if not hmac.compare_digest(request.headers.get('X-Auth-Secret', '').encode(), AUTH_SECRET.encode()):
        abort(403)
    # Other sites can't make the browser send JSON here without permission
    if request.method == 'POST' and not request.is_json:
        abort(415)


@app.after_request
def set_headers(response):
    if not (response.cache_control.public and response.status_code == 200):
        response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@app.teardown_appcontext
def close_session(_):
    db.remove()


def problem(message, status=400):
    return jsonify(error=message), status


def get_radios():
    return enabled_radios(db)


def get_playlist_id(radio):
    playlist = db.query(Playlist).filter_by(name=get_radios().get(radio)).first()
    return playlist.spotify_id if playlist else None


def similarity(a, b):
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def looks_wrong(song, track):
    """The artist is the best hint: covers have the right title, but someone else's name."""
    if track is None or not track.artist or not song.artist:
        return False
    heard, found = song.artist.lower(), track.artist.lower()
    first = found.split(', ')[0]
    if first in heard or heard in found:
        return False
    return similarity(heard, first) < SUSPICIOUS_BELOW


def track_json(track_id, tracks):
    if track_id is None:
        return None
    track = tracks.get(track_id)
    return {
        'id': track_id,
        'url': f'https://open.spotify.com/track/{track_id}',
        'name': track.name if track else None,
        'artist': track.artist if track else None,
        'image': track.image_url if track else None,
    }


@app.get('/health')
def health():
    return 'ok'


@app.get('/')
def overview_page():
    """The page with the stations already in it, so that the browser can start on the covers right away."""
    with open(os.path.join(PAGES, 'overview.html'), encoding='utf-8') as file:
        page = file.read()
    try:
        stations = list_radios()
    except Exception:
        logging.exception("Couldn't add the stations to the page, it will ask for them itself")
        return page
    images = dict.fromkeys(s['last_song']['image'] for s in stations if s['running'] and s['last_song'] and s['last_song']['image'])
    start = ''.join(f'<link rel="preload" as="image" href="{escape(image)}">\n' for image in images)
    # Song titles come from outside, so they can't be allowed to close the script
    start += f"<script>const START = {json.dumps(stations).replace('<', chr(92) + 'u003c')};</script>\n"
    return page.replace('<!-- stations -->\n', start)


@app.get('/<any("style.css", "common.js", "archivo.woff2"):name>')
def shared_file(name):
    response = send_from_directory(PAGES, name)
    if name.endswith('.woff2'):
        response.headers['Cache-Control'] = 'public, max-age=31536000'
    return response


@app.get('/admin')
def admin():
    return redirect('/admin/')


@app.get('/admin/')
def radios_page():
    return send_from_directory(PAGES, 'radios.html')


@app.get('/admin/songs')
def songs_page():
    return send_from_directory(PAGES, 'songs.html')


def short_name(name):
    return name.replace(' - Live Radio', '')


def last_track_id(playlist):
    return playlist.last_song.spotify_id if playlist and playlist.last_song else None


def readable(text):
    """Some radios send everything in capitals. Short names stay as they are, since they can be meant like that."""
    if text and text.isupper():
        return ' '.join(word if len(word) < 5 and len(text) < 5 else word.capitalize() for word in text.split(' '))
    return text


def radio_json(id, name, running, playlist, tracks):
    song = playlist and playlist.last_song
    track = tracks.get(last_track_id(playlist))
    return {
        'id': id,
        'name': short_name(name),
        'running': running,
        'playlist_url': f'https://open.spotify.com/playlist/{playlist.spotify_id}' if playlist else None,
        'updated_at': playlist.updated_at.astimezone().isoformat() if playlist and playlist.updated_at else None,
        'last_song': {
            'title': track.name if track else readable(song.title),
            'artist': (track and track.artist) or readable(song.artist),
            'image': track.image_url if track else None,
        } if song else None,
    }


@app.get('/api/radios')
def radios():
    """Public."""
    return jsonify(list_radios())


def list_radios():
    """The running radios, and those that were turned off but still have a playlist."""
    running = get_radios()
    playlists = {p.name: p for p in db.query(Playlist).options(joinedload(Playlist.last_song))}
    others = {**KNOWN_RADIOS, **dict(db.query(Station.id, Station.name).all())}
    off = {
        id: name for id, name in others.items()
        if id not in running and name not in running.values() and name in playlists and playlists[name].updated_at
    }
    off = dict(sorted(off.items(), key=lambda item: playlists[item[1]].updated_at, reverse=True))

    ids = [i for i in (last_track_id(playlists.get(name)) for name in [*running.values(), *off.values()]) if i]
    tracks = {track.id: track for track in db.query(SpotifyTrack).filter(SpotifyTrack.id.in_(ids))}
    missing = [i for i in ids if i not in tracks]
    if missing:
        load_names(missing)
    return (
        [radio_json(id, name, True, playlists.get(name), tracks) for id, name in running.items()]
        + [radio_json(id, name, False, playlists[name], tracks) for id, name in off.items()]
    )


@app.get('/admin/api/radios/available')
def available_radios():
    """Known radios that don't have a playlist yet"""
    names = {**KNOWN_RADIOS, **dict(db.query(Station.id, Station.name).all())}
    enabled = get_radios()
    used = {name for (name,) in db.query(Playlist.name).filter(Playlist.updated_at.isnot(None))} | set(enabled.values())
    options = [{'id': id, 'name': short_name(name)} for id, name in names.items() if name not in used]
    return jsonify(sorted(options, key=lambda option: option['name'].lower()))


def look_up_radio(identifier):
    """The name of a radio on OnlineRadioBox, or None if it has no list of played songs."""
    country, radio = identifier.split('.')
    url = f'https://onlineradiobox.com/{country}/{radio}/playlist/'
    try:
        response = requests.get(url, timeout=10)
    except requests.ConnectionError:
        response = requests.get(url, timeout=10)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    soup = BeautifulSoup(response.text, 'html.parser')
    title = soup.find('meta', property='og:title')
    if soup.find('table', attrs={'class': 'tablelist-schedule'}) is None or not title:
        return None
    return title['content'].strip() or None


@app.post('/admin/api/radios')
def add_radio():
    text = str(request.get_json().get('radio') or '').strip().lower()
    match = re.search(r'onlineradiobox\.com/([a-z]{2})/([a-z0-9_-]+)', text) or re.fullmatch(r'([a-z]{2})\.([a-z0-9_-]+)', text)
    if match is None:
        return problem("That isn't an OnlineRadioBox link. It should look like https://onlineradiobox.com/be/joe/")
    identifier = '.'.join(match.groups())

    station = db.get(Station, identifier)
    if station is None:
        name = KNOWN_RADIOS.get(identifier)
        if name is None:
            try:
                found = look_up_radio(identifier)
            except requests.RequestException:
                return problem("Couldn't reach OnlineRadioBox. Try again in a moment.", 503)
            if found is None:
                return problem("OnlineRadioBox has no list of played songs for this radio.")
            name = f'{found} - Live Radio'
        if db.query(Station).filter_by(name=name).first():
            return problem(f"There already is a radio called {short_name(name)}.", 409)
        station = Station(id=identifier, name=name)
        db.add(station)
    station.enabled = True
    name = short_name(station.name)
    db.commit()
    logging.info(f"Radio {identifier} enabled")
    return jsonify(name=name)


@app.post('/admin/api/radios/<identifier>/off')
def turn_off_radio(identifier):
    station = db.get(Station, identifier)
    if station is None:
        return problem("Unknown radio.", 404)
    station.enabled = False
    db.commit()
    logging.info(f"Radio {identifier} disabled")
    return jsonify(ok=True)


@app.get('/admin/api/plays')
def plays():
    radio = request.args.get('radio')
    if radio not in get_radios():
        return problem("Unknown radio.", 404)

    playlist_id, warning, in_playlist = get_playlist_id(radio), None, None
    if playlist_id:
        try:
            tracks = [t for t in spotify.playlist_tracks(playlist_id, fresh='fresh' in request.args) if t and t.get('id')]
            in_playlist = {track['id'] for track in tracks}
            for track in {track['id']: track for track in tracks}.values():
                save_track(track, db)
            db.commit()
        except SpotifyUnavailable as e:
            warning = str(e)

    recent = (
        db.query(RadioSong).join(Radio).options(joinedload(RadioSong.song))
        .filter(Radio.name == radio).order_by(RadioSong.id.desc()).limit(RECENT_PLAYS).all()
    )
    ids = {i for play in recent for i in (play.spotify_id, play.song.spotify_id) if i} | (in_playlist or set())
    known = {track.id: track for track in db.query(SpotifyTrack).filter(SpotifyTrack.id.in_(ids))}
    # Tracks that were matched before their names were kept. Only happens once per track.
    missing = [i for i in dict.fromkeys(i for play in recent for i in (play.spotify_id, play.song.spotify_id)) if i and i not in known]
    loading_names = load_names(missing) if missing else False

    rows = []
    for play in recent:
        song = play.song
        added_id = play.spotify_id or song.spotify_id
        rows.append({
            'song_id': song.id,
            'played_at': play.start_time.isoformat(),
            'heard': {'title': song.title, 'artist': song.artist},
            'track': track_json(added_id, known),
            'next': track_json(song.spotify_id, known),
            'in_playlist': None if in_playlist is None else added_id in in_playlist,
            'suspicious': added_id == song.spotify_id and looks_wrong(song, known.get(added_id)),
        })

    return jsonify(
        plays=rows,
        warning=warning,
        loading_names=loading_names,
        playlist_url=f'https://open.spotify.com/playlist/{playlist_id}' if playlist_id else None,
    )


names_lock = Lock()
names_failed = {} # track id: when


def load_names(track_ids):
    """Look up names in the background, since it can take a while. Returns whether there's more to come."""
    track_ids = [i for i in track_ids if time.time() - names_failed.get(i, 0) > TRY_NAMES_AGAIN_S]
    if not track_ids:
        return False
    if names_lock.acquire(blocking=False):
        Thread(target=_load_names, args=(track_ids,), daemon=True).start()
    return True


def _load_names(track_ids):
    try:
        for track_id in track_ids:
            try:
                track = spotify.embed_info(track_id)
            except (SpotifyUnavailable, UnknownTrack):
                names_failed[track_id] = time.time()
                continue
            if db.get(SpotifyTrack, track_id) is None:
                save_track(track, db)
            db.commit()
    except Exception:
        logging.exception("Looking up names failed")
    finally:
        db.remove()
        names_lock.release()


def watch_covers():
    """Look up the last song of each station when it's played, instead of when somebody opens the page."""
    while True:
        try:
            list_radios()
        except Exception:
            logging.exception("Looking for new covers failed")
        finally:
            db.remove()
        time.sleep(LOOK_FOR_COVERS_S)


def serve():
    """What gunicorn runs: the app, and the lookup of covers next to it."""
    Thread(target=watch_covers, daemon=True).start()
    return app


def change_match(song, new_id):
    """Point a song to another track (or none) and keep what was added for earlier plays."""
    db.query(RadioSong).filter_by(song_id=song.id, spotify_id=None).update({'spotify_id': song.spotify_id})
    song.spotify_id = new_id


@app.post('/admin/api/songs/<int:song_id>/match')
def set_match(song_id):
    data = request.get_json()
    song = db.get(Song, song_id)
    if song is None:
        return problem("Unknown song.", 404)
    new_id = parse_track_id(data.get('url'))
    if new_id is None:
        return problem("That isn't a Spotify track link. It should look like https://open.spotify.com/track/…")

    try:
        save_track(spotify.track(new_id), db)
    except UnknownTrack:
        return problem("Spotify doesn't know this track.")
    except SpotifyUnavailable as e:
        return problem(str(e), 503)

    # The playlist can hold another track than the current match, if that was changed before
    old_ids = {song.spotify_id}
    radio = data.get('radio')
    radio_id = db.query(Radio.id).filter_by(name=radio).scalar()
    recent = (
        db.query(RadioSong).filter_by(song_id=song.id, radio_id=radio_id)
        .order_by(RadioSong.id.desc()).limit(RECENT_PLAYS).all()
    )
    old_ids = (old_ids | {play.spotify_id for play in recent}) - {None, new_id}

    db.query(RejectedMatch).filter_by(song_id=song.id, spotify_id=new_id).delete()
    change_match(song, new_id)
    db.commit()

    replaced, warning = 0, None
    playlist_id = get_playlist_id(radio) if data.get('replace') else None
    if playlist_id:
        # Leave tracks alone that also belong to another song
        shared = {i for (i,) in db.query(Song.spotify_id).filter(Song.spotify_id.in_(old_ids), Song.id != song.id)}
        try:
            for old_id in old_ids - shared:
                count = spotify.replace_track(playlist_id, old_id, new_id)
                replaced += count
                if count:
                    db.query(RadioSong).filter_by(song_id=song.id, radio_id=radio_id, spotify_id=old_id).update({'spotify_id': new_id})
                    db.commit()
        except SpotifyUnavailable as e:
            warning = f"Saved for next time, but the playlist itself wasn't changed. {e}"
        if shared and not warning:
            warning = "Saved for next time. The playlist wasn't changed, because another song uses the same track."
    logging.info(f"Song '{song}' now uses track {new_id}, replaced {replaced} in the playlist")
    return jsonify(replaced=replaced, warning=warning)


@app.post('/admin/api/songs/<int:song_id>/forget')
def forget_match(song_id):
    song = db.get(Song, song_id)
    if song is None:
        return problem("Unknown song.", 404)
    if song.spotify_id:
        if request.get_json().get('reject'):
            db.merge(RejectedMatch(song_id=song.id, spotify_id=song.spotify_id))
        logging.info(f"Song '{song}' no longer uses track {song.spotify_id}")
        change_match(song, None)
        db.commit()
    return jsonify(ok=True)
