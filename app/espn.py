"""ESPN fantasy football leagues, through ESPN's fantasy API (lm-api-reads.fantasy.espn.com, v3).

A public league needs only its ID. A private league needs two cookies from your logged-in ESPN
browser session, espn_s2 and SWID (see the README). They're saved on this computer only, in the
"espn_cookies" setting, never in the league settings the page sees, and are sent only to ESPN.
ESPN players are matched to the app's (Sleeper) players by name, position and NFL team, like CBS.
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import cbs
import db

API = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}/segments/0/leagues/{league}"
COOKIES = "espn_cookies"

PRO_TEAMS = {1: "ATL", 2: "BUF", 3: "CHI", 4: "CIN", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GB", 10: "TEN",
             11: "IND", 12: "KC", 13: "LV", 14: "LAR", 15: "MIA", 16: "MIN", 17: "NE", 18: "NO", 19: "NYG", 20: "NYJ",
             21: "PHI", 22: "ARI", 23: "PIT", 24: "LAC", 25: "SF", 26: "SEA", 27: "TB", 28: "WAS", 29: "CAR", 30: "JAX",
             33: "BAL", 34: "HOU"}
POSITIONS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "DEF"}
# ESPN lineup slot ids -> the app's (Sleeper) slot names. 20 is the bench, 21 IR.
SLOTS = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 23: "FLEX", 7: "SUPER_FLEX", 3: "WRRB_FLEX", 5: "REC_FLEX", 16: "DEF", 17: "K"}


class EspnError(ValueError):
    pass


def parse_paste(league, espn_s2, swid):
    """League: an ID or a fantasy.espn.com address with ?leagueId=. Cookies: as copied (quotes,
    'espn_s2=' prefixes and a whole Cookie header are all fine)."""
    league, espn_s2, swid = (league or "").strip(), (espn_s2 or "").strip(), (swid or "").strip()
    m = re.search(r"leagueId=(\d+)", league)
    league = m.group(1) if m else league
    if not league.isdigit():
        raise EspnError("Enter your ESPN league's ID, or paste its address (it has leagueId=... in it)")
    for text in (espn_s2, swid):  # a whole Cookie header pasted into either box
        for k, v in re.findall(r"(espn_s2|SWID)=([^;\s]+)", text):
            if k == "espn_s2":
                espn_s2 = v
            else:
                swid = v
    espn_s2 = urllib.parse.unquote(espn_s2.strip('"\'')) if espn_s2 else ""
    guid = re.search(r"\{?([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})\}?", swid.strip('"\''))
    if swid and not guid:
        raise EspnError("That SWID doesn't look right. It's short, like {1A2B3C4D-5E6F-7A8B-9C0D-1E2F3A4B5C6D}; "
                        "the long value is espn_s2, which goes in the other box.")
    swid = "{" + guid.group(1).upper() + "}" if guid else ""
    if swid and not espn_s2:
        raise EspnError("A private league needs both cookies: espn_s2 and SWID")
    return league, espn_s2, swid


def _season():
    return int((db.get_setting("nfl_state") or {}).get("season") or time.strftime("%Y"))


def get(league, cookies, views, season=None, params=None):
    q = urllib.parse.urlencode([("view", v) for v in views] + list((params or {}).items()))
    url = API.format(season=season or _season(), league=league) + "?" + q
    headers = {"User-Agent": "FantasyFootballAnalyzer/1.0 (local app)", "Accept": "application/json"}
    if cookies and cookies.get("espn_s2"):
        headers["Cookie"] = f"espn_s2={urllib.parse.quote(cookies['espn_s2'], safe='%')}" + (f"; SWID={cookies['swid']}" if cookies.get("swid") else "")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=25) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise EspnError("ESPN says this league is private, or the espn_s2 / SWID cookies are wrong or expired. "
                            "Copy them again from your logged-in browser.") from None
        if e.code == 404:
            raise EspnError("ESPN has no league with that ID this season") from None
        raise EspnError(f"ESPN answered {e.code}") from None
    except urllib.error.URLError as e:
        raise OSError(f"Couldn't reach ESPN: {e.reason}") from None
    except ValueError:
        raise EspnError("ESPN sent back something that isn't league data") from None


def save_cookies(league, espn_s2, swid):
    all_ = db.get_setting(COOKIES) or {}
    all_[league] = {"espn_s2": espn_s2, "swid": swid}
    db.set_setting(COOKIES, all_)


def cookies_for(league):
    return (db.get_setting(COOKIES) or {}).get(league)


def forget_cookies(league):
    all_ = db.get_setting(COOKIES) or {}
    if all_.pop(league, None) is not None:
        db.set_setting(COOKIES, all_)


def _team_name(t):
    return t.get("name") or f"{t.get('location', '')} {t.get('nickname', '')}".strip() or f"Team {t.get('id')}"


def league_info(league, cookies):
    d = get(league, cookies, ["mSettings", "mTeam"])
    s = d.get("settings") or {}
    rec = next((i.get("points", 0) for i in (s.get("scoringSettings") or {}).get("scoringItems") or [] if i.get("statId") == 53), 0)
    slots = []
    for sid, n in ((s.get("rosterSettings") or {}).get("lineupSlotCounts") or {}).items():
        name = SLOTS.get(int(sid))
        slots += [name] * int(n or 0) if name else []
    order = ["QB", "RB", "WR", "TE", "FLEX", "WRRB_FLEX", "REC_FLEX", "SUPER_FLEX", "K", "DEF"]
    slots.sort(key=lambda x: order.index(x))
    swid = (cookies or {}).get("swid", "").lower()
    mine = next((t["id"] for t in d.get("teams") or [] if swid and swid in [str(o).lower() for o in t.get("owners") or []]), None)
    keepers = (s.get("draftSettings") or {}).get("keeperCount") or 0
    return {"name": s.get("name") or f"ESPN league {league}", "teams": len(d.get("teams") or []) or s.get("size") or 12,
            "roster": slots, "preset": "ppr" if rec >= 1 else "half" if rec >= 0.5 else "std",
            "type": "keeper" if keepers else "redraft", "my_roster_id": mine, "max_keepers": keepers}


def rosters(league, cookies):
    d = get(league, cookies, ["mTeam", "mRoster"])
    members = {m.get("id"): m.get("displayName") or "" for m in d.get("members") or []}
    match, teams, owners, unmatched = cbs._Matcher(), [], {}, []
    for t in d.get("teams") or []:
        n = 0
        for e in ((t.get("roster") or {}).get("entries")) or []:
            p = ((e.get("playerPoolEntry") or {}).get("player")) or {}
            pid = match.find({"fullname": p.get("fullName"), "position": POSITIONS.get(p.get("defaultPositionId"), ""),
                              "pro_team": PRO_TEAMS.get(p.get("proTeamId"), "")})
            if not pid:
                unmatched.append(p.get("fullName") or "?")
                continue
            slot = e.get("lineupSlotId")
            owners[pid] = {"roster_id": t["id"], "slot": "bench" if slot == 20 else "IR" if slot == 21 else "starter"}
            n += 1
        r = ((t.get("record") or {}).get("overall")) or {}
        teams.append({"roster_id": t["id"], "owner_id": None, "name": _team_name(t),
                      "owner": ", ".join(members.get(o, "") for o in t.get("owners") or [] if members.get(o)),
                      "wins": r.get("wins", 0), "losses": r.get("losses", 0), "ties": r.get("ties", 0), "players": n})
    teams.sort(key=lambda t: (-t["wins"], t["losses"], t["name"].lower()))
    return {"teams": teams, "owners": owners, "unmatched": unmatched[:50], "fetched_at": int(time.time())}


def _players_by_id(league, cookies, ids, season):
    """Names, positions and teams for ESPN player IDs (players dropped since the draft aren't on rosters)."""
    if not ids:
        return {}
    url = API.format(season=season, league=league) + "?view=kona_player_info"
    headers = {"User-Agent": "FantasyFootballAnalyzer/1.0 (local app)", "Accept": "application/json",
               "X-Fantasy-Filter": json.dumps({"players": {"filterIds": {"value": sorted(ids)}}})}
    if cookies and cookies.get("espn_s2"):
        headers["Cookie"] = f"espn_s2={urllib.parse.quote(cookies['espn_s2'], safe='%')}" + (f"; SWID={cookies['swid']}" if cookies.get("swid") else "")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=25) as r:
            data = json.loads(r.read())
    except (urllib.error.URLError, ValueError):
        return {}
    return {p["id"]: p.get("player") or {} for p in data.get("players") or [] if p.get("id") in ids}


