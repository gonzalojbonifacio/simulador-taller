-- Esquema del taller. Usa solo SQL común a SQLite y MySQL 8.
-- Las horas son minutos de trabajo acumulados desde el inicio de la medición.

-- Una sola fila con las reglas del taller.
CREATE TABLE turno (
    minutos_por_dia DOUBLE PRECISION NOT NULL,
    promesa_dias    DOUBLE PRECISION NOT NULL
);

CREATE TABLE estacion (
    id              INTEGER PRIMARY KEY,
    nombre          VARCHAR(40) NOT NULL UNIQUE
);

CREATE TABLE pedido (
    id              INTEGER PRIMARY KEY,
    familia         VARCHAR(40) NOT NULL,
    unidades        INTEGER NOT NULL CHECK (unidades > 0),
    llegada         DOUBLE PRECISION NOT NULL,
    liberacion      DOUBLE PRECISION,
    fin             DOUBLE PRECISION
);

-- Una fila por contenedor y estación.
CREATE TABLE operacion (
    pedido_id       INTEGER NOT NULL,
    sublote         INTEGER NOT NULL,
    estacion_id     INTEGER NOT NULL,
    unidades        INTEGER NOT NULL,
    en_cola_desde   DOUBLE PRECISION NOT NULL,
    inicio          DOUBLE PRECISION NOT NULL,
    preparacion     DOUBLE PRECISION NOT NULL,
    fin             DOUBLE PRECISION,          -- NULL = nadie anotó la hora
    PRIMARY KEY (pedido_id, sublote, estacion_id),
    FOREIGN KEY (pedido_id) REFERENCES pedido (id),
    FOREIGN KEY (estacion_id) REFERENCES estacion (id)
);

CREATE TABLE paro (
    id              INTEGER PRIMARY KEY,
    estacion_id     INTEGER NOT NULL,
    inicio          DOUBLE PRECISION NOT NULL,
    minutos         DOUBLE PRECISION NOT NULL,
    FOREIGN KEY (estacion_id) REFERENCES estacion (id)
);

-- Cronometraje de unidades sueltas.
CREATE TABLE estudio_tiempos (
    estacion_id     INTEGER NOT NULL,
    observacion     INTEGER NOT NULL,
    minutos         DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (estacion_id, observacion),
    FOREIGN KEY (estacion_id) REFERENCES estacion (id)
);

CREATE INDEX idx_operacion_estacion ON operacion (estacion_id, inicio);
