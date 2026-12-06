#!/usr/bin/env python3
"""Pattern finder on football results (no bookmaker needed): 20 seasons, 5 top leagues, free data from football-data.co.uk.

Every pattern is "when X happens, how often does Y happen compared with what is normal for that league, season and
venue?". Each one gets a 95% margin of error, a multiple-testing correction (Benjamini-Hochberg), a consistency check
across seasons, and an out-of-sample check: found in the older half of the seasons, confirmed in the newer half.
Pinnacle prices (when present) are used only to ask "did the market already know this?".

  python patterns_football.py     env: OUT_DIR=data/football  YEARS=20
Information only. Not betting advice.
"""
import csv, io, json, math, os, sys, urllib.request
from collections import defaultdict
from datetime import datetime, timezone

OUT = os.environ.get("OUT_DIR", "data/football")
YEARS = int(os.environ.get("YEARS", "20"))
LEAGUES = {"E0": "Premier League", "SP1": "La Liga", "I1": "Serie A", "D1": "Bundesliga", "F1": "Ligue 1"}
NOW = datetime.now(timezone.utc)
START = NOW.year if NOW.month >= 8 else NOW.year - 1
SEASONS = [f"{y % 100:02d}{(y + 1) % 100:02d}" for y in range(START - YEARS, START)]  # completed seasons only
OUTCOMES = {"win": "gana", "notlose": "no pierde", "over25": "+2.5 goles", "btts": "ambos marcan", "scored": "marca",
            "cs": "portería a cero"}


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def integer(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


def pdate(x):
    for f in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime((x or "").strip(), f)
        except ValueError:
            pass
    return None


def fetch(season, code):
    url = f"https://www.football-data.co.uk/mmz4281/{season}/{code}.csv"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "odds-lens-patterns/1.0"})
        with urllib.request.urlopen(req, timeout=40) as r:
            return list(csv.DictReader(io.StringIO(r.read().decode("latin-1"))))
    except Exception as e:
        print(f"  skip {season} {code}: {e}", file=sys.stderr)
        return []


def devig(*o):
    if not all(x and x > 1 for x in o):
        return None
    t = sum(1 / x for x in o)
    return [1 / x / t for x in o]


def load():
    ms = []
    for s in SEASONS:
        for code, name in LEAGUES.items():
            for r in fetch(s, code):
                d, hg, ag = pdate(r.get("Date")), integer(r.get("FTHG")), integer(r.get("FTAG"))
                if not d or hg is None or ag is None or not r.get("HomeTeam"):
                    continue
                f = devig(num(r.get("PSH")), num(r.get("PSD")), num(r.get("PSA")))
                ou = devig(num(r.get("P>2.5")), num(r.get("P<2.5")))
                ms.append({"s": s, "lg": name, "d": d, "h": r["HomeTeam"], "a": r["AwayTeam"], "hg": hg, "ag": ag,
                           "hth": integer(r.get("HTHG")), "hta": integer(r.get("HTAG")), "hs": integer(r.get("HS")),
                           "as": integer(r.get("AS")), "hr": integer(r.get("HR")), "ar": integer(r.get("AR")),
                           "pw": (f[0], f[2]) if f else None, "po": ou[0] if ou else None})
    ms.sort(key=lambda m: m["d"])
    return ms


