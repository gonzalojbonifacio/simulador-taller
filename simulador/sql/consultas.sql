-- Consultas del análisis. analisis.py las lee por su nombre.

-- nombre: resumen
-- ¿Cómo está el taller hoy?
SELECT COUNT(*)                                                    AS pedidos,
       SUM(unidades)                                               AS unidades,
       AVG((fin - llegada) / t.minutos_por_dia)                    AS entrega_dias,
       100.0 * AVG(CASE WHEN fin - llegada > t.promesa_dias * t.minutos_por_dia
                        THEN 1.0 ELSE 0.0 END)                     AS tarde_pct
FROM pedido
CROSS JOIN turno t
WHERE fin IS NOT NULL;

-- nombre: espera_por_estacion
-- ¿Dónde se detiene el material? Pareto con porcentaje acumulado.
WITH espera AS (
    SELECT e.nombre AS estacion,
           SUM((o.inicio - o.en_cola_desde) * o.unidades) / SUM(o.unidades) AS minutos
    FROM operacion o
    JOIN estacion e ON e.id = o.estacion_id
    GROUP BY e.nombre
)
SELECT estacion,
       minutos,
       100.0 * SUM(minutos) OVER (ORDER BY minutos DESC) / SUM(minutos) OVER () AS acumulado_pct
FROM espera
ORDER BY minutos DESC;

-- nombre: carga_por_familia
-- ¿Qué familia concentra el trabajo y cuál se entrega peor?
SELECT familia,
       COUNT(*)                                   AS pedidos,
       SUM(unidades)                              AS unidades,
       AVG((fin - llegada) / t.minutos_por_dia)   AS entrega_dias
FROM pedido
CROSS JOIN turno t
WHERE fin IS NOT NULL
GROUP BY familia
ORDER BY unidades DESC;

-- nombre: preparaciones
-- ¿Cuánto tiempo se va en cambiar de familia?
SELECT e.nombre                                         AS estacion,
       SUM(CASE WHEN o.preparacion > 0 THEN 1 ELSE 0 END) AS cambios,
       AVG(CASE WHEN o.preparacion > 0 THEN o.preparacion END) AS minutos_por_cambio
FROM operacion o
JOIN estacion e ON e.id = o.estacion_id
GROUP BY e.nombre
HAVING SUM(o.preparacion) > 0
ORDER BY cambios * minutos_por_cambio DESC;

-- nombre: calidad_de_datos
-- ¿Qué tan completos están los registros?
SELECT COUNT(*)                                       AS operaciones,
       SUM(CASE WHEN fin IS NULL THEN 1 ELSE 0 END)   AS sin_hora_de_fin
FROM operacion;

-- nombre: retrasos_por_dia
-- ¿Los retrasos se reparten o llegan en rachas? Los 10 peores días, por día de llegada.
SELECT FLOOR(p.llegada / t.minutos_por_dia) + 1               AS dia,
       COUNT(*)                                               AS pedidos,
       SUM(p.unidades)                                        AS unidades,
       SUM(CASE WHEN p.fin - p.llegada > t.promesa_dias * t.minutos_por_dia
                THEN 1 ELSE 0 END)                            AS tarde
FROM pedido p
CROSS JOIN turno t
WHERE p.fin IS NOT NULL
GROUP BY dia
ORDER BY tarde DESC, dia
LIMIT 10;

-- nombre: entrega_por_tamano
-- ¿Los pedidos grandes pagan más espera?
SELECT p.unidades                                             AS tamano,
       COUNT(*)                                               AS pedidos,
       AVG((p.fin - p.llegada) / t.minutos_por_dia)           AS entrega_dias,
       100.0 * AVG(CASE WHEN p.fin - p.llegada > t.promesa_dias * t.minutos_por_dia
                        THEN 1.0 ELSE 0.0 END)                AS tarde_pct
FROM pedido p
CROSS JOIN turno t
WHERE p.fin IS NOT NULL
GROUP BY p.unidades
ORDER BY p.unidades;

-- nombre: ritmo_por_hora
-- ¿Se trabaja igual de rápido todo el turno? 100 = ritmo promedio de cada estación;
-- más de 100 es más lento. Se quitan la preparación y las operaciones con paro.
WITH limpia AS (
    SELECT o.estacion_id,
           FLOOR((o.inicio - t.minutos_por_dia * FLOOR(o.inicio / t.minutos_por_dia)) / 60) + 1 AS hora,
           (o.fin - o.inicio - o.preparacion) / o.unidades    AS minutos
    FROM operacion o
    CROSS JOIN turno t
    LEFT JOIN paro p ON p.estacion_id = o.estacion_id AND p.inicio = o.inicio
    WHERE o.fin IS NOT NULL AND p.id IS NULL
),
relativa AS (
    SELECT hora, 100.0 * minutos / AVG(minutos) OVER (PARTITION BY estacion_id) AS indice
    FROM limpia
)
SELECT hora,
       COUNT(*)                                               AS operaciones,
       AVG(indice)                                            AS ritmo,
       SQRT((AVG(indice * indice) - AVG(indice) * AVG(indice)) / COUNT(*)) AS error_estandar
FROM relativa
GROUP BY hora
ORDER BY hora;
