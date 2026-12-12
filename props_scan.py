#!/usr/bin/env python3
"""Props scan: señales en props diarios de jugadores y jugadores calientes (NBA).

  python props_scan.py demo      # prueba sin claves, datos sintéticos
  python props_scan.py run       # líneas de hoy + game logs -> data/props/signals.json y log
  python props_scan.py settle    # cierra señales de días pasados con el resultado real
  python props_scan.py report    # hit rate y resultado a stake plano de las señales cerradas

Env: ODDS_API_KEY (líneas)  BDL_API_KEY (game logs, balldontlie.io)
     PROPS_MARKETS=player_points  PROPS_REGIONS=us  PROPS_MAX_EVENTS=8  SEASON=2025  OUT_DIR=data/props

Coste en The Odds API: mercados x regiones créditos POR PARTIDO. Con 1 mercado, 1 región y 8 partidos
son ~8 créditos por corrida. Ojo: el plan gratis (500/mes) ya lo usan casi entero odds_board y odds_agent.
Información y análisis, no es consejo de apuestas.
"""
import json
import os
import sys
from dataclasses import asdict
from datetime import datetime, timezone

from props import fuentes
from props.motor import MERCADOS, escanear, jugadores_calientes

OUT = os.environ.get("OUT_DIR", "data/props")
SEASON = int(os.environ.get("SEASON", "2025"))
MARKETS = tuple(m.strip() for m in os.environ.get("PROPS_MARKETS", "player_points").split(",") if m.strip())
REGIONS = os.environ.get("PROPS_REGIONS", "us")
MAX_EVENTS = int(os.environ.get("PROPS_MAX_EVENTS", "8"))
NOW = datetime.now(timezone.utc)
NOMBRES = {"pts": "Puntos", "reb": "Rebotes", "ast": "Asistencias", "fg3m": "Triples",
           "pra": "P+R+A", "pr": "P+R", "pa": "P+A", "ra": "R+A"}


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def publicar(lineas, logs):
    senales = escanear(lineas, logs, top=30)
    calientes = jugadores_calientes(logs, top=20)
    hoy = NOW.date().isoformat()
    _save(f"{OUT}/signals.json", {
        "generated": NOW.isoformat(),
        "aviso": "Información y análisis, no es una recomendación. Ninguna probabilidad es garantía. Solo mayores de 18.",
        "calientes": calientes,
        "senales": [{**asdict(s), "mercado_nombre": NOMBRES.get(s.mercado, s.mercado)} for s in senales],
    })
    # Log para backtest: una entrada por (día, jugador, mercado, lado).
    log = _load(f"{OUT}/signals_log.json", [])
    vistos = {(r["fecha"], r["jugador"], r["mercado"], r["lado"]) for r in log}
    for s in senales:
        k = (hoy, s.jugador, s.mercado, s.lado)
        if k not in vistos:
            log.append({"fecha": hoy, "jugador": s.jugador, "mercado": s.mercado, "lado": s.lado,
                        "linea": s.linea, "cuota": s.cuota, "casa": s.casa, "puntaje": s.puntaje,
                        "prob_modelo": s.prob_modelo, "resultado": None, "valor_real": None})
    _save(f"{OUT}/signals_log.json", log)
    return senales, calientes


def imprimir(senales, calientes):
    print("\n=== JUGADORES CALIENTES / FRÍOS ===")
    for c in calientes:
        print(f"{c['estado']:12} {c['jugador']:22} z={c['z']:+.1f}  L5 {c['media_l5']} vs temp {c['media_temporada']}")
    print("\n=== SEÑALES DEL DÍA ===")
    for s in senales:
        print(f"[{s.puntaje:5.1f}] {s.jugador} {s.lado} {s.linea} {NOMBRES.get(s.mercado)} ({s.casa} {s.cuota:.2f})  "
              f"modelo {s.prob_modelo:.0%} vs casa {s.prob_casa:.0%}  EV {s.valor_esperado:+.1%}  L10 {s.hit_l10}")
        for r in s.razones:
            print(f"         · {r}")


def settle():
    """Busca el valor real de cada señal abierta de días anteriores (BallDontLie)."""
    log = _load(f"{OUT}/signals_log.json", [])
    abiertas = [r for r in log if r["resultado"] is None and r["fecha"] < NOW.date().isoformat()]
    if not abiertas:
        print("Nada que cerrar.")
        return
    logs = fuentes.logs_balldontlie(sorted({r["jugador"] for r in abiertas}), SEASON, n=10)
    for r in abiertas:
        # El partido de la señal es el primero en o después de la fecha de la señal (fechas en hora US).
        partido = next((g for g in reversed(logs.get(r["jugador"], [])) if g["fecha"] >= r["fecha"]), None)
        if not partido:
            continue
        v = MERCADOS[r["mercado"]](partido)
        r["valor_real"] = v
        if v == r["linea"]:
            r["resultado"] = "push"
        else:
            r["resultado"] = "gana" if (v > r["linea"]) == (r["lado"] == "OVER") else "pierde"
    _save(f"{OUT}/signals_log.json", log)
    print(f"Cerradas {sum(r['resultado'] is not None for r in abiertas)} de {len(abiertas)}.")


def report():
    log = [r for r in _load(f"{OUT}/signals_log.json", []) if r["resultado"] in ("gana", "pierde")]
    if not log:
        print("Aún no hay señales cerradas.")
        return
    for nombre, filtro in (("Todas", lambda r: True), ("Puntaje >= 70", lambda r: r["puntaje"] >= 70)):
        sub = [r for r in log if filtro(r)]
        if not sub:
            continue
        g = sum(r["resultado"] == "gana" for r in sub)
        unidades = sum((r["cuota"] - 1) if r["resultado"] == "gana" else -1 for r in sub)
        print(f"{nombre:14} {g}/{len(sub)} ({g / len(sub):.0%})  stake plano: {unidades:+.2f} u  ROI {unidades / len(sub):+.1%}")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "demo":
        lineas, logs = fuentes.demo()
        imprimir(escanear(lineas, logs, top=15), jugadores_calientes(logs))
    elif cmd == "run":
        if not os.environ.get("ODDS_API_KEY") or not os.environ.get("BDL_API_KEY"):
            sys.exit("Faltan ODDS_API_KEY y/o BDL_API_KEY.")
        lineas = fuentes.lineas_odds_api(MARKETS, regiones=REGIONS, max_eventos=MAX_EVENTS)
        logs = fuentes.logs_balldontlie(sorted({l.jugador for l in lineas}), SEASON)
        imprimir(*publicar(lineas, logs))
    elif cmd == "settle":
        settle()
    elif cmd == "report":
        report()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
