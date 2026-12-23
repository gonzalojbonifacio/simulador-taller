"""Pruebas del motor. Correr con:  python -m unittest pruebas -v

Un simulador sin verificar solo produce números con buena apariencia. Aquí se
compara contra resultados que se conocen por otra vía: cálculo a mano, teoría de
colas y una segunda implementación independiente.
"""

import math
import sqlite3
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from itertools import repeat
from pathlib import Path

import numpy as np

import analisis
import datos
import motor as m
import planos

SUPUESTOS = m.cargar_supuestos(Path(__file__).with_name("supuestos.toml"))


def linea_simple(estaciones, **kw):
    base = dict(familias={"A": 1.0}, tamanos=(1,), prob_tamanos=(1.0,), demanda_por_dia=80,
                minutos_por_dia=100, cv_llegadas=1.0)
    return m.Taller(estaciones=tuple(estaciones), **{**base, **kw})


def por_recurrencia(taller, esc, pedidos, semilla):
    """Calcula horas de fin sin eventos, con ecuaciones de máximos.

    En una línea FIFO, un sublote empieza cuando ya llegó Y la estación quedó
    libre. No comparte lógica con el motor, así que un error tendría que
    cometerse igual en las dos versiones para pasar inadvertido.
    """
    n_est = len(taller.estaciones)
    d = m.distancias(taller, esc.distribucion)
    rng = [np.random.default_rng(x) for x in np.random.SeedSequence([semilla, 99]).spawn(n_est)]
    falla = [r.exponential(e.mtbf) if e.mtbf > 0 else math.inf
             for r, e in zip(rng, taller.estaciones)]
    media = [e.media for e in taller.estaciones]
    nombres = [e.nombre for e in taller.estaciones]
    if esc.mover:
        media[nombres.index(esc.mover["de"])] -= esc.mover["minutos"]
        media[nombres.index(esc.mover["a"])] += esc.mover["minutos"]
    libre = [0.0] * n_est
    familia = [None] * n_est
    inicios = [[] for _ in range(n_est)]
    fines = []
    for p in pedidos:
        disponible = p.llegada
        if esc.conwip and len(fines) >= esc.conwip:
            disponible = max(disponible, fines[-esc.conwip])
        for ini in range(0, p.unidades, esc.lote_traslado):
            n = min(esc.lote_traslado, p.unidades - ini)
            t = disponible
            for i, e in enumerate(taller.estaciones):
                s = max(t, libre[i])
                inicios[i].append(s)
                prep = 0.0
                if familia[i] not in (None, p.familia):
                    prep = p.preparacion[i] * esc.factor_preparacion
                familia[i] = p.familia
                trabajo = p.tiempos[i, ini:ini + n].sum() * media[i] / e.media
                if s % taller.minutos_por_dia >= taller.fatiga_desde:
                    trabajo *= taller.fatiga_factor
                resto, paro = trabajo, 0.0
                while falla[i] < resto:
                    resto -= falla[i]
                    paro += rng[i].exponential(e.mttr)
                    falla[i] = rng[i].exponential(e.mtbf)
                falla[i] -= resto
                c = s + prep + trabajo + paro
                if i == n_est - 1:
                    libre[i] = c
                    break
                j = len(inicios[i + 1])
                if esc.kanban and j >= esc.kanban:
                    c = max(c, inicios[i + 1][j - esc.kanban])
                t = c + taller.manejo + d[i] / taller.velocidad
                libre[i] = c + taller.manejo + 2 * d[i] / taller.velocidad
        fines.append(libre[-1])
    return fines


