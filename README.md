# Fantasy Football Analyzer

A local fantasy football analysis app. It pulls NFL data from the public Sleeper API, saves it in a SQLite database on this computer (`data/fantasy.db`), and serves the app at http://127.0.0.1:8765. It only listens on this computer.

It needs Python 3.10 or newer. The only add-on is `certifi` (`python -m pip install certifi`), an up-to-date certificate bundle. Without it, some secure sites, including the weather service, fail with "certificate has expired" on Windows.

## Matchups and strength of schedule

Built from the stored weekly stats, using your league's scoring:

- **Points allowed by position:** how many fantasy points each defense gives up per game to QBs, RBs, WRs, TEs, kickers and team defenses. It matches Sleeper's own figures to within 0.2 points per game.
- **Strength of schedule (SoS):** the average points allowed by a team's remaining opponents to that player's position, ranked 1 (easiest) to 32 (hardest). It appears as a column in Rankings and in each player's window with a week-by-week breakdown. The schedule comes from Sleeper and is refreshed every 6 hours.
- **Next opponent:** points allowed to every position, plus that team's offensive and defensive per-game stats with league ranks.

## Game-day weather

Each player's window shows their team's next game, with kickoff time and stadium from ESPN's public scoreboard. It also shows the forecast from kickoff through about 3 hours in: temperature, feels-like, wind and gusts, and chance of rain or snow, from [Open-Meteo](https://open-meteo.com) (free, no key). A short note flags fantasy-relevant conditions: wind of 15 mph or more, rain, snow, or 20°F or below. Indoor stadiums are marked as unaffected. Forecasts are available about 15 days ahead and are cached for an hour; they aren't saved to the database.

## Run it

Double-click `start.bat`, or run:

```
python app/server.py
```

The first time, click **Sync** (top right) to download the season from Sleeper. Sync downloads the season picked in the Rankings tab's Season menu: this season unless you pick another (seasons not on this computer yet are marked "not synced"). Later syncs only fetch new weeks (plus the last two weeks again, to pick up stat corrections) and refresh projections.

## Rankings

- **Season stats**: rank by total points or points per game over any range of weeks, with last-3-week average, consistency (±), snap share, and position stat columns.
- **Projections**: Sleeper's weekly projections for this week, next week or rest of season, scored with your league's rules.
- **League scoring**: Standard, Half PPR or PPR presets with your roster slots, or import an actual Sleeper league by ID. Points are recalculated from raw stats, so custom scoring (TE premium, 6-point pass TDs, and so on) works.
- **VOR and tiers**: value over replacement uses your league's team count and starting slots (flex included) so players compare across positions. Tiers split each position at its biggest scoring gaps.
- **My Board**: your own rankings. Fill it from the computed rankings, drag to reorder, add tier breaks and notes, and see how far you differ from the computed rank.

## Podcast Studio

