"""Constants for Smart Scale Enhanced."""

DOMAIN = "smart_scale_enhanced"

CONF_WEIGHT_ENTITY = "weight_entity"
CONF_IMPEDANCE_ENTITY = "impedance_entity"
CONF_HEART_RATE_ENTITY = "heart_rate_entity"

CONF_PERSONS = "persons"
CONF_TOLERANCE = "tolerance_kg"
DEFAULT_TOLERANCE_KG = 3.0
# Per person: drop their weighings without a fresh impedance (e.g. with socks).
CONF_REQUIRE_IMPEDANCE = "require_impedance"

# Babies: weighed as the difference between a person with and without them.
CONF_BABIES = "babies"
CONF_DELTA_WINDOW = "delta_window_min"
DEFAULT_DELTA_WINDOW_MIN = 5.0
# Offer a button that announces a baby weighing.
CONF_BABY_BUTTON = "baby_button"

# A weighing is complete this many seconds after the last weight update.
QUIET_SECONDS = 3
# Impedance / heart rate reported this long before the first weight update
# of a weighing still belong to it (the scale may send them first).
LEAD_SECONDS = 5
# The same weight again this long after a weighing belongs to it: the scale
# sends impedance (~4 s) and heart rate (~15 s) after the weight.
MERGE_SECONDS = 60

# Measurements kept per person (and unassigned).
MAX_HISTORY = 1000

UNASSIGNED = "unassigned"

EVENT_MEASUREMENT = f"{DOMAIN}_measurement"
# Impedance or heart rate added to a measurement already announced.
EVENT_MEASUREMENT_UPDATED = f"{DOMAIN}_measurement_updated"


def signal_update(entry_id: str) -> str:
    return f"{DOMAIN}_{entry_id}_update"
