"""Default heights above the local floor (ADR-0014, ADR-0015).

Seats, talkers and measurement points store their height above the floor at their position;
these are the defaults offered when an object is drawn.
"""

from typing import Final

from clarivo.domain.errors import InvalidLayoutError
from clarivo.domain.units import Length

# ADR-0014: seated listener's ear.
SEATED_EAR_HEIGHT: Final = Length.from_m(1.2)
# ADR-0014: seated talker's mouth.
SEATED_MOUTH_HEIGHT: Final = Length.from_m(1.2)
# ADR-0014 / ADR-0015: standing talker's mouth (TalkerArea default).
STANDING_MOUTH_HEIGHT: Final = Length.from_m(1.6)
# ADR-0014: Earthworks M23 on its stand, at seated ear height.
MEASUREMENT_MIC_HEIGHT: Final = Length.from_m(1.2)
# ADR-0015: table top.
TABLE_TOP_HEIGHT: Final = Length.from_m(0.75)


def require_above_floor(height: Length, field: str) -> None:
    """Check that a height above the local floor is strictly positive.

    Args:
        height: Height above the floor at the object's position.
        field: Attribute name, for the error message.

    Raises:
        InvalidLayoutError: If ``height`` is zero or negative.
    """
    if height.value_m <= 0.0:
        msg = f"{field} must be above the floor (> 0 m), got {height.value_m!r} m"
        raise InvalidLayoutError(msg)
