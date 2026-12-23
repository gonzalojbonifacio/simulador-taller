"""Respalda con simulaciones las decisiones de la hoja de ruta.

    python decisiones.py supuestos     ¿qué supuesto cambiaría la recomendación?
    python decisiones.py meta          ¿cuántos cambios hacen falta para llegar a la meta?
    python decisiones.py medicion      ¿conviene medir más días o con más precisión?
    python decisiones.py verdad        ¿la recomendación acierta en el taller verdadero?

Córrelo después de main.py. Cada parte tarda menos de un minuto, salvo
«medicion», que repite 240 estudios completos y tarda unos tres.
"""

import copy
import csv
import sqlite3
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np

import analisis
import datos
import experimentos
import motor as m

AQUI = Path(__file__).parent
META_TARDE = 10                    # % de pedidos tarde como máximo: 9 de cada 10 a tiempo


def cargar():
    s = m.cargar_supuestos(AQUI / "supuestos.toml")
    con = sqlite3.connect(AQUI / "salida" / "taller.db")
    try:
        modelo, _ = analisis.estimar_taller(con, s)
    finally:
        con.close()
    return s, modelo, m.crear_escenarios(s)


def guardar(nombre: str, filas: list[dict]) -> None:
    with open(AQUI / "salida" / "csv" / f"{nombre}.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0]))
        w.writeheader()
        w.writerows(filas)


def simular(taller, escenarios, s, replicas=None):
    e = s["experimento"]
    return experimentos.correr(taller, escenarios, replicas or e["replicas"], e["dias"],
                               e["dias_calentamiento"], e["semilla"])


def media(corridas, k):
    return float(np.mean([r[k] for r in corridas]))


def supuestos():
    """Mueve un supuesto a la vez y vuelve a comparar las dos parejas finalistas."""
    s, base, esc = cargar()
    actual, recomendado = esc["actual"], esc["recomendado"]
    rival = replace(actual, mover=recomendado.mover, lote_traslado=5)

    def por_estacion(**factores):
        return lambda t, f: replace(t, estaciones=tuple(
            replace(e, **{k: getattr(e, k) * f**p for k, p in factores.items()}) for e in t.estaciones))

    # nombre: (cómo se aplica el factor, bajo, alto)
    cambios = {
        "Tiempo por unidad ±5 %": (por_estacion(media=1), .95, 1.05),
        "Demanda ±5 %": (lambda t, f: replace(t, demanda_por_dia=t.demanda_por_dia * f), .95, 1.05),
        "Preparación ±25 %": (por_estacion(preparacion=1), .75, 1.25),
        "Reparación ±50 %": (por_estacion(mttr=1), .5, 1.5),
        "Variación de los tiempos ±50 %": (por_estacion(cv=1), .5, 1.5),
        "Variación de las llegadas ±25 %": (lambda t, f: replace(t, cv_llegadas=t.cv_llegadas * f), .75, 1.25),
        "Tiempo de traslado ±50 %": (lambda t, f: replace(t, manejo=t.manejo * f, velocidad=t.velocidad / f), .5, 1.5),
    }
    filas = []
    print(f"{'':33}{'':6}{'hoy':>7}{'recom.':>8}{'cambio':>8}   recomendada − rival (min por pedido)")
    for nombre, (aplicar, bajo, alto) in {"Sin mover nada": (lambda t, f: t, 1, None), **cambios}.items():
        for f in (x for x in (bajo, alto) if x is not None):
            res = simular(aplicar(base, f), [actual, recomendado, rival], s)
            hoy, rec = media(res[0], "entrega"), media(res[1], "entrega")
            # La confianza se reparte entre todos los casos de la tabla
            d = experimentos.intervalo(
                np.array([a["entrega"] - b["entrega"] for a, b in zip(res[1], res[2])]) * base.minutos_por_dia,
                1 - (1 - s["experimento"]["confianza"]) / (2 * len(cambios) + 1))
            gana = "gana" if d[2] < 0 else "pierde" if d[1] > 0 else "empate"
            print(f"{nombre:33}{f:6.2f}{hoy:7.2f}{rec:8.2f}{(rec / hoy - 1) * 100:+7.0f}%"
                  f"   {d[0]:+5.0f} [{d[1]:+.0f}, {d[2]:+.0f}] {gana}")
            filas.append({"supuesto": nombre, "factor": f, "entrega_hoy": hoy, "entrega_recomendada": rec,
                          "tarde_recomendada": media(res[1], "tarde"), "contra_rival_min": d[0],
                          "bajo": d[1], "alto": d[2], "resultado": gana})
    guardar("decision_1_supuestos", filas)


def meta():
    """Parte de la recomendación y agrega un tercer cambio."""
    s, base, esc = cargar()
    r, todo = esc["recomendado"], esc["combinado"]
    casos = {"Hoy": esc["actual"], "Recomendación": r,
             "+ contenedores de 5": replace(r, lote_traslado=5),
             "+ contenedores de 2": replace(r, lote_traslado=2),
             "+ reubicar": replace(r, distribucion=todo.distribucion),
             "+ agrupar": replace(r, agrupar=todo.agrupar),
             "+ kanban": replace(r, kanban=todo.kanban),
             "Todo combinado": todo}
    filas = []
    for factor in (1.00, 1.04, 1.08):
        t = replace(base, demanda_por_dia=base.demanda_por_dia * factor)
        res = simular(t, list(casos.values()), s)
        print(f"\n===== {t.demanda_por_dia:.0f} unidades/día · meta: {META_TARDE} % tarde o menos")
        for nombre, c in zip(casos, res):
            tarde = experimentos.intervalo([x["tarde"] for x in c], s["experimento"]["confianza"])
            print(f"{nombre:22}{media(c, 'entrega'):6.2f} d   {tarde[0]:5.1f} % tarde "
                  f"[{tarde[1]:.1f}, {tarde[2]:.1f}]{'  cumple' if tarde[2] <= META_TARDE else ''}")
            filas.append({"demanda": round(t.demanda_por_dia, 1), "caso": nombre, "entrega_dias": media(c, "entrega"),
                          "tarde_pct": tarde[0], "bajo": tarde[1], "alto": tarde[2], "unidades": media(c, "wip")})
    guardar("decision_2_meta", filas)


def _estudio(args) -> tuple[float, float]:
    """Un estudio completo: medir, estimar y comparar el modelo con la verdad a largo plazo.

    Devuelve el error de la entrega en %, primero con todo estimado y luego con
    la demanda verdadera, para separar cuánto del error viene de ella.
    """
    s, semilla, verdad = args
    s["medicion"]["semilla"] = semilla
    with tempfile.TemporaryDirectory() as carpeta:
        ruta = Path(carpeta) / "taller.db"
        datos.crear_base(s, ruta)
        con = sqlite3.connect(ruta)
        try:
            modelo, _ = analisis.estimar_taller(con, s)
        finally:
            con.close()
    exacta = replace(modelo, demanda_por_dia=s["taller"]["demanda_por_dia"])
    return tuple((np.mean([_entrega(t, r) for r in range(len(verdad))]) / np.mean(verdad) - 1) * 100
                 for t in (modelo, exacta))


def _entrega(taller, semilla) -> float:
    return m.simular(taller, m.Escenario("actual", "actual"), 500 + semilla, 120, 30)["entrega"]


def medicion(veces=48, replicas=8):
    """Repite el estudio completo con distinto esfuerzo y lo compara con la verdad.

    En un taller real la verdad no se conoce; aquí sí, y evita juzgar el plan
    por la suerte de los pocos días que se usan para validar.
    """
    s = m.cargar_supuestos(AQUI / "supuestos.toml")
    grupo = experimentos.grupo()
    real = m.crear_taller(s, con_realidad_oculta=True)
    verdad = list(grupo.map(_entrega, [real] * replicas, range(replicas)))
    filas = []
    print(f"Entrega verdadera: {np.mean(verdad):.2f} días. Error típico (mediana) en {veces} estudios:\n")
    print(f"{'días':>5}{'precisión':>11}{'cronometradas':>15}{'todo estimado':>15}{'dentro de ±10 %':>17}"
          f"{'con demanda exacta':>20}{'dentro':>8}")
    for dias, precision in ((60, .05), (120, .05), (240, .05), (60, .025), (120, .025)):
        x = copy.deepcopy(s)
        x["medicion"].update(dias=dias, dias_ajuste=dias - 20, error_tiempos=precision)
        errores = np.abs(list(grupo.map(_estudio, [(x, k, verdad) for k in range(1, veces + 1)])))
        # Cuántas unidades hay que cronometrar: n = (1.96 · cv / precisión)², sumado por estación
        n = sum(max(x["medicion"]["piloto"], (1.96 * e["cv"] / precision) ** 2) for e in s["estacion"])
        tipico, dentro = np.median(errores, axis=0), (errores <= 10).sum(axis=0)
        print(f"{dias:5}{precision * 100:10.1f}%{n:15.0f}{tipico[0]:14.0f} %{dentro[0]:11} de {veces}"
              f"{tipico[1]:18.0f} %{dentro[1]:5} de {veces}", flush=True)
        filas.append({"dias": dias, "precision_pct": precision * 100, "cronometradas": round(n),
                      "error_tipico_pct": tipico[0], "dentro_10": dentro[0],
                      "error_tipico_demanda_exacta_pct": tipico[1], "dentro_10_demanda_exacta": dentro[1],
                      "veces": veces})
    guardar("decision_3_medicion", filas)


def verdad():
    """Prueba las finalistas en el taller virtual, con su demanda y su fatiga reales."""
    s, _, esc = cargar()
    r = esc["recomendado"]
    casos = {"Hoy": esc["actual"], "Recomendación": r,
             "Ensamble + contenedores de 5": replace(esc["actual"], mover=r.mover, lote_traslado=5),
             "Recomendación + contenedores de 5": replace(r, lote_traslado=5),
             "Todo combinado": esc["combinado"]}
    res = simular(m.crear_taller(s, con_realidad_oculta=True), list(casos.values()), s)
    x = [np.array([c["entrega"] for c in corridas]) for corridas in res]
    filas = []
    for nombre, corridas, e in zip(casos, res, x):
        # Cada caso contra la recomendación; la confianza se reparte entre los cuatro
        d = experimentos.intervalo((e - x[1]) * s["taller"]["minutos_por_dia"], 1 - (1 - s["experimento"]["confianza"]) / 4)
        contra = "" if nombre == "Recomendación" else f"   {d[0]:+.0f} min [{d[1]:+.0f}, {d[2]:+.0f}] contra la recomendación"
        print(f"{nombre:35}{e.mean():5.2f} d ({(e.mean() / x[0].mean() - 1) * 100:+.0f} %)"
              f"{media(corridas, 'tarde'):5.0f} % tarde{contra}")
        filas.append({"caso": nombre, "entrega_dias": e.mean(), "tarde_pct": media(corridas, "tarde"),
                      "unidades": media(corridas, "wip"), "contra_recomendacion_min": d[0], "bajo": d[1], "alto": d[2]})
    guardar("decision_6_verdad", filas)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    partes = {"supuestos": supuestos, "meta": meta, "medicion": medicion, "verdad": verdad}
    if len(sys.argv) != 2 or sys.argv[1] not in partes:
        sys.exit(__doc__)
    partes[sys.argv[1]]()
