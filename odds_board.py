#!/usr/bin/env python3
"""Odds board: downloads every bookmaker's odds for the chosen leagues and writes JSON for the website.

Fits The Odds API free plan (500 credits/month). Cost per run = leagues x regions x markets.
  python odds_board.py            # sports list (free) + odds board
  python odds_board.py sports     # only the sports list (costs no credits)

Also keeps a signal log (data/odds/signals_log.json): every price whose edge vs the fair probability is
>= MIN_EDGE is logged once, its closing probability is refreshed until kickoff, and finished games are settled
with the scores endpoint (2 credits per league that has pending signals, at most once per SETTLE_HOURS).

Env: ODDS_API_KEY (required)  MIN_EDGE=0.03  MAX_EDGE=0.20  SETTLE_HOURS=20  SPORT_KEYS=basketball_nba  REGIONS=eu  MARKETS=h2h,spreads,totals  OUT_DIR=data/odds
Information only. Not betting advice.
"""
import json, os, sys, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone, timedelta

API = "https://api.the-odds-api.com/v4"
KEY = os.environ.get("ODDS_API_KEY", "")
KEYS = [k.strip() for k in os.environ.get("SPORT_KEYS", "basketball_nba").split(",") if k.strip()]
REGIONS = os.environ.get("REGIONS", "eu")
MARKETS = os.environ.get("MARKETS", "h2h,spreads,totals")
OUT = os.environ.get("OUT_DIR", "data/odds")
MIN_EDGE = float(os.environ.get("MIN_EDGE", "0.03"))
MAX_EDGE = float(os.environ.get("MAX_EDGE", "0.20"))
SETTLE_HOURS = float(os.environ.get("SETTLE_HOURS", "20"))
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
    return events


def fair_probs(ev):
    """Fair probability per outcome (h2h): Pinnacle de-vigged if present, else average of de-vigged books."""
    names = [ev["home"], ev["away"]] + (["Draw"] if any("Draw" in (b.get("h") or {}) for b in ev["books"]) else [])
    def dv(h):
        if not all(n in h and h[n] > 1 for n in names):
            return None
        tot = sum(1 / h[n] for n in names)
        return {n: (1 / h[n]) / tot for n in names}
    pin = [dv(b["h"]) for b in ev["books"] if b["k"] == "pinnacle" and b.get("h")]
    if pin and pin[0]:
        return names, pin[0], "pinnacle"
    allp = [p for p in (dv(b["h"]) for b in ev["books"] if b.get("h")) if p]
    if len(allp) < 3:
        return names, None, ""
    return names, {n: sum(p[n] for p in allp) / len(allp) for n in names}, "consenso"


def log_path():
    return os.path.join(OUT, "signals_log.json")


def load_log():
    try:
        with open(log_path()) as f:
            return json.load(f).get("rows", [])
    except Exception:
        return []


def track(events):
    rows = load_log()
    idx = {(r["eid"], r["selection"]): r for r in rows}
    now = datetime.now(timezone.utc)
    new = upd = 0
    for ev in events:
        ko = datetime.fromisoformat(ev["commence"].replace("Z", "+00:00"))
        if ko <= now:
            continue
        names, fair, src = fair_probs(ev)
        if not fair:
            continue
        for n in names:
            best, bk = 0, ""
            for b in ev["books"]:
                if b.get("h") and b["h"].get(n, 0) > best and b["k"] != "pinnacle":
                    best, bk = b["h"][n], b["n"]
            if best <= 1:
                continue
            edge = fair[n] - 1 / best
            r = idx.get((ev["id"], n))
            if r:
                if not r.get("result"):
                    r["close_p"] = round(fair[n], 5)
                    upd += 1
            elif MIN_EDGE <= edge <= MAX_EDGE:
                r = {"eid": ev["id"], "key": ev["key"], "home": ev["home"], "away": ev["away"], "league": ev["league"],
                     "selection": n, "book": bk, "odds": best, "fair_p": round(fair[n], 5), "edge": round(edge, 5),
                     "src": src, "commence": ev["commence"], "issued": STAMP, "close_p": round(fair[n], 5), "result": None}
                rows.append(r)
                idx[(ev["id"], n)] = r
                new += 1
    print(f"Signals: {new} new, {upd} closing lines refreshed, {len(rows)} in log")
    return rows


def settle(rows):
    now = datetime.now(timezone.utc)
    last = None
    try:
        last = datetime.fromisoformat(json.load(open(log_path())).get("settled_at"))
    except Exception:
        pass
    if last and (now - last).total_seconds() < SETTLE_HOURS * 3600:
        return rows, last.isoformat()
    pend = {}
    for r in rows:
        if not r.get("result") and datetime.fromisoformat(r["commence"].replace("Z", "+00:00")) < now:
            pend.setdefault(r["key"], []).append(r)
    done = 0
    for key, rs in pend.items():
        res = get(f"/sports/{key}/scores", daysFrom=3)  # 2 credits
        by = {g["id"]: g for g in res if isinstance(g, dict)}
        for r in rs:
            g = by.get(r["eid"])
            if not g or not g.get("completed") or not g.get("scores"):
                if datetime.fromisoformat(r["commence"].replace("Z", "+00:00")) < now.replace(microsecond=0) - timedelta(days=4):
                    r["result"] = "V"  # too old to find: mark void
                continue
            sc = {x["name"]: float(x["score"]) for x in g["scores"] if x.get("score") not in (None, "")}
            if r["home"] not in sc or r["away"] not in sc:
                continue
            h, a = sc[r["home"]], sc[r["away"]]
            win = r["home"] if h > a else r["away"] if a > h else "Draw"
            r["result"] = "W" if r["selection"] == win else "L"
            done += 1
    print(f"Settled {done} signals")
    return rows, now.isoformat() if pend or not last else (last.isoformat() if last else now.isoformat())


def save_log(rows, settled_at):
    write("signals_log.json", {"settled_at": settled_at, "rows": rows})


if __name__ == "__main__":
    if not KEY:
        sys.exit("Set ODDS_API_KEY first.")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("all", "sports"):
        sports()
    if cmd in ("all", "board"):
        evs = board()
        rows = track(evs)
        rows, sa = settle(rows)
        save_log(rows, sa)
