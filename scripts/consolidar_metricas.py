"""Consolidador offline das métricas territoriais e séries temporais de Guapó - GO.

Unifica as 4 dimensões (Demografia, Educação, Cultura e Profissão) a partir dos arquivos
oficiais já ingeridos em dados/, valida integridade/unicidade, aplica migrations no SQLite
e grava dados/metricas_territoriais.csv.

Uso:
    python scripts/consolidar_metricas.py                                        # CSV + SQLite local
    python scripts/consolidar_metricas.py --sem-sqlite                           # apenas CSV consolidado
    python scripts/consolidar_metricas.py --banco tmp/teste.sqlite --csv tmp.csv # caminhos alternativos

Sem acesso à rede. Usa apenas a biblioteca padrão do Python.
"""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

from baixar_pnds import gravar_csv
from schema_metricas import (
    COLUNAS_METRICAS,
    MUNICIPIO_IBGE,
    aplicar_migracoes,
    carregar_no_sqlite,
    conectar_sqlite,
    validar_metricas,
)

RAIZ = Path(__file__).resolve().parent.parent
SAIDA_CSV = RAIZ / "dados" / "metricas_territoriais.csv"
SAIDA_SQLITE = RAIZ / "dados" / "diagnostico_social.sqlite"

BAIRRO_MUNICIPIO = "Município"


def _ler_csv(caminho):
    with caminho.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _ler_json(caminho):
    return json.loads(caminho.read_text(encoding="utf-8"))


def _inferir_orgao(fonte):
    f = fonte.upper()
    if "IBGE" in f:
        return "IBGE"
    if "INEP" in f:
        return "INEP"
    if "MTE" in f or "CAGED" in f or "RAIS" in f:
        return "MTE"
    if "RECEITA" in f:
        return "Receita Federal"
    return "IBNP / Fontes Oficiais"


def _reg(bairro, ano, dimensao, metrica, valor, unidade, fonte, mes=0, segmento="", simbolo=""):
    val_txt = "" if valor is None else str(valor).strip()
    simb = simbolo
    if val_txt == "" and not simb:
        simb = "ND"
    return {
        "codigo_ibge": MUNICIPIO_IBGE,
        "bairro": bairro,
        "ano": str(ano),
        "mes": str(mes),
        "dimensao": dimensao,
        "metrica": metrica,
        "segmento": segmento,
        "valor": val_txt,
        "simbolo": simb,
        "unidade": unidade,
        "fonte": fonte,
    }


def coletar_territorios(raiz=RAIZ):
    """Coleta todos os territórios canônicos de Guapó (Município + bairros de bairros.geojson)."""
    bairros_geo = _ler_json(raiz / "dados" / "educacao" / "bairros.geojson")
    territorios = {
        BAIRRO_MUNICIPIO: {
            "codigo_ibge": MUNICIPIO_IBGE,
            "bairro": BAIRRO_MUNICIPIO,
            "nucleo": BAIRRO_MUNICIPIO,
            "enderecos_cnefe": 0,
            "eh_municipio_total": 1,
        }
    }
    for feat in bairros_geo.get("features", []):
        p = feat["properties"]
        territorios[p["bairro"]] = {
            "codigo_ibge": MUNICIPIO_IBGE,
            "bairro": p["bairro"],
            "nucleo": p["nucleo"],
            "enderecos_cnefe": int(p.get("total_enderecos_cnefe", 0)),
            "eh_municipio_total": 0,
        }
    territorios.setdefault(
        "Zona Rural",
        {
            "codigo_ibge": MUNICIPIO_IBGE,
            "bairro": "Zona Rural",
            "nucleo": "Zona Rural",
            "enderecos_cnefe": 0,
            "eh_municipio_total": 0,
        },
    )
    territorios.setdefault(
        "Não padronizado / Outros",
        {
            "codigo_ibge": MUNICIPIO_IBGE,
            "bairro": "Não padronizado / Outros",
            "nucleo": "Não identificado",
            "enderecos_cnefe": 0,
            "eh_municipio_total": 0,
        },
    )
    return list(territorios.values())


