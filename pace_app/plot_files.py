"""Describe and organize solver-produced PNGs without changing their contents."""
import re
import stat
from decimal import Decimal

_NUMBER = r"[+-]?\d+(?:\.\d+)?"
_NESTED = re.compile(rf"(outer|alpha)_({_NUMBER})_beta_({_NUMBER})_(.+)", re.I)
_SWEEP = re.compile(rf"(beta|alpha|outer)_({_NUMBER})_(.+)", re.I)
PNG_LIMIT = 64 * 1024 * 1024


def number_text(value):
    # Strip insignificant zeros, not significant digits. No float conversion.
    n = Decimal(value)
    return "0" if not n else format(n, "f").rstrip("0").rstrip(".") if "." in value else format(n, "f")


def describe(name):
    stem = name[:-4]
    nested = _NESTED.fullmatch(stem)
    single = _SWEEP.fullmatch(stem)
    if nested:
        key, a, b, stem = nested.groups()
        condition = [(key.lower(), number_text(a)), ("beta", number_text(b))]
    elif single:
        key, a, stem = single.groups()
        condition = [(key.lower(), number_text(a))]
    else:
        condition = []
    short = re.sub(r"(?:[_ ]+Monitor[_ ]+Plot|[_ ]+Monitor)$", "", stem, flags=re.I) or stem
    if "residual" in short.lower():
        group = "residuals"
    elif re.search(r"coefficient|force|moment|lift|drag|(?:^|[_ ])c[dlmxyznb](?:$|[_ ])", short, re.I):
        group = "forces"
    else:
        group = "other"
    return {"name": name, "short": short + ".png", "label": short.replace("_", " "),
            "condition": [{"parameter": key, "value": value} for key, value in condition], "group": group}


def valid_name(name):
    return bool(name and name.lower().endswith(".png") and name != ".png"
                and not re.search(r"[/\\\x00-\x1f]", name))


def native_plots(entries):
    records = []
    for a in entries:
        if valid_name(a.filename) and stat.S_ISREG(a.st_mode) and 0 < a.st_size <= PNG_LIMIT:
            records.append({**describe(a.filename), "size": a.st_size, "modified": a.st_mtime})
    return sorted(records, key=lambda p: (-p["modified"], p["name"].casefold(), p["name"]))
