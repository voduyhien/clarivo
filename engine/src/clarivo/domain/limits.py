"""Domain limits of a voice-lift room (decision B14, CLAUDE.md §1).

Exceeding a limit is reported by room validation; it never prevents saving a project.
"""

from typing import Final

from clarivo.domain.devices import MXA920_MAX_LOBES

# N MXA920 arrays per room.
MIN_MIC_ARRAYS: Final = 1
MAX_MIC_ARRAYS: Final = 10
# M loudspeakers per room.
MIN_SPEAKERS: Final = 4
MAX_SPEAKERS: Final = 40
# K zones; at least two, or there is no mix-minus.
MIN_ZONES: Final = 2
MAX_ZONES: Final = 16
# Every lobe of every array: 10 arrays x 8 lobes.
MAX_LOBES_TOTAL: Final = MAX_MIC_ARRAYS * MXA920_MAX_LOBES
MAX_TALKER_POSITIONS: Final = 32
MAX_MEASUREMENT_POINTS: Final = 60
# Above this many seats only a warning is given (B14).
MAX_SEATS_WITHOUT_WARNING: Final = 500