class Verificacion(unittest.TestCase):
    def test_calculo_a_mano(self):
        """Un pedido de 10 unidades solo en el taller: se puede sumar con lápiz."""
        t = linea_simple([m.Estacion("X", 2, 0, actual=(0, 0)), m.Estacion("Y", 3, 0, actual=(30, 0))],
                         velocidad=60, manejo=0.25)
        rng = np.random.default_rng(0)
        p = m.crear_pedido(t, 1, 0.0, "A", 10, rng, rng)
        completo = m.Simulacion(t, m.Escenario("a", "a", lote_traslado=10), [p]).correr()
        self.assertAlmostEqual(completo.pedidos[0].fin, 20 + 0.25 + 0.5 + 30)
        # De 5 en 5, Y empieza antes: 10 + 0.75 + 30 min seguidos en Y
        partido = m.Simulacion(t, m.Escenario("b", "b", lote_traslado=5), [p]).correr()
        self.assertAlmostEqual(partido.pedidos[0].fin, 10 + 0.75 + 30)

    def test_teoria_de_colas(self):
        """Una estación con llegadas al azar debe cumplir Pollaczek-Khinchine."""
        for cv in (1.0, 0.5):       # con cv = 1 los promedios son los de una cola M/M/1
            t = linea_simple([m.Estacion("X", 1.0, cv)])
            u = 0.8
            teoria = 1 + u * (1 + cv**2) / (2 * (1 - u))
            with ProcessPoolExecutor() as grupo:
                sim = [r["entrega"] * 100 for r in grupo.map(
                    m.simular, repeat(t), repeat(m.Escenario("a", "a")), range(10), repeat(400), repeat(25))]
            self.assertAlmostEqual(np.mean(sim), teoria, delta=0.05 * teoria)

    def test_contra_segunda_implementacion(self):
        """Todos los escenarios, pedido por pedido, contra las recurrencias."""
        t = m.crear_taller(SUPUESTOS, con_realidad_oculta=True)
        escenarios = list(m.crear_escenarios(SUPUESTOS).values())
        escenarios.append(replace(escenarios[-1], kanban=1, lote_traslado=1, conwip=4, agrupar=None))
        for esc in escenarios:
            if esc.agrupar and esc.conwip:
                continue             # la recurrencia supone que se liberan en orden de llegada
            for semilla in (1, 2):
                with self.subTest(escenario=esc.nombre, semilla=semilla):
                    pedidos = m.generar_demanda(t, 40, semilla)
                    sim = m.Simulacion(t, esc, pedidos, semilla, dias=400).correr()
                    # El orden de paso lo decide la regla, que tiene sus propias pruebas.
                    # Dado ese orden, las horas deben coincidir.
                    if not esc.agrupar:
                        self.assertEqual(sim.secuencia, [p.id for p in pedidos])
                    esperado = por_recurrencia(t, esc, [pedidos[k - 1] for k in sim.secuencia], semilla)
                    obtenido = [sim.pedidos[k - 1].fin for k in sim.secuencia]
                    np.testing.assert_allclose(obtenido, esperado, rtol=1e-9)

    def test_ley_de_little(self):
        t = m.crear_taller(SUPUESTOS)
        for esc in m.crear_escenarios(SUPUESTOS).values():
            r = m.simular(t, esc, 5, 400, 30)
            self.assertAlmostEqual(r["wip"], r["por_dia"] * r["piso_ponderado"], delta=0.03 * r["wip"])

    def test_limites_se_respetan(self):
        t = m.crear_taller(SUPUESTOS)
        esc = m.Escenario("k", "k", lote_traslado=5, kanban=2, conwip=6)
        sim = m.Simulacion(t, esc, m.generar_demanda(t, 40, 3), 3, 40)
        original, maximo = sim._programar, {"cola": 0, "piso": 0}

        def vigilar(*a):
            maximo["cola"] = max([maximo["cola"]] + [p.reservados for p in sim.puestos[1:]])
            maximo["piso"] = max(maximo["piso"], sim.en_piso)
            original(*a)

        sim._programar = vigilar
        sim.correr()
        self.assertEqual(maximo, {"cola": 2, "piso": 6})

    def test_muestreo(self):
        rng = np.random.default_rng(1)
        for dist in ("lognormal", "gamma"):
            x = m.muestrear(rng, 4.0, 0.3, 200_000, dist)
            self.assertAlmostEqual(x.mean(), 4.0, delta=0.02)
            self.assertAlmostEqual(x.std() / x.mean(), 0.3, delta=0.01)
            self.assertGreater(x.min(), 0)

    def test_misma_semilla_mismo_resultado(self):
        t, esc = m.crear_taller(SUPUESTOS), m.Escenario("a", "a")
        self.assertEqual(m.simular(t, esc, 7, 30), m.simular(t, esc, 7, 30))


