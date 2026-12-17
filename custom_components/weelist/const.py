"""Constants for the Weelist integration."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Final

DOMAIN: Final = "weelist"


@dataclass(frozen=True, slots=True, kw_only=True)
class Server:
    """Where Weelist lives. `key` is the public key the web app also uses, not a secret."""

    url: str
    key: str
    client_id: str

    @property
    def authorize_url(self) -> str:
        """Page where people sign in and allow the connection."""
        return f"{self.url}/auth/v1/oauth/authorize"

    @property
    def token_url(self) -> str:
        """Endpoint that hands out and renews tokens."""
        return f"{self.url}/auth/v1/oauth/token"

    @property
    def data_url(self) -> str:
        """Root of the data API."""
        return f"{self.url}/rest/v1"

    @property
    def notify_url(self) -> str:
        """Endpoint that tells the other people of a list that something is new."""
        return f"{self.url}/functions/v1/send-list-notification"


# The same public values the web app sends to every visitor. None of them is a secret.
SERVER: Final = Server(
    url="https://qimbxzzrvthgkvnqwgon.supabase.co",
    key="sb_publishable_Gk4SECkNY70y0CaRdvFMpQ_61Bhgprh",
    client_id="afdf1500-56fd-4dd3-b398-db84f5a00b75",
)

# How often we ask for changes. When nobody is looking, now and then is enough.
POLL_IDLE: Final = timedelta(minutes=5)
# Right after a change somebody is probably using the list, so for a while we ask more often.
POLL_ACTIVE: Final = timedelta(minutes=1)
ACTIVE_FOR: Final = timedelta(minutes=10)
# Somebody has a list open: what others tick off has to show up while they look at it.
POLL_WATCHED: Final = timedelta(seconds=10)
WATCHED_FOR: Final = timedelta(minutes=3)
# A list that is always open, for example on a tablet on the wall.
POLL_ALWAYS_OPEN: Final = timedelta(minutes=2)

# Lists that were shared, renamed or deleted.
REFRESH_LISTS_EVERY: Final = timedelta(minutes=30)
# Everything from scratch, as a safety net for what a change feed cannot tell.
REFRESH_ALL_EVERY: Final = timedelta(hours=6)

# Things added one after another are announced together.
ANNOUNCE_AFTER: Final = 10

# Same limits as the Weelist apps.
MAX_TEXT: Final = 500
MAX_QUANTITY: Final = 50
