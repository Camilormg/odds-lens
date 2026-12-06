#!/usr/bin/env python3
"""Backtest of the Odds Lens signal rule on past football seasons (free data from football-data.co.uk).

Rule (same as the live page): fair probability = Pinnacle pre-match line without margin; the price taken is the
best price in the market (MaxH/MaxD/MaxA); signal when MIN_EDGE <= fair_p - 1/best <= MAX_EDGE.
CLV = price taken x Pinnacle closing fair probability - 1. Flat 1 unit per signal.
Patterns are shown for older seasons (train) and the latest completed seasons (test) side by side,
so a pattern only counts if it also holds on seasons it was not found on.
Information only. Not betting advice.
  python backtest.py        env: MIN_EDGE=0.03 MAX_EDGE=0.20 OUT_DIR=data/odds
"""
import csv, io, json, os, sys, urllib.request
from datetime import datetime, timezone

MIN_EDGE = float(os.environ.get("BT_MIN_EDGE", "0.01"))  # lower than live: past best prices are rarely 3% above Pinnacle
MAX_EDGE = float(os.environ.get("MAX_EDGE", "0.20"))
OUT = os.environ.get("OUT_DIR", "data/odds")
LEAGUES = {"E0": "Premier League", "SP1": "La Liga"}
NOW = datetime.now(timezone.utc)
START = NOW.year if NOW.month >= 8 else NOW.year - 1  # first year of the current season
SEASONS = [f"{y % 100:02d}{(y + 1) % 100:02d}" for y in range(START - 8, START + 1)]
TEST_SEASONS = 2  # latest completed seasons held out as "test"


def num(x):
    try:
        v = float(x)
        return v if v > 1 else None
    except (TypeError, ValueError):
        return None


def devig(h, d, a):
    if not (h and d and a):
        return None
    t = 1 / h + 1 / d + 1 / a
    return [1 / h / t, 1 / d / t, 1 / a / t]


def fetch(season, code):
    url = f"https://www.football-data.co.uk/mmz4281/{season}/{code}.csv"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "odds-lens-backtest/1.0"})
        with urllib.request.urlopen(req, timeout=40) as r:
            return list(csv.DictReader(io.StringIO(r.read().decode("latin-1"))))
    except Exception as e:
        print(f"  skip {season} {code}: {e}", file=sys.stderr)
        return []


def first(r, *cols):
    for c in cols:
        v = num(r.get(c))
        if v:
            return v
    return None


def signals(rows, season, league, diag):
    out = []
    for r in rows:
        diag["rows"] += 1
        res = (r.get("FTR") or "").strip()
        if res not in ("H", "D", "A"):
            continue
        fair = devig(num(r.get("PSH")), num(r.get("PSD")), num(r.get("PSA")))
        if not fair:  # no Pinnacle column that season: fall back to the market average line
            fair = devig(first(r, "AvgH", "BbAvH"), first(r, "AvgD", "BbAvD"), first(r, "AvgA", "BbAvA"))
        else:
            diag["ps"] += 1
        best = [first(r, "MaxH", "BbMxH"), first(r, "MaxD", "BbMxD"), first(r, "MaxA", "BbMxA")]
        if all(best):
            diag["mx"] += 1
        if not fair or not all(best):
            continue
        close = devig(num(r.get("PSCH")), num(r.get("PSCD")), num(r.get("PSCA"))) or devig(
            first(r, "AvgCH"), first(r, "AvgCD"), first(r, "AvgCA"))
        for i, k in enumerate("HDA"):
            edge = fair[i] - 1 / best[i]
            if MIN_EDGE <= edge <= MAX_EDGE:
                out.append({"season": season, "league": league, "sel": k, "odds": best[i], "p": fair[i], "edge": edge,
                            "clv": best[i] * close[i] - 1 if close else None, "win": res == k})
    return out


def agg(rs):
    n = len(rs)
    if not n:
        return {"n": 0}
    u = sum(r["odds"] - 1 if r["win"] else -1 for r in rs)
    c = [r["clv"] for r in rs if r["clv"] is not None]
    return {"n": n, "hit": sum(r["win"] for r in rs) / n, "exp": sum(r["p"] for r in rs) / n, "units": u, "roi": u / n,
            "clv": sum(c) / len(c) if c else None}