def _coletar_demografia(raiz):
    """Consolida indicadores da dimensão Demografia a partir de dados/ibge/."""
    resumo = _ler_json(raiz / "dados" / "ibge" / "demografia_resumo.json")
    ano = resumo["ano_censo"]
    dem = resumo["demografia"]
    ren = resumo["renda"]
    vul = resumo["vulnerabilidade"]

    f_dem = "IBGE, Censo Demográfico 2022 (SIDRA 4714/4709)"
    f_pir = "IBGE, Censo Demográfico 2022 (SIDRA 9514)"
    f_ren = "IBGE, Censo Demográfico 2022 (SIDRA 10295/10296)"
    f_san = "IBGE, Censo Demográfico 2022 (SIDRA 6803/6805/6892)"

    linhas = [
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "populacao_total", dem["populacao_total"], "pessoas", f_dem),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "area_km2", dem["area_km2"], "km²", f_dem),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "densidade_demografica", dem["densidade_demografica"], "hab/km²", f_dem),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "variacao_populacao_2010_2022", dem["variacao_populacao_2010_2022"], "pessoas", f_dem),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "taxa_crescimento_geometrico", dem["taxa_crescimento_geometrico_pct"], "%", f_dem),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "renda_domiciliar_per_capita_media", ren["renda_domiciliar_per_capita_media"], "R$", f_ren),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "renda_domiciliar_per_capita_mediana", ren["renda_domiciliar_per_capita_mediana"], "R$", f_ren),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "pct_moradores_ate_meio_sm", vul["pct_moradores_ate_meio_sm_ou_sem_renda"], "%", f_ren),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "pct_moradores_ate_quarto_sm", vul["pct_moradores_ate_quarto_sm_ou_sem_renda"], "%", f_ren),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "domicilios_ocupados", vul["domicilios_particulares_permanentes_ocupados"], "domicilios", f_san),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "pct_domicilios_sem_rede_agua", vul["pct_domicilios_sem_rede_agua"], "%", f_san),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "pct_domicilios_esgotamento_inadequado", vul["pct_domicilios_esgotamento_inadequado"], "%", f_san),
        _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "pct_domicilios_sem_coleta_lixo", vul["pct_domicilios_sem_coleta_lixo"], "%", f_san),
    ]
    for faixa, info in dem["faixas_etarias"].items():
        linhas.append(
            _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "populacao_faixa_etaria", info["populacao"], "pessoas", f_pir, segmento=faixa)
        )
        linhas.append(
            _reg(BAIRRO_MUNICIPIO, ano, "Demografia", "pct_populacao_faixa_etaria", info["percentual"], "%", f_pir, segmento=faixa)
        )
    return linhas


def _coletar_educacao(raiz):
    """Consolida séries municipais (INEP) e cobertura escolar por bairro."""
    linhas = []
    for r in _ler_csv(raiz / "dados" / "educacao" / "indicadores.csv"):
        if r["nivel"] != "município" or r["localizacao"] != "Total":
            continue
        seg = f"{r['etapa']} | {r['rede']}"
        linhas.append(
            _reg(
                BAIRRO_MUNICIPIO,
                r["ano"],
                "Educação",
                r["metrica"],
                r["valor"],
                r["unidade"],
                r["fonte"],
                segmento=seg,
                simbolo=r["simbolo"],
            )
        )

    bairros_geo = _ler_json(raiz / "dados" / "educacao" / "bairros.geojson")
    f_esc = "INEP Censo Escolar 2025 + IBGE CNEFE 2022"
    for feat in bairros_geo.get("features", []):
        p = feat["properties"]
        bairro = p["bairro"]
        linhas.append(_reg(bairro, 2025, "Educação", "escolas_publicas_total", p.get("total_escolas_no_bairro", 0), "unidades", f_esc))
        dist = p.get("distancia_escola_mais_proxima_km")
        if dist is not None:
            linhas.append(_reg(bairro, 2025, "Educação", "distancia_escola_mais_proxima_km", dist, "km", f_esc))
    return linhas


