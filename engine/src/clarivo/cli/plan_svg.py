"""Render a :class:`~clarivo.domain.room.Room` as an SVG floor plan (developer tool).

Draws the walls, floor regions with their height, furniture, boards, talker areas and seats (role
colour and facing arrow), with the room's overall dimensions. Plan coordinates have y up the
drawing (ADR-0004 supplement); SVG has y down, so y is flipped. Pure: returns the SVG text.
Labels the engineer reads are Vietnamese (CLAUDE.md §12); names come from the room.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Final

from clarivo.domain.floor import FloorRegion, SlopedFloorRegion
from clarivo.domain.furniture import Table, TableShape
from clarivo.domain.geometry import Angle
from clarivo.domain.people import SEAT_FOOTPRINT_RADIUS, Seat, SeatRole
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.room import Room
from clarivo.domain.units import Length, LengthFormat, UnitSystem, format_length

SVG_NAMESPACE: Final = "http://www.w3.org/2000/svg"
# Drawing scale: 50 px per metre keeps a 20 m hall about 1100 px wide.
PX_PER_M: Final = 50.0
# Room for the title above, the depth dimension on the left and dimension + legend below.
MARGIN_TOP_PX: Final = 70.0
MARGIN_SIDE_PX: Final = 70.0
MARGIN_BOTTOM_PX: Final = 70.0
DIMENSION_OFFSET_PX: Final = 30.0
TICK_PX: Final = 6.0
# The legend is a column to the right of the plan, so it never overflows a narrow room.
LEGEND_GAP_PX: Final = 30.0
LEGEND_WIDTH_PX: Final = 210.0
LEGEND_ROW_PX: Final = 20.0
# Facing arrow drawn from the seat centre; longer than the 0.25 m footprint so its tip shows.
FACING_ARROW: Final = Length.from_m(0.40)
# Board labels sit this far into the room from the board.
BOARD_LABEL_OFFSET: Final = Length.from_m(0.30)
# Floor labels sit this far left of the region's left edge, in the free floor beside it (so they
# never cover the seats of a tiered row); inside the region when there is less free floor than
# FLOOR_LABEL_ROOM on that side.
FLOOR_LABEL_GAP: Final = Length.from_m(0.15)
FLOOR_LABEL_ROOM: Final = Length.from_m(1.5)
COORD_DECIMALS: Final = 2
TIMES: Final = chr(0x00D7)  # multiplication sign
DIAMETER: Final = chr(0x00D8)  # diameter sign
EM_DASH: Final = chr(0x2014)
ARROW: Final = chr(0x2192)  # rightwards arrow

ROLE_CLASS: Final = {SeatRole.LISTEN: "listen", SeatRole.SPEAK_AND_LISTEN: "speak"}
ROLE_LABEL: Final = {SeatRole.LISTEN: "NGHE", SeatRole.SPEAK_AND_LISTEN: "NÓI VÀ NGHE"}
ROLE_COLOUR: Final = {SeatRole.LISTEN: "#4a78b5", SeatRole.SPEAK_AND_LISTEN: "#e07b24"}
WALL_COLOUR: Final = "#222222"
FLOOR_COLOUR: Final = "#9fc1e6"
TABLE_COLOUR: Final = "#d9c3a0"
LECTERN_COLOUR: Final = "#a0805a"
OBSTACLE_COLOUR: Final = "#9a9a9a"
BOARD_COLOUR: Final = "#1f3b57"
TALKER_FILL: Final = "#f4c27a"
TALKER_STROKE: Final = "#c77b12"
HALF_TURN_DEG: Final = 180.0
FONT: Final = "font-family:sans-serif"
TABLE_FONT_PX: Final = 9.0
# Average advance of a sans-serif glyph as a fraction of the font size (rough, for fitting only).
GLYPH_WIDTH_PER_FONT_PX: Final = 0.55
# Floor regions are tinted from light (lowest) to darker (highest).
MIN_FLOOR_OPACITY: Final = 0.2
FLOOR_OPACITY_RANGE: Final = 0.5


def _num(value: float) -> str:
    return f"{value:.{COORD_DECIMALS}f}"


@dataclass(frozen=True, slots=True)
class _Frame:
    """Maps plan metres to SVG pixels (y flipped)."""

    min_x_m: float
    max_y_m: float

    def x(self, x_m: float) -> float:
        return MARGIN_SIDE_PX + (x_m - self.min_x_m) * PX_PER_M

    def y(self, y_m: float) -> float:
        return MARGIN_TOP_PX + (self.max_y_m - y_m) * PX_PER_M

    def point(self, point: Point2D) -> tuple[float, float]:
        return self.x(point.x.value_m), self.y(point.y.value_m)

    def points(self, polygon: Polygon2D) -> str:
        return " ".join(f"{_num(x)},{_num(y)}" for x, y in map(self.point, polygon.vertices))


def _sub(parent: ET.Element, tag: str, **attributes: str) -> ET.Element:
    return ET.SubElement(parent, tag, {k.replace("_", "-"): v for k, v in attributes.items()})


def _text(
    parent: ET.Element, x_px: float, y_px: float, content: str, **attributes: str
) -> ET.Element:
    element = _sub(parent, "text", x=_num(x_px), y=_num(y_px), style=FONT, **attributes)
    element.text = content
    return element


def _bounds(polygon: Polygon2D) -> tuple[float, float, float, float]:
    xs = [v.x.value_m for v in polygon.vertices]
    ys = [v.y.value_m for v in polygon.vertices]
    return min(xs), min(ys), max(xs), max(ys)


def _ahead(point: Point2D, facing: Angle, distance: Length) -> Point2D:
    return Point2D.from_m(
        point.x.value_m + distance.value_m * math.cos(facing.rad),
        point.y.value_m + distance.value_m * math.sin(facing.rad),
    )


class _Renderer:
    def __init__(self, room: Room, fmt: LengthFormat) -> None:
        self.room = room
        self.fmt = fmt
        min_x, min_y, max_x, max_y = _bounds(room.outline)
        self.width_m = max_x - min_x
        self.depth_m = max_y - min_y
        self.frame = _Frame(min_x, max_y)

    def length(self, value_m: float) -> str:
        return format_length(Length.from_m(value_m), self.fmt)

    def render(self) -> str:
        width_px = 2 * MARGIN_SIDE_PX + self.width_m * PX_PER_M + LEGEND_GAP_PX + LEGEND_WIDTH_PX
        height_px = MARGIN_TOP_PX + MARGIN_BOTTOM_PX + self.depth_m * PX_PER_M
        root = ET.Element(
            "svg",
            {
                "xmlns": SVG_NAMESPACE,
                "width": _num(width_px),
                "height": _num(height_px),
                "viewBox": f"0 0 {_num(width_px)} {_num(height_px)}",
            },
        )
        self._defs(root)
        self._title(root)
        self._floor(_sub(root, "g", id="floor"))
        self._walls(_sub(root, "g", id="walls"))
        self._talker_areas(_sub(root, "g", id="talker-areas"))
        self._furniture(_sub(root, "g", id="furniture"))
        self._boards(_sub(root, "g", id="boards"))
        self._seats(_sub(root, "g", id="seats"))
        self._dimensions(_sub(root, "g", id="dimensions"))
        self._legend(_sub(root, "g", id="legend"))
        ET.indent(root)
        return ET.tostring(root, encoding="unicode", xml_declaration=True)

    def _defs(self, root: ET.Element) -> None:
        marker = _sub(
            _sub(root, "defs"),
            "marker",
            id="arrow",
            viewBox="0 0 10 10",
            refX="9",
            refY="5",
            markerWidth="4",
            markerHeight="4",
            orient="auto-start-reverse",
        )
        _sub(marker, "path", d="M 0 0 L 10 5 L 0 10 z", fill=WALL_COLOUR)

    def _title(self, root: ET.Element) -> None:
        room = self.room
        size = f"{self.length(self.width_m)} {TIMES} {self.length(self.depth_m)}"
        ceiling = format_length(room.ceiling_height, self.fmt)
        title = f"{room.name} {EM_DASH} {size}, trần {ceiling}, {len(room.seats)} ghế"
        _text(root, MARGIN_SIDE_PX, MARGIN_TOP_PX / 2, title, font_size="18")

    def _floor_label(self, region: FloorRegion) -> str:
        if isinstance(region, SlopedFloorRegion):
            low = format_length(region.low_height, self.fmt)
            high = format_length(region.high_height, self.fmt)
            return f"{region.name} {low} {ARROW} {high}"
        sign = "+" if region.height.value_m > 0.0 else ""
        return f"{region.name} {sign}{format_length(region.height, self.fmt)}"

    def _floor(self, group: ET.Element) -> None:
        regions = self.room.floor.regions
        tops = [
            max(r.low_height, r.high_height).value_m
            if isinstance(r, SlopedFloorRegion)
            else r.height.value_m
            for r in regions
        ]
        low_m, high_m = min(tops, default=0.0), max(tops, default=0.0)
        for region, top_m in zip(regions, tops, strict=True):
            share = (top_m - low_m) / (high_m - low_m) if high_m > low_m else 1.0
            opacity = MIN_FLOOR_OPACITY + FLOOR_OPACITY_RANGE * share
            _sub(
                group,
                "polygon",
                points=self.frame.points(region.outline),
                fill=FLOOR_COLOUR,
                fill_opacity=_num(opacity),
                stroke=FLOOR_COLOUR,
            )
            min_x, _, _, _ = _bounds(region.outline)
            room_min_x, _, _, _ = _bounds(self.room.outline)
            outside = min_x - room_min_x >= FLOOR_LABEL_ROOM.value_m
            gap_m = -FLOOR_LABEL_GAP.value_m if outside else FLOOR_LABEL_GAP.value_m
            label_x = self.frame.x(min_x + gap_m)
            label_y = self.frame.y(region.outline.centroid.y.value_m)
            _text(
                group,
                label_x,
                label_y,
                self._floor_label(region),
                font_size="10",
                fill=BOARD_COLOUR,
                text_anchor="end" if outside else "start",
            )

    def _walls(self, group: ET.Element) -> None:
        _sub(
            group,
            "polygon",
            points=self.frame.points(self.room.outline),
            fill="none",
            stroke=WALL_COLOUR,
            stroke_width="3",
        )

    def _talker_areas(self, group: ET.Element) -> None:
        for area in self.room.talker_areas:
            _sub(
                group,
                "polygon",
                points=self.frame.points(area.outline),
                fill=TALKER_FILL,
                fill_opacity="0.35",
                stroke=TALKER_STROKE,
                stroke_dasharray="6 4",
            )
            x_px, y_px = self.frame.point(area.outline.centroid)
            _text(
                group,
                x_px,
                y_px,
                area.name,
                font_size="12",
                text_anchor="middle",
                fill=TALKER_STROKE,
            )

    def _table_label(self, table: Table) -> str:
        if table.shape is TableShape.ROUND:
            size = f"{DIAMETER}{format_length(table.width, self.fmt)}"
        else:
            width = format_length(table.width, self.fmt)
            size = f"{width} {TIMES} {format_length(table.depth, self.fmt)}"
        return f"{table.name} {size}".strip()

    def _furniture(self, group: ET.Element) -> None:
        for table in self.room.tables:
            footprint = table.footprint()
            shape = _sub(
                group,
                "polygon",
                points=self.frame.points(footprint),
                fill=TABLE_COLOUR,
                stroke=WALL_COLOUR,
            )
            label = self._table_label(table)
            _sub(shape, "title").text = label
            xs_m = [vertex.x.value_m for vertex in footprint.vertices]
            width_px = (max(xs_m) - min(xs_m)) * PX_PER_M
            if len(label) * TABLE_FONT_PX * GLYPH_WIDTH_PER_FONT_PX > width_px:
                label = table.name  # the full size stays in the tooltip
            x_px, y_px = self.frame.point(footprint.centroid)
            _text(group, x_px, y_px, label, font_size=_num(TABLE_FONT_PX), text_anchor="middle")
        for lectern in self.room.lecterns:
            shape = _sub(
                group,
                "polygon",
                points=self.frame.points(lectern.footprint()),
                fill=LECTERN_COLOUR,
                stroke=WALL_COLOUR,
            )
            _sub(shape, "title").text = lectern.name
        for obstacle in self.room.obstacles:
            shape = _sub(
                group,
                "polygon",
                points=self.frame.points(obstacle.outline),
                fill=OBSTACLE_COLOUR,
                stroke=WALL_COLOUR,
            )
            _sub(shape, "title").text = obstacle.name

    def _boards(self, group: ET.Element) -> None:
        for board in self.room.boards:
            (x1, y1), (x2, y2) = self.frame.point(board.start), self.frame.point(board.end)
            _sub(
                group,
                "line",
                x1=_num(x1),
                y1=_num(y1),
                x2=_num(x2),
                y2=_num(y2),
                stroke=BOARD_COLOUR,
                stroke_width="6",
            )
            middle = Point2D.from_m(
                (board.start.x.value_m + board.end.x.value_m) / 2,
                (board.start.y.value_m + board.end.y.value_m) / 2,
            )
            x_px, y_px = self.frame.point(_ahead(middle, board.facing, BOARD_LABEL_OFFSET))
            # Label runs along the board (left-to-right or bottom-to-top), clear of the wall.
            angle_deg = math.degrees(math.atan2(y2 - y1, x2 - x1))
            if angle_deg >= HALF_TURN_DEG / 2:
                angle_deg -= HALF_TURN_DEG
            elif angle_deg < -HALF_TURN_DEG / 2:
                angle_deg += HALF_TURN_DEG
            _text(
                group,
                x_px,
                y_px,
                board.name,
                font_size="12",
                text_anchor="middle",
                fill=BOARD_COLOUR,
                transform=f"rotate({_num(angle_deg)} {_num(x_px)} {_num(y_px)})",
            )

    def _seat(self, group: ET.Element, seat: Seat) -> None:
        element = _sub(group, "g", **{"class": f"seat {ROLE_CLASS[seat.role]}"})
        _sub(element, "title").text = f"{seat.name} {EM_DASH} {ROLE_LABEL[seat.role]}"
        x_px, y_px = self.frame.point(seat.position)
        _sub(
            element,
            "circle",
            cx=_num(x_px),
            cy=_num(y_px),
            r=_num(SEAT_FOOTPRINT_RADIUS.value_m * PX_PER_M),
            fill=ROLE_COLOUR[seat.role],
            fill_opacity="0.6",
            stroke=ROLE_COLOUR[seat.role],
        )
        tip_x, tip_y = self.frame.point(_ahead(seat.position, seat.facing, FACING_ARROW))
        _sub(
            element,
            "line",
            x1=_num(x_px),
            y1=_num(y_px),
            x2=_num(tip_x),
            y2=_num(tip_y),
            stroke=WALL_COLOUR,
            stroke_width="1.5",
            marker_end="url(#arrow)",
        )

    def _seats(self, group: ET.Element) -> None:
        for seat in self.room.seats:
            self._seat(group, seat)

    def _dimensions(self, group: ET.Element) -> None:
        left = MARGIN_SIDE_PX
        right = MARGIN_SIDE_PX + self.width_m * PX_PER_M
        top = MARGIN_TOP_PX
        bottom = MARGIN_TOP_PX + self.depth_m * PX_PER_M
        y_dim = bottom + DIMENSION_OFFSET_PX
        x_dim = left - DIMENSION_OFFSET_PX
        style = {"stroke": WALL_COLOUR, "stroke_width": "1"}
        _sub(group, "line", x1=_num(left), y1=_num(y_dim), x2=_num(right), y2=_num(y_dim), **style)
        _sub(group, "line", x1=_num(x_dim), y1=_num(top), x2=_num(x_dim), y2=_num(bottom), **style)
        for x_px in (left, right):
            _sub(
                group,
                "line",
                x1=_num(x_px),
                y1=_num(y_dim - TICK_PX),
                x2=_num(x_px),
                y2=_num(y_dim + TICK_PX),
                **style,
            )
        for y_px in (top, bottom):
            _sub(
                group,
                "line",
                x1=_num(x_dim - TICK_PX),
                y1=_num(y_px),
                x2=_num(x_dim + TICK_PX),
                y2=_num(y_px),
                **style,
            )
        _text(
            group,
            (left + right) / 2,
            y_dim - TICK_PX,
            self.length(self.width_m),
            font_size="12",
            text_anchor="middle",
        )
        middle_y = (top + bottom) / 2
        _text(
            group,
            x_dim - TICK_PX,
            middle_y,
            self.length(self.depth_m),
            font_size="12",
            text_anchor="middle",
            transform=f"rotate(-90 {_num(x_dim - TICK_PX)} {_num(middle_y)})",
        )

    def _legend(self, group: ET.Element) -> None:
        x_px = 2 * MARGIN_SIDE_PX + self.width_m * PX_PER_M + LEGEND_GAP_PX - MARGIN_SIDE_PX
        entries = (
            (ROLE_COLOUR[SeatRole.LISTEN], "Ghế NGHE"),
            (ROLE_COLOUR[SeatRole.SPEAK_AND_LISTEN], "Ghế NÓI VÀ NGHE"),
            (TALKER_FILL, "Khu vực người nói"),
            (FLOOR_COLOUR, "Vùng sàn (đậm hơn = cao hơn)"),
            (TABLE_COLOUR, "Bàn"),
            (LECTERN_COLOUR, "Bục giảng"),
            (BOARD_COLOUR, "Bảng / màn hình"),
        )
        for index, (colour, label) in enumerate(entries):
            y_px = MARGIN_TOP_PX + index * LEGEND_ROW_PX
            _sub(
                group, "rect", x=_num(x_px), y=_num(y_px - 10), width="12", height="12", fill=colour
            )
            _text(group, x_px + 18, y_px, label, font_size="11")


def room_to_svg(room: Room, *, unit_system: UnitSystem = UnitSystem.METRIC) -> str:
    """Return an SVG floor plan of ``room``.

    Args:
        room: The room to draw.
        unit_system: Units for every length label (metric with 2 decimals, or feet-inches).

    Returns:
        A standalone SVG document as text.
    """
    return _Renderer(room, LengthFormat(unit_system)).render()
