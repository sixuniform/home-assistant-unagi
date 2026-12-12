"""Constants for the Unagi / RECO electricity-price integration."""

from __future__ import annotations

DOMAIN = "unagi"
NAME = "Swedish Electricity Price Forecast"
VERSION = "0.2.0"

CONF_SOURCE = "source"
CONF_AREA = "area"
CONF_UPDATE_INTERVAL_HOURS = "update_interval_hours"

SOURCE_UNAGI = "unagi"
SOURCE_RECO_V3 = "reco_v3"
SOURCE_OPTIONS = [
    {"value": SOURCE_UNAGI, "label": "Unagi (unagieel.net)"},
    {"value": SOURCE_RECO_V3, "label": "RECO Elprisprognos v3"},
]

AREAS = ("SE1", "SE2", "SE3", "SE4")
DEFAULT_AREA = "SE3"
UPDATE_INTERVAL_OPTIONS = (3, 6, 12, 24)
DEFAULT_UPDATE_INTERVAL_HOURS = 6

UNAGI_API_BASE_URL = "https://catch.unagieel.net/v1/forecast"
# RECO_API_URL = "https://reco-elprislabb.sethakan.chatgpt.site/v3-archive.json"
RECO_API_URL = "https://sector7.nu/reco-v3.php"
API_TIMEOUT_SECONDS = 30
SOURCE_TIME_ZONE = "Europe/Stockholm"

ATTR_FORECAST_DATA = "raw_forecast"
ATTR_ACCURACY = "accuracy"