class AgruparPorFamilia(unittest.TestCase):
    @staticmethod
    def correr_pedidos(familias, **escenario):
        """Una estación, 10 min por pedido, 5 min por cambio. Llega uno por minuto."""
        t = linea_simple([m.Estacion("X", 1, 0)], familias={"A": 0.5, "B": 0.5})
        rng = np.random.default_rng(0)
        pedidos = [m.crear_pedido(t, k + 1, float(k), f, 10, rng, rng) for k, f in enumerate(familias)]
        for p in pedidos:
            p.preparacion[:] = 5
        return m.Simulacion(t, m.Escenario("a", "a", **escenario), pedidos, dias=100).correr()

    def test_a_mano(self):
        for modo in ({}, {"kanban": 1}, {"lote_traslado": 5}):   # la fila está dentro o fuera del taller
            with self.subTest(modo=modo):
                fifo = self.correr_pedidos("ABA", **modo)
                self.assertEqual([p.fin for p in fifo.pedidos], [10, 25, 40])
                junto = self.correr_pedidos("ABA", agrupar=2, **modo)
                self.assertEqual([p.fin for p in junto.pedidos], [10, 35, 20])

    def test_el_limite_corta_la_racha(self):
        """Con límite 2, B pasa tras dos A aunque queden más A en la fila."""
        self.assertEqual(self.correr_pedidos("ABAAAAA", agrupar=2).secuencia, [1, 3, 2, 4, 5, 6, 7])
        self.assertEqual(self.correr_pedidos("ABAAAAA", agrupar=math.inf).secuencia, [1, 3, 4, 5, 6, 7, 2])

    def test_nadie_espera_mas_de_lo_permitido(self):
        """En el taller completo: una racha solo pasa del límite si no hay otra familia esperando."""
        t = m.crear_taller(SUPUESTOS)
        for modo in ({}, {"kanban": 2, "lote_traslado": 5}):
            for limite in (2, 4):
                with self.subTest(modo=modo, limite=limite):
                    sim = m.Simulacion(t, m.Escenario("a", "a", agrupar=limite, **modo),
                                       m.generar_demanda(t, 60, 4), 4, 400, registrar=True).correr()
                    inicio = {op[0]: op[5] for op in sim.operaciones if op[2] == 0 and op[1] == 1}
                    racha, anterior, largas = 0, None, 0
                    for p in sorted(sim.pedidos, key=lambda p: inicio[p.id]):
                        racha = racha + 1 if p.familia == anterior else 1
                        anterior = p.familia
                        if racha > limite:
                            largas += 1
                            olvidados = [q.id for q in sim.pedidos if q.familia != p.familia
                                         and q.llegada < inicio[p.id] < inicio[q.id]]
                            self.assertEqual(olvidados, [])
                    self.assertGreater(largas, 0)      # si no, la prueba no probó nada

    def test_ahorra_preparacion(self):
        t = m.crear_taller(SUPUESTOS)
        prep = [m.simular(t, m.Escenario("a", "a", agrupar=n), 6, 300, 30)["uso"][0]["preparacion"]
                for n in (None, 2, 4, math.inf)]
        self.assertEqual(prep, sorted(prep, reverse=True))

    def test_limite_invalido(self):
        with self.assertRaises(ValueError):
            m.Escenario("a", "a", agrupar=1)


