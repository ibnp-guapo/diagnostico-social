"""Snapshot offline consolidado e leitor com cadeia de fallback (SQLite -> CSV -> JSON).

Audita as datas de extração de todas as fontes oficiais em dados/, gera o snapshot
estático dados/snapshot_offline.json e garante leitura resiliente sem internet.

Uso:
    python scripts/snapshot_offline.py                  # gera dados/snapshot_offline.json
    python scripts/snapshot_offline.py --saida tmp.json # destino alternativo

Sem acesso à rede. Usa apenas a biblioteca padrão do Python.
"""

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from schema_metricas import COLUNAS_METRICAS, MUNICIPIO_IBGE, conectar_sqlite

RAIZ = Path(__file__).resolve().parent.parent
SAIDA_SNAPSHOT = RAIZ / "dados" / "snapshot_offline.json"
CAMINHO_SQLITE = RAIZ / "dados" / "diagnostico_social.sqlite"
CAMINHO_CSV = RAIZ / "dados" / "metricas_territoriais.csv"

# (id, nome, dimensao, caminho_relativo_fonte, sla_dias, painel_associado)
CATALOGO_FONTES = (
    ("ibge_demografia", "IBGE — Censo 2022 e Localidades", "Demografia", "dados/ibge/fontes_ibge.json", 180, "status_dados.html"),
    ("ibge_vulnerabilidade", "IBGE — Renda, Alfabetização e Esgoto por Bairro", "Demografia", "dados/vulnerabilidade/fontes.json", 180, "index.html"),
    ("inep_educacao", "INEP — IDEB, Rendimento, Distorção e Evasão", "Educação", "dados/educacao/fontes.json", 180, "educacao.html"),
    ("inep_escolas", "INEP / IBGE — Escolas Públicas e Bairros", "Educação", "dados/educacao/fontes_escolas.json", 180, "educacao.html"),
    ("cultura_equipamentos", "IBGE / IBNP — Equipamentos de Cultura e Lazer", "Cultura", "dados/cultura/fontes_cultura.json", 180, "juventude.html"),
    ("cultura_juventude", "IBGE — Juventude e Desertos Culturais", "Cultura", "dados/cultura/fontes_juventude.json", 180, "juventude.html"),
    ("oscs_terceiro_setor", "Receita Federal — OSCs Ativas (Terceiro Setor)", "Cultura", "dados/oscs_guapo/fonte.json", 35, "terceiro_setor.html"),
    ("mte_caged_rais", "MTE — Novo CAGED e RAIS Vínculos", "Profissão", "dados/profissao/fontes_profissao.json", 45, "trabalho.html"),
    ("receita_economia_meis", "Receita Federal / IBGE — Empresas, MEIs e PIB", "Profissão", "dados/profissao/fontes_economia.json", 45, "economia.html"),
    ("mte_trabalho_regiao", "MTE / IBGE — Força de Trabalho e Qualificação", "Profissão", "dados/profissao/fontes_trabalho.json", 45, "trabalho.html"),
)

STATUS_VALIDOS = ("atualizado", "atencao", "defasado")


def classificar_frescor(dias, sla_dias):
    """Classifica o frescor de uma extração em relação ao SLA esperado em dias."""
    if dias <= sla_dias:
        return "atualizado"
    if dias <= sla_dias * 1.5:
        return "atencao"
    return "defasado"


def _extrair_data_iso(meta):
    for chave in ("data_da_consulta", "data_consulta", "consulta", "gerado_em"):
        val = meta.get(chave)
        if isinstance(val, str) and len(val) >= 10:
            return val[:10]
    return ""


