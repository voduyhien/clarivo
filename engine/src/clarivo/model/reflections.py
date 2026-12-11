"""Shortest first-order reflection path between two points in a room (decision L15, task 2.6).

Used to end the time window of the talker reference R before the first reflection arrives. Each
surface is taken as an infinite plane and the path is the distance to the source's mirror image
(J. B. Allen and D. A. Berkley, "Image method for efficiently simulating small-room acoustics",
J. Acoust. Soc. Am. 65(4), 1979). A wall counts only if source and receiver are on the same side
of it and the reflection point lies on the wall itself, so in a concave room no "reflection" is
shorter than the direct path (PR 3 review S1). Occlusion by another wall is not checked: a
blocked reflection is still counted, which only shortens the window, the safe side.

The floor is taken flat at the higher of its heights under the source and the receiver, and the
ceiling flat at the room's ceiling height. Furniture (tables near the talker) is not in the room
model; it can reflect earlier, to be checked on the bench (L15).
"""

from __future__ import annotations

import math

from clarivo.domain.geometry import Point3D
from clarivo.domain.plan import Point2D
from clarivo.domain.room import Room
from clarivo.domain.units import Length


def first_reflection_path(source: Point3D, receiver: Point3D, room: Room) -> Length:
    """Length of the shortest first-order reflection from ``source`` to ``receiver``.

    Args:
        source: Emitting point, inside the room.
        receiver: Receiving point, inside the room.
        room: The room: its outline (walls), floor and ceiling.

    Returns:
        The shortest mirror-image path over the floor, the ceiling and every wall.
    """
    sx, sy, sz = source.x.value_m, source.y.value_m, source.z.value_m
    rx, ry, rz = receiver.x.value_m, receiver.y.value_m, receiver.z.value_m
    floor_m = max(
        room.floor.floor_height_at(Point2D(source.x, source.y)).value_m,
        room.floor.floor_height_at(Point2D(receiver.x, receiver.y)).value_m,
    )
    ceiling_m = room.ceiling_height.value_m
    candidates = [
        math.dist((sx, sy, 2.0 * floor_m - sz), (rx, ry, rz)),
        math.dist((sx, sy, 2.0 * ceiling_m - sz), (rx, ry, rz)),
    ]
    for a, b in room.outline.edges:
        ax, ay, bx, by = a.x.value_m, a.y.value_m, b.x.value_m, b.y.value_m
        ex, ey = bx - ax, by - ay
        side_source = ex * (sy - ay) - ey * (sx - ax)
        side_receiver = ex * (ry - ay) - ey * (rx - ax)
        if side_source * side_receiver <= 0.0:
            continue  # on opposite sides of this wall's line (a concave corner): no reflection
        # Mirror the source across the edge's line: subtract twice its normal offset.
        t = ((sx - ax) * ex + (sy - ay) * ey) / (ex * ex + ey * ey)
        foot_x, foot_y = ax + t * ex, ay + t * ey
        ix, iy = 2.0 * foot_x - sx, 2.0 * foot_y - sy
        # Where the image -> receiver line meets the wall's line, as a fraction along the wall.
        crossing = side_source / (side_source + side_receiver)
        hit_x, hit_y = ix + crossing * (rx - ix), iy + crossing * (ry - iy)
        along = ((hit_x - ax) * ex + (hit_y - ay) * ey) / (ex * ex + ey * ey)
        if not 0.0 <= along <= 1.0:
            continue  # the reflection point is off the real wall
        candidates.append(math.dist((ix, iy, sz), (rx, ry, rz)))
    return Length.from_m(min(candidates))
