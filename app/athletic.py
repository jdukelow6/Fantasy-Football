"""Athleticism score (0-100) from NFL Combine results, adjusted for age.

Data (free, no key, saved in data/ and refreshed weekly):
- nflverse combine results, every combine since 2000:
  https://github.com/nflverse/nflverse-data/releases/tag/combine
- DynastyProcess player-ID map, which links Sleeper IDs to the combine's PFR IDs:
  https://github.com/dynastyprocess/data

How the score works:
1. Each drill is turned into a percentile against every combine participant at the
   same position since 2000. Speed uses size-adjusted "speed score"
   (weight x 200 / 40-time^4) for RB, WR and TE, since a fast 230-lb back is rarer
   than a fast 180-lb one; QBs use the plain 40.
2. Drills are grouped: speed (35%), explosiveness = vertical + broad jump (25%),
   agility = 3-cone + shuttle (20%), and build (20%): how well the player's
   frame (combine height and weight) fits the position, compared with the
   position's history:
     QB: taller is better (height 70%, weight 30%)
     RB: compact and heavy, i.e. weight for height (BMI 70%, weight 30%)
     WR: taller is better (height 70%, weight 30%); speed is already scored
     TE: big and tall (height 50%, weight 50%)
   Missing groups are skipped and the weights re-spread; a player needs at
   least two drills (not counting build) to get a score.
3. That composite is ranked again against the same position's history, so the
   combine score runs 0-100 with 50 = a typical combine player at that position.
4. Age: athletes lose burst after their peak, so the score drops for each year
   past the position's peak age (RB 25, WR 26, TE 27, QB 28): 4 points a year for
   RBs, 3 for others. This is an estimate, not a measurement.
"""
import bisect
import csv
import io
import os
import threading
import time
import urllib.request
from datetime import date

import db
import sleeper

DATA_DIR = os.path.join(db.ROOT, "data")
SOURCES = {
    "combine": ("https://github.com/nflverse/nflverse-data/releases/download/combine/combine.csv", "combine.csv"),
    "ids": ("https://raw.githubusercontent.com/dynastyprocess/data/master/files/db_playerids.csv", "db_playerids.csv"),
}
REFRESH = 7 * 24 * 3600

GROUPS = {"QB": "QB", "RB": "RB", "FB": "RB", "WR": "WR", "TE": "TE"}
PEAK_AGE = {"QB": 28, "RB": 25, "WR": 26, "TE": 27}
DECLINE = {"QB": 3, "RB": 4, "WR": 3, "TE": 3}
WEIGHTS = {"speed": 0.35, "explosive": 0.25, "agility": 0.20, "build": 0.20}
# Drill -> (group, True if a higher number is better)
DRILLS = {
    "speed": ("speed", True),          # speed score (or 40 time for QBs, handled below)
    "vertical": ("explosive", True),
    "broad_jump": ("explosive", True),
    "cone": ("agility", False),
    "shuttle": ("agility", False),
    # Body measurements: used only for the position's build score.
    "height": ("build", True),
    "weight": ("build", True),
    "bmi": ("build", True),
}
# How each position's build score mixes the measurements (percentiles vs the position).
BUILD = {
    "QB": {"height": 0.7, "weight": 0.3},
    "RB": {"bmi": 0.7, "weight": 0.3},
    "WR": {"height": 0.7, "weight": 0.3},
    "TE": {"height": 0.5, "weight": 0.5},
}

_lock = threading.Lock()
_cache = {"key": None, "scores": {"combine": {}, "body": {}}}


def _fetch(name):
    url, fname = SOURCES[name]
    path = os.path.join(DATA_DIR, fname)
    if not os.path.isfile(path) or time.time() - os.path.getmtime(path) > REFRESH:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": sleeper.USER_AGENT})
            with urllib.request.urlopen(req, timeout=60, context=sleeper._SSL) as resp:
                data = resp.read()
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except OSError:
            if not os.path.isfile(path):
                return None  # offline and never downloaded
    return path


def _num(v):
    try:
        x = float(v)
        return x if x > 0 else None
    except (TypeError, ValueError):
        return None


def _height_in(h):
    # "6-2" -> 74
    try:
        ft, inch = str(h).split("-")
        return int(ft) * 12 + int(inch)
    except ValueError:
        return None


def _norm(name):
    return "".join(c for c in (name or "").lower() if c.isalnum())


