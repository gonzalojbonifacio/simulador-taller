"""Corre muchas réplicas en paralelo y compara escenarios con estadística."""

from __future__ import annotations

import copy
import math
import os
import sqlite3
import tempfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy import stats

import analisis
import datos
import motor as m

NUCLEOS = max(1, (os.cpu_count() or 2) - 2)
INDICADORES = ("entrega", "entrega_p95", "piso", "tarde", "wip", "por_dia", "metros")


@lru_cache(maxsize=1)
def grupo() -> ProcessPoolExecutor:
    """Un solo grupo de procesos para todo el programa: crearlos en Windows es lento."""
    return ProcessPoolExecutor(NUCLEOS)


def _replica(args) -> list[dict]:
    """Una demanda, todos los escenarios. Generarla una sola vez ahorra casi todo el tiempo."""
    taller, escenarios, semilla, dias, calentamiento = args
    pedidos = m.generar_demanda(taller, dias + calentamiento, semilla)
    return [m.Simulacion(taller, e, pedidos, semilla, dias, calentamiento).correr().indicadores()
            for e in escenarios]


def correr(taller: m.Taller, escenarios: list[m.Escenario], replicas: int, dias: float,
           calentamiento: float, semilla: int) -> list[list[dict]]:
    """resultado[escenario][réplica]. La réplica r usa la misma demanda en todos."""
    tareas = [(taller, escenarios, semilla * 10_000 + r, dias, calentamiento)
              for r in range(replicas)]
    por_replica = list(grupo().map(_replica, tareas))
    return [list(corridas) for corridas in zip(*por_replica)]


def intervalo(x: np.ndarray, confianza: float) -> tuple[float, float, float]:
    x = np.asarray(x, float)
    margen = stats.t.ppf(0.5 + confianza / 2, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x))
    return float(x.mean()), float(x.mean() - margen), float(x.mean() + margen)


def comparar(taller: m.Taller, escenarios: list[m.Escenario], exp: dict) -> list[dict]:
    """El primer escenario es la referencia.

    Las diferencias se calculan réplica por réplica (muestras pareadas). La
    confianza se reparte entre las comparaciones (Bonferroni) para que valga
    para todas a la vez.
    """
    res = correr(taller, escenarios, exp["replicas"], exp["dias"], exp["dias_calentamiento"], exp["semilla"])
    conf = exp["confianza"]
    conjunta = 1 - (1 - conf) / max(1, len(escenarios) - 1)
    salida = []
    for esc, corridas in zip(escenarios, res):
        fila = {"id": esc.id, "nombre": esc.nombre,
                "uso": [{c: float(np.mean([r["uso"][i][c] for r in corridas])) for c in m.CATEGORIAS}
                        for i in range(len(taller.estaciones))]}
        for k in INDICADORES:
            x = np.array([r[k] for r in corridas])
            base = np.array([r[k] for r in res[0]])
            media, bajo, alto = intervalo(x, conf)
            fila[k] = {"media": media, "bajo": bajo, "alto": alto}
            if esc is not escenarios[0]:
                d, d_bajo, d_alto = intervalo(x - base, conjunta)
                fila[k]["cambio"] = {"media": d, "bajo": d_bajo, "alto": d_alto,
                                     "pct": d / base.mean() * 100 if base.mean() else None,
                                     "significativo": d_bajo > 0 or d_alto < 0}
        salida.append(fila)
    return salida


def barrer(taller: m.Taller, base: m.Escenario, barrido: dict, exp: dict) -> list[dict]:
    """Prueba todas las parejas de tamaño de contenedor y número de tarjetas."""
    parejas = [(lote, n) for lote in barrido["lotes"] for n in barrido["tarjetas"]]
    escenarios = [replace(base, lote_traslado=lote, kanban=n) for lote, n in parejas]
    res = correr(taller, escenarios, barrido["replicas"], exp["dias"],
                 exp["dias_calentamiento"], exp["semilla"])
    return [{"lote": lote, "tarjetas": n,
             **{k: float(np.mean([r[k] for r in corridas])) for k in INDICADORES}}
            for (lote, n), corridas in zip(parejas, res)]