def _coletar_cultura(raiz):
    """Consolida juventude, acesso a lazer, equipamentos culturais, entorno urbano e OSCs por bairro."""
    linhas = []
    f_juv = "IBGE Censo 2022 + CNEFE 2022 (Cálculo IBNP)"
    for r in _ler_csv(raiz / "dados" / "cultura" / "juventude_bairros.csv"):
        b = r["bairro"]
        linhas.append(_reg(b, 2022, "Cultura", "jovens_12_24", r["jovens_12_24"], "pessoas", f_juv))
        linhas.append(_reg(b, 2022, "Cultura", "indice_acesso_lazer_500m", r["indice_500m"], "%", f_juv))
        linhas.append(_reg(b, 2022, "Cultura", "indice_acesso_lazer_800m", r["indice_800m"], "%", f_juv))
        linhas.append(_reg(b, 2022, "Cultura", "indice_acesso_lazer_1000m", r["indice_1000m"], "%", f_juv))
        if r.get("distancia_media_m"):
            linhas.append(_reg(b, 2022, "Cultura", "distancia_media_lazer_m", r["distancia_media_m"], "m", f_juv))

    f_cov = "IBGE CNEFE / Entorno 2022 + Curadoria IBNP"
    cov_geo = _ler_json(raiz / "dados" / "cultura" / "cobertura_bairros.geojson")
    for feat in cov_geo.get("features", []):
        p = feat["properties"]
        b = p["bairro"]
        linhas.append(_reg(b, 2022, "Cultura", "equipamentos_cultura_total", p.get("total_equipamentos_no_bairro", 0), "unidades", f_cov))
        if p.get("distancia_equipamento_mais_proximo_km") is not None:
            linhas.append(_reg(b, 2022, "Cultura", "distancia_equipamento_mais_proximo_km", p["distancia_equipamento_mais_proximo_km"], "km", f_cov))
        for campo in ("iluminacao_publica_media_pct", "pavimentacao_media_pct", "arborizacao_media_pct"):
            if p.get(campo) is not None:
                linhas.append(_reg(b, 2022, "Cultura", campo, p[campo], "%", f_cov))

    oscs = _ler_csv(raiz / "dados" / "oscs_guapo" / "oscs-padronizadas.csv")
    fonte_oscs_meta = _ler_json(raiz / "dados" / "oscs_guapo" / "fonte.json")
    ano_osc = int(str(fonte_oscs_meta.get("data_da_consulta", "2026"))[:4])
    f_osc = "Receita Federal (CNPJ via Minha Receita — OSCs ativas)"
    cont_osc = Counter(r["bairro"] for r in oscs if r.get("bairro"))
    for bairro, qtd in sorted(cont_osc.items()):
        linhas.append(_reg(bairro, ano_osc, "Cultura", "oscs_ativas", qtd, "unidades", f_osc))
    return linhas


def _coletar_profissao(raiz):
    """Consolida Novo CAGED mensal, RAIS anual, PIB/VAB, MEIs por bairro e informalidade."""
    linhas = []
    pasta = raiz / "dados" / "profissao"

    for r in _ler_csv(pasta / "caged_mensal_setor.csv"):
        ano, mes, setor, fonte = r["ano"], r["mes"], r["grande_setor"], r["fonte"]
        linhas.append(_reg(BAIRRO_MUNICIPIO, ano, "Profissão", "caged_admissoes", r["admissoes"], "vinculos", fonte, mes=mes, segmento=setor))
        linhas.append(_reg(BAIRRO_MUNICIPIO, ano, "Profissão", "caged_desligamentos", r["desligamentos"], "vinculos", fonte, mes=mes, segmento=setor))
        linhas.append(_reg(BAIRRO_MUNICIPIO, ano, "Profissão", "caged_saldo", r["saldo"], "vinculos", fonte, mes=mes, segmento=setor))

    for r in _ler_csv(pasta / "rais_estoque.csv"):
        if r["dimensao"] != "total_setor":
            continue
        ano, setor, fonte = r["ano"], r["grande_setor"], r["fonte"]
        linhas.append(_reg(BAIRRO_MUNICIPIO, ano, "Profissão", "rais_vinculos_ativos", r["vinculos_ativos"], "vinculos", fonte, segmento=setor))
        if r.get("remuneracao_media_nominal"):
            linhas.append(_reg(BAIRRO_MUNICIPIO, ano, "Profissão", "rais_remuneracao_media_nominal", r["remuneracao_media_nominal"], "R$", fonte, segmento=setor))

    for r in _ler_csv(pasta / "pib_guapo.csv"):
        ano, fonte = r["ano"], r["fonte"]
        linhas.append(_reg(BAIRRO_MUNICIPIO, ano, "Profissão", "pib_mil_reais", r["pib_mil_reais"], "R$ mil", fonte))
        for col in ("vab_agropecuaria_mil", "vab_industria_mil", "vab_servicos_privados_mil", "vab_adm_publica_mil"):
            if r.get(col):
                linhas.append(_reg(BAIRRO_MUNICIPIO, ano, "Profissão", col, r[col], "R$ mil", fonte))

    ctx = _ler_json(pasta / "informalidade_contexto.json")
    ano_eco = int(str(ctx.get("data_da_consulta", "2026"))[:4])
    f_eco = f"Receita Federal (CNPJ via Minha Receita, base {ctx.get('base_receita', '')})"
    linhas.append(_reg(BAIRRO_MUNICIPIO, ano_eco, "Profissão", "empresas_ativas_total", ctx["empresas_ativas"], "unidades", f_eco))
    linhas.append(_reg(BAIRRO_MUNICIPIO, ano_eco, "Profissão", "mei_ativas_total", ctx["mei_ativas"], "unidades", f_eco))
    linhas.append(_reg(BAIRRO_MUNICIPIO, ano_eco, "Profissão", "mei_por_1000_hab", ctx["mei_por_1000_hab"], "MEIs/1.000 hab.", f_eco))
    linhas.append(_reg(BAIRRO_MUNICIPIO, ano_eco, "Profissão", "taxa_inaptidao_mei_pct", ctx["taxa_inaptidao_mei_pct"], "%", f_eco))
    if ctx.get("razao_formalizados_por_idade_ativa_pct") is not None:
        linhas.append(
            _reg(BAIRRO_MUNICIPIO, ano_eco, "Profissão", "razao_formalizados_idade_ativa_pct", ctx["razao_formalizados_por_idade_ativa_pct"], "%", f_eco)
        )

    for r in _ler_csv(pasta / "empresas_bairros.csv"):
        b, fonte = r["bairro"], r["fonte"]
        linhas.append(_reg(b, ano_eco, "Profissão", "empresas_ativas", r["ativas_total"], "unidades", fonte))
        linhas.append(_reg(b, ano_eco, "Profissão", "mei_ativas", r["mei_ativas"], "unidades", fonte))
        linhas.append(_reg(b, ano_eco, "Profissão", "mei_inaptas_suspensas", r["mei_inaptas_suspensas"], "unidades", fonte))
        if r.get("mei_por_100_enderecos"):
            linhas.append(_reg(b, ano_eco, "Profissão", "mei_por_100_enderecos", r["mei_por_100_enderecos"], "MEIs/100 endereços", fonte))

    return linhas