def coletar_status_fontes(raiz=RAIZ, hoje=None):
    """Lê metadados de extração de todas as fontes oficiais publicadas em dados/."""
    ref = hoje or date.today()
    lista = []
    for fid, nome, dim, rel, sla, painel in CATALOGO_FONTES:
        arq = Path(raiz) / rel
        if not arq.exists():
            lista.append({
                "id": fid,
                "nome": nome,
                "dimensao": dim,
                "data_extracao": "",
                "dias_desde_extracao": None,
                "sla_dias": sla,
                "status": "defasado",
                "arquivo_fonte": rel,
                "painel": painel,
                "disponivel_offline": False,
            })
            continue
        meta = json.loads(arq.read_text(encoding="utf-8"))
        data_iso = _extrair_data_iso(meta)
        dias = max(0, (ref - date.fromisoformat(data_iso)).days) if data_iso else 9999
        lista.append({
            "id": fid,
            "nome": nome,
            "dimensao": dim,
            "data_extracao": data_iso,
            "dias_desde_extracao": dias,
            "sla_dias": sla,
            "status": classificar_frescor(dias, sla),
            "arquivo_fonte": rel,
            "painel": painel,
            "disponivel_offline": True,
        })
    return lista


def _resumir_metricas_csv(caminho_csv):
    if not caminho_csv.exists():
        return {"total_metricas": 0, "por_dimensao": {}, "indicadores_recentes": []}
    with caminho_csv.open(encoding="utf-8-sig", newline="") as f:
        linhas = list(csv.DictReader(f))

    por_dim = dict(Counter(r["dimensao"] for r in linhas))
    # Guarda o ponto mais recente de cada série (bairro, dimensao, metrica, segmento) para fallback leve em JSON
    recentes = {}
    for r in linhas:
        chave = (r["bairro"], r["dimensao"], r["metrica"], r["segmento"])
        ordem = int(r["ano"]) * 100 + int(r["mes"])
        if chave not in recentes or ordem >= recentes[chave][0]:
            recentes[chave] = (ordem, r)

    amostra_recente = [
        {c: reg[c] for c in COLUNAS_METRICAS}
        for _, reg in sorted(recentes.values(), key=lambda x: (x[1]["dimensao"], x[1]["bairro"], x[1]["metrica"], x[1]["segmento"]))
    ]
    return {
        "total_metricas": len(linhas),
        "por_dimensao": por_dim,
        "indicadores_recentes": amostra_recente,
    }


def validar_snapshot(doc):
    """Valida estrutura e consistência de dados/snapshot_offline.json."""
    problemas = []
    if not isinstance(doc, dict):
        return ["snapshot deve ser objeto JSON"]
    if doc.get("codigo_ibge") != MUNICIPIO_IBGE:
        problemas.append(f"codigo_ibge inesperado: {doc.get('codigo_ibge')!r}")
    for campo in ("gerado_em", "ultima_extracao", "extracao_mais_antiga"):
        try:
            date.fromisoformat(str(doc.get(campo, "")))
        except ValueError:
            problemas.append(f"{campo} inválido: {doc.get(campo)!r}")

    fontes = doc.get("fontes")
    if not isinstance(fontes, list) or not fontes:
        problemas.append("lista de fontes vazia")
    else:
        for f in fontes:
            if f.get("status") not in STATUS_VALIDOS:
                problemas.append(f"fonte {f.get('id')}: status inválido")
            if f.get("disponivel_offline") and not f.get("data_extracao"):
                problemas.append(f"fonte {f.get('id')}: disponivel_offline sem data_extracao")

    resumo = doc.get("resumo_territorial")
    if not isinstance(resumo, dict) or not isinstance(resumo.get("indicadores_recentes"), list):
        problemas.append("resumo_territorial inválido")
    return problemas


