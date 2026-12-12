"""Motor de señales para props diarios y jugadores calientes.

No depende de ninguna API: recibe game logs y líneas ya normalizados
(ver fuentes.py) y devuelve señales puntuadas. Solo usa la librería estándar.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from statistics import mean, median, pstdev

# Stat del prop -> cómo calcularla desde una fila de game log.
MERCADOS = {
    "pts": lambda g: g["pts"],
    "reb": lambda g: g["reb"],
    "ast": lambda g: g["ast"],
    "fg3m": lambda g: g["fg3m"],
    "pra": lambda g: g["pts"] + g["reb"] + g["ast"],
    "pr": lambda g: g["pts"] + g["reb"],
    "pa": lambda g: g["pts"] + g["ast"],
    "ra": lambda g: g["reb"] + g["ast"],
}


# --------------------------------------------------------------------------
# Utilidades de probabilidad y cuotas
# --------------------------------------------------------------------------
def cuota_a_prob(cuota: float) -> float:
    """Probabilidad implícita de una cuota decimal (con vig)."""
    return 1 / cuota


def sin_vig(p_over: float, p_under: float) -> tuple[float, float]:
    total = p_over + p_under
    return p_over / total, p_under / total


def ganancia_por_unidad(cuota: float) -> float:
    return cuota - 1


def cdf_normal(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def media_ponderada(valores: list[float], alpha: float = 0.25) -> float:
    """Media exponencial: los partidos recientes pesan más. valores[0] = más reciente."""
    pesos = [(1 - alpha) ** i for i in range(len(valores))]
    return sum(v * w for v, w in zip(valores, pesos)) / sum(pesos)


# --------------------------------------------------------------------------
# Estructuras
# --------------------------------------------------------------------------
@dataclass
class Linea:
    jugador: str
    mercado: str            # clave de MERCADOS
    linea: float
    cuota_over: float   # decimal
    cuota_under: float
    casa: str
    linea_apertura: float | None = None   # para movimiento de línea


@dataclass
class Senal:
    jugador: str
    mercado: str
    lado: str                 # "OVER" / "UNDER"
    linea: float
    casa: str
    cuota: float
    puntaje: float            # 0-100, para ordenar
    prob_modelo: float
    prob_casa: float          # sin vig
    valor_esperado: float     # EV por unidad apostada
    hit_l5: str
    hit_l10: str
    hit_l20: str
    media_l5: float
    media_temporada: float
    razones: list[str] = field(default_factory=list)

    def dict(self):
        return asdict(self)


# --------------------------------------------------------------------------
# Jugadores calientes (independiente de las líneas)
# --------------------------------------------------------------------------
def indice_caliente(logs: list[dict], mercado: str = "pts") -> dict:
    """Compara la forma reciente con su propia temporada.

    logs: lista de partidos, el más reciente primero. Cada partido trae
    min, pts, reb, ast, fg3m, fga.
    Devuelve z-score de producción, tendencia de minutos y de tiros.
    """
    f = MERCADOS[mercado]
    vals = [f(g) for g in logs]
    if len(vals) < 8:
        return {"z": 0.0, "estado": "pocos datos"}
    temporada, desv = mean(vals), pstdev(vals) or 1.0
    l5 = mean(vals[:5])
    z = (l5 - temporada) / (desv / math.sqrt(5))

    mins = [g["min"] for g in logs]
    fga = [g.get("fga", 0) for g in logs]
    delta_min = mean(mins[:3]) - mean(mins)
    delta_fga = mean(fga[:5]) - mean(fga)

    # Racha: partidos seguidos por encima de su media de temporada.
    racha = 0
    for v in vals:
        if v > temporada:
            racha += 1
        else:
            break

    if z >= 1.5:
        estado = "🔥 caliente"
    elif z <= -1.5:
        estado = "🧊 frío"
    else:
        estado = "normal"
    return {
        "z": round(z, 2), "estado": estado, "media_l5": round(l5, 1),
        "media_temporada": round(temporada, 1), "delta_minutos_l3": round(delta_min, 1),
        "delta_tiros_l5": round(delta_fga, 1), "racha_sobre_media": racha,
    }


# --------------------------------------------------------------------------
# Señales sobre una línea concreta
# --------------------------------------------------------------------------
def _hit(vals: list[float], linea: float, n: int, lado: str) -> tuple[int, int]:
    sub = vals[:n]
    if lado == "OVER":
        return sum(v > linea for v in sub), len(sub)
    return sum(v < linea for v in sub), len(sub)


def evaluar_linea(linea: Linea, logs: list[dict], todas_las_lineas: list[Linea] | None = None,
                  min_partidos: int = 8) -> list[Senal]:
    """Evalúa OVER y UNDER de una línea y devuelve las señales con valor."""
    if linea.mercado not in MERCADOS or len(logs) < min_partidos:
        return []
    f = MERCADOS[linea.mercado]
    vals = [f(g) for g in logs]
    temporada = mean(vals)
    desv = max(pstdev(vals), 1.0)

    # Proyección: media exponencial, ajustada por minutos recientes.
    proy = media_ponderada(vals)
    mins = [g["min"] for g in logs]
    min_recientes, min_temp = mean(mins[:3]), mean(mins)
    if min_temp > 0:
        # Por minuto de temporada * minutos esperados (mezcla 50/50 con la EWMA).
        por_min = temporada / min_temp
        proy = 0.5 * proy + 0.5 * por_min * min_recientes

    # Probabilidad del modelo (normal con corrección de continuidad).
    p_over_normal = 1 - cdf_normal((linea.linea - proy) / desv)
    # Probabilidad empírica (hit rate L20), encogida hacia 50% si hay pocos partidos.
    h, n = _hit(vals, linea.linea, 20, "OVER")
    p_over_emp = (h + 5) / (n + 10)
    p_over = 0.6 * p_over_normal + 0.4 * p_over_emp

    po, pu = sin_vig(cuota_a_prob(linea.cuota_over), cuota_a_prob(linea.cuota_under))
    caliente = indice_caliente(logs, linea.mercado)

    senales = []
    for lado, p_mod, p_casa, cuota in (
        ("OVER", p_over, po, linea.cuota_over),
        ("UNDER", 1 - p_over, pu, linea.cuota_under),
    ):
        ev = p_mod * ganancia_por_unidad(cuota) - (1 - p_mod)
        razones = []
        h5, n5 = _hit(vals, linea.linea, 5, lado)
        h10, n10 = _hit(vals, linea.linea, 10, lado)
        h20, n20 = _hit(vals, linea.linea, 20, lado)

        if n10 and h10 / n10 >= 0.7:
            razones.append(f"Cumplió {h10}/{n10} en los últimos 10")
        signo = 1 if lado == "OVER" else -1
        if signo * (mean(vals[:5]) - linea.linea) > 0.5 * desv:
            razones.append(f"Promedia {mean(vals[:5]):.1f} en L5 vs línea {linea.linea}")
        if signo * (min_recientes - min_temp) >= 3:
            razones.append(f"Minutos {'arriba' if signo > 0 else 'abajo'}: {min_recientes:.0f} en L3 vs {min_temp:.0f}")
        if (lado == "OVER" and caliente["z"] >= 1.5) or (lado == "UNDER" and caliente["z"] <= -1.5):
            razones.append(f"Jugador {caliente['estado']} (z={caliente['z']})")

        # Movimiento de línea: si la línea subió y aún vemos OVER, el mercado coincide.
        if linea.linea_apertura is not None and linea.linea_apertura != linea.linea:
            mov = linea.linea - linea.linea_apertura
            if (mov > 0 and lado == "OVER") or (mov < 0 and lado == "UNDER"):
                razones.append(f"La línea se movió a favor ({linea.linea_apertura} → {linea.linea})")

        # Comparación entre casas: ¿esta casa da la mejor línea?
        if todas_las_lineas:
            otras = [l.linea for l in todas_las_lineas
                     if l.jugador == linea.jugador and l.mercado == linea.mercado]
            if len(otras) >= 2:
                med = median(otras)
                if (lado == "OVER" and linea.linea <= med - 1) or (lado == "UNDER" and linea.linea >= med + 1):
                    razones.append(f"Línea desfasada en {linea.casa}: {linea.linea} vs consenso {med}")

        if ev <= 0.02 or not razones:
            continue
        # Puntaje 0-100: edge de probabilidad + nº de razones que coinciden.
        edge = p_mod - p_casa
        puntaje = min(100, max(0, 40 + 150 * edge + 5 * len(razones)))
        senales.append(Senal(
            jugador=linea.jugador, mercado=linea.mercado, lado=lado, linea=linea.linea,
            casa=linea.casa, cuota=cuota, puntaje=round(puntaje, 1),
            prob_modelo=round(p_mod, 3), prob_casa=round(p_casa, 3),
            valor_esperado=round(ev, 3), hit_l5=f"{h5}/{n5}", hit_l10=f"{h10}/{n10}",
            hit_l20=f"{h20}/{n20}", media_l5=round(mean(vals[:5]), 1),
            media_temporada=round(temporada, 1), razones=razones,
        ))
    return senales


def escanear(lineas: list[Linea], logs_por_jugador: dict[str, list[dict]],
             top: int = 25) -> list[Senal]:
    """Corre todas las líneas del día y devuelve las mejores señales."""
    out = []
    for l in lineas:
        logs = logs_por_jugador.get(l.jugador)
        if logs:
            out.extend(evaluar_linea(l, logs, lineas))
    # Si varias casas dan la misma señal, quedarse con la mejor cuota/EV.
    mejor = {}
    for s in out:
        k = (s.jugador, s.mercado, s.lado)
        if k not in mejor or s.valor_esperado > mejor[k].valor_esperado:
            mejor[k] = s
    return sorted(mejor.values(), key=lambda s: s.puntaje, reverse=True)[:top]


def jugadores_calientes(logs_por_jugador: dict[str, list[dict]], mercado: str = "pts",
                        top: int = 15) -> list[dict]:
    filas = [{"jugador": j, **indice_caliente(logs, mercado)} for j, logs in logs_por_jugador.items()]
    filas = [f for f in filas if f["estado"] != "pocos datos"]
    return sorted(filas, key=lambda f: f["z"], reverse=True)[:top]
