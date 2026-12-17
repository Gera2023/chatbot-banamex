-- Esquema de Neon (Postgres + pgvector) para la POC.
-- Se puede ejecutar varias veces: solo crea lo que falta.

CREATE EXTENSION IF NOT EXISTS vector;

-- Una fila por fuente: cada página web o cada PDF.
CREATE TABLE IF NOT EXISTS paginas (
    id               BIGSERIAL PRIMARY KEY,
    fuente           TEXT NOT NULL UNIQUE,          -- URL de la página o nombre del PDF
    tipo             TEXT NOT NULL CHECK (tipo IN ('web', 'pdf')),
    url              TEXT,
    titulo           TEXT,
    fecha_documento  TEXT,                          -- vigencia impresa en el PDF
    fecha_extraccion TIMESTAMPTZ NOT NULL DEFAULT now(),
    hash_contenido   TEXT NOT NULL
);

-- Fragmentos para búsqueda semántica (chunking por estructura).
CREATE TABLE IF NOT EXISTS fragmentos (
    id             BIGSERIAL PRIMARY KEY,
    pagina_id      BIGINT NOT NULL REFERENCES paginas(id) ON DELETE CASCADE,
    cuenta         TEXT NOT NULL CHECK (cuenta IN ('switch', 'micuenta', 'priority')),
    seccion        TEXT,
    subseccion     TEXT,
    tipo_contenido TEXT NOT NULL,                   -- comisiones, beneficios, requisitos, apertura...
    orden          INT NOT NULL DEFAULT 0,
    texto          TEXT NOT NULL,
    url_origen     TEXT NOT NULL,
    hash           TEXT NOT NULL UNIQUE,
    embedding      vector(1536)
);
CREATE INDEX IF NOT EXISTS fragmentos_filtros ON fragmentos (cuenta, tipo_contenido);
CREATE INDEX IF NOT EXISTS fragmentos_embedding ON fragmentos
    USING hnsw (embedding vector_cosine_ops);

-- Comisiones estructuradas (una fila por cuenta, plan, modalidad y concepto).
CREATE TABLE IF NOT EXISTS comisiones (
    id              BIGSERIAL PRIMARY KEY,
    pagina_id       BIGINT NOT NULL REFERENCES paginas(id) ON DELETE CASCADE,
    cuenta          TEXT NOT NULL CHECK (cuenta IN ('switch', 'micuenta', 'priority')),
    plan            TEXT,                           -- MiCuenta: Renta | Saldo
    modalidad       TEXT,                           -- MiCuenta: Tarjeta | Chequera | Ambos
    seccion         TEXT,
    subseccion      TEXT,
    concepto        TEXT NOT NULL,
    periodicidad    TEXT,
    aplica          BOOLEAN NOT NULL,
    monto           NUMERIC(12, 2),
    moneda          TEXT,
    valor_original  TEXT,
    notas           TEXT[],
    condiciones     TEXT,
    pagina_pdf      INT,
    url_origen      TEXT NOT NULL,
    fecha_documento TEXT
);
CREATE INDEX IF NOT EXISTS comisiones_filtros ON comisiones (cuenta, plan, modalidad);

-- Memoria de conversación por sesión (soporta varios usuarios a la vez).
CREATE TABLE IF NOT EXISTS conversaciones (
    id                 BIGSERIAL PRIMARY KEY,
    session_id         TEXT NOT NULL,
    rol                TEXT NOT NULL CHECK (rol IN ('usuario', 'bot')),
    mensaje            TEXT NOT NULL,
    intencion          TEXT,
    cuenta_activa      TEXT,
    pregunta_pendiente TEXT,
    fecha              TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS conversaciones_sesion ON conversaciones (session_id, fecha);
-- Datos del turno del bot para evaluar conversaciones offline (evals/evaluar_conversaciones.py).
ALTER TABLE conversaciones ADD COLUMN IF NOT EXISTS pregunta_completa TEXT;  -- pregunta reescrita por el clasificador
ALTER TABLE conversaciones ADD COLUMN IF NOT EXISTS fuentes JSONB;           -- URLs citadas en la respuesta
ALTER TABLE conversaciones ADD COLUMN IF NOT EXISTS contexto TEXT;           -- contexto recuperado que vio el modelo
ALTER TABLE conversaciones ADD COLUMN IF NOT EXISTS latencia_ms INT;         -- tiempo del flujo de n8n

-- Resultados de cada corrida de evals.
CREATE TABLE IF NOT EXISTS eval_runs (
    id            BIGSERIAL PRIMARY KEY,
    corrida       TEXT NOT NULL,
    fecha         TIMESTAMPTZ NOT NULL DEFAULT now(),
    versiones     JSONB,                            -- modelos y prompts usados
    pregunta_id   INT,
    pregunta      TEXT,
    respuesta     TEXT,
    contexto      JSONB,
    juez          JSONB,                            -- calificaciones y justificación
    ragas         JSONB,
    latencia_ms   INT,
    costo_usd     NUMERIC(10, 5)
);
ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS tipo TEXT;         -- golden | conversacion
ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS session_id TEXT;   -- conversación evaluada (tipo = conversacion)
ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS turno INT;         -- número de turno; NULL = calificación de toda la conversación
