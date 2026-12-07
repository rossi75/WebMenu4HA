"""Constants for the WebMenü integration."""
from zoneinfo import ZoneInfo

DOMAIN = "webmenue4ha"

CONF_URL = "url"
CONF_WEEKS_AHEAD = "weeks_ahead"
CONF_UPDATE_HOURS = "update_hours"
CONF_EXCLUDED_WEEKDAYS = "excluded_weekdays"
CONF_EXCLUDED_DATES = "excluded_dates"
CONF_HIDE_ADDITIVES = "hide_additives"
CONF_SHORT_CALENDAR_TITLE = "short_calendar_title"
CONF_MASK_TITLE = "mask_title"

DEFAULT_WEEKS_AHEAD = 3
DEFAULT_UPDATE_HOURS = 6
UPDATE_HOURS_CHOICES = ["4", "6", "8"]

# The portal's deadlines are given in local German time.
PORTAL_TZ = ZoneInfo("Europe/Berlin")
