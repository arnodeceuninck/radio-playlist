"""Which radios get a playlist. They're kept in the database and managed in the web interface."""
import logging
import os

from sqlalchemy.exc import IntegrityError

from Database import Station

# OnlineRadioBox identifier -> playlist name
KNOWN_RADIOS = {
    'be.mnmhits': 'MNM Hits - Live Radio',
    'be.mnm': 'MNM - Live Radio',
    'be.studiobrussel': 'Studio Brussel (StuBru) - Live Radio',
    'be.qmusic': 'Qmusic - Live Radio',
    'be.willy': 'Willy Radio - Live Radio',
    'be.willyclassx': 'Willy Class X - Live Radio',
    'be.joe': 'JOE - Live Radio',
    'be.r1': 'Radio 1 - Live Radio',
    'be.ketnet': 'Ketnet Hits - Live Radio',
    'be.studiobrusseldetijdloze': 'StuBru - De Tijdloze - Live Radio',
    'be.studiobrusselbruut': 'StuBru - Bruut - Live Radio',
    'be.vuurland': 'StuBru - Vuurland - Live Radio',
    'be.topretroarena': 'TOPradio - TOPretroarena - Live Radio',
    'be.topselection': 'TOPradio - TOPtechno - Live Radio',
    'be.topschaamteloos': 'TOPradio - TOPschaamteloos - Live Radio',
    'be.topbam': 'TOPradio - TOPbam - Live Radio',
    'be.topradio': 'TOPradio - Live Radio',
    'be.studiobrusselikluisterbelgisch': 'StuBru - Ik Luister Belgisch - Live Radio',
    'be.studiobrusseluntz': 'StuBru - UNTZ - Live Radio',
    'be.stubrudejarennul': 'StuBru - De Jaren Nul - Live Radio'
}


def playlist_name(identifier):
    return KNOWN_RADIOS.get(identifier, f"{identifier} - Live Radio")


def seed_stations(db):
    """
    Fill the database the first time, from the RADIOS environment variable.

    Format: comma-separated list of radio identifiers (e.g., "be.mnmhits,be.mnm,be.studiobrussel")
    """
    if db.query(Station.id).first() is None:
        identifiers = list(dict.fromkeys(r.strip() for r in os.getenv('RADIOS', '').split(',') if r.strip()))
        stations = {identifier: playlist_name(identifier) for identifier in identifiers} or {'be.mnm': 'TST MNM - Live'}
        db.add_all(Station(id=identifier, name=name) for identifier, name in stations.items())
        try:
            db.commit()
            logging.info(f"Added {len(stations)} radios to the database")
        except IntegrityError:
            db.rollback() # the other service was first


def enabled_radios(db):
    """Radio identifier -> playlist name, for example be.qmusic -> Qmusic - Live Radio"""
    rows = db.query(Station.id, Station.name).filter_by(enabled=True).order_by(Station.name).all()
    return {identifier: name for identifier, name in rows}
