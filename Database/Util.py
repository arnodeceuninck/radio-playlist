from Database import Song, RadioSong, session, Radio, SpotifyTrack, RejectedMatch
from sqlalchemy import desc, column

def get_last_radio_song(radio_name):
    return session.query(RadioSong).join(Radio).filter(Radio.name == radio_name).order_by(desc(RadioSong.start_time)).first()

def get_or_create_song(title, artist):
    song = session.query(Song).filter_by(title=title, artist=artist).first()
    if song is None:
        song = Song(title=title, artist=artist)
        session.add(song)
        session.commit()
    return song

def get_or_create_radio(name):
    radio = session.query(Radio).filter_by(name=name).first()
    if radio is None:
        radio = Radio(name=name)
        session.add(radio)
        session.commit()
    return radio

def save_track(track, db=session):
    """Remember the name, artists and cover of a track from a Spotify API response."""
    images = track.get('album', {}).get('images') or []
    db.merge(SpotifyTrack(
        id=track['id'],
        name=track['name'],
        artist=', '.join(artist['name'] for artist in track['artists']),
        image_url=images[min(1, len(images) - 1)]['url'] if images else None, # from large to small, so this is the medium one
    ))

def get_rejected_ids(song, db=session):
    return {r.spotify_id for r in db.query(RejectedMatch).filter_by(song_id=song.id)}
