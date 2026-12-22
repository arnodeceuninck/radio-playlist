"""The few Spotify calls the web interface needs.

These count towards the same rate limit as the playlist builder, so results are kept for a while
and nothing is retried: when Spotify says to wait, we wait.
"""
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

import requests
import spotipy
from spotipy.oauth2 import SpotifyOAuth

CACHE_S = 180
TRACK_RE = re.compile(r'(?:open\.spotify\.com/(?:intl-[\w-]+/)?track/|^spotify:track:|^)([A-Za-z0-9]{22})(?:[?#/].*)?$')


class SpotifyUnavailable(Exception):
    pass


class UnknownTrack(Exception):
    pass


def parse_track_id(text):
    match = TRACK_RE.search((text or '').strip())
    return match.group(1) if match else None


class SpotifyClient:
    def __init__(self):
        self._api = None
        self._lock = Lock()
        self._blocked_until = 0
        self._playlists = {}

    def _call(self, name, *args, **kwargs):
        wait_s = self._blocked_until - time.time()
        if wait_s > 0:
            raise SpotifyUnavailable(f"Spotify is rate limiting us. Try again in {self._duration(wait_s)}.")
        try:
            if self._api is None:
                auth = SpotifyOAuth(scope='playlist-modify-public', open_browser=False)
                if auth.validate_token(auth.cache_handler.get_cached_token()) is None:
                    raise SpotifyUnavailable("There is no valid Spotify login. Check SPOTIFY_CACHE.")
                # Spotipy replaces an empty status_forcelist by its defaults, which would hide how long to wait
                self._api = spotipy.Spotify(auth_manager=auth, retries=0, status_forcelist=(599,), requests_timeout=15)
            return getattr(self._api, name)(*args, **kwargs)
        except spotipy.SpotifyException as e:
            if e.http_status == 429:
                wait_s = int((e.headers or {}).get('Retry-After', 60))
                self._blocked_until = time.time() + wait_s
                raise SpotifyUnavailable(f"Spotify is rate limiting us. Try again in {self._duration(wait_s)}.")
            if e.http_status in (400, 404) and name == 'track':
                raise UnknownTrack()
            logging.exception(f"Spotify call {name} failed")
            raise SpotifyUnavailable(f"Spotify refused the request ({e.http_status}).")
        except (requests.RequestException, spotipy.SpotifyOauthError) as e:
            logging.exception(f"Spotify call {name} failed")
            raise SpotifyUnavailable("Couldn't reach Spotify.") from e

    @staticmethod
    def _duration(seconds):
        return f"{round(seconds / 3600, 1)} hours" if seconds > 5400 else f"{max(1, round(seconds / 60))} min"

    def playlist_tracks(self, playlist_id, fresh=False):
        """The tracks that are in the playlist right now, oldest first."""
        with self._lock:
            loaded_at, tracks = self._playlists.get(playlist_id, (0, None))
            if fresh or time.time() - loaded_at > CACHE_S:
                tracks, offset = [], 0
                while True:
                    page = self._call('playlist_items', playlist_id, limit=100, offset=offset)
                    tracks += [item.get('track') or item.get('item') for item in page['items']]
                    offset += len(page['items'])
                    if not page.get('next') or not page['items']:
                        break
                self._playlists[playlist_id] = (time.time(), tracks)
            return tracks

    def track(self, track_id):
        """Details of one track. Falls back to the public embed info, which has no artist."""
        try:
            return self._call('track', track_id)
        except SpotifyUnavailable:
            return self.embed_info(track_id)

    @staticmethod
    def embed_info(track_id):
        """Title and cover from Spotify's public oEmbed service, which needs no login."""
        try:
            response = requests.get(
                'https://open.spotify.com/oembed',
                params={'url': f'https://open.spotify.com/track/{track_id}'},
                timeout=10,
            )
            if response.status_code in (400, 404):
                raise UnknownTrack()
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as e:
            raise SpotifyUnavailable("Couldn't reach Spotify to check that link.") from e
        image = data.get('thumbnail_url')
        return {'id': track_id, 'name': data['title'], 'artists': [], 'album': {'images': [{'url': image}] if image else []}}

    def embed_infos(self, track_ids):
        """Same for a few tracks at once, without the ones that fail."""
        def get(track_id):
            try:
                return self.embed_info(track_id)
            except (SpotifyUnavailable, UnknownTrack):
                return None
        with ThreadPoolExecutor(max_workers=4) as executor:
            return [track for track in executor.map(get, track_ids) if track]

    def replace_track(self, playlist_id, old_id, new_id):
        """Swap a track in the playlist, keeping its place. Returns how many were swapped."""
        tracks = self.playlist_tracks(playlist_id, fresh=True)
        positions = [i for i, track in enumerate(tracks) if track and track['id'] == old_id]
        if not positions or old_id == new_id:
            return 0
        # Add first: if the second call fails there's a duplicate instead of a missing song.
        # From back to front, so that the earlier positions stay correct.
        for position in reversed(positions):
            self._call('playlist_add_items', playlist_id, [f'spotify:track:{new_id}'], position=position)
        self._call('playlist_remove_all_occurrences_of_items', playlist_id, [f'spotify:track:{old_id}'])
        self._playlists.pop(playlist_id, None)
        return len(positions)
