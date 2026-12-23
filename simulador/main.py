"""Corre el proyecto completo.

    python main.py            todo, algo más de un minuto
    python main.py --rapido   menos réplicas, para probar cambios
    python main.py --abrir    abre el reporte al terminar
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
import sys
import time
import webbrowser
from pathlib import Path

import analisis
import datos
import experimentos
import motor as m

AQUI = Path(__file__).parent
SALIDA = AQUI / "salida"


def guardar_csv(ruta: Path, filas: list[dict]):
    with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0]))
        w.writeheader()
        w.writerows(filas)


def main():
    ap = argparse.ArgumentParser(description="Simulador de flujo y kanban")
    ap.add_argument("--rapido", action="store_true", help="menos réplicas")
    ap.add_argument("--abrir", action="store_true", help="abre el reporte en el navegador")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    inicio = time.time()
    s = m.cargar_supuestos(AQUI / "supuestos.toml")
    if args.rapido:
        s["experimento"]["replicas"] = 10
        s["barrido"]["replicas"] = 6
        s["agrupacion"]["replicas"] = 10
    SALIDA.mkdir(exist_ok=True)
    base = SALIDA / "taller.db"

    print("1. Midiendo el taller virtual")
    registro = datos.crear_base(s, base)
    datos.exportar_csv(base, SALIDA / "csv")
    print(f"   {registro['pedidos']} pedidos, {registro['operaciones']} operaciones, "
          f"{sum(registro['cronometradas'].values())} unidades cronometradas")

    print("2. Estimando el modelo desde la base")
    con = sqlite3.connect(base)
    try:
        tablas = {n: analisis.consultar(con, q) for n, q in analisis.leer_consultas().items()}
        modelo, info = analisis.estimar_taller(con, s)
        validacion = analisis.validar(con, modelo, s)
    finally:
        con.close()
    escenarios = m.crear_escenarios(s)
    manual = analisis.calculos(modelo, escenarios["actual"])
    print(f"   takt {manual['takt']:.2f} min, cuello de botella: {manual['cuello']}, "
          f"capacidad {manual['capacidad']:.0f} unidades/día")
    kingman = manual["espera_kingman"]
    print(f"   espera ante {modelo.estaciones[0].nombre}: Kingman "
          f"{'sin límite' if kingman is None else f'{kingman:.0f} min'}, registros "
          f"{next(f['minutos'] for f in tablas['espera_por_estacion'] if f['estacion'] == modelo.estaciones[0].nombre):.0f} min")
    print(f"   validación: medido {validacion['entrega']['medido']:.2f} días, modelo "
          f"{validacion['entrega']['modelo']:.2f} ({validacion['entrega']['error_pct']:+.1f} %)")

    if manual["capacidad"] < modelo.demanda_por_dia:
        print("   AVISO: la demanda supera la capacidad. La fila crece cada día y los promedios "
              "dependen de cuánto dure la simulación.")

    print("3. Repitiendo la medición para saber si la validación fue suerte")
    robustez = experimentos.robustez(s)
    print(f"   {robustez['dentro_10']} de {robustez['veces']} veces dentro de ±10 %")

    print("4. Comparando escenarios")
    comparacion = experimentos.comparar(modelo, list(escenarios.values()), s["experimento"])
    print(f"   {'':26}{'entrega':>9}{'tarde':>8}{'en taller':>11}{'cambio en entrega':>26}")
    for f in comparacion:
        c = f["entrega"].get("cambio")
        nota = "" if not c else f"{c['pct']:+.0f} %" + ("" if c["significativo"] else " (no concluyente)")
        print(f"   {f['nombre']:26}{f['entrega']['media']:7.2f} d{f['tarde']['media']:6.0f} %"
              f"{f['wip']['media']:9.0f} u{nota:>26}")

    print("5. Barriendo tamaño de contenedor y número de tarjetas")
    barrido = experimentos.barrer(modelo, escenarios[s["barrido"]["base"]], s["barrido"], s["experimento"])

    print("6. Probando límites para agrupar por familia")
    agrupacion = experimentos.barrer_agrupacion(modelo, escenarios, s["agrupacion"], s["experimento"])
    for d in agrupacion["demandas"]:
        print(f"   demanda {d['demanda']:.0f}/día: " + ", ".join(
            f"{f['limite']} {f['cambio']['pct']:+.0f} %" for f in d["filas"][1:]))

    verdad = analisis.con_realidad_exacta(s)
    resultados = {
        "taller": {"nombre": s["taller"]["nombre"], "promesa": modelo.promesa_dias,
                   "minutos_por_dia": modelo.minutos_por_dia, "demanda": modelo.demanda_por_dia},
        "experimento": s["experimento"], "medicion": s["medicion"],
        "estaciones": [{"nombre": e.nombre, "actual": e.actual, "propuesta": e.propuesta,
                        "estimado": {"media": e.media, "cv": e.cv, "preparacion": e.preparacion,
                                     "mtbf": e.mtbf, "mttr": e.mttr},
                        "verdadero": {"media": v.media, "cv": v.cv, "preparacion": v.preparacion,
                                      "mtbf": v.mtbf, "mttr": v.mttr}}
                       for e, v in zip(modelo.estaciones, verdad.estaciones)],
        "escenarios": {k: {"distribucion": e.distribucion, "lote": e.lote_traslado,
                           "preparacion": e.factor_preparacion, "kanban": e.kanban,
                           "conwip": e.conwip, "mover": e.mover,
                           "agrupar": "sin límite" if e.agrupar == math.inf else e.agrupar} for k, e in escenarios.items()},
        "comparacion": comparacion, "barrido": barrido, "barrido_base": escenarios[s["barrido"]["base"]].nombre,
        "agrupacion": agrupacion, "validacion": validacion, "robustez": robustez, "manual": manual, "sql": tablas,
        "aic": info["aic"], "atipicos": info["atipicos"], "registro": registro,
    }
    (SALIDA / "resultados.json").write_text(
        json.dumps(resultados, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    guardar_csv(SALIDA / "csv" / "resultado_escenarios.csv",
                [{"escenario": f["nombre"], **{k: f[k]["media"] for k in experimentos.INDICADORES}}
                 for f in comparacion])
    guardar_csv(SALIDA / "csv" / "resultado_barrido.csv", barrido)
    guardar_csv(SALIDA / "csv" / "resultado_agrupacion.csv",
                [{"demanda": round(d["demanda"], 1), "limite": f["limite"], "familia": nombre, **valores}
                 for d in agrupacion["demandas"] for f in d["filas"] for nombre, valores in f["familias"].items()])

    plantilla = (AQUI / "plantilla_reporte.html").read_text(encoding="utf-8")
    # "</" no puede aparecer dentro de una etiqueta script
    incrustado = json.dumps(resultados, ensure_ascii=False, default=float).replace("</", "<\\/")
    reporte = SALIDA / "reporte.html"
    reporte.write_text(plantilla.replace("__DATOS__", incrustado), encoding="utf-8")
    print(f"Listo en {time.time() - inicio:.0f} s. Reporte: {reporte}")
    if args.abrir:
        webbrowser.open(reporte.as_uri())


if __name__ == "__main__":
    main()
