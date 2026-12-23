"""¿La elección de contenedores aguanta si cambia la demanda?

    python sensibilidad.py

Compara dos opciones sobre «Todo combinado». Edita OPCIONES o DEMANDAS para
probar otras. Usa la base que dejó main.py, así que córrelo primero.
"""

import sqlite3
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

import analisis
import experimentos
import motor as m

AQUI = Path(__file__).parent
OPCIONES = {"2 u x 2 tarjetas": dict(lote_traslado=2, kanban=2),
            "5 u x 1 tarjeta": dict(lote_traslado=5, kanban=1)}
DEMANDAS = (0.90, 1.00, 1.05, 1.10)       # respecto de la demanda estimada
REPLICAS = 60


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    s = m.cargar_supuestos(AQUI / "supuestos.toml")
    con = sqlite3.connect(AQUI / "salida" / "taller.db")
    try:
        modelo, _ = analisis.estimar_taller(con, s)
    finally:
        con.close()
    base, exp = m.crear_escenarios(s)["combinado"], s["experimento"]
    a, b = OPCIONES
    print(f"Diferencia = «{a}» menos «{b}», con intervalo de {exp['confianza']:.0%}\n")
    for factor in DEMANDAS:
        taller = replace(modelo, demanda_por_dia=modelo.demanda_por_dia * factor)
        res = experimentos.correr(taller, [replace(base, **o) for o in OPCIONES.values()],
                                  REPLICAS, exp["dias"], exp["dias_calentamiento"], exp["semilla"])
        print(f"{taller.demanda_por_dia:.0f} unidades/día")
        for clave, nombre in (("entrega", "entrega (días)"), ("tarde", "pedidos tarde (%)"),
                              ("wip", "unidades en el taller")):
            x, y = (np.array([r[clave] for r in c]) for c in res)
            d, bajo, alto = experimentos.intervalo(x - y, exp["confianza"])
            nota = "" if bajo > 0 or alto < 0 else "  no concluyente"
            print(f"   {nombre:22} {x.mean():6.2f} vs {y.mean():6.2f}   {d:+.2f} [{bajo:+.2f}, {alto:+.2f}]{nota}")


if __name__ == "__main__":
    main()
