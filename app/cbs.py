"""CBS Sports fantasy leagues, through CBS's fantasy API (version 3.0) and your own access token.

CBS leagues are private, so every call carries the access token CBS gives a logged-in league member
(see the README for how to copy it). The token is saved on this computer only, in the
"cbs_tokens" setting, never in the league settings the page sees, and is sent only to
api.cbssports.com. Redirects are never followed: CBS answers a bad token with an error or a
sign-in redirect, which becomes a "paste a fresh token" message.

CBS players are matched to the app's (Sleeper) players by name, position and NFL team.
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor
import time
import urllib.error
import urllib.parse
import urllib.request

import db

API = "https://api.cbssports.com/fantasy/"
TOKENS = "cbs_tokens"


class CbsError(ValueError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


# ---------- what you paste: a token, a league address, or a whole API address from the browser ----------
def parse_paste(token, league):
    """Accepts the token and the league name as typed, or a copied api.cbssports.com address that
    carries both (?access_token=...&league_id=...), or a league address like
    https://myleague.football.cbssports.com/... Returns (token, league_id)."""
    token, league = (token or "").strip(), (league or "").strip()
    for text in (token, league):
        if "access_token=" in text:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(text if "://" in text else "https://x/?" + text.split("?", 1)[-1]).query)
            token = (qs.get("access_token") or [token])[0]
            if qs.get("league_id"):
                league = qs["league_id"][0]
    m = re.search(r"(?:https?://)?([a-z0-9-]+)\.football\.cbssports\.com", league, re.I)
    if m:
        league = m.group(1)
    league = league.strip().lower()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise CbsError("Paste your CBS access token")
    if not re.fullmatch(r"[a-z0-9-]{2,60}", league):
        raise CbsError("Enter your CBS league's name: the first part of its address, like myleague in myleague.football.cbssports.com")
    return token, league


def get(resource, token, league, **params):
    q = {"version": "3.0", "response_format": "json", "access_token": token, "league_id": league, **params}
    url = API + resource + "?" + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={"User-Agent": "FantasyFootballAnalyzer/1.0 (local app)", "Accept": "application/json"})
    try:
        with _opener.open(req, timeout=20) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        text = e.read(500).decode("utf-8", "replace").strip()
        if e.code in (301, 302, 303, 307, 308) or "authentic" in text.lower() or "token" in text.lower() or e.code in (401, 403):
            raise CbsError("CBS didn't accept the access token (it may have expired). Copy a fresh one from CBS and connect again.") from None
        raise CbsError(f"CBS answered {e.code}: {text[:160] or e.reason}") from None
    except urllib.error.URLError as e:
        raise OSError(f"Couldn't reach CBS Sports: {e.reason}") from None
    try:
        data = json.loads(body)
    except ValueError:
        raise CbsError("CBS sent back something that isn't league data. Check the league name and token.") from None
    return data.get("body", data)


# ---------- tokens: saved on this computer only ----------
def save_token(league, token):
    tokens = db.get_setting(TOKENS) or {}
    tokens[league] = token
    db.set_setting(TOKENS, tokens)


def token_for(league):
    return (db.get_setting(TOKENS) or {}).get(league)


def forget_token(league):
    tokens = db.get_setting(TOKENS) or {}
    if tokens.pop(league, None) is not None:
        db.set_setting(TOKENS, tokens)


# ---------- matching CBS players to the app's players ----------
_TEAM_FIX = {"JAC": "JAX", "WAS": "WAS", "WSH": "WAS", "LA": "LAR", "GNB": "GB", "KAN": "KC", "NWE": "NE", "NOR": "NO",
             "SFO": "SF", "TAM": "TB", "SDG": "LAC", "OAK": "LV", "STL": "LAR"}
_POS_FIX = {"DST": "DEF", "D/ST": "DEF", "DEF": "DEF", "PK": "K"}


def _norm(name):
    name = re.sub(r"[.'’`-]", "", (name or "").lower())
    name = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", name)
    return re.sub(r"\s+", " ", name).strip()


def _team(t):
    t = (t or "").upper()
    return _TEAM_FIX.get(t, t)