def draft(league, cookies, season=None):
    """This season's draft: {pid: [{season, round, pick_no, in_round, roster_id, keeper}]}."""
    season = season or _season()
    d = get(league, cookies, ["mDraftDetail", "mRoster", "mTeam"], season=season)
    known = {}
    for t in d.get("teams") or []:
        for e in ((t.get("roster") or {}).get("entries")) or []:
            p = ((e.get("playerPoolEntry") or {}).get("player")) or {}
            if p.get("id"):
                known[p["id"]] = p
    raw = (d.get("draftDetail") or {}).get("picks") or []
    known.update(_players_by_id(league, cookies, {p["playerId"] for p in raw if p.get("playerId") and p["playerId"] not in known}, season))
    match, picks = cbs._Matcher(), {}
    for p in raw:
        info = known.get(p.get("playerId")) or {}
        pid = match.find({"fullname": info.get("fullName"), "position": POSITIONS.get(info.get("defaultPositionId"), ""),
                          "pro_team": PRO_TEAMS.get(info.get("proTeamId"), "")})
        if not pid:
            continue
        picks.setdefault(pid, []).append({
            "season": str(season), "round": p.get("roundId"), "pick_no": p.get("overallPickNumber"),
            "in_round": p.get("roundPickNumber"), "roster_id": p.get("teamId"), "keeper": bool(p.get("keeper")), "amount": None})
    return picks


