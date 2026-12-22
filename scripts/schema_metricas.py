"""Schema, validação e camada relacional (migrations + SQLite) das métricas territoriais.

Sem acesso à rede. Usa apenas a biblioteca padrão do Python (incluindo sqlite3).
"""

import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

MUNICIPIO_IBGE = "5209200"
RAIZ = Path(__file__).resolve().parent.parent
PASTA_MIGRATIONS_SQLITE = RAIZ / "banco" / "migrations" / "sqlite"

DIMENSOES_VALIDAS = ("Educação", "Cultura", "Profissão", "Demografia")
SIMBOLOS_INDISPONIVEIS = ("--", "..", "...", "X", "ND", "***")
SIMBOLOS_VALIDOS = ("", "-", *SIMBOLOS_INDISPONIVEIS)

COLUNAS_METRICAS = [
    "codigo_ibge",
    "bairro",
    "ano",
    "mes",
    "dimensao",
    "metrica",
    "segmento",
    "valor",
    "simbolo",
    "unidade",
    "fonte",
]

CHAVE_UNICA = ("codigo_ibge", "bairro", "ano", "mes", "dimensao", "metrica", "segmento")


def validar_metricas(registros, territorios_validos=None):
    """Valida schema, domínios, regra anti-zero falso e unicidade da série histórica."""
    problemas = []
    if not registros:
        return ["metricas_territoriais está vazio"]

    vistos = set()
    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_METRICAS):
            problemas.append(f"metrica[{idx}]: colunas fora do schema")
            continue

        onde = f"{r['dimensao']}/{r['bairro']}/{r['metrica']}/{r['ano']}-{r['mes']}/{r['segmento']}"
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inválido ({r['codigo_ibge']!r})")
        if not (r["bairro"] or "").strip():
            problemas.append(f"{onde}: bairro vazio")
        elif territorios_validos is not None and r["bairro"] not in territorios_validos:
            problemas.append(f"{onde}: bairro fora de territorios ({r['bairro']!r})")

        try:
            ano = int(r["ano"])
            if not 1970 <= ano <= 2100:
                problemas.append(f"{onde}: ano fora de 1970..2100 ({ano})")
        except (TypeError, ValueError):
            problemas.append(f"{onde}: ano não inteiro ({r['ano']!r})")

        try:
            mes = int(r["mes"])
            if not 0 <= mes <= 12:
                problemas.append(f"{onde}: mes fora de 0..12 ({mes})")
        except (TypeError, ValueError):
            problemas.append(f"{onde}: mes não inteiro ({r['mes']!r})")

        if r["dimensao"] not in DIMENSOES_VALIDAS:
            problemas.append(f"{onde}: dimensao inválida ({r['dimensao']!r})")
        if not (r["metrica"] or "").strip():
            problemas.append(f"{onde}: metrica vazia")
        if not (r["unidade"] or "").strip():
            problemas.append(f"{onde}: unidade vazia")
        if not (r["fonte"] or "").strip():
            problemas.append(f"{onde}: fonte vazia")

        simbolo = r["simbolo"]
        if simbolo not in SIMBOLOS_VALIDOS:
            problemas.append(f"{onde}: simbolo inválido ({simbolo!r})")

        val_txt = str(r["valor"]).strip()
        if val_txt == "":
            if not simbolo:
                problemas.append(f"{onde}: valor vazio exige simbolo oficial da fonte")
        else:
            if simbolo in SIMBOLOS_INDISPONIVEIS:
                problemas.append(f"{onde}: simbolo de ausência ({simbolo!r}) não pode acompanhar valor numérico")
            try:
                float(val_txt)
            except ValueError:
                problemas.append(f"{onde}: valor não numérico ({val_txt!r})")

        chave = tuple(str(r[c]) for c in CHAVE_UNICA)
        if chave in vistos:
            problemas.append(f"{onde}: série histórica duplicada")
        vistos.add(chave)

    return problemas


