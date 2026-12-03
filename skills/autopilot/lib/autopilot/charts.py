"""Static SVG charts for the evolution report.

Drawn server-side so the report is one self-contained file and no chart needs a script.
Colours and type come from the page's CSS tokens (``--s1`` ... ``--s8``), so
the charts follow the light and dark themes with the rest of the page.
Marks follow one spec: bars at most 20px thick with a 2px surface gap between
segments, 2px lines, 4px end dots with a surface ring, hairline grid.
"""
from __future__ import annotations

import math
from html import escape
from typing import List, Sequence, Tuple

WIDTH = 720
MAX_SERIES = 8
NEUTRAL = 0  # slot for time in which nothing happened: drawn in a quiet neutral, not a series hue


def duration(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return "%ds" % seconds
    if seconds < 3600:
        return "%dm %02ds" % divmod(seconds, 60)
    hours, rest = divmod(seconds, 3600)
    return "%dh %02dm" % (hours, rest // 60)


def nice_ticks(maximum: float, target: int = 4) -> List[float]:
    """Round tick values from zero up to at least ``maximum``."""
    if maximum <= 0:
        return [0.0, 1.0]
    raw = maximum / target
    magnitude = 10.0 ** math.floor(math.log10(raw)) if raw >= 1 else 1.0
    step = next(m * magnitude for m in (1, 2, 5, 10) if m * magnitude >= raw)
    return [step * index for index in range(math.ceil(maximum / step) + 1)]


def time_unit(seconds: float) -> Tuple[float, str]:
    """``(divisor, unit)`` that keeps axis numbers small."""
    if seconds >= 2 * 3600:
        return 3600.0, "h"
    if seconds >= 120:
        return 60.0, "min"
    return 1.0, "s"


def number(value: float) -> str:
    return ("%.1f" % value).rstrip("0").rstrip(".")


def stacked_bars(rows: Sequence[Tuple[str, Sequence[Tuple[int, str, float]]]]) -> str:
    """Horizontal stacked bars: one row per round, one segment per phase.

    ``rows`` is ``[(label, [(series_slot, series_name, seconds), ...]), ...]``.
    """
    left, right, top, band = 120, 76, 8, 36
    plot = WIDTH - left - right
    height = top + band * len(rows) + 30
    longest = max([sum(s for _, _, s in segments) for _, segments in rows] or [0.0])
    divisor, unit = time_unit(longest)
    ticks = nice_ticks(longest / divisor)
    scale = plot / ticks[-1]
    parts = ['<svg class="chart" viewBox="0 0 %d %d" role="img">' % (WIDTH, height)]
    base = top + band * len(rows)
    for tick in ticks:
        x = left + tick * scale
        parts.append('<line class="grid" x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>' % (x, top, x, base))
        parts.append('<text class="axis" x="%.1f" y="%d" text-anchor="middle">%s</text>'
                     % (x, base + 18, number(tick) + (" " + unit if tick == ticks[-1] else "")))
    for index, (label, segments) in enumerate(rows):
        y = top + band * index + (band - 20) / 2
        total = sum(seconds for _, _, seconds in segments)
        parts.append('<text class="row" x="%d" y="%.1f" text-anchor="end">%s</text>'
                     % (left - 12, y + 14, escape(label)))
        parts.append('<g class="bars">')
        x = float(left)
        for slot, name, seconds in segments:
            width = seconds / divisor * scale
            if width <= 0:
                continue
            share = 100 * seconds / total
            parts.append(
                '<rect class="seg s%d" x="%.1f" y="%.1f" width="%.1f" height="20" rx="2">'
                '<title>%s · %s · %s (%.0f%%)</title></rect>'
                % (slot, x + 1, y, max(0.5, width - 2), escape(label), escape(name),
                   duration(seconds), share))
            x += width
        parts.append('</g>')
        parts.append('<text class="value" x="%.1f" y="%.1f">%s</text>'
                     % (x + 8, y + 14, duration(total)))
    parts.append('<line class="baseline" x1="%d" y1="%d" x2="%d" y2="%d"/>' % (left, top, left, base))
    parts.append('</svg>')
    return "".join(parts)


def burn_down(points: Sequence[Tuple[float, int]], ticks: Sequence[Tuple[float, str]],
              step: bool, name: str) -> str:
    """Open obstacles over rounds (straight segments) or over time (steps).

    ``points`` are ``(x, count)`` in data units; ``ticks`` are ``(x, label)``.
    """
    left, right, top, bottom, height = 30, 20, 16, 30, 190
    plot_w, plot_h = WIDTH - left - right, height - top - bottom
    xs = [x for x, _ in points] + [x for x, _ in ticks]
    x_min, x_max = min(xs), max(xs)
    span = (x_max - x_min) or 1.0
    y_ticks = [t for t in nice_ticks(max(count for _, count in points), 3) if t == int(t)]
    y_max = y_ticks[-1]

    def px(x: float) -> float:
        return left + (x - x_min) / span * plot_w

    def py(count: float) -> float:
        return top + plot_h - count / y_max * plot_h

    parts = ['<svg class="chart narrow" viewBox="0 0 %d %d" role="img">' % (WIDTH, height)]
    for tick in y_ticks:
        parts.append('<line class="grid" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
                     % (left, py(tick), WIDTH - right, py(tick)))
        parts.append('<text class="axis" x="%d" y="%.1f" text-anchor="end">%d</text>'
                     % (left - 8, py(tick) + 4, tick))
    for x, label in ticks:
        parts.append('<text class="axis" x="%.1f" y="%d" text-anchor="middle">%s</text>'
                     % (px(x), height - 10, escape(label)))
    path: List[str] = []
    for index, (x, count) in enumerate(points):
        if index and step:
            path.append("L%.1f %.1f" % (px(x), py(points[index - 1][1])))
        path.append("%s%.1f %.1f" % ("L" if index else "M", px(x), py(count)))
    line = " ".join(path)
    parts.append('<path class="area" d="%s L%.1f %.1f L%.1f %.1f Z"/>'
                 % (line, px(points[-1][0]), py(0), px(points[0][0]), py(0)))
    parts.append('<path class="line" d="%s"/>' % line)
    for index, (x, count) in enumerate(points):
        if step and 0 < index < len(points) - 1:
            continue
        parts.append('<circle class="dot" cx="%.1f" cy="%.1f" r="4"><title>%s: %d</title></circle>'
                     % (px(x), py(count), escape(name), count))
    last_x, last_count = points[-1]
    parts.append('<text class="value" x="%.1f" y="%.1f" text-anchor="end">%d</text>'
                 % (px(last_x) - 10, py(last_count) + 4, last_count))
    parts.append('<line class="baseline" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
                 % (left, py(0), WIDTH - right, py(0)))
    parts.append('</svg>')
    return "".join(parts)


def flight_track(segments: Sequence[Tuple[float, float, int, str]],
                 rounds: Sequence[Tuple[float, str]],
                 markers: Sequence[Tuple[float, str, str]], total: float) -> str:
    """The whole run on one line: phases as a band, rounds as ticks above it,
    obstacle sightings as shapes below it.

    ``segments`` are ``(start, end, series_slot, name)``, ``rounds`` are
    ``(start, label)`` and ``markers`` are ``(at, status, title)``; every
    time is in seconds since the start of the run.
    """
    width, band_y, band_h, mark_y = 1000, 24, 12, 48
    total = max(total, 1.0)
    scale = width / total
    divisor, unit = time_unit(total)
    parts = ['<svg class="chart" viewBox="0 0 %d 78" role="img">' % width, '<g class="bars">']
    for start, end, slot, name in segments:
        span = (end - start) * scale
        if span <= 0:
            continue
        parts.append('<rect class="seg s%d" x="%.1f" y="%d" width="%.1f" height="%d">'
                     '<title>%s · %s</title></rect>'
                     % (slot, start * scale, band_y, max(0.5, span - 1), band_h, escape(name),
                        duration(end - start)))
    parts.append('</g>')
    for start, label in rounds:
        x = min(start * scale, width - 1)
        parts.append('<line class="tick" x1="%.1f" y1="4" x2="%.1f" y2="%d"/>' % (x, x, band_y + band_h))
        parts.append('<text class="round" x="%.1f" y="13">%s</text>' % (x + 5, escape(label)))
    for at, status, title in markers:
        x = min(max(at * scale, 5.0), width - 5.0)
        tip = '<title>%s · %s</title>' % (escape(title), duration(at))
        if status == "blocked":
            shape = '<rect class="mark m-blocked" x="%.1f" y="%d" width="9" height="9">%s</rect>' % (
                x - 4.5, mark_y - 4, tip)
        elif status == "inefficient":
            shape = '<path class="mark m-inefficient" d="M%.1f %d l5.5 10 h-11 Z">%s</path>' % (
                x, mark_y - 5, tip)
        else:
            shape = '<circle class="mark m-avoided" cx="%.1f" cy="%d" r="4.5">%s</circle>' % (
                x, mark_y, tip)
        parts.append(shape)
    for tick in nice_ticks(total / divisor, 6):
        x = tick * divisor * scale
        if x > width + 0.5:
            break
        anchor = "start" if tick == 0 else ("end" if x > width - 24 else "middle")
        parts.append('<text class="axis" x="%.1f" y="74" text-anchor="%s">%s</text>'
                     % (x, anchor, number(tick) + (" " + unit if tick == 0 else "")))
    parts.append('</svg>')
    return "".join(parts)
