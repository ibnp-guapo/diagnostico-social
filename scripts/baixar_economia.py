"""Ingestão de empresas ativas, densidade de MEIs, PIB setorial e informalidade em Guapó.

Uso:
    python scripts/baixar_economia.py                  # baixa fontes oficiais e grava em dados/profissao/
    python scripts/baixar_economia.py --saida teste    # grava em pasta alternativa

Fontes oficiais:
- Receita Federal via API Minha Receita (https://minhareceita.org/?municipio=5209200)
- IBGE SIDRA — PIB dos Municípios (tabela 5938)
- IBGE SIDRA — Censo Demográfico 2022 População por idade (tabela 9514)
- IBGE SIDRA — PNAD Contínua Goiás: informalidade e posição na ocupação (tabelas 8529 e 4097)

LGPD: nenhum CNPJ, razão social, CPF, telefone, e-mail ou endereço individual é gravado.
Usa apenas a biblioteca padrão do Python.
"""

import argparse
import csv
import json
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

from baixar_pnds import buscar_json, gravar_csv
from curadoria_terceiro_setor import BAIRROS_RECEITA
from schema_economia import (
    COLUNAS_EMPRESAS_BAIRROS,
    COLUNAS_EMPRESAS_CNAE,
    COLUNAS_EMPRESAS_EVOLUCAO,
    COLUNAS_PIB,
    validar_empresas_bairros,
    validar_empresas_cnae,
    validar_empresas_evolucao,
    validar_informalidade_contexto,
    validar_pib,
)
from schema_profissao import (
    MUNICIPIO_IBGE,
    cnae_divisao_para_grande_setor,
)

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "dados" / "profissao"
PASTA_EDUCACAO = RAIZ / "dados" / "educacao"

API_RECEITA = "https://minhareceita.org"
URL_PIB_5938 = (
    f"https://apisidra.ibge.gov.br/values/t/5938/n6/{MUNICIPIO_IBGE}"
    "/v/37,513,517,525,6575,543/p/last%2010"
)
URL_POP_9514 = (
    f"https://apisidra.ibge.gov.br/values/t/9514/n6/{MUNICIPIO_IBGE}"
    "/v/93/p/2022/c2/6794/c287/all/c286/113635"
)
URL_PNAD_TAXA_8529 = "https://apisidra.ibge.gov.br/values/t/8529/n3/52/v/12466/p/last%204"
URL_PNAD_POS_4097 = "https://apisidra.ibge.gov.br/values/t/4097/n3/52/v/4090/p/last%204/c11913/all"

SITUACOES = {1: "Nula", 2: "Ativa", 3: "Suspensa", 4: "Inapta", 8: "Baixada"}

_FAIXAS_15_64 = {
    "15 a 19 anos", "20 a 24 anos", "25 a 29 anos", "30 a 34 anos", "35 a 39 anos",
    "40 a 44 anos", "45 a 49 anos", "50 a 54 anos", "55 a 59 anos", "60 a 64 anos",
}


def _simplificar(texto):
    decomposto = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return " ".join(re.sub(r"[.\-,/]+", " ", sem_acento.upper()).split())


def _padronizar_bairro_empresa(bairro_bruto):
    """Padroniza bairro da Receita para o vocabulário de bairros.geojson com fallback seguro."""
    chave = _simplificar(bairro_bruto)
    if not chave:
        return ("Não padronizado / Outros", "Não identificado")
    if chave in BAIRROS_RECEITA:
        return BAIRROS_RECEITA[chave]

    expandido = re.sub(r"^ST\b", "SETOR", chave)
    expandido = re.sub(r"^RES\b", "RESIDENCIAL", expandido)
    expandido = re.sub(r"^JD\b", "JARDIM", expandido)
    expandido = re.sub(r"^VL\b", "VILA", expandido)
    expandido = re.sub(r"^(?:CJ|CONJ)\b", "CONJUNTO", expandido)
    expandido = re.sub(r"^(?:LT|LOT)\b", "LOTEAMENTO", expandido)
    expandido = re.sub(r"^Z\s+RURAL$", "ZONA RURAL", expandido)
    if expandido in BAIRROS_RECEITA:
        return BAIRROS_RECEITA[expandido]

    sem_prefixo = re.sub(r"^(?:SETOR|BAIRRO|RESIDENCIAL|CONJUNTO|LOTEAMENTO)\s+", "", expandido)
    if sem_prefixo in BAIRROS_RECEITA:
        return BAIRROS_RECEITA[sem_prefixo]

    if any(k in expandido for k in ("ZONA RURAL", "FAZENDA", "CHACARA", "SITIO", "ESTRADA", "RODOVIA", "CORREGO")):
        return ("Zona Rural", "Zona Rural")
    return ("Não padronizado / Outros", "Não identificado")


