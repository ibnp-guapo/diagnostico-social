# Schema de Métricas Territoriais e Séries Temporais — Guapó - GO (`5209200`)

Modelagem relacional padronizada para unificar os indicadores das quatro dimensões do Diagnóstico Social da IBNP (**Demografia**, **Educação**, **Cultura** e **Profissão**) em **SQLite** e **PostgreSQL**, garantindo integridade referencial e unicidade de séries históricas.

## Diagrama Entidade-Relacionamento

```mermaid
erDiagram
    schema_migrations {
        TEXT versao PK
        TEXT nome
        TEXT checksum_sha256
        TEXT aplicada_em
    }
    territorios {
        TEXT codigo_ibge PK
        TEXT bairro PK
        TEXT nucleo
        INTEGER enderecos_cnefe
        INTEGER eh_municipio_total
    }
    fontes_dados {
        TEXT nome PK
        TEXT orgao
        TEXT dimensao_principal
        TEXT url
    }
    metricas_territoriais {
        INTEGER id PK
        TEXT codigo_ibge FK
        TEXT bairro FK
        INTEGER ano
        INTEGER mes
        TEXT dimensao
        TEXT metrica
        TEXT segmento
        REAL valor
        TEXT simbolo
        TEXT unidade
        TEXT fonte FK
        TEXT criado_em
    }
    territorios ||--o{ metricas_territoriais : "codigo_ibge, bairro"
    fontes_dados ||--o{ metricas_territoriais : "fonte"
```

## Dicionário de Campos (`metricas_territoriais`)

| Campo | Tipo (SQLite / PostgreSQL) | Obrigatório | Regra / Descrição |
|---|---|---|---|
| `codigo_ibge` | `TEXT` / `CHAR(7)` | Sim | Código IBGE de 7 dígitos do município (`5209200` para Guapó - GO). |
| `bairro` | `TEXT` | Sim | Bairro normalizado de `territorios` (ou `'Município'` para agregados municipais). |
| `ano` | `INTEGER` | Sim | Ano de referência da série (`1970..2100`). |
| `mes` | `INTEGER` | Sim | `0` para séries anuais; `1..12` para séries mensais (ex.: Novo CAGED). |
| `dimensao` | `TEXT` | Sim | Domínio fechado: `'Educação'`, `'Cultura'`, `'Profissão'`, `'Demografia'`. |
| `metrica` | `TEXT` | Sim | Identificador canônico em `snake_case` (ex.: `ideb`, `mei_ativas`, `indice_acesso_lazer_800m`). |
| `segmento` | `TEXT` | Sim | Recorte opcional da série (ex.: `'0-14'`, `'Comércio'`, `'Anos Iniciais | Municipal'`); `''` quando total. |
| `valor` | `REAL` / `DOUBLE PRECISION` | Não | Valor numérico; `NULL` exclusivamente quando a fonte oficial reporta ausência/sigilo (`simbolo <> ''`). |
| `simbolo` | `TEXT` | Sim | Convenção oficial (`''`, `'-'`, `'--'`, `'..'`, `'...'`, `'X'`, `'ND'`, `'***'`). Nunca converte dado ausente em `0`. |
| `unidade` | `TEXT` | Sim | Unidade padronizada (`pessoas`, `hab/km²`, `R$`, `R$ mil`, `%`, `pontos`, `unidades`, `vinculos`, etc.). |
| `fonte` | `TEXT` | Sim | Chave estrangeira para `fontes_dados(nome)`. |

## Garantias de Integridade e Unicidade

1. **Prevenção de duplicidade de séries históricas:**
   ```sql
   UNIQUE (codigo_ibge, bairro, ano, mes, dimensao, metrica, segmento)
   ```
   O uso de `mes = 0` e `segmento = ''` em vez de `NULL` assegura comportamento idêntico de unicidade em SQLite e PostgreSQL.
2. **Integridade referencial (`FOREIGN KEY`):** toda métrica precisa referenciar um território válido em `territorios` e uma fonte oficial catalogada em `fontes_dados`.
3. **Regra anti-zero falso (`CHECK`):**
   ```sql
   CHECK ((valor IS NOT NULL AND simbolo IN ('', '-')) OR (valor IS NULL AND simbolo <> ''))
   ```
4. **Migrations versionadas e idempotentes:** `schema_migrations` registra versão e `checksum_sha256` de cada arquivo em `banco/migrations/sqlite/` (e paridade em `banco/migrations/postgres/`).

## Views Analíticas

- `vw_metricas_bairro_recente`: retorna o recorte mais recente de cada métrica por bairro (excluindo `'Município'`), pronta para o cálculo do índice composto de vulnerabilidade (#22).
- `vw_series_municipais`: retorna séries históricas municipais ordenadas cronologicamente por dimensão e métrica.

## Exemplos de Uso

```bash
# Inicializa/migra o banco SQLite local e gera o CSV consolidado das 4 dimensões
python scripts/consolidar_metricas.py

# Gera apenas o CSV consolidado (sem criar .sqlite)
python scripts/consolidar_metricas.py --sem-sqlite
```

```sql
-- Consultar todos os indicadores mais recentes do bairro Centro
SELECT dimensao, metrica, valor, unidade, ano
FROM vw_metricas_bairro_recente
WHERE bairro = 'Centro'
ORDER BY dimensao, metrica;

-- Consultar evolução mensal do saldo do Novo CAGED por setor
SELECT ano, mes, segmento, valor
FROM vw_series_municipais
WHERE dimensao = 'Profissão' AND metrica = 'caged_saldo'
ORDER BY ano, mes, segmento;
```