def instances(ms):
    """One row per team per match (venue H/A) with features known BEFORE the match, plus one match-level row."""
    hist = defaultdict(list)  # (season, league, team) -> list of dicts
    total = defaultdict(int)
    for m in ms:
        total[(m["s"], m["lg"], m["h"])] += 1
        total[(m["s"], m["lg"], m["a"])] += 1
    rows = []
    for m in ms:
        sides = (("H", m["h"], m["hg"], m["ag"], m["hs"], m["as"], m["hr"], m["pw"][0] if m["pw"] else None),
                 ("A", m["a"], m["ag"], m["hg"], m["as"], m["hs"], m["ar"], m["pw"][1] if m["pw"] else None))
        feats = {}
        for v, t, gf, ga, sf, sa, red, pwin in sides:
            h = hist[(m["s"], m["lg"], t)]
            f = {}
            if h:
                p = h[-1]
                f["prev_win"] = p["res"] == "W"
                f["prev_draw"] = p["res"] == "D"
                f["prev_loss"] = p["res"] == "L"
                f["prev_bigwin"] = p["gf"] - p["ga"] >= 3
                f["prev_bigloss"] = p["ga"] - p["gf"] >= 3
                f["prev_cs"] = p["ga"] == 0
                f["prev_blank"] = p["gf"] == 0
                f["prev_over25"] = p["gf"] + p["ga"] >= 3
                f["prev_red"] = bool(p["red"])
                if p["sf"] is not None and p["sa"] is not None:
                    f["prev_lost_outshooting"] = p["res"] == "L" and p["sf"] - p["sa"] >= 5
                    f["prev_won_outshot"] = p["res"] == "W" and p["sa"] - p["sf"] >= 5
                f["rest_short"] = (m["d"] - p["d"]).days <= 3
                f["rest_long"] = (m["d"] - p["d"]).days >= 8
                f["first5"] = len(h) < 5
                f["last5"] = total[(m["s"], m["lg"], t)] - len(h) <= 5
                if len(h) >= 3:
                    l3 = [x["res"] for x in h[-3:]]
                    f["streak_3w"] = l3 == ["W"] * 3
                    f["streak_3l"] = l3 == ["L"] * 3
                    f["winless_3"] = "W" not in l3
                if len(h) >= 5:
                    f["unbeaten_5"] = "L" not in [x["res"] for x in h[-5:]]
            feats[v] = f
        for v, t, gf, ga, sf, sa, red, pwin in sides:
            of = feats["A" if v == "H" else "H"]
            f = dict(feats[v])
            for k in ("prev_bigloss", "prev_bigwin", "rest_short"):
                if k in of:
                    f["opp_" + k] = of[k]
            out = {"win": gf > ga, "notlose": gf >= ga, "over25": gf + ga >= 3, "btts": gf > 0 and ga > 0,
                   "scored": gf > 0, "cs": ga == 0}
            mk = {"win": pwin, "over25": m["po"]}
            rows.append({"s": m["s"], "lg": m["lg"], "v": v, "f": f, "o": out, "mk": mk})
        res = "W" if m["hg"] > m["ag"] else "D" if m["hg"] == m["ag"] else "L"
        for v, t, gf, ga, sf, sa, red, _ in sides:
            hist[(m["s"], m["lg"], t)].append({"d": m["d"], "gf": gf, "ga": ga, "sf": sf, "sa": sa, "red": red,
                                                "res": "W" if gf > ga else "D" if gf == ga else "L"})
        f = {f"mes_{m['d'].month:02d}": True, f"dia_{m['d'].weekday()}": True}
        out = {"over25": m["hg"] + m["ag"] >= 3, "btts": m["hg"] > 0 and m["ag"] > 0, "draw": res == "D", "homewin": res == "W"}
        rows.append({"s": m["s"], "lg": m["lg"], "v": "M", "f": f, "o": out, "mk": {}})
    return rows


def pval(z):
    return math.erfc(abs(z) / math.sqrt(2))


def test(rows, base, cond, outcome, v):
    """rows matching condition -> n, observed rate, expected rate from baselines, lift, z."""
    sel = [r for r in rows if r["v"] == v and r["f"].get(cond)]
    n = len(sel)
    if n < 50:
        return None
    obs = sum(r["o"][outcome] for r in sel)
    ps = [base[(r["s"], r["lg"], v, outcome)] for r in sel]
    exp, var = sum(ps), sum(p * (1 - p) for p in ps)
    if var <= 0:
        return None
    se = math.sqrt(var) / n
    return {"n": n, "obs": obs / n, "exp": exp / n, "lift": (obs - exp) / n, "se": se, "z": (obs - exp) / math.sqrt(var)}


def bh(ps):
    idx = sorted(range(len(ps)), key=lambda i: ps[i])
    q, prev = [0.0] * len(ps), 1.0
    for rank in range(len(idx), 0, -1):
        i = idx[rank - 1]
        prev = min(prev, ps[i] * len(ps) / rank)
        q[i] = prev
    return q


