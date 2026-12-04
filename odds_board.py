#!/usr/bin/env python3
"""Odds board: downloads every bookmaker's odds for the chosen leagues and writes JSON for the website.

Fits The Odds API free plan (500 credits/month). Cost per run = leagues x regions x markets.
  python odds_board.py            # sports list (free) + odds board
  python odds_board.py sports     # only the sports list (costs no credits)

Env: ODDS_API_KEY (required)  SPORT_KEYS=basketball_nba  REGIONS=eu  MARKETS=h2h,spreads,totals  OUT_DIR=data/odds
Information only. Not betting advice.
"""
import json, os, sys, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone

API = "https://api.the-odds-api.com/v4"
KEY = os.environ.get("ODDS_API_KEY", "")
KEYS = [k.strip() for k in os.environ.get("SPORT_KEYS", "basketball_nba").split(",") if k.strip()]
REGIONS = os.environ.get("REGIONS", "eu")
MARKETS = os.environ.get("MARKETS", "h2h,spreads,totals")
OUT = os.environ.get("OUT_DIR", "data/odds")
STAMP = datetime.now(timezone.utc).isoformat()
LEFT = {"remaining": None}


def get(path, **params):
    params["apiKey"] = KEY
    try:
        with urllib.request.urlopen(f"{API}{path}?{urllib.parse.urlencode(params)}", timeout=40) as r:
            LEFT["remaining"] = r.headers.get("x-requests-remaining", LEFT["remaining"])
            return json.load(r)
    except urllib.error.HTTPError as e:
        print(f"API error {e.code} on {path}", file=sys.stderr)
        return []


def write(name, payload):
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, name), "w") as f:
        json.dump({"generated": STAMP, **payload}, f, ensure_ascii=False, separators=(",", ":"))


def sports():
    rows = get("/sports/", all="true")  # free: does not use credits
    write("sports.json", {"sports": [{"key": s["key"], "title": s.get("title"), "group": s.get("group"),
                                      "details": s.get("description") or s.get("details"), "active": s.get("active")} for s in rows]})
    print(f"Wrote {len(rows)} sports")


def board():
    events = []
    for key in KEYS:
        for ev in get(f"/sports/{key}/odds", regions=REGIONS, markets=MARKETS, oddsFormat="decimal"):
            books = []
            for b in ev.get("bookmakers", []):
                row = {"k": b["key"], "n": b["title"], "u": b.get("last_update")}
                for m in b.get("markets", []):
                    if m["key"] == "h2h":
                        row["h"] = {o["name"]: o["price"] for o in m["outcomes"]}
                    elif m["key"] == "spreads":
                        row["s"] = {o["name"]: [o.get("point"), o["price"]] for o in m["outcomes"]}
                    elif m["key"] == "totals":
                        row["t"] = {o["name"]: [o.get("point"), o["price"]] for o in m["outcomes"]}
                books.append(row)
            events.append({"id": ev["id"], "key": ev["sport_key"], "league": ev.get("sport_title", ""), "home": ev["home_team"],
                           "away": ev["away_team"], "commence": ev["commence_time"], "books": books})
    events.sort(key=lambda e: e["commence"])
    write("board.json", {"events": events, "remaining": LEFT["remaining"], "regions": REGIONS})
    print(f"Wrote {len(events)} events. Credits remaining: {LEFT['remaining']}")


if __name__ == "__main__":
    if not KEY:
        sys.exit("Set ODDS_API_KEY first.")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("all", "sports"):
        sports()
    if cmd in ("all", "board"):
        board()
