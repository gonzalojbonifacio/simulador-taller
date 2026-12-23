"""El "taller virtual": hace de realidad y deja sus registros en una base SQL.

Corre la situación actual con la fatiga oculta activada y ensucia los datos
como pasaría al capturarlos a mano. El análisis solo puede ver la base.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import numpy as np

import motor as m

AQUI = Path(__file__).parent


def cronometrar(taller: m.Taller, i: int, n: int, rng, prob_error: float) -> np.ndarray:
    """n observaciones de una unidad en la estación i, a horas al azar del turno."""
    e = taller.estaciones[i]
    x = m.muestrear(rng, e.media, e.cv, n, taller.distribucion_tiempos)
    hora = rng.uniform(0, taller.minutos_por_dia, n)
    x = np.where(hora >= taller.fatiga_desde, x * taller.fatiga_factor, x)
    return np.where(rng.random(n) < prob_error, x * 10, x).round(3)


def observaciones_necesarias(piloto: np.ndarray, error: float, z: float = 1.96) -> int:
    """n = (z·s / (e·x̄))², sin contar los errores evidentes de captura."""
    x = quitar_atipicos(piloto)
    return int(np.ceil((z * x.std(ddof=1) / (error * x.mean())) ** 2))


def quitar_atipicos(x: np.ndarray, k: float = 4.0) -> np.ndarray:
    """Descarta lo que está a más de k desviaciones robustas, en escala logarítmica.

    Con k = 4 se pierde 1 dato bueno de cada 16 000. Con k = 6 se colaban puntos
    decimales mal puestos en Ensamble y el modelo erraba 28 % en la validación.
    """
    y = np.log(x)
    centro = np.median(y)
    escala = 1.4826 * np.median(np.abs(y - centro))
    return x[np.abs(y - centro) <= k * max(escala, 1e-9)]


def crear_base(supuestos: dict, ruta: Path) -> dict:
    """Simula la medición y la guarda. Devuelve un resumen de lo registrado."""
    med = supuestos["medicion"]
    real = m.crear_taller(supuestos, con_realidad_oculta=True)
    actual = m.crear_escenarios(supuestos)["actual"]
    pedidos = m.generar_demanda(real, med["dias"], med["semilla"])
    sim = m.Simulacion(real, actual, pedidos, med["semilla"], med["dias"], registrar=True).correr()
    rng = np.random.default_rng([med["semilla"], 7])

    ruta.unlink(missing_ok=True)          # la base se regenera completa en cada corrida
    con = sqlite3.connect(ruta)
    try:
        con.executescript((AQUI / "sql" / "esquema.sql").read_text(encoding="utf-8"))
        con.execute("INSERT INTO turno VALUES (?, ?)", (real.minutos_por_dia, real.promesa_dias))
        con.executemany("INSERT INTO estacion VALUES (?, ?)",
                        [(i + 1, e.nombre) for i, e in enumerate(real.estaciones)])
        con.executemany("INSERT INTO pedido VALUES (?, ?, ?, ?, ?, ?)",
                        [(p.id, p.familia, p.unidades, p.llegada, p.liberacion, p.fin)
                         for p in sim.pedidos])
        falta = rng.random(len(sim.operaciones)) < med["prob_fin_faltante"]
        en_proceso = [op[7] > sim.hasta for op in sim.operaciones]
        con.executemany("INSERT INTO operacion VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        [(op[0], op[1], op[2] + 1, *op[3:7], None if f or a else op[7])
                         for op, f, a in zip(sim.operaciones, falta, en_proceso)])
        con.executemany("INSERT INTO paro VALUES (?, ?, ?, ?)",
                        [(k + 1, i + 1, t, d) for k, (i, t, d) in enumerate(sim.paros)])

        cronometradas = {}
        for i, e in enumerate(real.estaciones):
            x = cronometrar(real, i, med["piloto"], rng, med["prob_error_captura"])
            n = observaciones_necesarias(x, med["error_tiempos"])
            if n > len(x):
                extra = cronometrar(real, i, n - len(x), rng, med["prob_error_captura"])
                x = np.concatenate([x, extra])
            cronometradas[e.nombre] = len(x)
            con.executemany("INSERT INTO estudio_tiempos VALUES (?, ?, ?)",
                            [(i + 1, k + 1, float(v)) for k, v in enumerate(x)])
        con.commit()
    finally:
        con.close()
    return {"pedidos": len(sim.pedidos), "operaciones": len(sim.operaciones),
            "paros": len(sim.paros), "cronometradas": cronometradas}


def exportar_csv(ruta_base: Path, carpeta: Path) -> list[str]:
    """Una hoja CSV por tabla, lista para Tableau, Minitab o Excel."""
    carpeta.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(ruta_base)
    try:
        tablas = [f[0] for f in con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        for tabla in tablas:
            cur = con.execute(f"SELECT * FROM {tabla}")
            with open(carpeta / f"{tabla}.csv", "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow([c[0] for c in cur.description])
                w.writerows(cur)
        return tablas
    finally:
        con.close()
