"""Motor de simulación de eventos discretos de una línea de producción.

Idea central: el reloj no avanza minuto a minuto, salta de un evento al
siguiente. Los eventos futuros viven en una cola de prioridad (heapq) ordenada
por hora, y cada uno llama a un método que cambia el estado del taller y
programa nuevos eventos.

Recorrido de un pedido:
    llega -> se libera -> [cola -> preparación -> proceso -> traslado] x estación -> termina
"""

from __future__ import annotations

import heapq
import math
import tomllib
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

LIBRE, OCUPADO, BLOQUEADO = "libre", "ocupado", "bloqueado"
CATEGORIAS = ("proceso", "preparacion", "traslado", "paro", "bloqueo")


# --------------------------------------------------------------------------
# Configuración
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Estacion:
    nombre: str
    media: float
    cv: float
    preparacion: float = 0.0
    mtbf: float = 0.0
    mttr: float = 0.0
    actual: tuple = (0, 0)
    propuesta: tuple = (0, 0)


@dataclass(frozen=True)
class Escenario:
    id: str
    nombre: str
    distribucion: str = "actual"
    lote_traslado: int = 15
    factor_preparacion: float = 1.0
    kanban: int | None = None
    conwip: int | None = None
    mover: dict | None = None
    agrupar: float | None = None     # pedidos seguidos de una familia si hay otras esperando

    def __post_init__(self):
        if self.agrupar is not None and self.agrupar < 2:
            raise ValueError("agrupar debe ser 2 o más; quítalo para atender por orden de llegada")


@dataclass(frozen=True)
class Taller:
    estaciones: tuple
    familias: dict
    tamanos: tuple
    prob_tamanos: tuple
    demanda_por_dia: float
    minutos_por_dia: float = 450
    promesa_dias: float = 3
    cv_llegadas: float = 1.0
    distribucion_tiempos: str = "lognormal"
    velocidad: float = 60
    manejo: float = 0.0
    fatiga_desde: float = math.inf
    fatiga_factor: float = 1.0
    nombre: str = "Taller"

    @property
    def tamano_medio(self) -> float:
        return float(np.dot(self.tamanos, self.prob_tamanos))

    @property
    def takt(self) -> float:
        return self.minutos_por_dia / self.demanda_por_dia


def cargar_supuestos(ruta: Path | str) -> dict:
    with open(ruta, "rb") as f:
        return tomllib.load(f)


def crear_taller(s: dict, con_realidad_oculta: bool = False) -> Taller:
    t = s["taller"]
    oculta = s["realidad_oculta"] if con_realidad_oculta else {}
    return Taller(
        nombre=t["nombre"],
        estaciones=tuple(
            Estacion(**{**e, "actual": tuple(e["actual"]), "propuesta": tuple(e["propuesta"])})
            for e in s["estacion"]
        ),
        familias=dict(s["familias"]),
        tamanos=tuple(t["tamanos_pedido"]),
        prob_tamanos=tuple(t["prob_tamanos"]),
        demanda_por_dia=t["demanda_por_dia"],
        minutos_por_dia=t["minutos_por_dia"],
        promesa_dias=t["promesa_dias"],
        cv_llegadas=t["cv_llegadas"],
        distribucion_tiempos=t["distribucion_tiempos"],
        velocidad=t["velocidad_caminata"],
        manejo=t["manejo_por_traslado"],
        fatiga_desde=oculta.get("fatiga_desde", math.inf),
        fatiga_factor=oculta.get("fatiga_factor", 1.0),
    )


def crear_escenarios(s: dict) -> dict[str, Escenario]:
    return {e["id"]: Escenario(**e) for e in s["escenario"]}


def distancias(taller: Taller, distribucion: str) -> list[float]:
    """Metros entre estaciones consecutivas, por pasillos en ángulo recto."""
    p = [getattr(e, distribucion) for e in taller.estaciones]
    return [abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in zip(p, p[1:])]


