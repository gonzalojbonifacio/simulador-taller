"""De los registros al modelo: consulta la base, estima parámetros y valida.

Nada de este archivo lee los tiempos de supuestos.toml: todo se estima desde la
base, igual que en un taller de verdad.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import replace
from pathlib import Path

import numpy as np
from scipy import stats

import motor as m
from datos import quitar_atipicos

AQUI = Path(__file__).parent


def leer_consultas(ruta: Path = AQUI / "sql" / "consultas.sql") -> dict[str, str]:
    partes = re.split(r"^-- nombre:\s*(\w+)\s*$", ruta.read_text(encoding="utf-8"), flags=re.M)
    return dict(zip(partes[1::2], (p.strip() for p in partes[2::2])))


def consultar(con: sqlite3.Connection, sql: str) -> list[dict]:
    cur = con.execute(sql)
    columnas = [c[0] for c in cur.description]
    return [dict(zip(columnas, fila)) for fila in cur]


# --------------------------------------------------------------------------
# Estimación
# --------------------------------------------------------------------------
def comparar_distribuciones(x: np.ndarray) -> dict[str, float]:
    """AIC de tres candidatas. Menor es mejor; menos de 2 puntos es empate."""
    s, _, esc = stats.lognorm.fit(x, floc=0)
    a, _, b = stats.gamma.fit(x, floc=0)
    return {
        "lognormal": 4 - 2 * stats.lognorm.logpdf(x, s, 0, esc).sum(),
        "gamma": 4 - 2 * stats.gamma.logpdf(x, a, 0, b).sum(),
        "normal": 4 - 2 * stats.norm.logpdf(x, x.mean(), x.std()).sum(),
    }


def estimar_taller(con: sqlite3.Connection, supuestos: dict) -> tuple[m.Taller, dict]:
    """Construye el modelo con los datos de los días de ajuste."""
    t, med = supuestos["taller"], supuestos["medicion"]
    corte = med["dias_ajuste"] * t["minutos_por_dia"]
    planos = {e["nombre"]: e for e in supuestos["estacion"]}   # solo las coordenadas

    estaciones, aic, atipicos, limpios = [], {"lognormal": 0.0, "gamma": 0.0, "normal": 0.0}, 0, {}
    for id_, nombre in con.execute("SELECT id, nombre FROM estacion ORDER BY id").fetchall():
        crudo = np.array([f[0] for f in con.execute(
            "SELECT minutos FROM estudio_tiempos WHERE estacion_id = ?", (id_,))])
        x = quitar_atipicos(crudo)
        atipicos += len(crudo) - len(x)
        limpios[nombre] = x
        for k, v in comparar_distribuciones(x).items():
            aic[k] += v
        prep = con.execute("SELECT AVG(preparacion) FROM operacion "
                           "WHERE estacion_id = ? AND preparacion > 0 AND inicio < ?",
                           (id_, corte)).fetchone()[0]
        n_paros, mttr = con.execute("SELECT COUNT(*), AVG(minutos) FROM paro "
                                    "WHERE estacion_id = ? AND inicio < ?", (id_, corte)).fetchone()
        unidades = con.execute("SELECT SUM(unidades) FROM operacion "
                               "WHERE estacion_id = ? AND inicio < ?", (id_, corte)).fetchone()[0]
        estaciones.append(m.Estacion(
            nombre=nombre, media=float(x.mean()), cv=float(x.std(ddof=1) / x.mean()),
            preparacion=prep or 0.0,
            mtbf=unidades * float(x.mean()) / n_paros if n_paros else 0.0,
            mttr=mttr or 0.0,
            actual=tuple(planos[nombre]["actual"]), propuesta=tuple(planos[nombre]["propuesta"])))

    # La demanda usa todos los días: la validación recibe los pedidos reales, no estos parámetros.
    pedidos = con.execute("SELECT familia, unidades, llegada FROM pedido ORDER BY llegada").fetchall()
    familias, veces = np.unique([p[0] for p in pedidos], return_counts=True)
    tamanos, repeticiones = np.unique([p[1] for p in pedidos], return_counts=True)
    entre = np.diff([p[2] for p in pedidos])
    unidades = sum(p[1] for p in pedidos)

    modelo = m.Taller(
        nombre="Modelo estimado", estaciones=tuple(estaciones),
        familias={str(f): float(v / veces.sum()) for f, v in zip(familias, veces)},
        tamanos=tuple(int(x) for x in tamanos),
        prob_tamanos=tuple(float(x) for x in repeticiones / repeticiones.sum()),
        demanda_por_dia=unidades / med["dias"],
        minutos_por_dia=t["minutos_por_dia"], promesa_dias=t["promesa_dias"],
        cv_llegadas=float(entre.std(ddof=1) / entre.mean()),
        distribucion_tiempos=min(("lognormal", "gamma"), key=aic.get),
        velocidad=t["velocidad_caminata"], manejo=t["manejo_por_traslado"])
    return modelo, {"aic": aic, "atipicos": atipicos, "observaciones": limpios}


# --------------------------------------------------------------------------
# Validación
# --------------------------------------------------------------------------
def validar(con: sqlite3.Connection, modelo: m.Taller, supuestos: dict, replicas: int = 60) -> dict:
    """Compara modelo y realidad en los días que no se usaron para ajustar.

    El modelo recibe los pedidos que de verdad llegaron. Con pedidos sorteados,
    la diferencia mezclaría el error del modelo con la suerte de la demanda.
    """
    med, dia = supuestos["medicion"], modelo.minutos_por_dia
    filas = con.execute("SELECT id, llegada, familia, unidades, fin FROM pedido ORDER BY llegada").fetchall()
    desde, dias = med["dias_ajuste"], med["dias"] - med["dias_ajuste"]
    hechos = [(f[4] - f[1]) / dia for f in filas if f[4] is not None and f[4] >= desde * dia]
    real = {"entrega": float(np.mean(hechos)),
            "por_dia": sum(f[3] for f in filas if f[4] and f[4] >= desde * dia) / dias}
    actual = m.Escenario("actual", "Situación actual")
    sims = []
    for r in range(replicas):
        r_t, r_p = (np.random.default_rng(x) for x in np.random.SeedSequence([r, 5]).spawn(2))
        pedidos = [m.crear_pedido(modelo, *f[:4], r_t, r_p) for f in filas]
        sims.append(m.Simulacion(modelo, actual, pedidos, r, dias, desde).correr().indicadores())
    salida = {}
    for k, medido in real.items():
        x = np.array([s[k] for s in sims])
        salida[k] = {"medido": medido, "modelo": float(x.mean()),
                     "bajo": float(np.percentile(x, 2.5)), "alto": float(np.percentile(x, 97.5)),
                     "error_pct": float((x.mean() / medido - 1) * 100)}
    return salida


# --------------------------------------------------------------------------
# Cálculos de la hoja de ruta
# --------------------------------------------------------------------------
def calculos(taller: m.Taller, esc: m.Escenario) -> dict:
    """Los cálculos manuales de la sección 3, con los números del modelo."""
    trabajo = sum(e.media for e in taller.estaciones)
    lote = taller.tamano_medio
    # Probabilidad de que dos pedidos seguidos sean de familias distintas
    cambio = 1 - sum(p**2 for p in taller.familias.values())
    d = m.distancias(taller, esc.distribucion) + [0]
    filas = []
    for i, e in enumerate(taller.estaciones):
        viaje = (taller.manejo + 2 * d[i] / taller.velocidad) if i < len(taller.estaciones) - 1 else 0
        paro = e.media * e.mttr / e.mtbf if e.mtbf else 0
        efectivo = e.media + cambio * e.preparacion * esc.factor_preparacion / lote + viaje / lote + paro
        filas.append({"estacion": e.nombre, "ciclo": e.media, "efectivo": efectivo,
                      "uso": efectivo / taller.takt * 100})
    cuello = max(filas, key=lambda f: f["uso"])

    # Kingman ante la primera estación: es la única cuyas llegadas se conocen sin simular
    e, u = taller.estaciones[0], filas[0]["uso"] / 100
    n, p = np.array(taller.tamanos), np.array(taller.prob_tamanos)
    servicio = filas[0]["efectivo"] * lote
    varianza = (e.media**2 * (p @ n**2 - lote**2)
                + (e.preparacion * esc.factor_preparacion) ** 2 * cambio * (1 - cambio))
    kingman = None                    # con u >= 1 la fila crece sin límite
    if u < 1:
        kingman = float((taller.cv_llegadas**2 + varianza / servicio**2) / 2 * u / (1 - u) * servicio)
    return {
        "takt": taller.takt, "trabajo": trabajo, "operadores": trabajo / taller.takt,
        "balance": trabajo / (len(filas) * taller.takt) * 100,
        "estaciones": filas, "cuello": cuello["estacion"],
        "capacidad": taller.minutos_por_dia / cuello["efectivo"],
        "espera_kingman": kingman,
    }


def con_realidad_exacta(supuestos: dict) -> m.Taller:
    """Taller con los parámetros verdaderos, para saber cuánto erró la estimación."""
    t = m.crear_taller(supuestos, con_realidad_oculta=True)
    prop = 1 - t.fatiga_desde / t.minutos_por_dia
    f = 1 + prop * (t.fatiga_factor - 1)
    return replace(t, estaciones=tuple(replace(e, media=e.media * f) for e in t.estaciones),
                   fatiga_factor=1.0)