def cuts(rs):
    def odds_band(o):
        return "<2.0" if o < 2 else "2.0-3.0" if o < 3 else "3.0-5.0" if o < 5 else "5.0+"

    def edge_band(e):
        return "3-5%" if e < .05 else "5-7%" if e < .07 else "7-10%" if e < .10 else "10%+"
    spec = {"sel": lambda r: {"H": "home", "D": "draw", "A": "away"}[r["sel"]], "odds": lambda r: odds_band(r["odds"]),
            "edge": lambda r: edge_band(r["edge"]), "league": lambda r: r["league"]}
    return {name: {k: agg([r for r in rs if f(r) == k]) for k in sorted({f(r) for r in rs})} for name, f in spec.items()}


# ---------- pattern miner: fixed list of candidate rules, judged on seasons they were not tuned on ----------
OUTS = {"H": 0, "D": 1, "A": 2}


def pdate(x):
    for f in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime((x or "").strip(), f)
        except ValueError:
            pass
    return datetime(2000, 1, 1)


def match_info(r, season, league):
    res = (r.get("FTR") or "").strip()
    fair = devig(num(r.get("PSH")), num(r.get("PSD")), num(r.get("PSA")))
    if res not in OUTS or not fair:  # only matches with a Pinnacle line: no circular reference
        return None
    close = devig(num(r.get("PSCH")), num(r.get("PSCD")), num(r.get("PSCA")))
    m = {"season": season, "league": league, "date": pdate(r.get("Date")), "res": res, "fair": fair, "close": close,
         "px": {"b365": [num(r.get("B365H")), num(r.get("B365D")), num(r.get("B365A"))],
                "avg": [first(r, "AvgH", "BbAvH"), first(r, "AvgD", "BbAvD"), first(r, "AvgA", "BbAvA")],
                "max": [first(r, "MaxH", "BbMxH"), first(r, "MaxD", "BbMxD"), first(r, "MaxA", "BbMxA")]}}
    try:
        goals = int(r.get("FTHG")) + int(r.get("FTAG"))
        po, pu = num(r.get("P>2.5")), num(r.get("P<2.5"))
        if po and pu:
            t = 1 / po + 1 / pu
            ct = devig2(num(r.get("PC>2.5")), num(r.get("PC<2.5")))
            m["ou"] = {"fair": [1 / po / t, 1 / pu / t], "close": ct, "over": goals > 2.5,
                       "px": {"b365": [num(r.get("B365>2.5")), num(r.get("B365<2.5"))],
                              "avg": [first(r, "Avg>2.5"), first(r, "Avg<2.5")],
                              "max": [first(r, "Max>2.5"), first(r, "Max<2.5")]}}
    except (TypeError, ValueError):
        pass
    return m


def devig2(a, b):
    return [1 / a / (1 / a + 1 / b), 1 / b / (1 / a + 1 / b)] if a and b else None


def bets_for(m, market, sides, src, thr):
    out = []
    if market == "1x2":
        for k in sides:
            i = OUTS[k]
            o = m["px"][src][i]
            if o and m["fair"][i] - 1 / o >= thr and m["fair"][i] - 1 / o <= MAX_EDGE:
                out.append((m, o, m["fair"][i], m["res"] == k, m["close"][i] * o - 1 if m["close"] else None))
    elif "ou" in m:
        q = m["ou"]
        for k in sides:
            i = 0 if k == "over" else 1
            o = q["px"][src][i]
            if o and q["fair"][i] - 1 / o >= thr and q["fair"][i] - 1 / o <= MAX_EDGE:
                out.append((m, o, q["fair"][i], q["over"] == (k == "over"), q["close"][i] * o - 1 if q["close"] else None))
    return out


def kelly(bets):
    bank, peak, dd = 100.0, 100.0, 0.0
    for m, o, p, win, _ in sorted(bets, key=lambda b: b[0]["date"]):
        f = min(0.02, 0.25 * max(0.0, (p * o - 1) / (o - 1)))
        bank += bank * f * (o - 1 if win else -1)
        peak = max(peak, bank)
        dd = max(dd, 1 - bank / peak)
    return {"final": round(bank, 1), "maxdd": round(dd, 3)}


