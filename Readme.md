# radio-playlist
Create spotify playlists from the songs currently playing on the radio.

## Usage
- Update your environment variables. You can copy the `.env-template` filet to `.env` and fill in the values.
- Make sure to create the database in advance/do merges in advances before running all docker containers (e.g. by just running main.py manually)
- The radio_playlist.db file must exists before the docker containers get started. (this is automatically created by running main.py manually)
- Make sure docker-compose is installed
- Build the docker images with `docker compose build`
- Run the docker containers with `docker compose up -d`
- Check the logs with `docker compose logs -f --tail 100`
- Stop the docker containers with `docker compose down`


### Using the sevice
- The radio-playlist.service file must be placed in `/etc/systemd/system/`.
- Reload the systemd daemon with `systemctl daemon-reload`
- Enabled the service with `systemctl enable radio-playlist.service --now`
- Check the status of the service with `systemctl status radio-playlist.service`
- Hosting on a small VM? Make sure to clean your logs: `journalctl --vacuum-time=10d`

### Web interface
The front page is public and lists the running radios, with a link to each playlist and when it was last updated. Under `/admin` you can:
- add and remove radios. They're kept in the database; `RADIOS` in `.env` is only used the first time.
- see what the radio said it played next to the Spotify track that was picked for it. You can link a song to another Spotify track, or have it looked up again the next time it plays.

The admin part needs a [TinyAuth](https://tinyauth.app) login in front of it, see `docker-compose.web.yml` for the settings.