class _Matcher:
    def __init__(self):
        with db.connect() as conn:
            rows = conn.execute("SELECT player_id, full_name, position, team, search_rank FROM players").fetchall()
        self.by_key, self.by_name, self.by_last = {}, {}, {}
        for r in sorted(rows, key=lambda r: r["search_rank"] or 10 ** 9, reverse=True):  # best-known player wins a tie
            n = _norm(r["full_name"])
            self.by_key[(n, r["position"])] = r["player_id"]
            self.by_key[(n, r["position"], r["team"])] = r["player_id"]
            self.by_name[n] = r["player_id"]
            if n:
                self.by_last.setdefault((n.split(" ")[-1], r["position"], r["team"]), set()).add(r["player_id"])
        self.defs = {r["player_id"] for r in rows if r["position"] == "DEF"}

    def find(self, p):
        pos = _POS_FIX.get((p.get("position") or "").upper(), (p.get("position") or "").upper())
        team = _team(p.get("pro_team"))
        if pos == "DEF":
            return team if team in self.defs else None
        n = _norm(p.get("fullname") or f"{p.get('firstname', '')} {p.get('lastname', '')}")
        hit = self.by_key.get((n, pos, team)) or self.by_key.get((n, pos)) or self.by_name.get(n)
        if not hit and n:  # Kenneth / Kenny: same last name, position and team, and only one such player
            same = self.by_last.get((n.split(" ")[-1], pos, team)) or set()
            hit = next(iter(same)) if len(same) == 1 else None
        return hit


# ---------- the league itself ----------
def _rid(team_id, fallback):
    s = str(team_id or "")
    return int(s) if s.isdigit() else fallback


def _walk(node, want):
    """Every dict under node that has all the keys in want."""
    if isinstance(node, dict):
        if all(k in node for k in want):
            yield node
        for v in node.values():
            yield from _walk(v, want)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v, want)