def _read_csv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _pctile(sorted_vals, v, higher_better):
    """Share of the position's history this result beats, 0-100."""
    n = len(sorted_vals)
    if n == 0:
        return None
    lo = bisect.bisect_left(sorted_vals, v)
    hi = bisect.bisect_right(sorted_vals, v)
    below = (lo + hi) / 2  # ties count half
    p = below / n
    return round(100 * (p if higher_better else 1 - p), 1)


def _drills(row, group):
    forty, wt = _num(row.get("forty")), _num(row.get("wt"))
    if forty and group == "QB":
        speed = -forty  # QBs: plain 40 time (negated so higher is better)
    elif forty and wt:
        speed = wt * 200 / forty ** 4
    else:
        speed = None
    ht = _height_in(row.get("ht"))
    return {"speed": speed, "vertical": _num(row.get("vertical")), "broad_jump": _num(row.get("broad_jump")),
            "cone": _num(row.get("cone")), "shuttle": _num(row.get("shuttle")),
            "height": ht, "weight": wt, "bmi": 703 * wt / ht ** 2 if ht and wt else None}


def _build():
    cpath, ipath = _fetch("combine"), _fetch("ids")
    if not cpath or not ipath:
        return {"combine": {}, "body": {}}
    combine = [r for r in _read_csv(cpath) if r.get("pos") in GROUPS]

    # 1. Each position's history for every drill.
    hist = {}
    for r in combine:
        g = GROUPS[r["pos"]]
        for k, v in _drills(r, g).items():
            if v is not None:
                hist.setdefault((g, k), []).append(v)
    for vals in hist.values():
        vals.sort()

    # 2. Composite per combine participant.
    def composite(r):
        g = GROUPS[r["pos"]]
        d = _drills(r, g)
        pct = {k: _pctile(hist.get((g, k), []), v, DRILLS[k][1]) for k, v in d.items() if v is not None}
        # Build: the position's mix of body measurements.
        mix = {k: w for k, w in BUILD[g].items() if pct.get(k) is not None}
        if mix:
            pct["build"] = round(sum(pct[k] * w for k, w in mix.items()) / sum(mix.values()), 1)
        drills = {k: p for k, p in pct.items() if DRILLS.get(k, ("build",))[0] != "build"}
        if len(drills) < 2:
            return None, pct
        by_group = {}
        for k, p in drills.items():
            by_group.setdefault(DRILLS[k][0], []).append(p)
        group_scores = {gr: sum(ps) / len(ps) for gr, ps in by_group.items()}
        if "build" in pct:
            group_scores["build"] = pct["build"]
        wsum = sum(WEIGHTS[gr] for gr in group_scores)
        return sum(WEIGHTS[gr] * s for gr, s in group_scores.items()) / wsum, pct

    entries = []
    for r in combine:
        comp, pct = composite(r)
        entries.append((r, comp, pct))
    comp_hist = {}
    for r, comp, _ in entries:
        if comp is not None:
            comp_hist.setdefault(GROUPS[r["pos"]], []).append(comp)
    for vals in comp_hist.values():
        vals.sort()

    by_pfr, by_name = {}, {}
    for r, comp, pct in entries:
        g = GROUPS[r["pos"]]
        rec = {
            "group": g, "combine_year": r.get("season"), "school": r.get("school"),
            "combine_score": _pctile(comp_hist[g], comp, True) if comp is not None else None,
            "pct": pct,
            "drills": {"forty": _num(r.get("forty")), "vertical": _num(r.get("vertical")),
                       "broad_jump": _num(r.get("broad_jump")), "cone": _num(r.get("cone")),
                       "shuttle": _num(r.get("shuttle")), "bench": _num(r.get("bench")),
                       "height": _height_in(r.get("ht")), "weight": _num(r.get("wt"))},
        }
        if r.get("pfr_id"):
            by_pfr[r["pfr_id"]] = rec
        by_name.setdefault((_norm(r.get("player_name")), r.get("season")), rec)

    # 3. Link to Sleeper IDs: PFR ID first, then name + draft year.
    out, body = {}, {}
    for row in _read_csv(ipath):
        sid = row.get("sleeper_id")
        if not sid or sid == "NA":
            continue
        rec = by_pfr.get(row.get("pfr_id")) or by_name.get((_norm(row.get("name")), row.get("draft_year")))
        if rec:
            out[sid] = {**rec, "birthdate": row.get("birthdate") if row.get("birthdate") != "NA" else None}
        # Current listed height/weight (inches, lb) for every player, combine or not.
        h, w = _num(row.get("height")), _num(row.get("weight"))
        if h or w or rec:
            body[sid] = {"height": h or (rec or {}).get("drills", {}).get("height"),
                         "weight": w or (rec or {}).get("drills", {}).get("weight")}
    return {"combine": out, "body": body, "hist": hist, "by_name": by_name}


