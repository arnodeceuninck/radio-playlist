import time
from dotenv import load_dotenv
import argparse
import logging

from concurrent.futures import ThreadPoolExecutor, TimeoutError

from PlaylistBuilders.SpotifyPlaylistBuilder import SpotifyPlaylistBuilder
from SongChangeDetectors.HtmlSongChangeDetector import HtmlSongChangeDetector
from SongChangeDetectors.QmusicSongChangeDetector import QMusicBelgiumSongChangeDetector
from SongChangeDetectors.VRTSongChangeDetector.VRTSongChangeDetector import VRTSongChangeDetector
from SongChangeDetectors.OnlineRadioBoxSongChangeDetector import OnlineRadioBoxSongChangeDetector
from cache_loader import load_cache_from_env
from radios import enabled_radios, seed_stations
from Database import session

class MultiRadioPlaylistBuilder:
    POLL_INTERVAL_S = 60 # note that the actual polling will be longer due to the time taken to process each radio

    def __init__(self, playlist_builder):
        self.playlist_builder = playlist_builder
        self.change_detectors = {}

    def start(self):
        logging.info("MultiRadioPlaylistBuilder started")
        while True:
            self.poll()

    def poll(self):
        """Check each radio once. The radios are read again each time, since they can change in the web interface."""
        try:
            radios = enabled_radios(session)
            session.commit()
        except Exception as e:
            session.rollback()
            logging.exception(f"Error loading the radios: {e}")
            radios = {}

        if not radios:
            time.sleep(self.POLL_INTERVAL_S)

        for radio_id, playlist_name in radios.items():
            try:
                logging.info(f"Processing {playlist_name}")

                self.playlist_builder.switch_playlist(playlist_name)
                song_change_detector = self.get_change_detector(radio_id)

                with ThreadPoolExecutor() as executor:
                    future = executor.submit(song_change_detector.handle_new_songs)
                    try:
                        # Wait for handle_new_songs() to complete with a 60-minute timeout
                        future.result(timeout=60 * 60)
                    except TimeoutError:
                        logging.warning("handle_new_songs timed out after 60 minutes")
                        # cancel the future if you want to ensure it doesn't run further
                        future.cancel()
            except Exception as e:
                logging.exception(f"Error processing {playlist_name}: {e}")

            time.sleep(self.POLL_INTERVAL_S / len(radios))

    def get_change_detector(self, radio_id):
        if radio_id not in self.change_detectors:
            self.change_detectors[radio_id] = OnlineRadioBoxSongChangeDetector(
                change_handler=self.playlist_builder.add_song,
                radio_name=radio_id,
                max_songs=3
            )
        return self.change_detectors[radio_id]

if __name__ == '__main__':
    load_dotenv()  # Load environment variables from .env file
    load_cache_from_env()

    logging.basicConfig(format='%(asctime)s - %(levelname)s - %(message)s', level=logging.INFO)

    seed_stations(session)
    MultiRadioPlaylistBuilder(SpotifyPlaylistBuilder()).start()
