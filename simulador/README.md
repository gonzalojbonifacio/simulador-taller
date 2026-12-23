# Simulador de flujo y kanban

Simula un taller ficticio de soportes metálicos, lo mide como si fuera real, construye un modelo con esos registros y compara 9 formas de mejorarlo.

**Es un caso simulado.** Ningún dato viene de una empresa.

## Cómo correrlo

```powershell
python main.py --abrir
```

Tarda cerca de un minuto y deja el reporte en `salida/reporte.html`. Para probar cambios rápido usa `python main.py --rapido`, que hace menos réplicas y da resultados menos precisos.

Las pruebas:

```powershell
python -m unittest pruebas
```

Necesita Python 3.11 o más nuevo, NumPy y SciPy.

## Cómo está armado

```
supuestos.toml ─> datos.py ─> taller.db ─> analisis.py ─> experimentos.py ─> reporte.html
 (lo inventado)   (mide el     (SQL)       (estima el      (compara
                  taller)                  modelo)         escenarios)
                      └──────── motor.py: la simulación ────────┘
```

| Archivo | Qué hace |
|---|---|
| `supuestos.toml` | Todo lo asumido: tiempos, demanda, planos, escenarios. **Empieza por aquí** |
| `motor.py` | Simulación de eventos discretos, hecha desde cero con una cola de prioridad |
| `datos.py` | Mide el taller virtual y guarda los registros, con errores de captura incluidos |
| `sql/` | Esquema de la base y consultas |
| `analisis.py` | Limpia datos, estima parámetros, valida y hace los cálculos manuales |
| `experimentos.py` | Réplicas en paralelo, intervalos de confianza y barridos de tarjetas y de agrupación |
| `sensibilidad.py` | Prueba si la elección de contenedores aguanta otros niveles de demanda |
| `parejas.py` | Prueba cada mejora sola y de dos en dos, y mide si se ayudan o se estorban |
| `decisiones.py` | Sensibilidad de los supuestos, meta, cuánto medir y prueba final en el taller verdadero |
| `planos.py` | Dibuja los planos actual y propuesto en DXF, para AutoCAD |
| `pruebas.py` | 18 pruebas del motor, la regla de agrupar, los planos y el análisis |
| `salida/csv/` | Tablas listas para Tableau, Minitab o Excel |
| `salida/planos/` | Planos en DXF |

El análisis **no lee los tiempos verdaderos**: los estima desde la base. El taller virtual tiene además un efecto que el modelo desconoce (los tiempos suben 6 % al final del turno).

## Cómo sé que el motor funciona

- **A mano:** un pedido solo, sumado con lápiz.
- **Teoría de colas:** una estación reproduce la fórmula de Pollaczek-Khinchine.
- **Segunda implementación:** las horas de fin de cada pedido coinciden con otro cálculo, hecho con ecuaciones y sin eventos, en todos los escenarios.
- **Agrupar por familia:** una fila de 3 pedidos resuelta a mano, y comprobación de que nadie espera más de lo que permite el límite.
- **Ley de Little:** inventario = ritmo × tiempo, con menos de 3 % de diferencia.

## Qué encontré con los supuestos de fábrica

| Escenario | Entrega | Pedidos tarde | Unidades en el taller |
|---|---|---|---|
| Situación actual | 0.97 días | 37 % | 86 |
| Trasladar de 5 en 5 | 0.80 días | 25 % | 71 |
| Agrupar por familia, hasta 4 | 0.92 días | 32 % | 82 |
| Solo kanban | 0.98 días | 38 % | 58 |
| Solo límite de 6 pedidos | 2.55 días | 81 % | 58 |
| Preparar en la mitad + rebalancear Ensamble | 0.77 días | 18 % | 69 |
| Todo combinado | 0.45 días | 7 % | 19 |