def conectar_sqlite(caminho):
    """Abre conexão SQLite com integridade referencial (FOREIGN KEY) ativada."""
    conn = sqlite3.connect(str(caminho))
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def aplicar_migracoes(conn, pasta_migrations=PASTA_MIGRATIONS_SQLITE):
    """Aplica migrations SQL em ordem crescente de versão, de forma idempotente."""
    pasta = Path(pasta_migrations)
    arquivos = sorted(pasta.glob("*.sql"))
    if not arquivos:
        raise RuntimeError(f"nenhuma migration SQL encontrada em {pasta}")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            versao          TEXT PRIMARY KEY,
            nome            TEXT NOT NULL,
            checksum_sha256 TEXT NOT NULL,
            aplicada_em     TEXT NOT NULL
        );
        """
    )
    ja_aplicadas = {
        versao: checksum
        for versao, checksum in conn.execute("SELECT versao, checksum_sha256 FROM schema_migrations")
    }

    aplicadas_agora = []
    for arq in arquivos:
        m = re.match(r"^(\d+)_", arq.name)
        if not m:
            continue
        versao = m.group(1)
        sql = arq.read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()

        if versao in ja_aplicadas:
            if ja_aplicadas[versao] != checksum:
                raise RuntimeError(
                    f"migration {arq.name} (versão {versao}) foi alterada após aplicação "
                    f"(esperado {ja_aplicadas[versao][:12]}, atual {checksum[:12]})"
                )
            continue

        conn.executescript(sql)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(
            "INSERT INTO schema_migrations (versao, nome, checksum_sha256, aplicada_em) VALUES (?, ?, ?, ?)",
            (versao, arq.name, checksum, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        aplicadas_agora.append(versao)

    return aplicadas_agora


def carregar_no_sqlite(conn, territorios, fontes, metricas, modo="estrito"):
    """Carrega territórios, fontes e métricas no SQLite em transação única.

    modo='estrito' falha com sqlite3.IntegrityError se houver duplicidade de série histórica.
    modo='upsert' atualiza valor/simbolo/unidade/fonte preservando unicidade.
    """
    if modo not in ("estrito", "upsert"):
        raise ValueError(f"modo inválido: {modo!r}")

    agora = datetime.now(timezone.utc).isoformat()
    sql_metrica = (
        """
        INSERT INTO metricas_territoriais
            (codigo_ibge, bairro, ano, mes, dimensao, metrica, segmento, valor, simbolo, unidade, fonte, criado_em)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        if modo == "estrito"
        else """
        INSERT INTO metricas_territoriais
            (codigo_ibge, bairro, ano, mes, dimensao, metrica, segmento, valor, simbolo, unidade, fonte, criado_em)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (codigo_ibge, bairro, ano, mes, dimensao, metrica, segmento) DO UPDATE SET
            valor = excluded.valor,
            simbolo = excluded.simbolo,
            unidade = excluded.unidade,
            fonte = excluded.fonte,
            criado_em = excluded.criado_em
        """
    )

    with conn:
        conn.executemany(
            """
            INSERT INTO territorios (codigo_ibge, bairro, nucleo, enderecos_cnefe, eh_municipio_total)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (codigo_ibge, bairro) DO UPDATE SET
                nucleo = excluded.nucleo,
                enderecos_cnefe = excluded.enderecos_cnefe,
                eh_municipio_total = excluded.eh_municipio_total
            """,
            [
                (
                    t["codigo_ibge"],
                    t["bairro"],
                    t["nucleo"],
                    int(t.get("enderecos_cnefe", 0)),
                    int(t.get("eh_municipio_total", 0)),
                )
                for t in territorios
            ],
        )
        conn.executemany(
            """
            INSERT INTO fontes_dados (nome, orgao, dimensao_principal, url)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (nome) DO UPDATE SET
                orgao = excluded.orgao,
                dimensao_principal = excluded.dimensao_principal,
                url = excluded.url
            """,
            [
                (f["nome"], f["orgao"], f["dimensao_principal"], f.get("url", ""))
                for f in fontes
            ],
        )
        linhas_sql = []
        for m in metricas:
            val_txt = str(m["valor"]).strip()
            valor = None if val_txt == "" else float(val_txt)
            linhas_sql.append(
                (
                    m["codigo_ibge"],
                    m["bairro"],
                    int(m["ano"]),
                    int(m["mes"]),
                    m["dimensao"],
                    m["metrica"],
                    m["segmento"],
                    valor,
                    m["simbolo"],
                    m["unidade"],
                    m["fonte"],
                    agora,
                )
            )
        conn.executemany(sql_metrica, linhas_sql)

    return len(metricas)