def _cambio(corridas: list[dict], base: list[dict], confianza: float) -> dict:
    """Cambio pareado en el tiempo de entrega, en % de la base."""
    x, b = (np.array([r["entrega"] for r in c]) for c in (corridas, base))
    media, bajo, alto = (v / b.mean() * 100 for v in intervalo(x - b, confianza))
    return {"pct": media, "bajo": bajo, "alto": alto, "significativo": bajo > 0 or alto < 0}


def barrer_agrupacion(taller: m.Taller, escenarios: dict[str, m.Escenario], cfg: dict, exp: dict) -> dict:
    """¿Cuánto ayuda agrupar, a quién, y se suma a las otras mejoras?"""
    comun = (cfg["replicas"], exp["dias"], exp["dias_calentamiento"], exp["semilla"])
    limites = [None, *cfg["limites"]]
    conjunta = 1 - (1 - exp["confianza"]) / len(cfg["limites"])
    demandas = []
    for factor in (1.0, cfg["demanda_alta"]):
        t = replace(taller, demanda_por_dia=taller.demanda_por_dia * factor)
        res = correr(t, [replace(escenarios["actual"], agrupar=n) for n in limites], *comun)
        demandas.append({"demanda": t.demanda_por_dia, "filas": [
            {"limite": "No agrupar" if n is None else "Sin límite" if math.isinf(n) else str(n),
             "entrega": float(np.mean([r["entrega"] for r in corridas])),
             "cambio": _cambio(corridas, res[0], conjunta),
             "preparacion": float(np.mean([r["uso"][0]["preparacion"] for r in corridas])),
             "familias": {f: {k: float(np.mean([r["familias"][f][k] for r in corridas]))
                              for k in ("entrega", "entrega_p95", "tarde")} for f in taller.familias}}
            for n, corridas in zip(limites, res)]})
    pares = [(replace(escenarios[b], agrupar=None), replace(escenarios[b], agrupar=cfg["referencia"])) for b in cfg["bases"]]
    res = correr(taller, [e for par in pares for e in par], *comun)
    bases = [{"nombre": sin.nombre, "sin": float(np.mean([r["entrega"] for r in res[2 * k]])),
              "con": float(np.mean([r["entrega"] for r in res[2 * k + 1]])),
              "cambio": _cambio(res[2 * k + 1], res[2 * k], exp["confianza"])}
             for k, (sin, _) in enumerate(pares)]
    return {"demandas": demandas, "bases": bases, "referencia": cfg["referencia"]}


def _medir_y_validar(args) -> dict:
    supuestos, semilla = args
    s = copy.deepcopy(supuestos)
    s["medicion"]["semilla"] = semilla
    with tempfile.TemporaryDirectory() as carpeta:
        ruta = Path(carpeta) / "taller.db"
        datos.crear_base(s, ruta)
        con = sqlite3.connect(ruta)
        try:
            modelo, _ = analisis.estimar_taller(con, s)
            e = analisis.validar(con, modelo, s, replicas=30)["entrega"]
        finally:
            con.close()
    return {"error_pct": e["error_pct"], "dentro": e["bajo"] <= e["medido"] <= e["alto"]}


def robustez(supuestos: dict, veces: int = 24) -> dict:
    """Repite medir -> estimar -> validar con otras semillas.

    Una validación buena puede ser suerte. Esto mide qué tan seguido saldría
    bien si el estudio se hiciera de nuevo.
    """
    r = list(grupo().map(_medir_y_validar, [(supuestos, s) for s in range(1, veces + 1)]))
    errores = np.array([x["error_pct"] for x in r])
    return {"veces": veces, "dentro_10": int((abs(errores) <= 10).sum()),
            "dentro_intervalo": sum(x["dentro"] for x in r),
            "error_mediano": float(np.median(abs(errores))), "peor": float(abs(errores).max())}
