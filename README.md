# ¿Qué acorta de verdad la entrega en un taller?

Simulador en Python de una línea de 5 estaciones. Mide un taller ficticio como si fuera real, construye un modelo con esos registros y compara mejoras de manufactura esbelta con estadística.

**Es un caso simulado:** ningún dato viene de una empresa.

![Reporte con el efecto de cada cambio](imagenes/reporte.png)

## Resultado

Si solo se pueden hacer dos cambios, conviene **rebalancear Ensamble y preparar las máquinas en la mitad del tiempo**.

| | Hoy | Con los dos cambios |
|---|---|---|
| Entrega promedio | 0.97 días | 0.77 días (−20 %) |
| Pedidos tarde | 37 % | 18 % |
| Unidades en el taller | 86 | 69 |

Al probarlos en el taller virtual, con efectos que el modelo no conocía, la entrega bajó 22 %.

Tres hallazgos:

- **El kanban por sí solo no acelera nada.** Baja el inventario un tercio, pero los pedidos esperan afuera.
- **El tamaño ideal del contenedor depende de la distancia.** De 2 en 2 es lo mejor con las estaciones juntas y empeora la entrega 28 % con las distancias de hoy.
- **Medir más días ayuda más que cronometrar más.** Con las estaciones casi 90 % ocupadas, un error pequeño en la demanda cambia mucho las esperas.

![Plano actual, 61 m de recorrido, y propuesto, 16 m](imagenes/planos.png)

## Qué incluye

- Motor de simulación de eventos discretos, hecho desde cero
- Verificación contra teoría de colas y contra una segunda implementación, con 18 pruebas automáticas
- Base SQL con registros imperfectos, limpieza de datos y validación
- Comparación de escenarios con intervalos de confianza pareados
- Planos en DXF para AutoCAD y tablas en CSV para Tableau o Minitab

## Cómo correrlo

Necesita Python 3.11 o más nuevo.

```
pip install numpy scipy
python simulador/main.py --abrir
```

Tarda cerca de un minuto y medio. El detalle de los archivos, los resultados y las limitaciones está en [simulador/README.md](simulador/README.md).
