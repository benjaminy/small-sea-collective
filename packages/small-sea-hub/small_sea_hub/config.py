# Top Matter

import platformdirs
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SMALL_SEA_",
        toml_file="small_sea_hub.toml",
    )

    root_dir: str = ""
    port: int = 11437
    app_name: str = "SmallSeaCollectiveCore"
    app_author: str = "Benjamin Ylvisaker"
    debug: bool = False
    auto_approve_sessions: bool = False
    sandbox_mode: bool = False
    print_pins: bool = False  # also print each PIN, for whoever started the Hub; its output must not reach the apps
    log_level: str = "INFO"  # console log level; file always gets DEBUG
    watcher_interval: int = 60  # seconds between peer-signal poll rounds; 0 never polls
    live_on_network: bool = False  # let teammates' computers reach this one for live sessions
    live_avoid_tailscale: bool = False  # for trials: don't offer or dial Tailscale addresses, and warn if one is used
    live_relay: str = ""  # a file with the key to a relay for live sessions (see relay.py); empty means none
    live_lookup: str = ""  # a server that tells us our public address, such as stun:example.org:3478; empty means none
    look_interval: int = 300  # seconds between telling waiting apps to look in storage anyway; 0 never does

    def get_root_dir(self) -> str:
        if self.root_dir:
            return self.root_dir
        return platformdirs.user_data_dir(self.app_name, self.app_author)