# --------------------------------------------------------------------------
# Demanda: se genera antes de simular
# --------------------------------------------------------------------------
# Todos los escenarios reciben los MISMOS pedidos con los MISMOS tiempos por
# unidad (números aleatorios comunes). Así la diferencia entre escenarios se
# debe al diseño y no a la suerte.

@dataclass
class Pedido:
    id: int
    llegada: float
    familia: str
    unidades: int
    tiempos: np.ndarray          # [estación, unidad]
    preparacion: np.ndarray      # [estación]
    acumulado: list              # suma parcial de tiempos: evita sumar en cada evento
    liberacion: float | None = None
    fin: float | None = None
    pendientes: int = 0


def muestrear(rng, media: float, cv: float, tamano, distribucion: str = "lognormal"):
    """Tiempos positivos con la media y el coeficiente de variación pedidos."""
    if media <= 0:
        return np.zeros(tamano)
    if cv <= 0:
        return np.full(tamano, float(media))
    if distribucion == "gamma":
        return rng.gamma(1 / cv**2, media * cv**2, tamano)
    s2 = math.log(1 + cv**2)
    return rng.lognormal(math.log(media) - s2 / 2, math.sqrt(s2), tamano)


def generar_demanda(taller: Taller, dias: float, semilla: int) -> list[Pedido]:
    r_llegada, r_familia, r_tamano, r_tiempos, r_prep = (
        np.random.default_rng(x) for x in np.random.SeedSequence(semilla).spawn(5)
    )
    horizonte = dias * taller.minutos_por_dia
    entre_pedidos = taller.takt * taller.tamano_medio
    nombres, probs = list(taller.familias), list(taller.familias.values())
    pedidos, t = [], 0.0
    while True:
        t += float(muestrear(r_llegada, entre_pedidos, taller.cv_llegadas, 1, "gamma")[0])
        if t > horizonte:
            return pedidos
        n = int(r_tamano.choice(taller.tamanos, p=taller.prob_tamanos))
        familia = str(r_familia.choice(nombres, p=probs))
        pedidos.append(crear_pedido(taller, len(pedidos) + 1, t, familia, n, r_tiempos, r_prep))


def crear_pedido(taller, id_, llegada, familia, unidades, r_tiempos, r_prep) -> Pedido:
    """Un pedido con sus tiempos ya sorteados."""
    tiempos = np.array([muestrear(r_tiempos, e.media, e.cv, unidades, taller.distribucion_tiempos)
                        for e in taller.estaciones])
    return Pedido(
        id=id_, llegada=llegada, familia=familia, unidades=unidades, tiempos=tiempos,
        acumulado=np.pad(tiempos.cumsum(axis=1), ((0, 0), (1, 0))).tolist(),
        preparacion=np.array([
            muestrear(r_prep, e.preparacion, 0.2, 1)[0] for e in taller.estaciones
        ]),
        pendientes=unidades,
    )


# --------------------------------------------------------------------------
# Simulación
# --------------------------------------------------------------------------
@dataclass
class Sublote:
    pedido: Pedido
    numero: int
    inicio: int                  # primera unidad del pedido que contiene
    unidades: int
    en_cola_desde: float = 0.0


@dataclass
class Puesto:
    """Estado de una estación durante la simulación."""
    estado: str = LIBRE
    cola: deque = field(default_factory=deque)
    reservados: int = 0          # contenedores en cola o en camino
    familia: str | None = None
    hasta_falla: float = math.inf
    retenido: Sublote | None = None
    bloqueado_desde: float = 0.0
    minutos: dict = field(default_factory=lambda: dict.fromkeys(CATEGORIAS, 0.0))