def season_moves(league, cookies, season, weeks):
    """Waiver claims and free-agent adds, plus every team's weekly roster, for the Waiver Wizard."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(6) as ex:
        txs = list(ex.map(lambda w: get(league, cookies, ["mTransactions2"], season, {"scoringPeriodId": w}), weeks))
        ros = list(ex.map(lambda w: get(league, cookies, ["mRoster"], season, {"scoringPeriodId": w}), weeks))
    s = get(league, cookies, ["mSettings", "mTeam"], season)
    st = s.get("settings") or {}
    known = {}
    for d in ros:
        for t in d.get("teams") or []:
            for e in ((t.get("roster") or {}).get("entries")) or []:
                p = ((e.get("playerPoolEntry") or {}).get("player")) or {}
                if p.get("id"):
                    known[p["id"]] = p
    raw, seen = [], set()
    for d in txs:
        for x in d.get("transactions") or []:
            if x.get("id") in seen or x.get("status") != "EXECUTED" or x.get("type") not in ("WAIVER", "FREEAGENT"):
                continue
            seen.add(x.get("id"))
            raw.append(x)
    ids = {i.get("playerId") for x in raw for i in x.get("items") or []} - set(known) - {None}
    known.update(_players_by_id(league, cookies, ids, season))
    match, pid_of = cbs._Matcher(), {}

    def pid(espn_id):
        if espn_id not in pid_of:
            p = known.get(espn_id) or {}
            pid_of[espn_id] = match.find({"fullname": p.get("fullName"), "position": POSITIONS.get(p.get("defaultPositionId"), ""),
                                          "pro_team": PRO_TEAMS.get(p.get("proTeamId"), "")})
        return pid_of[espn_id]

    transactions = []
    for x in raw:
        adds = {pid(i["playerId"]): str(i.get("toTeamId")) for i in x.get("items") or [] if i.get("type") == "ADD" and pid(i.get("playerId"))}
        drops = {pid(i["playerId"]): str(i.get("fromTeamId")) for i in x.get("items") or [] if i.get("type") == "DROP" and pid(i.get("playerId"))}
        if adds:
            transactions.append({"type": "waiver" if x["type"] == "WAIVER" else "free_agent", "week": x.get("scoringPeriodId"),
                                 "created": x.get("processDate") or x.get("proposedDate"), "adds": adds, "drops": drops,
                                 "bid": x.get("bidAmount") or None})
    lineups = {}
    for w, d in zip(weeks, ros):
        wk = {}
        for t in d.get("teams") or []:
            m = wk[str(t["id"])] = {"players": [], "starters": [], "points": {}}
            for e in ((t.get("roster") or {}).get("entries")) or []:
                p = pid(((e.get("playerPoolEntry") or {}).get("player") or {}).get("id"))
                if p:
                    m["players"].append(p)
                    if e.get("lineupSlotId") not in (20, 21):
                        m["starters"].append(p)
        if wk:
            lineups[str(w)] = wk
    acq = st.get("acquisitionSettings") or {}
    return {"team_names": {str(t["id"]): _team_name(t) for t in s.get("teams") or []},
            "faab": bool(acq.get("isUsingAcquisitionBudget")), "budget": acq.get("acquisitionBudget") or 0,
            "playoff_week": ((st.get("scheduleSettings") or {}).get("matchupPeriodCount") or 14) + 1,
            "transactions": transactions, "matchups": lineups}

def weekly_scores(league, cookies, season=None):
    """Regular-season scores for the Standings tab, in the same shape as cbs.weekly_scores."""
    d = get(league, cookies, ["mMatchupScore", "mSettings"], season)
    st = d.get("settings") or {}
    ss = st.get("scheduleSettings") or {}
    weeks = {}
    for x in d.get("schedule") or []:
        if x.get("playoffTierType", "NONE") != "NONE" or x.get("winner") == "UNDECIDED":
            continue  # playoffs, or not finished yet
        for side in ("home", "away"):
            s = x.get(side)
            if s:
                weeks.setdefault(str(x.get("matchupPeriodId")), []).append(
                    {"roster_id": str(s.get("teamId")), "matchup_id": x.get("id"), "points": float(s.get("totalPoints") or 0)})
    return {"name": st.get("name") or f"ESPN league {league}", "weeks": weeks,
            "playoff_start": (ss.get("matchupPeriodCount") or 14) + 1, "playoff_teams": ss.get("playoffTeamCount") or 6}