Click **🎙️ Podcast Studio** in the header (or open http://127.0.0.1:8765/podcast.html). It turns the same rankings, projections, matchups and league rosters into podcast material for the latest week (pick an earlier week at the top):

- **Headline numbers:** the week's high score, 20-point games, how many players beat their projection, scoring vs the week before.
- **Episode title ideas** from the week's biggest storylines. Click one to use it.
- **Segments**, each with talking points and the players behind them: week recap (top scorers, booms and busts vs projection), risers and fallers (last 3 games vs earlier), buy low / sell high (points per game vs what the player's carries and targets usually produce at the position), next week's smash spots, tough draws and start/sit debates, waiver pickups (players not rostered in your connected league), injury watch, stat nuggets, your league's standings and storylines, and hot takes where My Board disagrees with the computed rankings.
- **Episode builder:** add or remove segments, set minutes and order, write notes and a cold open (click a stat nugget to drop it in). It's saved on this computer as you type (`podcast_plan` setting). Export show notes with timestamps (copy or download as Markdown), social posts, and start/sit listener polls.

Player names open the player's profile in the analyzer (`/?player=<id>`). Sleeper only keeps projections for recent weeks, so booms, busts and next-week matchups appear only for recent weeks.

## Layout

| Path | What it is |
|---|---|
| `app/sleeper.py` | Sleeper API client |
| `app/sync.py` | Downloads players, weekly stats and projections into the database |
| `app/league.py` | Scoring presets, roster slots, Sleeper league import, your own hand-built league (team names and rosters, for leagues on other sites), rosters, each player's draft position in your league (this season and up to four earlier ones), and keeper choices in keeper leagues (saved on this computer only) |
| `app/teams.py` | Points allowed by position, strength of schedule, team offense/defense stats |
| `app/weather.py` | Next game (ESPN), stadium locations, forecast (Open-Meteo) |
| `app/rankings.py` | Points, VOR, tiers, player detail |
| `app/podcast.py` | Podcast Studio: segments, talking points, title ideas and headline numbers built from the rankings (`/api/podcast`), and the saved episode plan (`/api/podcast/plan`). The page is `static/podcast.html`. |
| `app/server.py` | Local web server and JSON API |
| `static/` | The browser interface |
| `data/fantasy.db` | Your local data (created on first run) |
| `app/images.py` | Player headshots and team logos from Sleeper's image server (sleepercdn.com), downloaded the first time each is shown |
| `app/athletic.py` | Athleticism score (0-100) from nflverse NFL Combine results (speed, jumps, agility, and build for the position), linked to Sleeper IDs with the DynastyProcess player-ID map, adjusted for age. Both files are saved in `data/` and refreshed weekly. |
| Mock Draft tab | Manual mock drafts: you make every pick for every team (snake or linear), from your My Board order or the Rankings view. A new mock starts from the open league (Sleeper, CBS, ESPN or your own): its teams in the order they picked in its latest draft, and that draft's rounds. Each league keeps its own mock, saved in the database as you go (`/api/mockdraft`, setting `mock_drafts`). |
| `app/doctor.py` | Fantasy Doctor section of player profiles: career games missed season by season (from stored weekly stats; Sleeper has no injury history), the current injury, and a 0-100 injury rating (100 = durable). |
| `app/draft_review.py` | Draft Analyzer tab: loads the open league's real draft: Sleeper (this season and earlier ones), CBS or ESPN (this season only, what their APIs serve). Any other Sleeper league can be loaded by ID, scores each pick as value over draft slot (season VOR with that league's scoring, minus the average return of players finishing near that pick), and lists the best-value picks, busts, team draft grades and the best undrafted players. |
| Redraft / Dynasty switch | The 🔁 Redraft / 👑 Dynasty switch in the header. Each mode keeps its own league, rosters, drafts, mock draft and My Board (`db.get_mode()`; dynasty settings carry a `:dynasty` suffix and its board is the `my_rankings_dynasty` table). Star ratings and potential tags are shared. In Dynasty, Rankings add Age and a Dynasty value (age-adjusted, the same value My Team uses) and sort by it; a new dynasty board starts in that order, rookies included. |
| League pills | Pills beside the Redraft / Dynasty switch, one per saved league in the current mode (gold = active; site logo in front; click to switch. Delete a league from League settings (the ⚙ button in the top-right corner), at the bottom, in two steps; a deleted Sleeper league stays out of the daily check until you tick "Bring back" under + → Sleeper). **+** connects every Sleeper league for a username at once (`league.connect_all`, saved in the `sleeper_leagues` setting). Sleeper dynasty leagues go to Dynasty, the rest to Redraft. Leagues stay saved until disconnected; once a day the app checks Sleeper for new and renewed leagues. A league you built yourself shows as a pill too. |
| `app/cbs.py` | CBS Sports leagues (+ → CBS Sports): rosters, teams and records from CBS's fantasy API v3 (`api.cbssports.com/fantasy/league/...`) with your own access token. Get the token from a request to api.cbssports.com while signed in to your league (F12 → Network, filter `access_token`). It's saved only in this computer's database (`cbs_tokens`) and sent only to CBS. CBS players are matched to Sleeper's by name, position and team. |
| `app/espn.py` | ESPN leagues (+ → ESPN): rosters, teams, records, roster slots and PPR scoring from ESPN's fantasy API (`lm-api-reads.fantasy.espn.com/apis/v3`). Public leagues need only the ID. Private ones need the `espn_s2` and `SWID` cookies from your signed-in browser (F12 → Application → Cookies), saved only locally (`espn_cookies`) and sent only to ESPN. Draft Analyzer and Waiver Wizard use the league's draft, transactions (`mTransactions2`) and weekly rosters (`mRoster`); Standings uses its schedule scores (`mMatchupScore`). |
| Keeper rules | With Keepers on (League settings → League format), every player has a K on My Board and a keeper button in his profile, showing what keeping him costs (`league.KEEPER_RULES`): the first year, the round he was drafted in this season (round 8 if undrafted); kept again the next year, round 1. Whether a player can be kept at all is your call: "Mark not keepable" in his profile (`keeper_blocked`) turns his K into a red crossed-out one. Picks are checked against the team each player is on: up to the league's keeper number per team (2 when not set) and one keeper per position; other players on a full team, or at a taken position, get a grey K until a keeper is turned off (checked in the page and again by `league.set_keeper`). Draft rounds and keeper flags come from Sleeper, CBS and ESPN (`cbs.draft` / `espn.draft`); CBS/ESPN keepers are saved each season (`keeper_history`). |
| `app/standings.py` | Standings tab: the open league's regular season from its weekly matchups (Sleeper; CBS from `league/scoring/live`, where the playoff team count is read from who plays in playoff week 1; ESPN from `mMatchupScore`), three ways: normal head-to-head standings, breakdown (all-play: your record against every team every week, with expected wins and luck), and head-to-head plus an extra game against each week's median score. Earlier seasons through a Sleeper league's history; CBS and ESPN give the current season only. |
| `static/loader.js` | Loading indicator on every page: two pixel-art players tossing a football back and forth, centered in the window over a faint wash of the page (clicks pass through) while the page waits on the local server for more than a quarter second (and for the whole of a sync). It wraps `fetch()`, leaving out quiet background requests (scores ribbon, sync polling, autosaves). |
| `app/scores.py` | Scores ticker in the header: this week's NFL games from ESPN's public scoreboard (final scores with the winner highlighted, live scores, or kickoff times and TV). Cached for a minute; the page refreshes it every minute during games, otherwise every 10 minutes. |
| `app/waivers.py` | Waiver Wizard tab: every waiver claim and free-agent add in the open league: Sleeper (this season and earlier ones), ESPN (its transaction log) or CBS (this season; CBS's API has no transaction log, so a pickup is a player who turns up on a team's weekly lineup in `league/scoring/live` without being drafted or traded there, and one added and dropped within the same week isn't seen). Points stop at the last week synced to this computer, graded by the fantasy points the player scored from the pickup week to the end of the season (wherever he played; a later re-pickup takes over from then), compared with the season's other pickups at his position. Also team waiver grades and dropped players who got away. |
| `app/trade.py` | My Team tab: your roster in the connected Sleeper league, each position ranked against the league, every team's needs and surpluses, and trade targets with suggested offers. Uses redraft or dynasty values depending on the league type (from Sleeper, or chosen on the tab). |
| `app/prospects.py` | Prospects tab: the next NFL draft's college prospects from ESPN's big board (rank, school, conference, class, size, college stats, scouting report) and the app's projected mock draft from current NFL standings. Saved in `data/prospects_<year>.json`, refreshed daily. |
| `app/schemes.json` | Each team's base defensive front, main coverage and blitz rate, shown in player profiles for the next opponent. Edited by hand: the app re-reads it on change. |
| `data/img/` | Saved headshots and logos. Delete the folder to download fresh copies. |