class Simulacion:
    def __init__(self, taller: Taller, escenario: Escenario, pedidos: list[Pedido],
                 semilla: int = 0, dias: float = 100, dias_calentamiento: float = 0,
                 registrar: bool = False):
        self.taller, self.esc = taller, escenario
        self.pedidos = [replace(p, liberacion=None, fin=None, pendientes=p.unidades)
                        for p in pedidos]
        self.desde = dias_calentamiento * taller.minutos_por_dia
        self.hasta = (dias_calentamiento + dias) * taller.minutos_por_dia
        self.registrar = registrar
        self.operaciones: list[tuple] = []
        self.paros: list[tuple] = []

        self.reloj = 0.0
        self._eventos: list = []
        self._orden = 0
        self.por_liberar: deque[Pedido] = deque()
        self.secuencia: list[int] = []   # orden en que los pedidos entran a la primera estación
        self.racha = 0                   # pedidos seguidos de la familia montada
        self.en_piso = 0
        self.metros = 0.0
        self.metros_por_tramo = distancias(taller, escenario.distribucion)

        self.ultima = len(taller.estaciones) - 1
        self.puestos = [Puesto() for _ in taller.estaciones]
        self.r_fallas = [np.random.default_rng(x)
                         for x in np.random.SeedSequence([semilla, 99]).spawn(self.ultima + 1)]
        for puesto, est, rng in zip(self.puestos, taller.estaciones, self.r_fallas):
            if est.mtbf > 0:
                puesto.hasta_falla = rng.exponential(est.mtbf)
        self.escala = self._escala_por_balance()

    def _escala_por_balance(self) -> list[float]:
        """Mover trabajo entre estaciones reescala sus tiempos por unidad."""
        medias = {e.nombre: e.media for e in self.taller.estaciones}
        nuevas = dict(medias)
        if self.esc.mover:
            m = self.esc.mover
            nuevas[m["de"]] -= m["minutos"]
            nuevas[m["a"]] += m["minutos"]
            if nuevas[m["de"]] <= 0:
                raise ValueError(f"No se pueden quitar {m['minutos']} min a {m['de']}")
        return [nuevas[n] / medias[n] for n in medias]

    # -- reloj -------------------------------------------------------------
    def _programar(self, t: float, accion, *args):
        self._orden += 1         # desempata eventos simultáneos por orden de creación
        heapq.heappush(self._eventos, (t, self._orden, accion, args))

    def correr(self) -> "Simulacion":
        for p in self.pedidos:
            self._programar(p.llegada, self._llega_pedido, p)
        while self._eventos and self._eventos[0][0] <= self.hasta:
            self.reloj, _, accion, args = heapq.heappop(self._eventos)
            accion(*args)
        self.reloj = self.hasta
        for puesto in self.puestos:
            if puesto.estado == BLOQUEADO:
                self._sumar(puesto, "bloqueo", self.hasta - puesto.bloqueado_desde)
        return self

    def _sumar(self, puesto: Puesto, categoria: str, minutos: float):
        if self.reloj >= self.desde:
            puesto.minutos[categoria] += minutos

    # -- entrada de pedidos --------------------------------------------------
    def _llega_pedido(self, pedido: Pedido):
        self.por_liberar.append(pedido)
        self._liberar()

    def _puede_liberar(self) -> bool:
        if self.esc.conwip is not None and self.en_piso >= self.esc.conwip:
            return False
        if self.esc.kanban is not None:   # el material sale del almacén al empezar
            return self.puestos[0].estado == LIBRE and not self.puestos[0].cola
        return True

    def _liberar(self):
        while self.por_liberar and self._puede_liberar():
            # Con kanban se libera al empezar: la fila está aquí y no ante la primera estación
            k = self._elegir([p.familia for p in self.por_liberar]) if self.esc.kanban else 0
            p = self.por_liberar[k]
            del self.por_liberar[k]
            p.liberacion = self.reloj
            self.en_piso += 1
            lote = self.esc.lote_traslado
            for k, ini in enumerate(range(0, p.unidades, lote), start=1):
                self.puestos[0].cola.append(
                    Sublote(p, k, ini, min(lote, p.unidades - ini), self.reloj))
            self._iniciar(0)

    # -- agrupar por familia ---------------------------------------------------
    def _elegir(self, familias: list[str]) -> int:
        """Qué pedido sigue, dadas las familias en espera por orden de llegada.

        Mientras la racha no llegue al límite, el más antiguo de la familia
        montada; después, el más antiguo de cualquier otra. Si no hay ninguno
        así, el más antiguo de todos.
        """
        if self.esc.agrupar is None:
            return 0
        montada = self.puestos[0].familia
        misma = self.racha < self.esc.agrupar
        return next((k for k, f in enumerate(familias) if (f == montada) == misma), 0)

    def _adelantar(self):
        """Pasa al frente de la primera estación todos los contenedores del pedido elegido."""
        cola = self.puestos[0].cola
        esperan = [s.pedido for s in cola if s.numero == 1]
        k = self._elegir([p.familia for p in esperan])
        if k:
            elegido = esperan[k]
            self.puestos[0].cola = deque([s for s in cola if s.pedido is elegido]
                                         + [s for s in cola if s.pedido is not elegido])

    # -- trabajo en una estación -----------------------------------------------
    def _iniciar(self, i: int):
        puesto = self.puestos[i]
        if puesto.estado != LIBRE:
            return
        if not puesto.cola:
            if i == 0:
                self._liberar()
            return
        if i == 0 and puesto.cola[0].numero == 1:     # un pedido empezado no se interrumpe
            if self.esc.agrupar is not None:
                self._adelantar()
            pedido = puesto.cola[0].pedido
            self.racha = self.racha + 1 if pedido.familia == puesto.familia else 1
            self.secuencia.append(pedido.id)
        sub = puesto.cola.popleft()
        puesto.estado = OCUPADO

        prep = 0.0
        if puesto.familia != sub.pedido.familia:
            if puesto.familia is not None:
                prep = float(sub.pedido.preparacion[i]) * self.esc.factor_preparacion
            puesto.familia = sub.pedido.familia

        suma = sub.pedido.acumulado[i]
        proceso = (suma[sub.inicio + sub.unidades] - suma[sub.inicio]) * self.escala[i]
        if self.reloj % self.taller.minutos_por_dia >= self.taller.fatiga_desde:
            proceso *= self.taller.fatiga_factor
        paro = self._fallas(i, proceso)

        fin = self.reloj + prep + proceso + paro
        self._sumar(puesto, "preparacion", prep)
        self._sumar(puesto, "proceso", proceso)
        self._sumar(puesto, "paro", paro)
        if self.registrar:
            self.operaciones.append((sub.pedido.id, sub.numero, i, sub.unidades,
                                     sub.en_cola_desde, self.reloj, prep, fin))
        self._programar(fin, self._termina, i, sub)

        if i > 0:                          # se vació un contenedor: vuelve su tarjeta
            puesto.reservados -= 1
            self._desbloquear(i - 1)

    def _fallas(self, i: int, trabajo: float) -> float:
        """Minutos de paro mientras se trabaja. La máquina solo falla en uso."""
        puesto, est, rng = self.puestos[i], self.taller.estaciones[i], self.r_fallas[i]
        total = 0.0
        while puesto.hasta_falla < trabajo:
            trabajo -= puesto.hasta_falla
            reparacion = rng.exponential(est.mttr)
            total += reparacion
            puesto.hasta_falla = rng.exponential(est.mtbf)
            if self.registrar:
                self.paros.append((i, self.reloj, reparacion))
        puesto.hasta_falla -= trabajo
        return total

    def _termina(self, i: int, sub: Sublote):
        puesto = self.puestos[i]
        if i == self.ultima:
            p = sub.pedido
            p.pendientes -= sub.unidades
            puesto.estado = LIBRE
            if p.pendientes == 0:
                p.fin = self.reloj
                self.en_piso -= 1
                self._liberar()
            self._iniciar(i)
        elif self._hay_lugar(i + 1):
            self._trasladar(i, sub)
        else:
            puesto.estado = BLOQUEADO
            puesto.retenido = sub
            puesto.bloqueado_desde = self.reloj

    # -- traslado y kanban -----------------------------------------------------
    def _hay_lugar(self, i: int) -> bool:
        return self.esc.kanban is None or self.puestos[i].reservados < self.esc.kanban

    def _desbloquear(self, i: int):
        puesto = self.puestos[i]
        if puesto.estado == BLOQUEADO and self._hay_lugar(i + 1):
            self._sumar(puesto, "bloqueo", self.reloj - max(puesto.bloqueado_desde, self.desde))
            sub, puesto.retenido = puesto.retenido, None
            puesto.estado = OCUPADO
            self._trasladar(i, sub)

    def _trasladar(self, i: int, sub: Sublote):
        """El operario lleva el contenedor y vuelve: mover también cuesta capacidad."""
        self.puestos[i + 1].reservados += 1
        ida = self.metros_por_tramo[i] / self.taller.velocidad
        self._programar(self.reloj + self.taller.manejo + ida, self._entrega, i + 1, sub)
        self._programar(self.reloj + self.taller.manejo + 2 * ida, self._regresa, i)
        self._sumar(self.puestos[i], "traslado", self.taller.manejo + 2 * ida)
        if self.reloj >= self.desde:
            self.metros += 2 * self.metros_por_tramo[i]

    def _entrega(self, i: int, sub: Sublote):
        sub.en_cola_desde = self.reloj
        self.puestos[i].cola.append(sub)
        self._iniciar(i)

    def _regresa(self, i: int):
        self.puestos[i].estado = LIBRE
        self._iniciar(i)

    # -- resultados --------------------------------------------------------------
    def indicadores(self) -> dict:
        ventana = self.hasta - self.desde
        dia = self.taller.minutos_por_dia
        hechos = [p for p in self.pedidos if p.fin is not None and p.fin >= self.desde]
        if not hechos:
            raise RuntimeError("Ningún pedido terminó dentro de la ventana de medición")
        entrega = np.array([p.fin - p.llegada for p in hechos]) / dia
        piso = np.array([p.fin - p.liberacion for p in hechos]) / dia
        unidades = np.array([p.unidades for p in hechos])
        familias = np.array([p.familia for p in hechos])
        wip = sum(
            p.unidades * max(0.0, min(p.fin or self.hasta, self.hasta) - max(p.liberacion, self.desde))
            for p in self.pedidos if p.liberacion is not None
        ) / ventana
        return {
            "entrega": float(entrega.mean()),              # días, llegada a fin
            "entrega_p95": float(np.percentile(entrega, 95)),
            "piso": float(piso.mean()),                    # días, liberación a fin
            "piso_ponderado": float(np.average(piso, weights=unidades)),
            "tarde": float((entrega > self.taller.promesa_dias).mean() * 100),
            "wip": wip,                                    # unidades dentro del taller
            "por_dia": float(unidades.sum() / ventana * dia),
            "metros": self.metros / float(unidades.sum()),
            "uso": [{c: v / ventana * 100 for c, v in p.minutos.items()} for p in self.puestos],
            "familias": {f: self._por_familia(entrega[familias == f]) for f in self.taller.familias
                         if (familias == f).any()},
        }

    def _por_familia(self, entrega: np.ndarray) -> dict:
        """Un promedio general puede esconder a la familia que paga la mejora de las demás."""
        return {"entrega": float(entrega.mean()),
                "entrega_p95": float(np.percentile(entrega, 95)),
                "tarde": float((entrega > self.taller.promesa_dias).mean() * 100)}


def simular(taller, escenario, semilla, dias, dias_calentamiento=0) -> dict:
    """Genera la demanda, corre una réplica y devuelve sus indicadores."""
    pedidos = generar_demanda(taller, dias + dias_calentamiento, semilla)
    return Simulacion(taller, escenario, pedidos, semilla, dias, dias_calentamiento).correr().indicadores()
