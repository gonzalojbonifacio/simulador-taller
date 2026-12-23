"""Dibuja los planos actual y propuesto en DXF, para abrirlos en AutoCAD.

    python planos.py

Las posiciones salen de supuestos.toml. El formato es DXF R12, que es texto
plano y lo abre cualquier programa de CAD, así que no hace falta ninguna
biblioteca. Una unidad del dibujo es un metro.
"""

from pathlib import Path

import motor as m

AQUI = Path(__file__).parent
ANCHO, FONDO, MARGEN = 1.8, 1.2, 2.0      # medidas asumidas de cada puesto y del borde, en metros
CAPAS = {"MUROS": 7, "ESTACIONES": 5, "FLUJO": 1, "DISTANCIAS": 1, "COTAS": 8, "TEXTO": 7}


class Dibujo:
    """Lo mínimo del formato: cada dato es una pareja (código, valor)."""

    def __init__(self):
        self.datos: list[str] = []

    def _agregar(self, *pares):
        self.datos += [f"{codigo}\n{valor}" for codigo, valor in pares]

    def linea(self, capa, a, b):
        self._agregar((0, "LINE"), (8, capa), (10, a[0]), (20, a[1]), (30, 0), (11, b[0]), (21, b[1]), (31, 0))

    def rectangulo(self, capa, x0, y0, x1, y1):
        p = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        for a, b in zip(p, p[1:] + p[:1]):
            self.linea(capa, a, b)

    def flecha(self, capa, punta, dx, dy, largo=0.35):
        """Triángulo relleno en `punta`; (dx, dy) es la dirección, con longitud 1."""
        atras = (punta[0] - dx * largo, punta[1] - dy * largo)
        lado = (-dy * largo / 3, dx * largo / 3)
        a, b = (atras[0] + lado[0], atras[1] + lado[1]), (atras[0] - lado[0], atras[1] - lado[1])
        self._agregar((0, "SOLID"), (8, capa), *((c + 10 * j, v) for c, p in enumerate((punta, a, b, b), 10)
                                                 for j, v in enumerate((p[0], p[1], 0))))

    def texto(self, capa, x, y, alto, contenido, centrado=True):
        pares = [(0, "TEXT"), (8, capa), (10, x), (20, y), (30, 0), (40, alto), (1, contenido)]
        if centrado:
            pares += [(72, 1), (11, x), (21, y), (31, 0), (73, 2)]
        self._agregar(*pares)

    def guardar(self, ruta: Path, x0, y0, x1, y1):
        capas = "\n".join(f"0\nLAYER\n2\n{n}\n70\n0\n62\n{c}\n6\nCONTINUOUS" for n, c in CAPAS.items())
        partes = [f"0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n9\n$DWGCODEPAGE\n3\nANSI_1252"
                  f"\n9\n$EXTMIN\n10\n{x0}\n20\n{y0}\n30\n0\n9\n$EXTMAX\n10\n{x1}\n20\n{y1}\n30\n0\n0\nENDSEC",
                  f"0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n{len(CAPAS)}\n{capas}\n0\nENDTAB\n0\nENDSEC",
                  "0\nSECTION\n2\nENTITIES", *self.datos, "0\nENDSEC\n0\nEOF\n"]
        ruta.write_text("\n".join(partes), encoding="cp1252", newline="\r\n")


def recorrido(puntos):
    """Tramos en ángulo recto entre estaciones seguidas: primero en x, luego en y."""
    return [[a, (b[0], a[1]), b] if a[0] != b[0] and a[1] != b[1] else [a, b]
            for a, b in zip(puntos, puntos[1:])]


def dibujar(taller: m.Taller, distribucion: str, titulo: str, caja: tuple, ruta: Path) -> float:
    d, (x0, y0, x1, y1) = Dibujo(), caja
    puntos = [getattr(e, distribucion) for e in taller.estaciones]
    metros = m.distancias(taller, distribucion)
    d.rectangulo("MUROS", x0, y0, x1, y1)
    for i, (e, (x, y)) in enumerate(zip(taller.estaciones, puntos), 1):
        d.rectangulo("ESTACIONES", x - ANCHO / 2, y - FONDO / 2, x + ANCHO / 2, y + FONDO / 2)
        d.texto("TEXTO", x, y + 0.25, 0.28, str(i))
        d.texto("TEXTO", x, y - 0.2, 0.19, e.nombre)     # cabe también con la letra ancha de AutoCAD

    for tramo, largo in zip(recorrido(puntos), metros):
        # Se dibuja de borde a borde de los puestos; la distancia se mide de centro a centro
        lados = list(zip(tramo, tramo[1:]))
        direcciones = [((b[0] > a[0]) - (b[0] < a[0]), (b[1] > a[1]) - (b[1] < a[1])) for a, b in lados]
        for k, ((a, b), (dx, dy)) in enumerate(zip(lados, direcciones)):
            borde = abs(dx) * ANCHO / 2 + abs(dy) * FONDO / 2
            if k == 0:
                a = (a[0] + dx * borde, a[1] + dy * borde)
            if k == len(lados) - 1:
                b = (b[0] - dx * borde, b[1] - dy * borde)
                d.flecha("FLUJO", b, dx, dy)
            d.linea("FLUJO", a, b)
        # La distancia va junto al lado más largo del tramo
        (a, b), (dx, _) = max(zip(lados, direcciones),
                              key=lambda t: abs(t[0][0][0] - t[0][1][0]) + abs(t[0][0][1] - t[0][1][1]))
        medio = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        d.texto("DISTANCIAS", medio[0] + (0 if dx else 0.5), medio[1] + (0.25 if dx else 0), 0.25, f"{largo:g} m")

    # Medidas exteriores del área
    for a, b, tx, ty, valor in (((x0, y0 - 0.7), (x1, y0 - 0.7), (x0 + x1) / 2, y0 - 1.05, x1 - x0),
                                ((x0 - 0.7, y0), (x0 - 0.7, y1), x0 - 1.3, (y0 + y1) / 2, y1 - y0)):
        dx, dy = (1, 0) if a[1] == b[1] else (0, 1)
        d.linea("COTAS", a, b)
        d.flecha("COTAS", b, dx, dy)
        d.flecha("COTAS", a, -dx, -dy)
        d.texto("COTAS", tx, ty, 0.28, f"{valor:g} m")

    total = sum(metros)
    d.texto("TEXTO", x0, y1 + 1.0, 0.45, titulo, centrado=False)
    d.texto("TEXTO", x0, y1 + 0.35, 0.28,
            f"Recorrido del material: {total:g} m. Taller ficticio; 1 unidad = 1 metro.", centrado=False)
    d.guardar(ruta, x0 - 2, y0 - 2, x1 + 1, y1 + 2)
    return total


def main():
    taller = m.crear_taller(m.cargar_supuestos(AQUI / "supuestos.toml"))
    todos = [p for e in taller.estaciones for p in (e.actual, e.propuesta)]
    xs, ys = zip(*todos)
    caja = (min(xs) - MARGEN, min(ys) - MARGEN, max(xs) + MARGEN, max(ys) + MARGEN)   # la misma en los dos
    carpeta = AQUI / "salida" / "planos"
    carpeta.mkdir(parents=True, exist_ok=True)
    for distribucion, titulo in (("actual", "Distribución actual"), ("propuesta", "Distribución propuesta")):
        ruta = carpeta / f"plano_{distribucion}.dxf"
        total = dibujar(taller, distribucion, titulo, caja, ruta)
        print(f"{titulo}: {total:g} m de recorrido -> {ruta}")


if __name__ == "__main__":
    main()
