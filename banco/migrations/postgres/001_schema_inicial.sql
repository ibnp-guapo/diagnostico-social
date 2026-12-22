-- Migration 001: Schema inicial de métricas territoriais e séries temporais (PostgreSQL)
-- Diagnóstico Social IBNP Guapó - GO (5209200)

CREATE TABLE IF NOT EXISTS schema_migrations (
    versao          TEXT PRIMARY KEY,
    nome            TEXT NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    aplicada_em     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS territorios (
    codigo_ibge        CHAR(7) NOT NULL CHECK (length(codigo_ibge) = 7),
    bairro             TEXT NOT NULL CHECK (length(trim(bairro)) > 0),
    nucleo             TEXT NOT NULL CHECK (length(trim(nucleo)) > 0),
    enderecos_cnefe    INTEGER NOT NULL DEFAULT 0 CHECK (enderecos_cnefe >= 0),
    eh_municipio_total SMALLINT NOT NULL DEFAULT 0 CHECK (eh_municipio_total IN (0, 1)),
    PRIMARY KEY (codigo_ibge, bairro)
);

CREATE TABLE IF NOT EXISTS fontes_dados (
    nome               TEXT PRIMARY KEY CHECK (length(trim(nome)) > 0),
    orgao              TEXT NOT NULL CHECK (length(trim(orgao)) > 0),
    dimensao_principal TEXT NOT NULL CHECK (dimensao_principal IN ('Educação', 'Cultura', 'Profissão', 'Demografia')),
    url                TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS metricas_territoriais (
    id          BIGSERIAL PRIMARY KEY,
    codigo_ibge CHAR(7) NOT NULL CHECK (length(codigo_ibge) = 7),
    bairro      TEXT NOT NULL CHECK (length(trim(bairro)) > 0),
    ano         INTEGER NOT NULL CHECK (ano BETWEEN 1970 AND 2100),
    mes         INTEGER NOT NULL DEFAULT 0 CHECK (mes BETWEEN 0 AND 12),
    dimensao    TEXT NOT NULL CHECK (dimensao IN ('Educação', 'Cultura', 'Profissão', 'Demografia')),
    metrica     TEXT NOT NULL CHECK (length(trim(metrica)) > 0),
    segmento    TEXT NOT NULL DEFAULT '',
    valor       DOUBLE PRECISION,
    simbolo     TEXT NOT NULL DEFAULT '' CHECK (simbolo IN ('', '-', '--', '..', '...', 'X', 'ND', '***')),
    unidade     TEXT NOT NULL CHECK (length(trim(unidade)) > 0),
    fonte       TEXT NOT NULL,
    criado_em   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((valor IS NOT NULL AND simbolo IN ('', '-')) OR (valor IS NULL AND simbolo <> '')),
    UNIQUE (codigo_ibge, bairro, ano, mes, dimensao, metrica, segmento),
    FOREIGN KEY (codigo_ibge, bairro) REFERENCES territorios (codigo_ibge, bairro),
    FOREIGN KEY (fonte) REFERENCES fontes_dados (nome)
);

CREATE INDEX IF NOT EXISTS idx_metricas_dimensao_ano
    ON metricas_territoriais (dimensao, ano, mes);

CREATE INDEX IF NOT EXISTS idx_metricas_bairro_dimensao
    ON metricas_territoriais (codigo_ibge, bairro, dimensao, metrica);

CREATE OR REPLACE VIEW vw_metricas_bairro_recente AS
SELECT
    m.codigo_ibge,
    m.bairro,
    t.nucleo,
    m.dimensao,
    m.metrica,
    m.segmento,
    m.ano,
    m.mes,
    m.valor,
    m.simbolo,
    m.unidade,
    m.fonte
FROM metricas_territoriais m
JOIN territorios t
    ON t.codigo_ibge = m.codigo_ibge
   AND t.bairro = m.bairro
WHERE t.eh_municipio_total = 0
  AND (m.ano * 100 + m.mes) = (
      SELECT MAX(m2.ano * 100 + m2.mes)
      FROM metricas_territoriais m2
      WHERE m2.codigo_ibge = m.codigo_ibge
        AND m2.bairro = m.bairro
        AND m2.dimensao = m.dimensao
        AND m2.metrica = m.metrica
        AND m2.segmento = m.segmento
  );

CREATE OR REPLACE VIEW vw_series_municipais AS
SELECT
    m.codigo_ibge,
    m.dimensao,
    m.metrica,
    m.segmento,
    m.ano,
    m.mes,
    m.valor,
    m.simbolo,
    m.unidade,
    m.fonte
FROM metricas_territoriais m
JOIN territorios t
    ON t.codigo_ibge = m.codigo_ibge
   AND t.bairro = m.bairro
WHERE t.eh_municipio_total = 1
ORDER BY m.dimensao, m.metrica, m.segmento, m.ano, m.mes;
