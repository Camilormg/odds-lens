"""Adaptadores de datos. Cada uno devuelve el formato que usa motor.py.

- The Odds API  (líneas de props por casa)   -> ODDS_API_KEY
- BallDontLie    (game logs de jugadores NBA) -> BDL_API_KEY
- demo           (datos sintéticos para probar sin claves)
"""
from __future__ import annotations

import json
import os
import random
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .motor import Linea

# Mercados de The Odds API -> claves internas
MAPA_ODDS = {
    "player_points": "pts",
    "player_rebounds": "reb",
    "player_assists": "ast",
    "player_threes": "fg3m",
    "player_points_rebounds_assists": "pra",
    "player_points_rebounds": "pr",
    "player_points_assists": "pa",
    "player_rebounds_assists": "ra",
}


_ULTIMA = {"t": 0.0}


def _get(url: str, headers: dict | None = None, rpm: int | None = None):
    if rpm:  # respetar el límite de peticiones por minuto
        espera = 60 / rpm - (time.time() - _ULTIMA["t"])
        if espera > 0:
            time.sleep(espera)
        _ULTIMA["t"] = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": "senales-props/0.1", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


# --------------------------------------------------------------------------
# The Odds API  https://the-odds-api.com
# Coste: (nº mercados) x (nº regiones) créditos por partido.
# --------------------------------------------------------------------------
def lineas_odds_api(mercados=("player_points", "player_rebounds", "player_assists"),
                    casas: str | None = None, deporte: str = "basketball_nba",
                    regiones: str = "us", max_eventos: int = 8, horas: int = 24) -> list[Linea]:
    """Solo partidos que empiezan en las próximas `horas`. El endpoint de eventos no gasta créditos."""
    key = os.environ["ODDS_API_KEY"]
    base = f"https://api.the-odds-api.com/v4/sports/{deporte}"
    ahora = datetime.now(timezone.utc)
    limite = ahora + timedelta(hours=horas)
    eventos = [e for e in _get(f"{base}/events?apiKey={key}")
               if ahora <= datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")) <= limite]
    lineas: list[Linea] = []
    for ev in eventos[:max_eventos]:
        q = {"apiKey": key, "regions": regiones, "markets": ",".join(mercados), "oddsFormat": "decimal"}
        if casas:
            q["bookmakers"] = casas
        data = _get(f"{base}/events/{ev['id']}/odds?{urllib.parse.urlencode(q)}")
        for casa in data.get("bookmakers", []):
            for m in casa.get("markets", []):
                interno = MAPA_ODDS.get(m["key"])
                if not interno:
                    continue
                pares: dict[tuple, dict] = {}
                for o in m["outcomes"]:
                    k = (o.get("description"), o.get("point"))
                    pares.setdefault(k, {})[o["name"].upper()] = o["price"]
                for (jugador, punto), precios in pares.items():
                    if jugador and punto is not None and "OVER" in precios and "UNDER" in precios:
                        lineas.append(Linea(jugador, interno, float(punto),
                                            precios["OVER"], precios["UNDER"], casa["key"]))
    return lineas


# --------------------------------------------------------------------------
# BallDontLie  https://www.balldontlie.io  (stats requieren plan de pago)
# --------------------------------------------------------------------------
def logs_balldontlie(nombres: list[str], temporada: int, n: int = 30) -> dict[str, list[dict]]:
    key = os.environ["BDL_API_KEY"]
    h = {"Authorization": key}
    rpm = int(os.environ.get("BDL_RPM", "55"))  # plan All-Star: 60/min; gratis: 5/min
    base = "https://api.balldontlie.io/v1"
    out = {}
    for nombre in nombres:
        res = _get(f"{base}/players?search={urllib.parse.quote(nombre.split()[-1])}&per_page=100", h, rpm)["data"]
        jug = next((p for p in res if f"{p['first_name']} {p['last_name']}".lower() == nombre.lower()), None)
        if not jug:
            continue
        stats = _get(f"{base}/stats?player_ids[]={jug['id']}&seasons[]={temporada}&per_page=100", h, rpm)["data"]
        filas = []
        for s in stats:
            try:
                minutos = float(str(s.get("min") or "0").split(":")[0])
            except ValueError:
                minutos = 0
            if minutos <= 0:
                continue  # no jugó
            filas.append({"fecha": s["game"]["date"][:10], "min": minutos, "pts": s["pts"],
                          "reb": s["reb"], "ast": s["ast"], "fg3m": s["fg3m"], "fga": s["fga"]})
        filas.sort(key=lambda g: g["fecha"], reverse=True)
        out[nombre] = filas[:n]
    return out


# --------------------------------------------------------------------------
# Demo sin claves
# --------------------------------------------------------------------------
def demo(seed: int = 7):
    rnd = random.Random(seed)
    perfiles = {  # nombre: (pts, reb, ast, min, tendencia reciente)
        "Jugador A": (27, 6, 5, 35, +6),    # caliente
        "Jugador B": (22, 10, 3, 33, 0),
        "Jugador C": (18, 4, 8, 32, -5),    # frío
        "Jugador D": (14, 5, 3, 24, +4),    # le subieron los minutos
        "Jugador E": (25, 7, 7, 36, 0),
        "Jugador F": (11, 12, 2, 28, +2),
    }
    logs, lineas = {}, []
    for nombre, (p, r, a, m, t) in perfiles.items():
        filas = []
        for i in range(25):
            boost = t if i < 5 else 0
            extra_min = 6 if (nombre == "Jugador D" and i < 4) else 0
            mins = max(10, rnd.gauss(m + extra_min, 3))
            esc = mins / m
            filas.append({"fecha": f"g{i}", "min": round(mins, 1),
                          "pts": max(0, round(rnd.gauss(p + boost, 5) * esc)),
                          "reb": max(0, round(rnd.gauss(r, 2.5) * esc)),
                          "ast": max(0, round(rnd.gauss(a, 2) * esc)),
                          "fg3m": max(0, round(rnd.gauss(2.5, 1.3))),
                          "fga": max(0, round(rnd.gauss(p * 0.8 + boost * 0.6, 3)))})
        logs[nombre] = filas
        # Las casas ponen la línea cerca de la media de temporada (algo atrasadas).
        for casa, ajuste in (("casa1", 0), ("casa2", 0.5), ("casa3", -1.0 if nombre == "Jugador A" else 0)):
            lineas.append(Linea(nombre, "pts", p + 0.5 + ajuste, 1.91, 1.91, casa, linea_apertura=p + 0.5))
            lineas.append(Linea(nombre, "reb", r + 0.5, 1.87, 1.95, casa))
            lineas.append(Linea(nombre, "ast", a + 0.5, 1.91, 1.91, casa))
    return lineas, logs
