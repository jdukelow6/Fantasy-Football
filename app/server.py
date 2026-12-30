"""Local web server for the Fantasy Football analyzer.

Run:  python app/server.py   then open http://127.0.0.1:8765
Only listens on this computer (127.0.0.1).
"""
import json
import mimetypes
import os
import sys
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import athletic  # noqa: E402
import db  # noqa: E402
import doctor  # noqa: E402
import draft_review  # noqa: E402
import images  # noqa: E402
import league  # noqa: E402
import podcast  # noqa: E402
import prospects  # noqa: E402
import rankings  # noqa: E402
import sync  # noqa: E402
import trade  # noqa: E402
import waivers  # noqa: E402
import scores  # noqa: E402
import standings  # noqa: E402
import teams  # noqa: E402
import weather  # noqa: E402

HOST = "127.0.0.1"
PORT = int(os.environ.get("FF_PORT", "8765"))
STATIC_DIR = os.path.join(db.ROOT, "static")
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}


class ApiError(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def _int(q, key, default):
    try:
        return int(q.get(key, [default])[0])
    except (TypeError, ValueError):
        raise ApiError(f"'{key}' must be a number")


def _str(q, key, default=None):
    return q.get(key, [default])[0]


FLAGS = ("green", "red", "sleep")  # My Board flags: green flag, red flag, sleeper (zzz)
POTENTIALS = ("elite", "star", "flex", "backup")  # player profile: your view of the player's ceiling


def _clean_ratings(ratings):
    """Keep only whole-number 1-5 star ratings with short category keys."""
    if not isinstance(ratings, dict):
        return {}
    out = {}
    for k, v in ratings.items():
        if isinstance(k, str) and len(k) <= 40 and isinstance(v, (int, float)) and 1 <= v <= 5:
            out[k] = int(v)
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "FFAnalyzer/0.1"

    def log_message(self, fmt, *args):
        pass

    # ---- helpers -------------------------------------------------------
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

    def _read_json(self):
        # Requiring a JSON content type means another website can't post here
        # without a CORS preflight, which this server never approves.
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            raise ApiError("Expected application/json", 415)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except json.JSONDecodeError:
            raise ApiError("Invalid JSON")

    def _guard_host(self):
        # Blocks DNS-rebinding: only answer requests addressed to this machine.
        if self.headers.get("Host") not in ALLOWED_HOSTS:
            self._send(403, b"Forbidden", "text/plain")
            return False
        return True

    def _dispatch(self, routes):
        if not self._guard_host():
            return
        url = urlparse(self.path)
        q = parse_qs(url.query)
        try:
            for prefix, fn in routes:
                if url.path == prefix or (prefix.endswith("/") and url.path.startswith(prefix)):
                    return fn(url.path, q)
            if self.command == "GET":
                return self._static(url.path)
            raise ApiError("Not found", 404)
        except ApiError as e:
            self._json({"error": str(e)}, e.code)
        except Exception as e:
            traceback.print_exc()
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def _static(self, path):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        full = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not full.startswith(STATIC_DIR + os.sep) or not os.path.isfile(full):
            raise ApiError("Not found", 404)
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    # ---- routes --------------------------------------------------------
    def do_GET(self):
        self._dispatch([
            ("/api/status", self.get_status),
            ("/api/sync/progress", lambda p, q: self._json(sync.PROGRESS)),
            ("/api/league", lambda p, q: self._json({"config": league.get_config(),
                                                     "presets": {k: v["label"] for k, v in league.PRESETS.items()},
                                                     "slots": league.sleeper.FANTASY_POSITIONS + list(league.FLEX_SLOTS)})),
            ("/api/league/find", self.get_league_find),
            ("/api/league/rosters", lambda p, q: self._json({"rosters": league.get_rosters()})),
            ("/api/league/custom", lambda p, q: self._json({"custom": league.get_custom()})),
            ("/api/players/search", self.get_player_search),
            ("/api/players/names", self.get_player_names),
            ("/api/rankings", self.get_rankings),
            ("/api/player/", self.get_player),
            ("/api/myboard", self.get_board),
            ("/api/weather/", self.get_weather),
            ("/api/matchup/", self.get_matchup),
            ("/api/prospects", self.get_prospects),
            ("/api/myteam", self.get_myteam),
            ("/api/mockdraft", self.get_mockdraft),
            ("/api/draftreview", self.get_draftreview),
            ("/api/waivers", self.get_waivers),
            ("/api/scores", self.get_scores),
            ("/api/standings", self.get_standings),
            ("/api/leagues", self.get_leagues),
            ("/api/podcast", self.get_podcast),
            ("/img/", self.get_image),
        ])

    def get_image(self, path, q):
        # /img/player/<sleeper id>  or  /img/team/<abbr>
        parts = path.strip("/").split("/")
        found = images.get(parts[1], parts[2]) if len(parts) == 3 else None
        if not found:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            return
        body, ctype = found
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self._dispatch([
            ("/api/sync", self.post_sync),
            ("/api/mode", self.post_mode),
            ("/api/leagues/connect", self.post_leagues_connect),
            ("/api/leagues/activate", self.post_leagues_activate),
            ("/api/leagues/disconnect", self.post_leagues_disconnect),
            ("/api/leagues/cbs", self.post_leagues_cbs),
            ("/api/leagues/espn", self.post_leagues_espn),
            ("/api/league/import", self.post_league_import),
            ("/api/league/myteam", self.post_league_myteam),
            ("/api/league/rosters/refresh", self.post_rosters_refresh),
            ("/api/league", self.post_league),
            ("/api/myboard/reset", self.post_board_reset),
            ("/api/prospects/potential", self.post_prospect_potential),
            ("/api/league/type", self.post_league_type),
            ("/api/league/keepers", self.post_keepers),
            ("/api/league/keeper_block", self.post_keeper_block),
            ("/api/league/keeper", self.post_keeper),
            ("/api/league/custom/use", self.post_custom_use),
            ("/api/league/custom", self.post_custom),
            ("/api/myboard", self.post_board),
            ("/api/mockdraft", self.post_mockdraft),
            ("/api/podcast/plan", self.post_podcast_plan),
        ])

    # ---------- Podcast Studio: segments and ideas built from the rankings ----------
    def get_podcast(self, path, q):
        week = _str(q, "week")
        try:
            self._json(podcast.analyze(_str(q, "season"), int(week) if week and week.isdigit() else None))
        except ValueError as e:
            raise ApiError(str(e))

    def post_podcast_plan(self, path, q):
        try:
            self._json({"plan": podcast.save_plan(self._read_json().get("plan"))})
        except ValueError as e:
            raise ApiError(str(e))

    # ---------- manual mock drafts: saved whole, as the page sends them, one per league ----------
    @staticmethod
    def _mock_key():
        """Which saved mock: the open league's own ("none" with no league open)."""
        return str(league.get_config().get("league_id") or league.get_config().get("source") or "none")

    def get_mockdraft(self, path, q):
        self._json({"mock": (db.get_setting("mock_drafts") or {}).get(self._mock_key())})

    def post_mockdraft(self, path, q):
        m = self._read_json().get("mock")
        if m is not None:
            if not isinstance(m, dict):
                raise ApiError("'mock' must be an object")
            def clamp(v, lo, hi):
                try:
                    return max(lo, min(hi, int(v)))
                except (TypeError, ValueError):
                    raise ApiError("Teams, rounds and your pick must be numbers")
            teams, rounds = clamp(m.get("teams"), 2, 32), clamp(m.get("rounds"), 1, 40)
            picks = m.get("picks") or []
            if not isinstance(picks, list) or len(picks) > teams * rounds:
                raise ApiError("Too many picks for this draft size")
            m = {"teams": teams, "rounds": rounds, "order": "linear" if m.get("order") == "linear" else "snake",
                 "my_slot": clamp(m.get("my_slot") or 1, 1, teams), "source": "rank" if m.get("source") == "rank" else "board",
                 "names": [str(n)[:40] for n in (m.get("names") or [])][:teams],
                 "picks": [str(p) if p else None for p in picks]}
        saved = db.get_setting("mock_drafts") or {}
        if m is None:
            saved.pop(self._mock_key(), None)
        else:
            saved[self._mock_key()] = m
        db.set_setting("mock_drafts", saved)
        self._json({"mock": m})

    def get_status(self, path, q):
        try:
            state = sync.get_state()
            state_error = None
        except Exception as e:
            state, state_error = db.get_setting("nfl_state"), str(e)
        self._json({
            "state": state,
            "state_error": state_error,
            "seasons": sync.synced_seasons(),
            "players_synced": db.get_sync("players"),
            "progress": sync.PROGRESS,
            "league": league.get_config()["name"],
            "app_mode": db.get_mode(),
        })

    def get_leagues(self, path, q):
        self._json(league.saved_leagues())

    def _league_call(self, fn, *args):
        try:
            return fn(*args)
        except ValueError as e:
            raise ApiError(str(e))
        except OSError as e:
            raise ApiError(f"Couldn't reach Sleeper: {e}", 502)

    def post_leagues_connect(self, path, q):
        b = self._read_json()
        out = self._league_call(league.connect_all, b.get("username"), bool(b.get("restore")))
        self._json({**out, **league.saved_leagues()})

    def post_leagues_activate(self, path, q):
        cfg = self._league_call(league.activate, self._read_json().get("league_id"))
        self._json({"league": cfg.get("name"), **league.saved_leagues()})

    def post_leagues_cbs(self, path, q):
        b = self._read_json()
        out = self._league_call(league.connect_cbs, b.get("token"), b.get("league"), b.get("league_type"), b.get("preset"))
        self._json({**out, **league.saved_leagues()})

    def post_leagues_espn(self, path, q):
        b = self._read_json()
        out = self._league_call(league.connect_espn, b.get("league"), b.get("espn_s2"), b.get("swid"), b.get("league_type"))
        self._json({**out, **league.saved_leagues()})

    def post_keeper_block(self, path, q):
        b = self._read_json()
        self._json({"rosters": self._league_call(league.set_keeper_blocked, b.get("player_id"), bool(b.get("on")))})

    def post_keepers(self, path, q):
        b = self._read_json()
        self._league_call(league.set_keepers, b.get("on"), b.get("max"))
        self._json({"rosters": league.get_rosters()})

    def post_leagues_disconnect(self, path, q):
        out = self._league_call(league.disconnect, self._read_json().get("league_id"))
        self._json({**out, **league.saved_leagues()})

    def post_mode(self, path, q):
        try:
            mode = db.set_mode(self._read_json().get("mode"))
        except ValueError as e:
            raise ApiError(str(e))
        self._json({"app_mode": mode, "league": league.get_config()["name"]})

    def post_sync(self, path, q):
        body = self._read_json()
        started = sync.run_sync(season=body.get("season"), force=bool(body.get("force")))
        self._json({"started": started, "progress": sync.PROGRESS})

    def get_rankings(self, path, q):
        mode = _str(q, "mode", "season")
        season = _str(q, "season") or (db.get_setting("nfl_state") or {}).get("season")
        if not season:
            raise ApiError("No data yet: sync first")
        wf, wt = _int(q, "from", 1), _int(q, "to", 18)
        if wf > wt:
            wf, wt = wt, wf
        if mode == "proj":
            result = rankings.projection_rankings(season, wf, wt)
        else:
            result = rankings.season_rankings(season, wf, wt, metric=_str(q, "metric", "total"),
                                              min_games=_int(q, "min_games", 1))
        self._add_sos(result, season)
        self._add_team_weeks(result, season)
        if db.get_mode() == "dynasty":
            self._add_dynasty(result, season)
        try:
            athletic.scores_for(result["rows"])
        except Exception as e:  # combine data unreachable: rankings still work
            result["meta"]["athl_error"] = str(e)
        self._json(result)

    def _add_dynasty(self, result, season):
        """Dynasty value for each row (points per game over replacement, adjusted for age and
        youth upside; the same value the My Team tab uses) and its rank."""
        state = db.get_setting("nfl_state") or {}
        week = state.get("week") if str(state.get("season")) == str(season) else None
        try:
            vals = trade._values(season, week, league.get_config())
        except Exception as e:  # rankings still work without it
            result["meta"]["dyn_error"] = str(e)
            return
        for r in result["rows"]:
            v = vals.get(r["player_id"])
            r["dyn"] = v["dynasty"] if v else None
        order = sorted((r for r in result["rows"] if r.get("dyn") is not None), key=lambda r: -r["dyn"])
        by_pos = {}
        for i, r in enumerate(order):
            r["dyn_rank"] = i + 1
            by_pos[r["position"]] = by_pos.get(r["position"], 0) + 1
            r["dyn_pos_rank"] = by_pos[r["position"]]
        result["meta"]["app_mode"] = "dynasty"

    def get_prospects(self, path, q):
        """Next NFL draft's college prospects plus the app's projected mock draft."""
        season = (db.get_setting("nfl_state") or {}).get("season")
        if not season:
            raise ApiError("No data yet: sync first")
        season = int(season)
        year = season + 1
        if _str(q, "refresh"):
            prospects.board(year, force=True)
        try:
            result = prospects.mock_draft(season, year)
        except Exception as e:
            # Standings unreachable: still show the big board, without projected picks.
            try:
                data = prospects.board(year)
            except Exception as e2:
                raise ApiError(f"Couldn't load the {year} prospects from ESPN: {e2}", 502)
            result = {**data, "season": season, "order": [], "picks": [], "mock_error": str(e)}
        with db.connect() as conn:
            notes = {r["prospect_id"]: r["potential"] for r in conn.execute("SELECT prospect_id, potential FROM prospect_notes")}
        players = []
        for p in result["players"]:
            try:
                a = athletic.prospect_score(p["name"], p["position"], p.get("height"), p.get("weight"), year)
            except Exception:
                a = None
            players.append({**p, "athletic": a, "athl": a and a["score"], "potential": notes.get(p["id"])})
        self._json({**result, "players": players})

    def get_draftreview(self, path, q):
        try:
            self._json(draft_review.analyze(_str(q, "league_id"), _str(q, "season")))
        except ValueError as e:
            raise ApiError(str(e))

    def get_standings(self, path, q):
        try:
            self._json(standings.analyze(_str(q, "league_id"), _str(q, "season")))
        except ValueError as e:
            raise ApiError(str(e))

    def get_scores(self, path, q):
        try:
            self._json(scores.scoreboard())
        except Exception as e:
            raise ApiError(f"Couldn't load scores from ESPN: {e}", 502)

    def get_waivers(self, path, q):
        try:
            self._json(waivers.analyze(_str(q, "league_id"), _str(q, "season")))
        except ValueError as e:
            raise ApiError(str(e))

    def get_myteam(self, path, q):
        """Your team in the connected Sleeper league, position needs and trade targets."""
        state = db.get_setting("nfl_state") or {}
        season = state.get("season")
        if not season:
            raise ApiError("No data yet: sync first")
        week = int(state.get("week") or 0) if state.get("season_type") == "regular" else 0
        self._json(trade.analyze(season, week))

    def post_league_type(self, path, q):
        body = self._read_json()
        try:
            league.set_league_type(body.get("type"))
        except ValueError as e:
            raise ApiError(str(e))
        self._json({"ok": True})

    def post_prospect_potential(self, path, q):
        body = self._read_json()
        pid, pot = str(body.get("id") or ""), body.get("potential")
        if not pid.isdigit():
            raise ApiError("Missing prospect id")
        if pot is not None and pot not in POTENTIALS:
            raise ApiError("Unknown potential")
        with db.connect() as conn:
            if pot:
                conn.execute("INSERT OR REPLACE INTO prospect_notes(prospect_id, potential) VALUES(?, ?)", (pid, pot))
            else:
                conn.execute("DELETE FROM prospect_notes WHERE prospect_id=?", (pid,))
        self._json({"id": pid, "potential": pot})

    def _add_team_weeks(self, result, season):
        """Per team: bye weeks and completed weeks, so sparklines can mark byes and missed games."""
        try:
            sched = teams.schedule(season)
        except Exception:
            return
        info = {}
        for g in sched:
            for side in ("home", "away"):
                t = info.setdefault(g[side], {"played": set(), "done": []})
                t["played"].add(g["week"])
                if g.get("status") == "complete":
                    t["done"].append(g["week"])
        result["meta"]["team_weeks"] = {
            t: {"bye": [w for w in range(1, 19) if w not in v["played"]], "done": sorted(v["done"])}
            for t, v in info.items()
        }

    def _add_sos(self, result, season):
        """Attach rest-of-season strength of schedule to each row (current season only)."""
        state = db.get_setting("nfl_state") or {}
        if str(season) != str(state.get("season")) or state.get("season_type") != "regular":
            return
        try:
            table = teams.sos_table(season)
        except Exception as e:  # schedule unreachable: rankings still work
            result["meta"]["sos_error"] = str(e)
            return
        for r in result["rows"]:
            s = table.get(r["position"], {}).get(r.get("team"))
            if s:
                r["sos_rank"], r["sos_pct"] = s["rank"], s["vs_avg_pct"]
        result["meta"]["sos_teams"] = max((len(v) for v in table.values()), default=32)

    def get_matchup(self, path, q):
        pid = path[len("/api/matchup/"):]
        with db.connect() as conn:
            p = conn.execute("SELECT team, position FROM players WHERE player_id=?", (pid,)).fetchone()
        if not p:
            raise ApiError("Unknown player", 404)
        state = sync.get_state()
        if state.get("season_type") != "regular":
            self._json({"available": False, "message": "No regular-season games coming up."})
            return
        self._json(teams.matchup(p["team"], p["position"], state["season"]))

    def get_player(self, path, q):
        pid = path[len("/api/player/"):]
        season = _str(q, "season") or (db.get_setting("nfl_state") or {}).get("season")
        d = rankings.player_detail(pid, season)
        p = d.get("player") or {}
        try:
            d["athletic"] = athletic.score(pid, p.get("position"), p.get("age"))
            d["body"] = athletic.body(pid)
        except Exception:
            d["athletic"], d["body"] = None, None
        try:
            d["doctor"] = doctor.profile(pid)
        except Exception:
            traceback.print_exc()
            d["doctor"] = None
        self._json(d)

    def get_weather(self, path, q):
        team = path[len("/api/weather/"):].upper()
        if team and not team.isalpha():
            raise ApiError("Bad team")
        state = sync.get_state()
        if state.get("season_type") != "regular":
            self._json({"game": None, "message": "No regular-season games coming up."})
            return
        self._json(weather.game_weather(team, state["season"], state["week"]))

    def post_league(self, path, q):
        cfg = league.save_config(self._read_json())
        if cfg.get("source") not in ("sleeper", "cbs", "espn"):
            db.set_setting("league_rosters", None)  # a standard format has no league rosters
        self._json({"config": cfg})

    def post_league_import(self, path, q):
        body = self._read_json()
        try:
            cfg = league.import_sleeper_league(body.get("league_id"), body.get("user_id"))
        except ValueError as e:
            raise ApiError(str(e), 400)
        self._json({"config": cfg, "rosters": league.get_rosters()})

    def get_league_find(self, path, q):
        season = _str(q, "season") or sync.get_state().get("season")
        try:
            self._json(league.find_leagues(_str(q, "username", ""), season))
        except ValueError as e:
            raise ApiError(str(e), 404)

    def post_league_myteam(self, path, q):
        rid = self._read_json().get("roster_id")
        rosters = league.get_rosters() or {}
        if rid not in (None, "") and int(rid) not in {t["roster_id"] for t in rosters.get("teams", [])}:
            raise ApiError("That team isn't in the connected league")
        league.set_my_team(rid)
        self._json({"rosters": league.get_rosters()})

    def post_rosters_refresh(self, path, q):
        self._read_json()
        try:
            league.refresh_rosters()
        except ValueError as e:
            raise ApiError(str(e))
        except OSError as e:
            raise ApiError(str(e), 502)
        try:
            league.refresh_drafts()
        except OSError:
            pass  # keep the saved draft results
        self._json({"rosters": league.get_rosters()})

    def get_player_search(self, path, q):
        """Fantasy-relevant players whose name (or team) matches, best known first."""
        text = (_str(q, "q", "") or "").strip()
        if len(text) < 2:
            self._json({"players": []})
            return
        with db.connect() as conn:
            rows = conn.execute(
                "SELECT player_id, full_name AS name, position, team, age FROM players "
                "WHERE position IN ('QB','RB','WR','TE','K','DEF') AND (full_name LIKE ? OR team = ?) "
                "ORDER BY (team IS NULL), COALESCE(search_rank, 99999) LIMIT 12",
                (f"%{text}%", text.upper())).fetchall()
        self._json({"players": [dict(r) for r in rows]})

    def get_player_names(self, path, q):
        """Name, position and team for a list of IDs (?ids=1,2,3)."""
        ids = [i for i in (_str(q, "ids", "") or "").split(",") if i][:600]
        if not ids:
            self._json({"players": {}})
            return
        with db.connect() as conn:
            rows = conn.execute(f"SELECT player_id, full_name AS name, position, team FROM players WHERE player_id IN ({','.join('?' * len(ids))})", ids).fetchall()
        self._json({"players": {r["player_id"]: dict(r) for r in rows}})

    def post_custom(self, path, q):
        try:
            league.save_custom(self._read_json().get("league"))
        except (ValueError, TypeError) as e:
            raise ApiError(str(e))
        self._json({"config": league.get_config(), "rosters": league.get_rosters(), "custom": league.get_custom()})

    def post_custom_use(self, path, q):
        self._read_json()
        try:
            league.activate_custom()
        except ValueError as e:
            raise ApiError(str(e))
        self._json({"config": league.get_config(), "rosters": league.get_rosters()})

    def post_keeper(self, path, q):
        body = self._read_json()
        try:
            league.set_keeper(body.get("player_id"), bool(body.get("on")))
        except ValueError as e:
            raise ApiError(str(e))
        self._json({"rosters": league.get_rosters()})

    def _default_order(self):
        """Every ranked player for the current season, best first: full-season totals in
        redraft; dynasty value (age-adjusted, rookies included) in dynasty."""
        state = db.get_setting("nfl_state") or {}
        season = state.get("season")
        if not season:
            return []
        weeks = sync.weeks_played(state, season) or 18
        result = rankings.season_rankings(season, 1, weeks)
        ranked = [r["player_id"] for r in result["rows"] if r.get("rank")]
        if db.get_mode() != "dynasty":
            return ranked
        vals = trade._values(season, state.get("week"), league.get_config())
        keep = set(ranked) | {pid for pid, v in vals.items() if v["team"] and v["dynasty"] > 0}
        return sorted((pid for pid in keep if pid in vals), key=lambda pid: -vals[pid]["dynasty"])

    def _fill_board(self, reset=False):
        """The board always holds every ranked player. An empty board (or a reset)
        is filled in computed order with one tier per draft round for the first
        15 rounds; players new since then are added at the bottom."""
        order = self._default_order()
        teams_n = int(league.get_config()["teams"])
        table = db.board_table()
        with db.connect() as conn:
            if reset:
                conn.execute(f"DELETE FROM {table}")
            have = {r["player_id"]: r["tier"] for r in conn.execute(f"SELECT player_id, tier FROM {table}")}
            start = conn.execute(f"SELECT COALESCE(MAX(rank), 0) FROM {table}").fetchone()[0]
            last_tier = conn.execute(f"SELECT tier FROM {table} ORDER BY rank DESC LIMIT 1").fetchone()
            new = [pid for pid in order if pid not in have]
            rows = []
            for i, pid in enumerate(new):
                if have:  # adding to an existing board: append to the bottom tier
                    tier = last_tier[0] if last_tier else 1
                else:
                    tier = min(i // teams_n + 1, 16)
                rows.append((pid, start + i + 1, tier, ""))
            conn.executemany(f"INSERT INTO {table}(player_id, rank, tier, note) VALUES(?,?,?,?)", rows)
        return len(rows)

    def get_board(self, path, q):
        self._fill_board()
        with db.connect() as conn:
            if db.get_mode() == "dynasty":
                # Order, tiers, notes and flags from the dynasty board; ratings and potential are shared.
                rows = conn.execute(
                    "SELECT m.player_id, m.rank, m.tier, m.note, s.ratings, m.flag, s.potential, p.full_name AS name, p.position, p.team, "
                    "p.injury_status FROM my_rankings_dynasty m LEFT JOIN my_rankings s USING(player_id) "
                    "LEFT JOIN players p ON p.player_id = m.player_id ORDER BY m.rank"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT m.player_id, m.rank, m.tier, m.note, m.ratings, m.flag, m.potential, p.full_name AS name, p.position, p.team, "
                    "p.injury_status FROM my_rankings m LEFT JOIN players p USING(player_id) ORDER BY m.rank"
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["ratings"] = json.loads(d["ratings"]) if d["ratings"] else {}
            out.append(d)
        self._json({"rows": out})

    def post_board_reset(self, path, q):
        self._read_json()
        self._json({"added": self._fill_board(reset=True)})

    def post_board(self, path, q):
        rows = self._read_json().get("rows", [])
        if not isinstance(rows, list):
            raise ApiError("'rows' must be a list")
        clean = [(str(r["player_id"]), i + 1, int(r.get("tier") or 1), str(r.get("note") or "")[:500],
                  json.dumps(_clean_ratings(r.get("ratings"))),
                  r.get("flag") if r.get("flag") in FLAGS else None,
                  r.get("potential") if r.get("potential") in POTENTIALS else None)
                 for i, r in enumerate(rows) if r.get("player_id")]
        with db.connect() as conn:
            if db.get_mode() == "dynasty":
                conn.execute("DELETE FROM my_rankings_dynasty")
                conn.executemany("INSERT OR REPLACE INTO my_rankings_dynasty(player_id, rank, tier, note, flag) VALUES(?,?,?,?,?)",
                                 [(pid, rank, tier, note, flag) for pid, rank, tier, note, _, flag, _ in clean])
                # Ratings and potential are shared with the redraft board: update them there
                # (a player not on the redraft board yet goes to its bottom).
                start = conn.execute("SELECT COALESCE(MAX(rank), 0) FROM my_rankings").fetchone()[0]
                last_tier = (conn.execute("SELECT tier FROM my_rankings ORDER BY rank DESC LIMIT 1").fetchone() or [1])[0]
                for n, (pid, _, _, _, ratings, _, pot) in enumerate(clean):
                    conn.execute(
                        "INSERT INTO my_rankings(player_id, rank, tier, note, ratings, potential) VALUES(?,?,?,?,?,?) "
                        "ON CONFLICT(player_id) DO UPDATE SET ratings=excluded.ratings, potential=excluded.potential",
                        (pid, start + n + 1, last_tier, "", ratings, pot))
            else:
                conn.execute("DELETE FROM my_rankings")
                conn.executemany(
                    "INSERT OR REPLACE INTO my_rankings(player_id, rank, tier, note, ratings, flag, potential) VALUES(?,?,?,?,?,?,?)",
                    clean)
        self._json({"saved": len(rows)})


def main():
    db.init()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    print(f"Fantasy Football Analyzer running at {url}  (Ctrl+C to stop)")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
