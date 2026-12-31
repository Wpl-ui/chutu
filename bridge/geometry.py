"""Typed geometry in millimeters. Validate an entire batch before contacting CAD."""

import math
import unicodedata
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


def literal(value: str) -> str:
    if not value.strip() or not value.isprintable() or "%<" in value:
        raise ValueError("Use nonempty, single-line text without CAD field expressions.")
    return value


Number = Annotated[float, Field(strict=True, ge=-1e7, le=1e7, allow_inf_nan=False)]
Length = Annotated[float, Field(strict=True, gt=0, le=1e6, allow_inf_nan=False)]
Point = Annotated[list[Number], Field(min_length=2, max_length=2)]
Label = Annotated[str, Field(max_length=240), AfterValidator(literal)]
Tag = Annotated[str, Field(max_length=12), AfterValidator(literal)]
Layer = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,48}$")]
Handle = Annotated[str, Field(pattern=r"^[0-9A-Fa-f]{1,16}$")]


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Segment(Spec):
    start: Point
    end: Point
    layer: Layer = "CT-WIRE"

    @model_validator(mode="after")
    def span(self):
        if math.dist(self.start, self.end) < 1e-6:
            raise ValueError("Endpoints must differ.")
        return self


class Line(Segment):
    kind: Literal["line"] = "line"


class Circle(Spec):
    kind: Literal["circle"] = "circle"
    center: Point
    radius: Length
    layer: Layer = "CT-PART"


class Arc(Spec):
    kind: Literal["arc"] = "arc"
    center: Point
    radius: Length
    start_deg: Number
    end_deg: Number
    layer: Layer = "CT-PART"

    @model_validator(mode="after")
    def sweep(self):
        if abs((self.end_deg - self.start_deg) % 360) < 1e-6:
            raise ValueError("Use a circle for a full turn.")
        return self


class Polyline(Spec):
    kind: Literal["polyline"] = "polyline"
    points: list[Point] = Field(min_length=2, max_length=256)
    closed: bool = Field(False, strict=True)
    layer: Layer = "CT-WIRE"

    @model_validator(mode="after")
    def segments(self):
        if self.closed and len({tuple(p) for p in self.points}) < 3:
            raise ValueError("A closed polyline requires three distinct vertices.")
        vertices = self.points + self.points[:int(self.closed)]
        if any(math.dist(a, b) < 1e-6 for a, b in zip(vertices, vertices[1:])):
            raise ValueError("Remove consecutive or repeated closing vertices.")
        return self


class Text(Spec):
    kind: Literal["text"] = "text"
    at: Point
    text: Label
    height: Length = 3.0
    angle_deg: Number = 0.0
    layer: Layer = "CT-NOTE"


class Dimension(Segment):
    kind: Literal["dimension"] = "dimension"
    at: Point
    layer: Layer = "CT-DIM"
    override: Label | None = None
    height: Length | None = None


class Diameter(Segment):
    kind: Literal["diameter"] = "diameter"
    leader: Length = 5.0
    layer: Layer = "CT-DIM"
    override: Label | None = None
    height: Length | None = None


Shape = Annotated[Line | Circle | Arc | Polyline | Text | Dimension | Diameter, Field(discriminator="kind")]
Batch = Annotated[list[Shape], Field(min_length=1, max_length=250)]


class Move(Spec):
    action: Literal["move"]
    delta: Point


class ReplaceText(Spec):
    action: Literal["text"]
    text: Label


class Height(Spec):
    action: Literal["height"]
    height: Length


class Override(Spec):
    action: Literal["dimension"]
    text: Label | None = Field(description="Use null to restore the measured value.")


Change = Annotated[Move | ReplaceText | Height | Override, Field(discriminator="action")]


class Branch(Spec):
    tag: Tag
    offset: Length
    length: Length
    side: Literal["up", "down"]