def _classificar_porte(eh_mei, porte_bruto):
    if eh_mei:
        return "MEI"
    p = _simplificar(porte_bruto)
    if "MICRO" in p:
        return "Microempresa (não MEI)"
    if "PEQUENO" in p:
        return "Pequeno Porte"
    return "Demais"


def classificar_estabelecimento(reg):
    """Extrai apenas atributos agregáveis de um registro da Receita (descarta dados pessoais)."""
    sit_cod = reg.get("situacao_cadastral")
    try:
        sit_cod = int(sit_cod)
    except (TypeError, ValueError):
        sit_cod = 0
    situacao = SITUACOES.get(sit_cod, "Outra")

    eh_mei = (reg.get("opcao_pelo_mei") is True) or (
        situacao == "Baixada" and bool(reg.get("data_opcao_pelo_mei"))
    )
    tipo_empresa = _classificar_porte(eh_mei, reg.get("porte") or "")

    cnae_raw = reg.get("cnae_fiscal")
    digitos = "".join(c for c in str(cnae_raw or "") if c.isdigit())
    if digitos and int(digitos) > 0:
        cnae_codigo = digitos.zfill(7)[:7]
        cnae_divisao = cnae_codigo[:2]
        grande_setor = cnae_divisao_para_grande_setor(cnae_codigo)
        cnae_desc = " ".join((reg.get("cnae_fiscal_descricao") or "").split()) or f"CNAE {cnae_codigo}"
    else:
        cnae_codigo = "0000000"
        cnae_divisao = "00"
        grande_setor = "Não identificado"
        cnae_desc = "Não informado"

    data_ini = str(reg.get("data_inicio_atividade") or "").strip()
    m_ano = re.match(r"^((?:19|20)\d\d)", data_ini)
    ano_abertura = int(m_ano.group(1)) if m_ano else None

    bairro, nucleo = _padronizar_bairro_empresa(reg.get("bairro") or "")

    return {
        "situacao": situacao,
        "eh_mei": eh_mei,
        "tipo_empresa": tipo_empresa,
        "grande_setor": grande_setor,
        "cnae_divisao": cnae_divisao,
        "cnae_codigo": cnae_codigo,
        "cnae_descricao": cnae_desc,
        "ano_abertura": ano_abertura,
        "bairro": bairro,
        "nucleo": nucleo,
    }