def stat(b):
    n = len(b)
    if not n:
        return {"n": 0}
    u = sum(o - 1 if w else -1 for _, o, _, w, _ in b)
    c = [x[4] for x in b if x[4] is not None]
    return {"n": n, "hit": sum(x[3] for x in b) / n, "exp": sum(x[2] for x in b) / n, "roi": u / n,
            "clv": sum(c) / len(c) if c else None}


def mine(matches, train, test):
    rules = []
    names = {"H": "local", "D": "empate", "A": "visitante", "any": "cualquiera", "over": "más de 2.5", "under": "menos de 2.5"}
    for market, sides_opts in (("1x2", ["H", "D", "A", "any"]), ("ou", ["over", "under", "any"])):
        for so in sides_opts:
            sides = ("H", "D", "A") if so == "any" and market == "1x2" else ("over", "under") if so == "any" else (so,)
            for src in ("b365", "avg", "max"):
                for thr in (0.02, 0.03, 0.05):
                    rules.append((f"{'1X2' if market == '1x2' else 'Goles'} · {names[so]} · {src.upper()} · ≥{int(thr * 100)}%", market, sides, src, thr))
    out = []
    for name, market, sides, src, thr in rules:
        b = [x for m in matches for x in bets_for(m, market, sides, src, thr)]
        per = {s: stat([x for x in b if x[0]["season"] == s]) for s in sorted({x[0]["season"] for x in b})}
        tr = [x for x in b if x[0]["season"] in train]
        te = [x for x in b if x[0]["season"] in test]
        st, se = stat(tr), stat(te)
        trs = [per[s] for s in train if s in per and per[s]["n"] >= 20]
        pos = sum(1 for x in trs if x["roi"] > 0)
        ok = (st["n"] >= 150 and st["roi"] > 0 and trs and pos >= max(1, round(len(trs) * 2 / 3)) and se["n"] >= 50
              and se["roi"] > 0 and (se.get("clv") or 0) > 0)
        out.append({"name": name, "src": src, "train": st, "test": se, "pos": pos, "of": len(trs), "pass": bool(ok),
                    "kelly_test": kelly(te) if te else None, "per": {s: round(v["roi"], 4) for s, v in per.items() if v["n"] >= 20}})
    out.sort(key=lambda r: (not r["pass"], -(r["test"].get("roi") or -9)))
    return out


def payload_train(done, test_s):
    return [s for s in done if s not in test_s]


def main():
    allr, seasons_ok, diags, mats = [], [], {}, []
    for s in SEASONS:
        got = 0
        diags[s] = {"rows": 0, "ps": 0, "mx": 0}
        for code, name in LEAGUES.items():
            rows = fetch(s, code)
            mats += [x for x in (match_info(r, s, name) for r in rows) if x]
            sg = signals(rows, s, name, diags[s])
            allr += sg
            got += len(rows)
        if got:
            seasons_ok.append(s)
    if not allr:
        sys.exit("No data downloaded.")
    done = [s for s in seasons_ok if s != SEASONS[-1]]  # the running season is incomplete
    test_s = set(done[-TEST_SEASONS:])
    train = [r for r in allr if r["season"] in done and r["season"] not in test_s]
    test = [r for r in allr if r["season"] in test_s]
    by_season = {s: {**agg([r for r in allr if r["season"] == s]), **diags[s]} for s in seasons_ok}
    os.makedirs(OUT, exist_ok=True)
    payload = {"generated": NOW.isoformat(), "min_edge": MIN_EDGE, "max_edge": MAX_EDGE, "seasons": seasons_ok,
               "train_seasons": [s for s in done if s not in test_s], "test_seasons": sorted(test_s),
               "all": agg(allr), "train": {"total": agg(train), "cuts": cuts(train)},
               "test": {"total": agg(test), "cuts": cuts(test)}, "by_season": by_season,
               "patterns": mine(mats, set(payload_train(done, test_s)), test_s)}
    with open(os.path.join(OUT, "backtest.json"), "w") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Backtest: {len(allr)} signals over seasons {seasons_ok}")


if __name__ == "__main__":
    main()
