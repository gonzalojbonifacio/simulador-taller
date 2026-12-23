"""Si solo se pudieran hacer dos cambios, ¿cuáles?

    python parejas.py

Toma cada mejora de «Todo combinado», la prueba sola y en pareja con las demás,
y mide si se ayudan o se estorban. Córrelo después de main.py.
"""

import csv
import sqlite3
import sys
from dataclasses import replace
from itertools import combinations
from pathlib import Path

import numpy as np

import analisis
import experimentos
import motor as m

AQUI = Path(__file__).parent
MEJORAS = {"Reubicar": "distribucion", "Preparar": "factor_preparacion", "Agrupar": "agrupar",
           "Ensamble": "mover", "Kanban": "kanban"}
# El tamaño 2 se eligió con las estaciones juntas; con las distancias de hoy puede no convenir
CONTENEDORES = {"Cont. de 2": 2, "Cont. de 5": 5}
PREDICCION = ("Ensamble", "Cont. de 2")
DEMANDAS = (1.00, 1.04, 1.08)           # respecto de la demanda estimada


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    s = m.cargar_supuestos(AQUI / "supuestos.toml")
    con = sqlite3.connect(AQUI / "salida" / "taller.db")
    try:
        modelo, _ = analisis.estimar_taller(con, s)
    finally:
        con.close()
    escenarios, exp = m.crear_escenarios(s), s["experimento"]
    actual, todo = escenarios["actual"], escenarios["combinado"]

    cambios = {n: {campo: getattr(todo, campo)} for n, campo in MEJORAS.items()}
    cambios |= {n: {"lote_traslado": lote} for n, lote in CONTENEDORES.items()}
    grupos = [()] + [g for n in (1, 2) for g in combinations(cambios, n) if g != tuple(CONTENEDORES)]
    casos = [replace(actual, **{k: v for x in g for k, v in cambios[x].items()}) for g in grupos]
    parejas = [g for g in grupos if len(g) == 2]
    filas = []
    for factor in DEMANDAS:
        taller = replace(modelo, demanda_por_dia=modelo.demanda_por_dia * factor)
        res = dict(zip(grupos, experimentos.correr(
            taller, casos, exp["replicas"], exp["dias"], exp["dias_calentamiento"], exp["semilla"])))
        x = {g: np.array([r["entrega"] for r in c]) for g, c in res.items()}
        media = {g: v.mean() for g, v in x.items()}
        prom = {g: {k: np.mean([r[k] for r in c]) for k in ("tarde", "wip")} for g, c in res.items()}
        # La confianza se reparte entre todas las comparaciones con la predicción
        conf = 1 - (1 - exp["confianza"]) / (len(parejas) - 1)

        print(f"\n===== {taller.demanda_por_dia:.0f} unidades/día · hoy: {media[()]:.2f} días, "
              f"{prom[()]['tarde']:.0f} % tarde, {prom[()]['wip']:.0f} u")
        print("Solas:   " + ", ".join(f"{g[0]} {(media[g] / media[()] - 1) * 100:+.0f} %"
                                      for g in sorted((g for g in grupos if len(g) == 1), key=media.get)))
        print(f"{'Pareja':30}{'entrega':>8}{'cambio':>8}{'tarde':>7}{'u':>5}{'sinergia':>10}   contra tu predicción")
        for g in sorted(parejas, key=media.get):
            # Sinergia: minutos por pedido que la pareja ahorra de más (o de menos) frente a la suma
            solas = sum(x[()] - x[(p,)] for p in g)
            sinergia = float(((x[()] - x[g]) - solas).mean()) * taller.minutos_por_dia
            d, bajo, alto = experimentos.intervalo((x[g] - x[PREDICCION]) * taller.minutos_por_dia, conf)
            nota = ("<- tu predicción" if g == PREDICCION else
                    f"{d:+.0f} min [{bajo:+.0f}, {alto:+.0f}]" + ("" if bajo > 0 or alto < 0 else " empate"))
            print(f"{' + '.join(g):30}{media[g]:8.2f}{(media[g] / media[()] - 1) * 100:+7.0f}%"
                  f"{prom[g]['tarde']:6.0f}%{prom[g]['wip']:5.0f}{sinergia:+10.0f}   {nota}")
            filas.append({"demanda": round(taller.demanda_por_dia, 1), "pareja": " + ".join(g),
                          "entrega_dias": media[g], **prom[g], "sinergia_min": sinergia})
    with open(AQUI / "salida" / "csv" / "resultado_parejas.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0]))
        w.writeheader()
        w.writerows(filas)


if __name__ == "__main__":
    main()