def agregar_estabelecimentos(estabelecimentos, bairros_geo, base_receita):
    """Agrega estabelecimentos classificados por CNAE, evolução anual e bairro."""
    enderecos_por_bairro = {
        f["properties"]["bairro"]: int(f["properties"].get("total_enderecos_cnefe", 0))
        for f in bairros_geo.get("features", [])
    }
    fonte = f"Receita Federal (CNPJ via Minha Receita, base {base_receita})"

    cnae_baldes = {}
    evol_baldes = {}
    bairro_baldes = {}
    resumo = {
        "total_cadastrados": len(estabelecimentos),
        "ativas_total": 0,
        "mei_ativas": 0,
        "me_nao_mei_ativas": 0,
        "epp_ativas": 0,
        "demais_ativas": 0,
        "mei_inaptas_suspensas": 0,
        "mei_baixadas": 0,
        "bairros_padronizados_ativas": 0,
    }

    for e in estabelecimentos:
        ativa = e["situacao"] == "Ativa"
        mei = e["eh_mei"]
        inapta_susp = e["situacao"] in ("Inapta", "Suspensa")
        baixada = e["situacao"] == "Baixada"

        # 1. Balde CNAE (inclui todas ativas e MEIs inaptas/baixadas para análise de vulnerabilidade)
        if ativa or (mei and (inapta_susp or baixada)):
            k_cnae = (e["grande_setor"], e["cnae_divisao"], e["cnae_codigo"])
            b = cnae_baldes.setdefault(k_cnae, [e["cnae_descricao"], 0, 0, 0, 0, 0, 0, 0])
            if ativa:
                b[1] += 1
                if e["tipo_empresa"] == "MEI":
                    b[2] += 1
                elif e["tipo_empresa"] == "Microempresa (não MEI)":
                    b[3] += 1
                elif e["tipo_empresa"] == "Pequeno Porte":
                    b[4] += 1
                else:
                    b[5] += 1
            elif mei and inapta_susp:
                b[6] += 1
            elif mei and baixada:
                b[7] += 1

        # 2. Balde Evolução anual
        ano_str = str(e["ano_abertura"]) if e["ano_abertura"] is not None else "Não informado"
        k_ev = (ano_str, e["grande_setor"])
        ev = evol_baldes.setdefault(k_ev, [0, 0, 0, 0])
        ev[0] += 1
        if mei:
            ev[1] += 1
        if ativa:
            ev[2] += 1
            if mei:
                ev[3] += 1

        # 3. Balde Bairro
        if ativa or (mei and inapta_susp):
            k_bai = (e["bairro"], e["nucleo"])
            bb = bairro_baldes.setdefault(k_bai, [0, 0, 0, 0])  # ativas, mei_at, nao_mei_at, mei_inap
            if ativa:
                bb[0] += 1
                if mei:
                    bb[1] += 1
                else:
                    bb[2] += 1
            elif mei and inapta_susp:
                bb[3] += 1

        # Resumo global
        if ativa:
            resumo["ativas_total"] += 1
            if e["bairro"] != "Não padronizado / Outros":
                resumo["bairros_padronizados_ativas"] += 1
            if e["tipo_empresa"] == "MEI":
                resumo["mei_ativas"] += 1
            elif e["tipo_empresa"] == "Microempresa (não MEI)":
                resumo["me_nao_mei_ativas"] += 1
            elif e["tipo_empresa"] == "Pequeno Porte":
                resumo["epp_ativas"] += 1
            else:
                resumo["demais_ativas"] += 1
        elif mei and inapta_susp:
            resumo["mei_inaptas_suspensas"] += 1
        elif mei and baixada:
            resumo["mei_baixadas"] += 1

    # Garante todos os bairros oficiais de bairros.geojson presentes mesmo com 0 empresas
    for feat in bairros_geo.get("features", []):
        props = feat["properties"]
        bairro_baldes.setdefault((props["bairro"], props["nucleo"]), [0, 0, 0, 0])

    linhas_cnae = []
    for (setor, div, cod), (desc, at, mei, me, epp, dem, inap, baix) in sorted(
        cnae_baldes.items(), key=lambda x: (-x[1][1], -x[1][2], x[0])
    ):
        linhas_cnae.append({
            "codigo_ibge": MUNICIPIO_IBGE,
            "grande_setor": setor,
            "cnae_divisao": div,
            "cnae_codigo": cod,
            "cnae_descricao": desc,
            "ativas_total": str(at),
            "mei_ativas": str(mei),
            "me_nao_mei_ativas": str(me),
            "epp_ativas": str(epp),
            "demais_ativas": str(dem),
            "mei_inaptas_suspensas": str(inap),
            "mei_baixadas": str(baix),
            "fonte": fonte,
        })

    linhas_evol = []
    for (ano_str, setor), (ab_t, ab_m, at_t, at_m) in sorted(evol_baldes.items()):
        linhas_evol.append({
            "codigo_ibge": MUNICIPIO_IBGE,
            "ano_abertura": ano_str,
            "grande_setor": setor,
            "aberturas_total": str(ab_t),
            "aberturas_mei": str(ab_m),
            "ativas_hoje_total": str(at_t),
            "ativas_hoje_mei": str(at_m),
            "fonte": fonte,
        })

    linhas_bairros = []
    for (bairro, nucleo), (at, mei, nmei, inap) in sorted(
        bairro_baldes.items(), key=lambda x: (-x[1][0], x[0])
    ):
        ends = enderecos_por_bairro.get(bairro, 0)
        dens = f"{(100.0 * mei / ends):.2f}" if ends > 0 else ""
        linhas_bairros.append({
            "codigo_ibge": MUNICIPIO_IBGE,
            "bairro": bairro,
            "nucleo": nucleo,
            "ativas_total": str(at),
            "mei_ativas": str(mei),
            "nao_mei_ativas": str(nmei),
            "mei_inaptas_suspensas": str(inap),
            "enderecos_cnefe": str(ends),
            "mei_por_100_enderecos": dens,
            "fonte": fonte,
        })

    return linhas_cnae, linhas_evol, linhas_bairros, resumo