class Harness(Spec):
    length: Length
    start: Tag
    end: Tag
    branches: list[Branch] = Field(default_factory=list, max_length=12)
    origin: Point = Field(default_factory=lambda: [0, 0])

    @model_validator(mode="after")
    def unique(self):
        tags = [self.start, self.end, *(b.tag for b in self.branches)]
        if len(set(tags)) != len(tags):
            raise ValueError("Use a unique identifier for each endpoint.")
        offsets = [b.offset for b in self.branches]
        if any(x >= self.length for x in offsets) or len(set(offsets)) != len(offsets):
            raise ValueError("Use distinct branch stations strictly inside the main run.")
        return self


def harness(plan: Harness) -> list[Shape]:
    """Build a dimensioned centerline schematic. Circles mark terminals, not physical housings."""
    x, y = plan.origin
    end = x + plan.length
    arms = sorted(plan.branches, key=lambda b: b.offset)
    stations = [x, *(x + b.offset for b in arms), end]
    gap = min(b - a for a, b in zip(stations, stations[1:]))
    h = min(5.0, plan.length / 70, gap / 28, *(b.length / 14 for b in arms))
    if h < 0.3:
        raise ValueError("Stations are too close for legible labels. Use separate detail views.")
    top = y + max((b.length for b in arms if b.side == "up"), default=0)
    bottom = y - max((b.length for b in arms if b.side == "down"), default=0)
    items = [Line(start=[x, y], end=[end, y])]
    for px, tag, direction in [(x, plan.start, -1), (end, plan.end, 1)]:
        items.extend([Circle(center=[px, y], radius=h),
                      Text(at=[px + (2 if direction > 0 else -2 - len(tag) * 1.2) * h,
                               y - h / 2], text=tag, height=h)])
    for arm in arms:
        bx = x + arm.offset
        sign = 1 if arm.side == "up" else -1
        by = y + sign * arm.length
        items.extend([Line(start=[bx, y], end=[bx, by]),
                      Circle(center=[bx, by], radius=h),
                      Circle(center=[bx, y], radius=h / 3, layer="CT-NODE"),
                      Text(at=[bx + 1.6*h, by + (1.6 if sign == 1 else -2.6)*h],
                           text=arm.tag, height=h),
                      Dimension(start=[bx, y], end=[bx, by], at=[bx - 4*h, by], height=h)])
    if arms:
        for a, b in zip(stations, stations[1:]):
            items.append(Dimension(start=[a, y], end=[b, y], at=[a, bottom - 6*h], height=h))
    items.extend([Dimension(start=[x, y], end=[end, y], at=[x, top + 7*h], height=h),
                  Text(at=[x, bottom - 12*h], text="CENTERLINE SCHEMATIC  /  mm", height=h)])
    return items


class Table(Spec):
    origin: Point
    headers: list[Label] = Field(min_length=1, max_length=8)
    rows: list[list[Label | None]] = Field(min_length=1, max_length=40)
    height: Length = 3.0

    @model_validator(mode="after")
    def aligned(self):
        if any(len(row) != len(self.headers) for row in self.rows):
            raise ValueError("Each row must match the header count. Use null for an empty cell.")
        if (len(self.headers) + 1) * (len(self.rows) + 2) + 1 > 250:
            raise ValueError("Split this table into smaller sections.")
        return self


def table(spec: Table) -> list[Shape]:
    """Use editable lines and text with conservative column widths."""
    x, y = spec.origin
    h = spec.height
    rows = [spec.headers, *spec.rows]
    xs = [x]
    for col in zip(*rows):
        width = max(sum(1.5 if unicodedata.east_asian_width(c) in "WF" else 1.1
                        for c in value or "") for value in col)
        xs.append(xs[-1] + (width + 2.5) * h)
    ys = [y - 2.5 * h * i for i in range(len(rows) + 1)]
    lines = [Line(start=[a, y], end=[a, ys[-1]], layer="CT-TABLE") for a in xs]
    lines.extend(Line(start=[x, b], end=[xs[-1], b], layer="CT-TABLE") for b in ys)
    return [*lines, *(Text(at=[xs[j] + h, ys[i] - 1.7*h], height=h, text=value)
                      for i, row in enumerate(rows) for j, value in enumerate(row) if value)]