def _age(birthdate, fallback):
    try:
        y, m, d = map(int, birthdate.split("-"))
        today = date.today()
        return round((today - date(y, m, d)).days / 365.25, 1)
    except (AttributeError, ValueError):
        return fallback


def _all():
    """Combine records by Sleeper ID, rebuilt when the downloaded files change."""
    with _lock:
        paths = [os.path.join(DATA_DIR, f) for _, f in SOURCES.values()]
        stale = any(not os.path.isfile(p) or time.time() - os.path.getmtime(p) > REFRESH for p in paths)
        key = None if stale else tuple(os.path.getmtime(p) for p in paths)
        if key is None or key != _cache["key"]:
            _cache["scores"] = _build()
            _cache["key"] = tuple(os.path.getmtime(p) for p in paths if os.path.isfile(p))
        return _cache["scores"]


def score(player_id, position, age=None):
    """{score, combine_score, age_penalty, age, ...} or None when there's no usable combine data."""
    pos = GROUPS.get(position)
    if not pos:
        return None
    rec = _all()["combine"].get(str(player_id))
    if not rec or rec["combine_score"] is None:
        return None
    a = _age(rec.get("birthdate"), age)
    penalty = round(max(0.0, (a or 0) - PEAK_AGE[pos]) * DECLINE[pos], 1) if a else 0.0
    return {
        "score": int(round(max(0.0, min(100.0, rec["combine_score"] - penalty)))),
        "combine_score": int(round(rec["combine_score"])),
        "age": a, "age_penalty": penalty, "peak_age": PEAK_AGE[pos],
        "combine_year": rec["combine_year"], "drills": rec["drills"], "pct": rec["pct"],
        "build_text": BUILD_TEXT[pos],
    }


def body(player_id):
    """{height (inches), weight (lb)} as currently listed, or None."""
    return _all()["body"].get(str(player_id))


BUILD_TEXT = {
    "QB": "taller is better (height 70%, weight 30%)",
    "RB": "compact and heavy: weight for height (70%) plus weight (30%)",
    "WR": "taller is better (height 70%, weight 30%)",
    "TE": "big and tall (height 50%, weight 50%)",
}


def prospect_score(name, position, height, weight, draft_year):
    """Athleticism for a college prospect.

    After the prospect's combine (late February of the draft year, once nflverse
    adds it) this is the full score, matched by name and combine year. Before
    that, only height and weight are known, so it's the build score alone,
    marked build_only. College prospects are all before their athletic peak,
    so there's no age adjustment.
    """
    pos = GROUPS.get(position)
    if not pos:
        return None
    data = _all()
    rec = data.get("by_name", {}).get((_norm(name), str(draft_year)))
    if rec and rec.get("combine_score") is not None:
        return {"score": int(round(rec["combine_score"])), "combine_score": int(round(rec["combine_score"])),
                "age": None, "age_penalty": 0.0, "peak_age": PEAK_AGE[pos], "combine_year": rec["combine_year"],
                "drills": rec["drills"], "pct": rec["pct"], "build_text": BUILD_TEXT[pos]}
    hist = data.get("hist") or {}
    ht, wt = _num(height), _num(weight)
    vals = {"height": ht, "weight": wt, "bmi": 703 * wt / ht ** 2 if ht and wt else None}
    pct = {k: _pctile(hist.get((pos, k), []), v, True) for k, v in vals.items() if v is not None}
    mix = {k: w for k, w in BUILD[pos].items() if pct.get(k) is not None}
    if not mix:
        return None
    pct["build"] = round(sum(pct[k] * w for k, w in mix.items()) / sum(mix.values()), 1)
    return {"score": int(round(pct["build"])), "build_only": True, "pct": pct,
            "drills": {"height": ht, "weight": wt}, "build_text": BUILD_TEXT[pos], "peak_age": PEAK_AGE[pos]}


def scores_for(rows):
    """Add 'athl' (0-100 or None) to ranking rows."""
    for r in rows:
        s = score(r["player_id"], r.get("position"), r.get("age"))
        r["athl"] = s["score"] if s else None
    return rows
