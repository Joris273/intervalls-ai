"""Re-Export des zentralen Root-Moduls intervals_api für Abwärtskompatibilität."""
import os
import sys

try:
    from intervals_api import *
    from intervals_api import (
        IntervalsApiService, IntervalsApiError, friendly_error, _message_for_status,
        parse_pace_to_speed, _to_int, _to_float, _zone_definitions, build_profile,
        REQUEST_TIMEOUT, API_BASE, VALID_ACTIVITY_TYPES, OUTDOOR_RIDE_TYPES, RUN_TYPES,
    )
except ImportError:
    PARENT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if PARENT_DIR not in sys.path:
        sys.path.insert(0, PARENT_DIR)
    from intervals_api import *
    from intervals_api import (
        IntervalsApiService, IntervalsApiError, friendly_error, _message_for_status,
        parse_pace_to_speed, _to_int, _to_float, _zone_definitions, build_profile,
        REQUEST_TIMEOUT, API_BASE, VALID_ACTIVITY_TYPES, OUTDOOR_RIDE_TYPES, RUN_TYPES,
    )