def gerar_snapshot_offline(raiz=RAIZ, saida=SAIDA_SNAPSHOT, hoje=None):
    """Consolida datas de extração e snapshot JSON offline validado."""
    raiz = Path(raiz)
    fontes = coletar_status_fontes(raiz, hoje=hoje)
    datas = sorted(f["data_extracao"] for f in fontes if f["data_extracao"])
    ref_iso = (hoje or date.today()).isoformat()

    doc = {
        "codigo_ibge": MUNICIPIO_IBGE,
        "municipio": "Guapó - GO",
        "gerado_em": datas[-1] if datas else ref_iso,
        "ultima_extracao": datas[-1] if datas else ref_iso,
        "extracao_mais_antiga": datas[0] if datas else ref_iso,
        "fontes": fontes,
        "resumo_territorial": _resumir_metricas_csv(raiz / "dados" / "metricas_territoriais.csv"),
    }
    problemas = validar_snapshot(doc)
    if problemas:
        raise ValueError("\n".join(problemas))

    saida = Path(saida)
    saida.parent.mkdir(parents=True, exist_ok=True)
    tmp = saida.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(saida)
    return doc


def carregar_metricas_com_fallback(
    raiz=RAIZ,
    banco_sqlite=None,
    csv_metricas=None,
    snapshot_json=None,
):
    """Carrega métricas com cadeia automática de fallback: SQLite -> CSV -> JSON snapshot."""
    raiz = Path(raiz)
    arq_db = Path(banco_sqlite) if banco_sqlite is not None else raiz / "dados" / "diagnostico_social.sqlite"
    arq_csv = Path(csv_metricas) if csv_metricas is not None else raiz / "dados" / "metricas_territoriais.csv"
    arq_snap = Path(snapshot_json) if snapshot_json is not None else raiz / "dados" / "snapshot_offline.json"

    avisos = []
    data_extracao = ""
    if arq_snap.exists():
        try:
            data_extracao = json.loads(arq_snap.read_text(encoding="utf-8")).get("ultima_extracao", "")
        except (OSError, ValueError):
            pass

    # 1. Tenta SQLite snapshot
    if arq_db.exists():
        try:
            conn = conectar_sqlite(arq_db)
            try:
                cur = conn.execute(
                    """
                    SELECT codigo_ibge, bairro, ano, mes, dimensao, metrica, segmento,
                           valor, simbolo, unidade, fonte
                    FROM metricas_territoriais
                    """
                )
                linhas = [dict(zip(COLUNAS_METRICAS, row)) for row in cur.fetchall()]
            finally:
                conn.close()
            if linhas:
                return {"origem": "sqlite", "data_extracao": data_extracao, "metricas": linhas, "avisos": avisos}
        except (sqlite3.DatabaseError, OSError) as exc:
            avisos.append(f"SQLite indisponível ({exc}); aplicando fallback local.")

    # 2. Fallback para CSV consolidado
    if arq_csv.exists():
        try:
            with arq_csv.open(encoding="utf-8-sig", newline="") as f:
                linhas = list(csv.DictReader(f))
            if linhas:
                return {"origem": "csv_fallback", "data_extracao": data_extracao, "metricas": linhas, "avisos": avisos}
        except (OSError, csv.Error) as exc:
            avisos.append(f"CSV consolidado indisponível ({exc}); aplicando fallback JSON.")

    # 3. Fallback final para snapshot JSON
    if arq_snap.exists():
        doc = json.loads(arq_snap.read_text(encoding="utf-8"))
        linhas = doc.get("resumo_territorial", {}).get("indicadores_recentes", [])
        return {
            "origem": "json_snapshot_fallback",
            "data_extracao": doc.get("ultima_extracao", ""),
            "metricas": linhas,
            "avisos": avisos,
        }

    raise RuntimeError("nenhuma camada offline disponível (SQLite, CSV ou snapshot JSON)")


def main(argv=None):
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gera snapshot offline consolidado das fontes oficiais.")
    parser.add_argument("--saida", type=Path, default=SAIDA_SNAPSHOT, help="arquivo JSON de destino")
    args = parser.parse_args(argv)

    doc = gerar_snapshot_offline(RAIZ, saida=args.saida)
    print(
        f"Snapshot gravado em {args.saida}: {len(doc['fontes'])} fontes "
        f"(extrações entre {doc['extracao_mais_antiga']} e {doc['ultima_extracao']})."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
