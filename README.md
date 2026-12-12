# odds-lens
## Props NBA: señales y jugadores calientes

`props_scan.py` busca valor en props de jugadores (puntos, rebotes, asistencias...) y detecta jugadores calientes o fríos.

- **Jugador caliente / frío:** promedio de los últimos 5 vs su temporada, en desviaciones estándar (z ≥ 1.5 = 🔥, z ≤ -1.5 = 🧊), más cambio de minutos y tiros.
- **Señal en un prop:** proyección (media reciente ponderada + producción por minuto × minutos recientes) → probabilidad de pasar la línea → se compara con la cuota sin vig. Solo se publica si el valor esperado es > 2% y hay al menos una razón clara (hit rate L10, promedio L5 vs línea, minutos, racha, línea desfasada vs otras casas, movimiento de línea).
- Escribe `data/props/signals.json` (para la página) y `data/props/signals_log.json` (cada señal con su resultado real, para el backtest). `python props_scan.py report` da hit rate y ROI a stake plano.

```
python props_scan.py demo        # sin claves
python props_scan.py run         # necesita ODDS_API_KEY y BDL_API_KEY
python props_scan.py settle      # cierra señales de días pasados
python props_scan.py report
```

Para activarlo en GitHub Actions: secreto `BDL_API_KEY` (balldontlie.io, plan NBA de pago para stats) y variable `PROPS_ENABLED=true`. Coste en The Odds API: mercados × regiones créditos por partido (1 mercado, 1 región, 8 partidos ≈ 8 créditos por día).