1. **El kanban por sí solo no acelera la entrega.** Baja el inventario un tercio, pero los pedidos esperan afuera en vez de adentro.
2. **Un límite demasiado estricto empeora todo.** Con 6 pedidos como máximo, las estaciones se quedan sin trabajo y la fila de afuera crece.
3. **El tamaño del contenedor pesa más que el número de tarjetas.** Llevar de 2 en 2 es lo más rápido; de 1 en 1 empeora, porque se va demasiado tiempo caminando.
4. **Un error de datos casi arruina el modelo.** Unos pocos tiempos con el punto decimal mal puesto duplicaron la variación de Ensamble y llevaron el error de validación a 28 %. La validación lo detectó.

### Contenedores de 2 con 2 tarjetas

Es la configuración elegida para «Todo combinado». Frente a llevar de 5 en 5 con 1 tarjeta (`python sensibilidad.py`):

| Demanda (unidades/día) | Entrega | Pedidos tarde |
|---|---|---|
| 78 | 0.33 vs 0.40 días | 2 % vs 2 % |
| 87 (estimada hoy) | 0.45 vs 0.49 días | 7 % vs 6 % |
| 91 | 0.58 vs 0.58 días | 15 % vs 11 % |
| 95 | 0.87 vs 0.74 días | 31 % vs 22 % |

Siempre deja un tercio menos de inventario, pero **su ventaja en rapidez desaparece cerca de 91 unidades por día**: los viajes extra ocupan 4 % del turno en vez de 1.5 %, y con el taller casi lleno ese tiempo hace falta.

### Si solo se pueden hacer dos cambios

Tiempo de entrega de las parejas más útiles (`python parejas.py` muestra las 20):

| Pareja | 87 al día | 90 al día | 94 al día |
|---|---|---|---|
| Hoy, sin cambios | 0.97 | 1.18 | 1.62 |
| Contenedores de 5 + rebalancear Ensamble | **0.72** | 0.95 | 1.47 |
| Preparar en la mitad + rebalancear Ensamble | 0.77 | **0.87** | **1.03** |
| Contenedores de 2 + rebalancear Ensamble | 1.05 | 1.85 | 3.53 |

- **El tamaño ideal del contenedor depende de la distancia.** De 2 en 2 es lo mejor con las estaciones juntas, pero con las distancias de hoy empeora la entrega 28 % por sí solo: los operarios pasan demasiado tiempo caminando.
- **La mejor pareja depende de la demanda.** Los contenedores chicos ganan con holgura; quitar trabajo a las estaciones gana cuando el taller se llena. El cruce está cerca de 90 unidades por día.

**Recomendación elegida: preparar en la mitad y rebalancear Ensamble.** Hoy es unos 24 min por pedido más lenta que la pareja con contenedores de 5, pero aguanta mejor si crece la demanda. Con 94 al día sigue ganando aunque preparar solo baje 10 %. Con 90 necesita bajar cerca de 25 % para igualar a la otra.

### ¿Acierta la recomendación?

El taller virtual tiene una demanda y una fatiga que el modelo no conoce. Probar ahí las finalistas es algo que un taller real no permite (`python decisiones.py verdad`):

| Opción | Según el modelo | En el taller verdadero | Tarde, en el verdadero |
|---|---|---|---|
| Hoy | 0.97 días | 1.14 días | 49 % |
| **Recomendación** | 0.77 días (−20 %) | 0.89 días (−22 %) | 29 % |
| Ensamble + contenedores de 5 | 0.72 días (−26 %) | 0.98 días (−15 %) | 37 % |
| Recomendación + contenedores de 5 | 0.56 días (−42 %) | 0.71 días (−38 %) | 20 % |

- **El modelo falló en el nivel y acertó en el cambio.** Estimó 87 unidades al día cuando la demanda verdadera es 90, y a esa ocupación esa diferencia pesa mucho.
- **La ventaja sobre los contenedores de 5 no es concluyente:** 36 min por pedido, con un intervalo de 0 a 73.
- **El mejor tercer cambio son los contenedores de 5** (`python decisiones.py meta`). Con ellos el modelo llega a 10 % de pedidos tarde, justo la meta; en el taller verdadero quedan en 20 %.