class Planos(unittest.TestCase):
    def test_dxf_coincide_con_el_motor(self):
        """El recorrido dibujado debe medir lo mismo que el que usa la simulación."""
        t = m.crear_taller(SUPUESTOS)
        for distribucion in ("actual", "propuesta"):
            with self.subTest(distribucion=distribucion), tempfile.TemporaryDirectory() as carpeta:
                puntos = [getattr(e, distribucion) for e in t.estaciones]
                dibujado = sum(abs(a[0] - b[0]) + abs(a[1] - b[1])
                               for tramo in planos.recorrido(puntos) for a, b in zip(tramo, tramo[1:]))
                self.assertAlmostEqual(dibujado, sum(m.distancias(t, distribucion)))
                ruta = Path(carpeta) / "plano.dxf"
                total = planos.dibujar(t, distribucion, "Plano", (0, 0, 20, 12), ruta)
                self.assertAlmostEqual(total, dibujado)
                lineas = ruta.read_text(encoding="cp1252").splitlines()
                self.assertEqual(len(lineas) % 2, 0)              # siempre parejas de código y valor
                self.assertTrue(all(c.strip().isdigit() for c in lineas[::2]))
                self.assertEqual(lineas[-2:], ["0", "EOF"])
                for e in t.estaciones:
                    self.assertIn(e.nombre, lineas)


class DatosYAnalisis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.carpeta = tempfile.TemporaryDirectory()
        cls.ruta = Path(cls.carpeta.name) / "taller.db"
        cls.resumen = datos.crear_base(SUPUESTOS, cls.ruta)
        cls.con = sqlite3.connect(cls.ruta)
        cls.modelo, cls.info = analisis.estimar_taller(cls.con, SUPUESTOS)

    @classmethod
    def tearDownClass(cls):
        cls.con.close()
        cls.carpeta.cleanup()

    def test_consultas_corren(self):
        for nombre, sql in analisis.leer_consultas().items():
            with self.subTest(consulta=nombre):
                self.assertTrue(analisis.consultar(self.con, sql))

    def test_consulta_contra_python(self):
        """El resumen en SQL debe coincidir con el mismo cálculo en Python."""
        r = analisis.consultar(self.con, analisis.leer_consultas()["resumen"])[0]
        x = np.array([b - a for a, b in self.con.execute(
            "SELECT llegada, fin FROM pedido WHERE fin IS NOT NULL")]) / 450
        self.assertAlmostEqual(r["entrega_dias"], x.mean())
        self.assertAlmostEqual(r["tarde_pct"], (x > SUPUESTOS["taller"]["promesa_dias"]).mean() * 100)

    def test_sql_descubre_la_fatiga(self):
        """La consulta no sabe que existe; debe hallarla en su hora y con su tamaño."""
        r = analisis.consultar(self.con, analisis.leer_consultas()["ritmo_por_hora"])
        oculta = SUPUESTOS["realidad_oculta"]
        corte = oculta["fatiga_desde"] / 60          # hora completa, para que ninguna fila mezcle
        self.assertEqual(corte, int(corte))
        antes, despues = ([f["ritmo"] for f in r if (f["hora"] > corte) == lado] for lado in (False, True))
        self.assertLess(max(antes), min(despues))
        self.assertAlmostEqual(np.mean(despues) / np.mean(antes), oculta["fatiga_factor"], delta=0.015)

    def test_estimacion_cerca_de_la_verdad(self):
        verdad = analisis.con_realidad_exacta(SUPUESTOS)
        for e, v in zip(self.modelo.estaciones, verdad.estaciones):
            with self.subTest(estacion=e.nombre):
                self.assertAlmostEqual(e.media, v.media, delta=0.08 * v.media)
                self.assertAlmostEqual(e.cv, v.cv, delta=0.35 * v.cv)

    def test_errores_de_captura_se_eliminan(self):
        """Regresión: 4.0 anotado como 40 inflaba la variación de Ensamble."""
        rng = np.random.default_rng(3)
        x = m.muestrear(rng, 4.4, 0.3, 140)
        sucio = np.concatenate([x, x[:2] * 10])
        self.assertLess(datos.quitar_atipicos(sucio).max(), 15)
        self.assertGreaterEqual(len(datos.quitar_atipicos(x)), 139)


if __name__ == "__main__":
    unittest.main()