def _num(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return 0


def league_info(token, league):
    """Checks the token and reads the league: name, teams and which team is yours."""
    details = get("league/details", token, league)
    d = details.get("league_details") or details
    teams_body = get("league/teams", token, league)
    teams = teams_body.get("teams") or []
    mine = None
    for i, t in enumerate(teams):
        if str(t.get("logged_in_team")) in ("1", "true", "True") or any(str(o.get("logged_in_owner")) in ("1", "true", "True") for o in t.get("owners") or []):
            mine = _rid(t.get("id"), i + 1)
    return {"name": d.get("name") or league, "teams": _num(d.get("num_teams")) or len(teams) or 12,
            "draft_type": d.get("draft", {}).get("type") if isinstance(d.get("draft"), dict) else None,
            "my_roster_id": mine}


def rosters(token, league):
    """Every team's roster, in the same shape as the Sleeper rosters the app already uses."""
    body = get("league/rosters", token, league, team_id="all")
    raw = (body.get("rosters") or {}).get("teams") if isinstance(body.get("rosters"), dict) else body.get("teams")
    raw = raw or list(_walk(body, ("id", "players")))
    records = {}
    try:
        st = get("league/standings/overall", token, league)
        for t in _walk(st, ("id",)):
            w = t.get("wins", t.get("overall_wins"))
            if w is not None:
                records[str(t["id"])] = (_num(w), _num(t.get("losses", t.get("overall_losses"))), _num(t.get("ties", t.get("overall_ties"))))
    except CbsError:
        pass  # standings are a nice-to-have
    owners_body = {}
    try:
        for i, t in enumerate(get("league/teams", token, league).get("teams") or []):
            owners_body[str(t.get("id"))] = ", ".join(o.get("name", "") for o in t.get("owners") or [] if o.get("name"))
    except CbsError:
        pass
    match, teams, owners, unmatched = _Matcher(), [], {}, []
    for i, t in enumerate(raw):
        rid = _rid(t.get("id"), i + 1)
        n = 0
        for p in t.get("players") or []:
            pid = match.find(p)
            if not pid:
                unmatched.append(p.get("fullname") or "?")
                continue
            status = str(p.get("roster_status") or "").upper()
            owners[pid] = {"roster_id": rid, "slot": "starter" if status == "A" else "IR" if status in ("I", "IR") else "bench"}
            n += 1
        w, l, tie = records.get(str(t.get("id")), (0, 0, 0))
        teams.append({"roster_id": rid, "owner_id": None, "name": t.get("name") or f"Team {rid}",
                      "owner": owners_body.get(str(t.get("id")), ""), "wins": w, "losses": l, "ties": tie, "players": n})
    teams.sort(key=lambda t: (-t["wins"], t["losses"], t["name"].lower()))
    return {"teams": teams, "owners": owners, "unmatched": unmatched[:50], "fetched_at": int(time.time())}


def draft(token, league, season):
    """This season's draft: {pid: [{season, round, pick_no, in_round, roster_id, keeper}]}.
    CBS only serves the current season's draft."""
    body = get("league/draft/results", token, league)
    picks, match = {}, _Matcher()
    for i, p in enumerate((body.get("draft_results") or {}).get("picks") or []):
        pid = match.find(p.get("player") or {})
        if not pid:
            continue
        picks.setdefault(pid, []).append({
            "season": str(season), "round": _num(p.get("round")) or None, "pick_no": _num(p.get("overall_pick")) or i + 1,
            "in_round": _num(p.get("round_pick")) or None, "roster_id": _rid((p.get("team") or {}).get("id"), None),
            "keeper": str(p.get("is_keeper")) in ("1", "true", "True"), "amount": None})
    return picks


def league_details(token, league):
    """Season facts for the Waiver Wizard: weeks in the regular season and the current week."""
    d = get("league/details", token, league)
    d = d.get("league_details") or d
    return {"regular_weeks": _num(d.get("regular_season_periods")), "current": _num(d.get("current_period")),
            "name": d.get("name") or league}


def weekly_lineups(token, league, weeks):
    """Every team's players in each week, from CBS's live scoring (CBS serves the current season only):
    {week: {roster_id: {players: [pid], starters: [pid], points: {pid: CBS fantasy points}}}}."""
    match = _Matcher()

    def one(w):
        try:
            ls = get("league/scoring/live", token, league, period=str(w)).get("live_scoring") or {}
        except CbsError:
            return None
        out = {}
        for i, t in enumerate(ls.get("teams") or []):
            rid = _rid(t.get("id"), i + 1)
            m = out[str(rid)] = {"players": [], "starters": [], "points": {}}
            for p in t.get("players") or []:
                pid = match.find(p)
                if not pid:
                    continue
                m["players"].append(pid)
                if str(p.get("status")) == "Active":
                    m["starters"].append(pid)
                try:
                    m["points"][pid] = float(p.get("fpts") or 0)
                except (TypeError, ValueError):
                    pass
        return out or None

    with ThreadPoolExecutor(6) as ex:
        found = list(ex.map(one, weeks))
    return {str(w): r for w, r in zip(weeks, found) if r}

def weekly_scores(token, league):
    """Regular-season scores for the Standings tab: {weeks: {week: [{roster_id, matchup_id, points}]},
    playoff_start, playoff_teams}. Only finished weeks count (CBS serves the current season only)."""
    det = league_details(token, league)
    regular, current = det["regular_weeks"] or 14, det["current"] or 99

    def one(w):
        try:
            ls = get("league/scoring/live", token, league, period=str(w)).get("live_scoring") or {}
        except CbsError:
            return w, None, []
        rows = []
        for i, t in enumerate(ls.get("teams") or []):
            m = (t.get("matchups") or [{}])[0]
            rows.append({"roster_id": str(_rid(t.get("id"), i + 1)), "matchup_id": m.get("id"), "type": m.get("type"),
                         "points": float(t.get("pts") or 0)})
        return w, ls.get("matchup_status"), rows

    with ThreadPoolExecutor(6) as ex:
        found = list(ex.map(one, range(1, regular + 2)))
    weeks, playoff_teams = {}, 6
    for w, status, rows in found:
        if w > regular:
            # CBS doesn't say how many teams make the playoffs: count who plays in round 1
            # (4 playing means 6 teams, 2 with byes).
            n = sum(1 for r in rows if r["type"] == "playoff")
            playoff_teams = 6 if n == 4 else n if n >= 2 else 6
        elif rows and (status == "final" or w < current):
            weeks[str(w)] = [{k: r[k] for k in ("roster_id", "matchup_id", "points")} for r in rows]
    return {"name": det["name"], "weeks": weeks, "playoff_start": regular + 1, "playoff_teams": playoff_teams}