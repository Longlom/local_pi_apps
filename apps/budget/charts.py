from __future__ import annotations

import math
from typing import Any

MONTH_ABBR = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

COLORS = {
    "ten": "#C9941A",
    "ten_usd": "#D8AD49",
    "savings": "#36BEB0",
    "savings_usd": "#1E8AA8",
    "daughter": "#D46A8A",
    "daughter_usd": "#A84D6E",
    "everyday": "#F5C200",
    "usd": "#1E8AA8",
    "spent": "#E8583A",
}


def segments(items: list[tuple[str, str, int]], colors: dict[str, str] | None = None) -> list[dict[str, Any]]:
    palette = colors or COLORS
    total = sum(max(cents, 0) for _, _, cents in items)
    circumference = 314.16
    out: list[dict[str, Any]] = []
    offset = 0.0
    for key, label, cents in items:
        value = max(cents, 0)
        pct = (value / total * 100) if total else 0.0
        dash = circumference * pct / 100
        out.append(
            {
                "key": key,
                "label": label,
                "cents": value,
                "pct": pct,
                "dash": round(dash, 2),
                "gap": round(circumference - dash, 2),
                "offset": round(offset, 2),
                "color": palette.get(key, "#666"),
            }
        )
        offset -= dash
    return out


def axis_money(cents: int) -> str:
    if cents == 0:
        return "0"
    sign = "-" if cents < 0 else ""
    value = abs(cents) / 100
    if value >= 100:
        body = f"{value:,.0f}".replace(",", " ")
    else:
        body = f"{value:,.2f}".replace(",", " ")
    return f"{sign}{body}"


def signed_money(cents: int, currency: str, format_money) -> str:
    if cents > 0:
        return f"+{format_money(cents, currency)}"
    return format_money(cents, currency)


def _nice_ticks(low: int, high: int, count: int = 4) -> list[int]:
    if high < low:
        low, high = high, low
    if low == high:
        pad = max(abs(low) // 8, 10_000)
        low -= pad
        high += pad
    span = high - low
    raw = span / max(count - 1, 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw else 10_000
    step = mag
    for candidate in (1, 2, 2.5, 5, 10):
        if candidate * mag >= raw * 0.9:
            step = candidate * mag
            break
    step = max(int(step), 1)
    start = math.floor(low / step) * step
    ticks: list[int] = []
    value = start
    for _ in range(12):
        ticks.append(int(round(value)))
        if value >= high:
            break
        value += step
    if low <= 0 <= high and 0 not in ticks:
        ticks.append(0)
        ticks.sort()
    return ticks


def _x_tick_days(last_day: int) -> list[int]:
    if last_day <= 4:
        return list(range(1, last_day + 1))
    if last_day <= 10:
        mid = (1 + last_day) // 2
        days = [1, last_day]
        if mid not in days:
            days.insert(1, mid)
        return days
    marks = [1, 8, 15, 22, last_day]
    days: list[int] = []
    for day in marks:
        day = min(max(day, 1), last_day)
        if day not in days:
            days.append(day)
    return days


def cashflow_plot(
    events: list[dict[str, Any]],
    *,
    last_day: int,
    end_day: int,
    month: int,
    currency: str,
    format_money,
) -> dict[str, Any] | None:
    """Build a month time-series for a stock-style cashflow chart."""
    if not events:
        return None
    end_day = min(max(end_day, max(event["day"] for event in events)), last_day)
    month_name = MONTH_ABBR[month - 1]

    cum = 0
    cum_values = [0]
    for event in events:
        cum += int(event["delta_cents"])
        event["cum_cents"] = cum
        event["when"] = f"{event['day']} {month_name}"
        event["delta_label"] = signed_money(int(event["delta_cents"]), currency, format_money)
        event["cum_label"] = format_money(cum, currency)
        cum_values.append(cum)

    low, high = min(cum_values), max(cum_values)
    pad_spread = max(int((high - low) * 0.12), 1)
    y_min, y_max = low - pad_spread, high + pad_spread
    if y_min > 0:
        y_min = 0
    if y_max < 0:
        y_max = 0
    spread = (y_max - y_min) or 1

    width, height = 720, 280
    pad_l, pad_r, pad_t, pad_b = 20, 72, 18, 24
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    span_day = max(end_day, 2)
    denom = span_day - 1

    def x_of(day: int) -> float:
        return pad_l + (day - 1) / denom * plot_w

    def y_of(value: int) -> float:
        return pad_t + (y_max - value) / spread * plot_h

    origin = {
        "x": round(x_of(1), 1),
        "y": round(y_of(0), 1),
        "day": 1,
        "kind": "start",
        "href": "",
        "label": "Start of month",
        "when": f"1 {month_name}",
        "title": "Start of month",
        "delta_cents": 0,
        "cum_cents": 0,
        "delta_label": format_money(0, currency),
        "cum_label": format_money(0, currency),
    }
    for event in events:
        event["x"] = round(x_of(event["day"]), 1)
        event["y"] = round(y_of(event["cum_cents"]), 1)
        event.pop("sort", None)

    scrub = [origin, *events]
    parts = [f"M {origin['x']:.1f} {origin['y']:.1f}"]
    for event in events:
        parts.append(f"H {event['x']:.1f}")
        parts.append(f"V {event['y']:.1f}")
    end_x = round(x_of(end_day), 1)
    end_y = events[-1]["y"]
    parts.append(f"H {end_x:.1f}")
    line_path = " ".join(parts)
    floor_y = round(height - pad_b, 1)
    area_path = f"{line_path} L {end_x:.1f} {floor_y:.1f} L {origin['x']:.1f} {floor_y:.1f} Z"

    top_bound = pad_t + 8
    floor_bound = height - pad_b - 8
    y_ticks = []
    for value in _nice_ticks(y_min, y_max):
        y = round(y_of(value), 1)
        if y < top_bound or y > floor_bound:
            continue
        y_ticks.append({"y": y, "cents": value, "label": axis_money(value)})
    x_ticks = []
    for day in _x_tick_days(span_day):
        x_ticks.append({"x": round(x_of(day), 1), "day": day, "label": str(day)})

    tone = "up" if cum >= 0 else "down"
    return {
        "width": width,
        "height": height,
        "pad_l": pad_l,
        "pad_r": pad_r,
        "pad_t": pad_t,
        "pad_b": pad_b,
        "line_path": line_path,
        "area_path": area_path,
        "zero_y": round(y_of(0), 1),
        "y_ticks": y_ticks,
        "x_ticks": x_ticks,
        "events": events,
        "scrub": scrub,
        "tone": tone,
        "low": low,
        "high": high,
        "end_cents": cum,
        "end_label": format_money(cum, currency),
        "end_change": signed_money(cum, currency, format_money),
        "end_when": events[-1]["when"],
        "end_x": end_x,
        "end_y": end_y,
    }
