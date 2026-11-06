"""TravelTime API client configured from the environment.

Credentials come from TRAVELTIME_APP_ID and TRAVELTIME_API_KEY, read from the
process environment or, failing that, from the .env next to this file
(see .env.example). Variables already set in the environment win.
"""

import os

from dotenv import load_dotenv
from traveltimepy import Client

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))


def client() -> Client:
    return Client(app_id=os.environ["TRAVELTIME_APP_ID"],
                  api_key=os.environ["TRAVELTIME_API_KEY"])