def analyse(rows, seasons):
    base_n, base_s = defaultdict(int), defaultdict(int)
    for r in rows:
        for o, val in r["o"].items():
            base_n[(r["s"], r["lg"], r["v"], o)] += 1
            base_s[(r["s"], r["lg"], r["v"], o)] += val
    base = {k: base_s[k] / base_n[k] for k in base_n}
    half = len(seasons) // 2
    old, new = set(seasons[:half]), set(seasons[half:])
    by_key = defaultdict(list)
    for r in rows:
        for c, on in r["f"].items():
            if on:
                by_key[(c, r["v"])].append(r)
    res = []
    for (c, v), rs in by_key.items():
        for o in (("win", "notlose", "over25", "btts", "scored", "cs") if v != "M" else ("over25", "btts", "draw", "homewin")):
            full = test(rs, base, c, o, v)
            if not full:
                continue
            ps = [r for r in rs if r["s"] in old]
            ns = [r for r in rs if r["s"] in new]
            a, b = test(ps, base, c, o, v), test(ns, base, c, o, v)
            per = {}
            for s in seasons:
                t = test([r for r in rs if r["s"] == s], base, c, o, v) if False else None
            # per-season lift (needs >= 30 cases)
            for s in seasons:
                sub = [r for r in rs if r["s"] == s]
                if len(sub) >= 30:
                    obs = sum(r["o"][o] for r in sub)
                    exp = sum(base[(r["s"], r["lg"], v, o)] for r in sub)
                    per[s] = (obs - exp) / len(sub)
            same = sum(1 for x in per.values() if x * full["lift"] > 0) / len(per) if per else 0
            # did the market already know it? (only where Pinnacle prices exist)
            mk = [(r["o"][o], r["mk"].get(o)) for r in rs if r["mk"].get(o) is not None] if o in ("win", "over25") else []
            mkt = None
            if len(mk) >= 100:
                mo, me = sum(x[0] for x in mk), sum(x[1] for x in mk)
                var = sum(x[1] * (1 - x[1]) for x in mk)
                mkt = {"n": len(mk), "lift": (mo - me) / len(mk), "z": (mo - me) / math.sqrt(var)}
            res.append({"cond": c, "venue": v, "out": o, **full, "p": pval(full["z"]), "old": a, "new": b,
                        "same_sign": same, "seasons": len(per), "mkt": mkt})
    q = bh([r["p"] for r in res])
    for r, qq in zip(res, q):
        r["q"] = qq
        a, b = r["old"], r["new"]
        r["consistent"] = bool(a and b and qq < 0.05 and abs(r["lift"]) >= 0.01 and abs(a["z"]) > 1.96 and abs(b["z"]) > 1.96
                               and a["lift"] * b["lift"] > 0 and r["same_sign"] >= 0.7 and r["seasons"] >= 5)
    res.sort(key=lambda r: (not r["consistent"], r["q"]))
    return res


def halftime(ms, seasons):
    """Final outcome and second-half goals given the halftime score, per state, with 95% margin and per-season range."""
    states = {"local gana por 1": lambda h, a: h - a == 1, "local gana por 2+": lambda h, a: h - a >= 2,
              "empate 0-0": lambda h, a: h == 0 and a == 0, "empate con goles": lambda h, a: h == a and h > 0,
              "visitante gana por 1": lambda h, a: a - h == 1, "visitante gana por 2+": lambda h, a: a - h >= 2}
    out = []
    for name, fn in states.items():
        sel = [m for m in ms if m["hth"] is not None and m["hta"] is not None and fn(m["hth"], m["hta"])]
        if len(sel) < 100:
            continue
        n = len(sel)
        row = {"state": name, "n": n}
        for k, f in (("home", lambda m: m["hg"] > m["ag"]), ("draw", lambda m: m["hg"] == m["ag"]), ("away", lambda m: m["hg"] < m["ag"]),
                     ("g2h2", lambda m: (m["hg"] - m["hth"]) + (m["ag"] - m["hta"]) >= 2)):
            p = sum(f(m) for m in sel) / n
            per = []
            for s in seasons:
                sub = [m for m in sel if m["s"] == s]
                if len(sub) >= 30:
                    per.append(sum(f(m) for m in sub) / len(sub))
            row[k] = {"p": p, "moe": 1.96 * math.sqrt(p * (1 - p) / n), "min": min(per) if per else None, "max": max(per) if per else None}
        row["g2h_avg"] = sum((m["hg"] - m["hth"]) + (m["ag"] - m["hta"]) for m in sel) / n
        out.append(row)
    return out


def trends(ms, seasons):
    out = {}
    for lg in LEAGUES.values():
        out[lg] = []
        for s in seasons:
            sub = [m for m in ms if m["s"] == s and m["lg"] == lg]
            if sub:
                n = len(sub)
                out[lg].append({"s": s, "n": n, "home": sum(m["hg"] > m["ag"] for m in sub) / n, "draw": sum(m["hg"] == m["ag"] for m in sub) / n,
                                "goals": sum(m["hg"] + m["ag"] for m in sub) / n, "over25": sum(m["hg"] + m["ag"] >= 3 for m in sub) / n})
    return out


def main():
    ms = load()
    if not ms:
        sys.exit("No data downloaded.")
    seasons = sorted({m["s"] for m in ms})
    rows = instances(ms)
    res = analyse(rows, seasons)
    os.makedirs(OUT, exist_ok=True)
    payload = {"generated": NOW.isoformat(), "seasons": seasons, "matches": len(ms), "tests": len(res),
               "consistent": sum(r["consistent"] for r in res), "patterns": res[:160], "halftime": halftime(ms, seasons),
               "trends": trends(ms, seasons), "labels": OUTCOMES}
    with open(os.path.join(OUT, "patterns.json"), "w") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(ms)} matches, {len(res)} tests, {payload['consistent']} consistent")


if __name__ == "__main__":
    main()