### Qué supuestos importan

Con `python decisiones.py supuestos`, moviendo uno a la vez:

- **La recomendación siempre mejora al taller de hoy**, entre 15 % y 29 %, en los 15 casos.
- **Frente a los contenedores de 5 no hay un ganador fijo:** pierde en 7 casos, los más holgados, y empata en 8.
- **Mandan el tiempo por unidad y la demanda.** Mover 5 % el tiempo por unidad lleva la entrega de hoy de 0.80 a 1.30 días. Son los dos datos que más conviene medir bien.

### Cuánto medir

Error típico al estimar la entrega, en 48 estudios completos por plan (`python decisiones.py medicion`):

| Días de registros | Unidades cronometradas | Error típico |
|---|---|---|
| 60 (actual) | unas 360 | 22 % |
| 120 | unas 360 | 17 % |
| 240 | unas 360 | 13 % |
| 60 | unas 1430 | 18 % |
| 120 | unas 1430 | 14 % |

Conviene **registrar más días antes que cronometrar más**: los registros se acumulan solos y además mejoran la demanda estimada.

### Lo que muestra el SQL

- **La fatiga oculta aparece con una consulta** (`ritmo_por_hora`): desde la hora 7 se trabaja 6 % más lento, muy por encima del error de medición.
- **Los retrasos llegan en rachas** (`retrasos_por_dia`): 10 de los 60 días concentran 100 de los 191 pedidos tarde.
- **Los pedidos grandes llegan más tarde** (`entrega_por_tamano`): 45 % de los de 15 unidades, contra 31 % de los de 5.

### Agrupar por familia

La primera estación sigue con la misma familia hasta un máximo de pedidos seguidos mientras otras esperan. La regla está en `motor.py`, en `_elegir` y `_adelantar`.

5. **Acorta la entrega 5 % sin comprar nada**, y casi todo se logra con un máximo de 3 o 4. Más allá no se gana, porque rara vez hay tantos pedidos iguales en la fila.
6. **Ayuda más cuando el taller va más lleno:** 10 % con 8 % más de demanda. Con fila larga hay más de dónde elegir.
7. **El límite decide a quién favorece.** Con 2 ganan las familias chicas; sin límite gana la grande. Con 4, las tres mejoran casi igual; es el máximo elegido.
8. **Su efecto depende de dónde esté el cuello de botella.** Si preparar ya tarda la mitad, agrupar aporta solo 1 % más, porque manda Ensamble (88 % ocupado), que no tiene preparación: lo ahorrado antes se pierde en su fila. Al rebalancear Ensamble, manda Taladrado y agrupar vuelve a rendir: 3 % sobre esas dos mejoras y 9 % dentro de «Todo combinado».

## Limitaciones

- **La validación es más fácil que en la vida real.** El taller virtual y el modelo usan el mismo motor. Eso prueba la estimación, no que el motor represente un taller verdadero.
- **±10 % no se logra siempre.** Al repetir el estudio 24 veces, 16 validaciones quedaron dentro y el peor error fue de 49 %. Contra la verdad es más duro: el error típico es de 22 %. Con estaciones ocupadas cerca de 88 %, un error de 5 % en los tiempos cambia mucho las esperas.
- **Los intervalos de los escenarios no incluyen esa incertidumbre:** suponen que los parámetros estimados son correctos.
- No hay defectos, faltantes de material, ausencias ni pedidos urgentes. Salvo al agrupar por familia, los pedidos se atienden en orden de llegada.
- Mover trabajo de Ensamble a Empaque y preparar en la mitad del tiempo son supuestos, no resultados.
- El esquema SQL usa sintaxis común a MySQL 8, pero solo se ha probado en SQLite.