def interpretar_pib_sidra(linhas_sidra):
    """Interpreta resposta JSON da tabela SIDRA 5938 (PIB dos Municípios)."""
    mapa_vars = {
        "37": "pib_mil_reais",
        "513": "vab_agropecuaria_mil",
        "517": "vab_industria_mil",
        "6575": "vab_servicos_privados_mil",
        "525": "vab_adm_publica_mil",
        "543": "impostos_liquidos_mil",
    }
    por_ano = {}
    for row in linhas_sidra[1:]:
        var = row.get("D2C")
        ano = row.get("D3C")
        if var in mapa_vars and ano:
            bruto = str(row.get("V", "")).strip()
            valor = "" if bruto in ("", "...", "..", "-", "X") else bruto
            por_ano.setdefault(ano, {})[mapa_vars[var]] = valor

    registros = []
    for ano in sorted(por_ano):
        vals = por_ano[ano]
        if vals.get("pib_mil_reais"):
            registros.append({
                "codigo_ibge": MUNICIPIO_IBGE,
                "ano": ano,
                **{campo: vals.get(campo, "") for campo in mapa_vars.values()},
                "fonte": "IBGE, PIB dos Municípios (SIDRA 5938)",
            })
    return registros


def interpretar_populacao_censo(linhas_sidra):
    """Extrai população total e população em idade ativa (15 a 64 anos) da tabela SIDRA 9514."""
    total, pop_15_64 = None, 0
    for row in linhas_sidra[1:]:
        cod = row.get("D5C")
        nome = (row.get("D5N") or "").strip()
        val_txt = (row.get("V") or "").strip()
        try:
            val = int(val_txt)
        except ValueError:
            continue
        if cod == "100362" or nome == "Total":
            total = val
        elif nome in _FAIXAS_15_64:
            pop_15_64 += val
    if not total or not pop_15_64:
        raise RuntimeError("não foi possível extrair população total e 15–64 anos do Censo 2022")
    return {"populacao_total": total, "populacao_15_64": pop_15_64}


def interpretar_pnad_goias(linhas_taxa, linhas_posicao):
    """Extrai série recente de informalidade e posição na ocupação em Goiás (PNAD Contínua)."""
    serie_taxa = []
    for row in linhas_taxa[1:]:
        try:
            serie_taxa.append({
                "codigo_trimestre": row["D3C"],
                "trimestre": row["D3N"],
                "taxa_informalidade_pct": float(row["V"]),
            })
        except (KeyError, ValueError):
            continue
    serie_taxa.sort(key=lambda x: x["codigo_trimestre"])
    if not serie_taxa:
        raise RuntimeError("não foi possível ler a taxa de informalidade da PNAD Contínua (GO)")
    ultimo = serie_taxa[-1]

    pos_ultimo = {}
    for row in linhas_posicao[1:]:
        if row.get("D3C") != ultimo["codigo_trimestre"]:
            continue
        try:
            pos_ultimo[row["D4C"]] = int(row["V"])
        except (KeyError, ValueError):
            continue

    total_ocup = pos_ultimo.get("96165", 0)
    conta_prop = pos_ultimo.get("96171", 0)
    return {
        "abrangencia": "Goiás (referência estadual — PNAD Contínua não publica recorte municipal de Guapó)",
        "ultimo_trimestre": ultimo["trimestre"],
        "taxa_informalidade_pct": ultimo["taxa_informalidade_pct"],
        "serie_informalidade": serie_taxa,
        "ocupados_total_mil": total_ocup,
        "conta_propria_mil": conta_prop,
        "conta_propria_pct": round(100.0 * conta_prop / total_ocup, 1) if total_ocup else None,
        "privado_sem_carteira_mil": pos_ultimo.get("31723", 0),
        "domestico_sem_carteira_mil": pos_ultimo.get("31726", 0),
        "familiar_auxiliar_mil": pos_ultimo.get("31731", 0),
        "fonte": "IBGE, PNAD Contínua Trimestral (SIDRA 8529 e 4097 — UF Goiás)",
    }