def coletar_todas_metricas(raiz=RAIZ):
    """Reúne territórios, catálogo de fontes e métricas consolidadas das 4 dimensões."""
    territorios = coletar_territorios(raiz)
    metricas = (
        _coletar_demografia(raiz)
        + _coletar_educacao(raiz)
        + _coletar_cultura(raiz)
        + _coletar_profissao(raiz)
    )
    metricas.sort(
        key=lambda r: (r["dimensao"], r["bairro"], r["metrica"], r["segmento"], int(r["ano"]), int(r["mes"]))
    )

    fontes_map = {}
    for m in metricas:
        if m["fonte"] not in fontes_map:
            fontes_map[m["fonte"]] = {
                "nome": m["fonte"],
                "orgao": _inferir_orgao(m["fonte"]),
                "dimensao_principal": m["dimensao"],
                "url": "",
            }
    return territorios, sorted(fontes_map.values(), key=lambda f: f["nome"]), metricas


def consolidar(raiz=RAIZ, saida_csv=SAIDA_CSV, saida_sqlite=SAIDA_SQLITE):
    """Valida e persiste métricas consolidadas no CSV e opcionalmente no banco SQLite."""
    territorios, fontes, metricas = coletar_todas_metricas(raiz)
    nomes_territorios = {t["bairro"] for t in territorios}
    problemas = validar_metricas(metricas, territorios_validos=nomes_territorios)
    if problemas:
        raise ValueError("\n".join(problemas[:30]))

    if saida_sqlite is not None:
        saida_sqlite = Path(saida_sqlite)
        saida_sqlite.parent.mkdir(parents=True, exist_ok=True)
        conn = conectar_sqlite(saida_sqlite)
        try:
            aplicar_migracoes(conn)
            carregar_no_sqlite(conn, territorios, fontes, metricas, modo="upsert")
        finally:
            conn.close()

    if saida_csv is not None:
        saida_csv = Path(saida_csv)
        saida_csv.parent.mkdir(parents=True, exist_ok=True)
        gravar_csv(saida_csv, COLUNAS_METRICAS, [[m[c] for c in COLUNAS_METRICAS] for m in metricas])

    por_dimensao = dict(Counter(m["dimensao"] for m in metricas))
    return {
        "total_territorios": len(territorios),
        "total_fontes": len(fontes),
        "total_metricas": len(metricas),
        "por_dimensao": por_dimensao,
    }


def main(argv=None):
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Consolida métricas territoriais das 4 dimensões em CSV e SQLite."
    )
    parser.add_argument("--csv", type=Path, default=SAIDA_CSV, help="caminho do CSV consolidado")
    parser.add_argument("--banco", type=Path, default=SAIDA_SQLITE, help="caminho do banco SQLite")
    parser.add_argument("--sem-sqlite", action="store_true", help="gera apenas o CSV, sem criar SQLite")
    args = parser.parse_args(argv)

    try:
        resumo = consolidar(RAIZ, saida_csv=args.csv, saida_sqlite=None if args.sem_sqlite else args.banco)
    except (RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    det = ", ".join(f"{k}: {v}" for k, v in sorted(resumo["por_dimensao"].items()))
    print(f"Consolidadas {resumo['total_metricas']} métricas ({det}) em {args.csv}")
    if not args.sem_sqlite:
        print(f"Banco SQLite inicializado/atualizado em {args.banco}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