def consultar_minha_receita_municipio():
    """Pagina todos os CNPJs de Guapó na API Minha Receita, descartando dados pessoais."""
    parametros = {"municipio": MUNICIPIO_IBGE}
    classificados = []
    paginas = 0
    while True:
        pagina = buscar_json(f"{API_RECEITA}/?{urlencode(parametros)}")
        dados = pagina.get("data", [])
        for reg in dados:
            classificados.append(classificar_estabelecimento(reg))
        paginas += 1
        if paginas % 10 == 0:
            print(f"  {paginas} páginas lidas ({len(classificados)} registros agregados)...", flush=True)
        if not pagina.get("cursor"):
            break
        parametros["cursor"] = pagina["cursor"]
    if not classificados:
        raise RuntimeError("Minha Receita não devolveu nenhum estabelecimento para Guapó")
    return classificados


def _ler_estoque_rais_local(pasta):
    caminho = pasta / "rais_estoque.csv"
    if not caminho.exists():
        return None, None
    with caminho.open(encoding="utf-8-sig", newline="") as f:
        linhas = [r for r in csv.DictReader(f) if r["dimensao"] == "total_setor"]
    if not linhas:
        return None, None
    ultimo_ano = max(int(r["ano"]) for r in linhas)
    total = sum(int(r["vinculos_ativos"]) for r in linhas if int(r["ano"]) == ultimo_ano)
    return ultimo_ano, total


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Mapeia setores econômicos, densidade de MEIs, PIB e informalidade em Guapó."
    )
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()

    bairros_geo = json.loads((PASTA_EDUCACAO / "bairros.geojson").read_text(encoding="utf-8"))

    print("Consultando estabelecimentos e MEIs de Guapó na API Minha Receita...", flush=True)
    base_receita = buscar_json(f"{API_RECEITA}/updated")["message"]
    estabelecimentos = consultar_minha_receita_municipio()
    print(f"  {len(estabelecimentos)} registros processados (base Receita {base_receita})", flush=True)

    cnae, evolucao, bairros, resumo = agregar_estabelecimentos(estabelecimentos, bairros_geo, base_receita)

    print("Consultando PIB Municipal (IBGE SIDRA 5938)...", flush=True)
    pib = interpretar_pib_sidra(buscar_json(URL_PIB_5938))

    print("Consultando Censo 2022 População (IBGE SIDRA 9514)...", flush=True)
    pop = interpretar_populacao_censo(buscar_json(URL_POP_9514))

    print("Consultando PNAD Contínua Goiás (IBGE SIDRA 8529 e 4097)...", flush=True)
    pnad_go = interpretar_pnad_goias(buscar_json(URL_PNAD_TAXA_8529), buscar_json(URL_PNAD_POS_4097))

    ano_rais, vinculos_rais = _ler_estoque_rais_local(SAIDA)
    mei_at = resumo["mei_ativas"]
    mei_inap = resumo["mei_inaptas_suspensas"]
    mei_baix = resumo["mei_baixadas"]
    denom_vuln = mei_at + mei_inap
    taxa_inaptidao_mei = round(100.0 * mei_inap / denom_vuln, 1) if denom_vuln else 0.0

    # Vulnerabilidade por grande setor
    vuln_setor = {}
    for r in cnae:
        s = r["grande_setor"]
        a0, i0, b0 = vuln_setor.get(s, (0, 0, 0))
        vuln_setor[s] = (a0 + int(r["mei_ativas"]), i0 + int(r["mei_inaptas_suspensas"]), b0 + int(r["mei_baixadas"]))
    vulnerabilidade_por_setor = [
        {
            "grande_setor": s,
            "mei_ativas": a,
            "mei_inaptas_suspensas": i,
            "mei_baixadas": b,
            "taxa_inaptidao_pct": round(100.0 * i / (a + i), 1) if (a + i) else 0.0,
        }
        for s, (a, i, b) in sorted(vuln_setor.items(), key=lambda x: -(x[1][0] + x[1][1]))
    ]

    contexto = {
        "codigo_ibge": MUNICIPIO_IBGE,
        "municipio": "Guapó - GO",
        "data_da_consulta": date.today().isoformat(),
        "base_receita": base_receita,
        "populacao_total": pop["populacao_total"],
        "populacao_15_64": pop["populacao_15_64"],
        "empresas_ativas": resumo["ativas_total"],
        "mei_ativas": mei_at,
        "participacao_mei_pct": round(100.0 * mei_at / resumo["ativas_total"], 1) if resumo["ativas_total"] else 0.0,
        "mei_por_1000_hab": round(1000.0 * mei_at / pop["populacao_total"], 1),
        "mei_por_1000_idade_ativa": round(1000.0 * mei_at / pop["populacao_15_64"], 1),
        "rais_ano_referencia": ano_rais,
        "rais_vinculos_ativos": vinculos_rais,
        "formalizados_rais_mais_mei": (vinculos_rais + mei_at) if vinculos_rais is not None else None,
        "razao_formalizados_por_idade_ativa_pct": (
            round(100.0 * (vinculos_rais + mei_at) / pop["populacao_15_64"], 1)
            if vinculos_rais is not None
            else None
        ),
        "mei_inaptas_suspensas": mei_inap,
        "mei_baixadas": mei_baix,
        "taxa_inaptidao_mei_pct": taxa_inaptidao_mei,
        "vulnerabilidade_por_setor": vulnerabilidade_por_setor,
        "pnad_goias": pnad_go,
    }

    problemas = (
        validar_empresas_cnae(cnae)
        + validar_empresas_evolucao(evolucao, cnae)
        + validar_empresas_bairros(bairros, cnae)
        + validar_pib(pib)
        + validar_informalidade_contexto(contexto)
    )
    if problemas:
        print("\n".join(problemas[:30]), file=sys.stderr)
        print(f"{len(problemas)} problemas de validação; nada foi gravado.", file=sys.stderr)
        return 1

    args.saida.mkdir(parents=True, exist_ok=True)
    gravar_csv(args.saida / "empresas_cnae.csv", COLUNAS_EMPRESAS_CNAE, [[r[c] for c in COLUNAS_EMPRESAS_CNAE] for r in cnae])
    gravar_csv(args.saida / "empresas_evolucao_anual.csv", COLUNAS_EMPRESAS_EVOLUCAO, [[r[c] for c in COLUNAS_EMPRESAS_EVOLUCAO] for r in evolucao])
    gravar_csv(args.saida / "empresas_bairros.csv", COLUNAS_EMPRESAS_BAIRROS, [[r[c] for c in COLUNAS_EMPRESAS_BAIRROS] for r in bairros])
    gravar_csv(args.saida / "pib_guapo.csv", COLUNAS_PIB, [[r[c] for c in COLUNAS_PIB] for r in pib])

    def _gravar_json(caminho, obj):
        tmp = caminho.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(caminho)

    _gravar_json(args.saida / "informalidade_contexto.json", contexto)
    _gravar_json(
        args.saida / "fontes_economia.json",
        {
            "municipio": "Guapó - GO",
            "codigo_ibge": MUNICIPIO_IBGE,
            "data_da_consulta": date.today().isoformat(),
            "base_receita": base_receita,
            "resumo": resumo,
            "fontes": [
                {"nome": "Receita Federal (CNPJ) via Minha Receita", "url": f"{API_RECEITA}/?municipio={MUNICIPIO_IBGE}"},
                {"nome": "IBGE — PIB dos Municípios (SIDRA 5938)", "url": URL_PIB_5938},
                {"nome": "IBGE — Censo 2022 População (SIDRA 9514)", "url": URL_POP_9514},
                {"nome": "IBGE — PNAD Contínua Informalidade GO (SIDRA 8529)", "url": URL_PNAD_TAXA_8529},
                {"nome": "IBGE — PNAD Contínua Posição na Ocupação GO (SIDRA 4097)", "url": URL_PNAD_POS_4097},
            ],
        },
    )
    print(
        f"Concluído em {args.saida}: {resumo['ativas_total']} empresas ativas "
        f"({resumo['mei_ativas']} MEIs, {contexto['mei_por_1000_hab']} MEIs/1.000 hab.), "
        f"{len(cnae)} CNAEs e {len(pib)} anos de PIB."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
