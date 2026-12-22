"""Conector de ingestão demográfica e socioeconômica via APIs oficiais do IBGE.

Consome a API de Localidades e o SIDRA (Censo Demográfico 2022) para Guapó - GO (5209200):
- Localidades: hierarquia territorial oficial e distritos
- SIDRA 4714 / 4709: população total, área territorial, densidade demográfica e crescimento 2010–2022
- SIDRA 9514: pirâmide etária por sexo (21 faixas quinquenais + consolidação 0-14, 15-29, 30-59, 60+)
- SIDRA 10295: rendimento domiciliar per capita nominal médio e mediano (total e por sexo)
- SIDRA 10296: classes de rendimento domiciliar per capita (vulnerabilidade <= 1/2 SM e <= 1/4 SM)
- SIDRA 6803 / 6805 / 6892: domicílios particulares permanentes ocupados por água, esgoto e lixo

Uso:
    python scripts/baixar_ibge.py                  # baixa fontes oficiais e grava em dados/ibge/
    python scripts/baixar_ibge.py --saida teste    # grava em pasta alternativa

Usa apenas a biblioteca padrão do Python.
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from baixar_pnds import buscar_json, gravar_csv
from cache_offline import PASTA_CACHE, criar_buscador_resiliente
from schema_ibge import (
    COLUNAS_PIRAMIDE,
    COLUNAS_RENDA_FAIXAS,
    COLUNAS_SANEAMENTO,
    FAIXAS_ESTRATEGICAS,
    MUNICIPIO_IBGE,
    SEXOS_VALIDOS,
    SIMBOLOS_INDISPONIVEIS,
    validar_piramide,
    validar_renda_faixas,
    validar_resumo_demografico,
    validar_saneamento,
)

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "dados" / "ibge"
ANO_CENSO = 2022

# 21 faixas quinquenais oficiais da classificação c287 (SIDRA 9514) mapeadas nas 4 macrofaixas
FAIXAS_QUINQUENAIS_9514 = (
    ("93070", "0 a 4 anos", "0-14"),
    ("93084", "5 a 9 anos", "0-14"),
    ("93085", "10 a 14 anos", "0-14"),
    ("93086", "15 a 19 anos", "15-29"),
    ("93087", "20 a 24 anos", "15-29"),
    ("93088", "25 a 29 anos", "15-29"),
    ("93089", "30 a 34 anos", "30-59"),
    ("93090", "35 a 39 anos", "30-59"),
    ("93091", "40 a 44 anos", "30-59"),
    ("93092", "45 a 49 anos", "30-59"),
    ("93093", "50 a 54 anos", "30-59"),
    ("93094", "55 a 59 anos", "30-59"),
    ("93095", "60 a 64 anos", "60+"),
    ("93096", "65 a 69 anos", "60+"),
    ("93097", "70 a 74 anos", "60+"),
    ("93098", "75 a 79 anos", "60+"),
    ("49108", "80 a 84 anos", "60+"),
    ("49109", "85 a 89 anos", "60+"),
    ("60040", "90 a 94 anos", "60+"),
    ("60041", "95 a 99 anos", "60+"),
    ("6653", "100 anos ou mais", "60+"),
)
_SEXOS_SIDRA = {"6794": "Total", "4": "Homens", "5": "Mulheres"}

# 11 classes mutuamente exclusivas da classificação c386 (SIDRA 10296)
CLASSES_RENDA_10296 = (
    ("9692", "Sem rendimento", True, True),
    ("9681", "Até 1/4 de salário mínimo", True, True),
    ("9682", "Mais de 1/4 a 1/2 salário mínimo", True, False),
    ("9683", "Mais de 1/2 a 1 salário mínimo", False, False),
    ("9684", "Mais de 1 a 2 salários mínimos", False, False),
    ("9685", "Mais de 2 a 3 salários mínimos", False, False),
    ("9686", "Mais de 3 a 5 salários mínimos", False, False),
    ("9687", "Mais de 5 a 10 salários mínimos", False, False),
    ("9688", "Mais de 10 a 15 salários mínimos", False, False),
    ("9689", "Mais de 15 a 20 salários mínimos", False, False),
    ("9690", "Mais de 20 salários mínimos", False, False),
)

# Categorias mutuamente exclusivas de saneamento (sem duplicar subtotais hierárquicos)
CATEGORIAS_AGUA_6803 = (
    ("72144", "Possui ligação à rede geral e a utiliza como forma principal", False),
    ("72145", "Possui ligação à rede geral, mas utiliza principalmente outra forma", False),
    ("72153", "Não possui ligação com a rede geral", True),
)
CATEGORIAS_ESGOTO_6805 = (
    ("72110", "Rede geral ou pluvial", False),
    ("72111", "Fossa séptica ou fossa filtro ligada à rede", False),
    ("72112", "Fossa séptica ou fossa filtro não ligada à rede", False),
    ("72113", "Fossa rudimentar ou buraco", True),
    ("92858", "Vala", True),
    ("72114", "Rio, lago, córrego ou mar", True),
    ("72115", "Outra forma", True),
    ("92861", "Não tinham banheiro nem sanitário", True),
)
CATEGORIAS_LIXO_6892 = (
    ("72120", "Coletado no domicílio por serviço de limpeza", False),
    ("72121", "Depositado em caçamba de serviço de limpeza", False),
    ("72122", "Queimado na propriedade", True),
    ("72123", "Enterrado na propriedade", True),
    ("72124", "Jogado em terreno baldio, encosta ou área pública", True),
    ("1091", "Outro destino", True),
)


def urls_ibge(codigo_ibge=MUNICIPIO_IBGE):
    """Monta o catálogo completo de endpoints oficiais do IBGE para o município."""
    return {
        "localidades_municipio": f"https://servicodados.ibge.gov.br/api/v1/localidades/municipios/{codigo_ibge}",
        "localidades_distritos": f"https://servicodados.ibge.gov.br/api/v1/localidades/municipios/{codigo_ibge}/distritos",
        "sidra_4714": f"https://apisidra.ibge.gov.br/values/t/4714/n6/{codigo_ibge}/v/93,6318,614/p/{ANO_CENSO}",
        "sidra_4709": f"https://apisidra.ibge.gov.br/values/t/4709/n6/{codigo_ibge}/v/93,5936,10605/p/{ANO_CENSO}",
        "sidra_9514": f"https://apisidra.ibge.gov.br/values/t/9514/n6/{codigo_ibge}/v/93/p/{ANO_CENSO}/c2/all/c287/all/c286/113635",
        "sidra_10295": f"https://apisidra.ibge.gov.br/values/t/10295/n6/{codigo_ibge}/v/13604,13431,13534/p/{ANO_CENSO}/c2/all/c86/95251/c58/95253",
        "sidra_10296": f"https://apisidra.ibge.gov.br/values/t/10296/n6/{codigo_ibge}/v/13604,1013604/p/{ANO_CENSO}/c2/6794/c86/95251/c386/all",
        "sidra_6803": f"https://apisidra.ibge.gov.br/values/t/6803/n6/{codigo_ibge}/v/381,1000381/p/{ANO_CENSO}/c1821/all",
        "sidra_6805": f"https://apisidra.ibge.gov.br/values/t/6805/n6/{codigo_ibge}/v/381,1000381/p/{ANO_CENSO}/c11558/all",
        "sidra_6892": f"https://apisidra.ibge.gov.br/values/t/6892/n6/{codigo_ibge}/v/381,1000381/p/{ANO_CENSO}/c67/all",
    }


def _valor_ibge(bruto, tipo="int"):
    """Converte célula SIDRA respeitando a convenção IBGE ('-' = zero absoluto; '...','..','X' = vazio)."""
    txt = str(bruto if bruto is not None else "").strip()
    if txt == "-":
        return ("0" if tipo == "int" else "0.00"), "-"
    if txt in SIMBOLOS_INDISPONIVEIS or txt == "":
        return "", (txt or "...")
    if tipo == "int":
        return str(int(round(float(txt)))), ""
    return f"{float(txt):.2f}", ""


def interpretar_localidade(municipio_json, distritos_json, codigo_esperado=MUNICIPIO_IBGE):
    """Extrai hierarquia territorial oficial da API de Localidades do IBGE."""
    if not isinstance(municipio_json, dict) or str(municipio_json.get("id")) != str(codigo_esperado):
        raise RuntimeError(
            f"API de Localidades do IBGE não confirmou o município {codigo_esperado}: {municipio_json!r}"
        )
    micro = municipio_json.get("microrregiao") or {}
    meso = micro.get("mesorregiao") or {}
    uf = meso.get("UF") or {}
    reg = uf.get("regiao") or {}
    imediata = municipio_json.get("regiao-imediata") or {}
    intermediaria = imediata.get("regiao-intermediaria") or {}
    distritos = sorted({d["nome"] for d in (distritos_json or []) if isinstance(d, dict) and d.get("nome")})
    return {
        "municipio": municipio_json["nome"],
        "uf_sigla": uf.get("sigla", ""),
        "uf_nome": uf.get("nome", ""),
        "regiao": reg.get("nome", ""),
        "microrregiao": micro.get("nome", ""),
        "mesorregiao": meso.get("nome", ""),
        "regiao_imediata": imediata.get("nome", ""),
        "regiao_intermediaria": intermediaria.get("nome", ""),
        "distritos": distritos,
    }


def interpretar_demografia_basica(sidra_4714, sidra_4709):
    """Extrai população total, área, densidade e variação 2010–2022 (SIDRA 4714 e 4709)."""
    v4714 = {r.get("D2C"): r.get("V") for r in sidra_4714[1:]}
    v4709 = {r.get("D2C"): r.get("V") for r in sidra_4709[1:]}
    try:
        pop = int(v4714["93"])
        area = float(v4714["6318"])
        dens = float(v4714["614"])
        var_abs = int(v4709["5936"])
        cresc = float(v4709["10605"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("resposta incompleta nas tabelas SIDRA 4714/4709") from exc
    return {
        "populacao_total": pop,
        "area_km2": area,
        "densidade_demografica": dens,
        "variacao_populacao_2010_2022": var_abs,
        "taxa_crescimento_geometrico_pct": cresc,
    }


def interpretar_piramide_etaria(sidra_9514):
    """Extrai pirâmide etária quinquenal e consolida nas 4 faixas estratégicas por sexo."""
    fonte = "IBGE, Censo Demográfico 2022 (SIDRA 9514)"
    mapa_quinq = {cod: (nome, macro) for cod, nome, macro in FAIXAS_QUINQUENAIS_9514}
    valores = {}
    for r in sidra_9514[1:]:
        sexo = _SEXOS_SIDRA.get(r.get("D4C"))
        cod_id = r.get("D5C")
        if sexo and cod_id in mapa_quinq:
            val_str, _ = _valor_ibge(r.get("V"), "int")
            if val_str == "":
                raise RuntimeError(f"SIDRA 9514 trouxe valor indisponível em {cod_id}/{sexo}")
            valores[(cod_id, sexo)] = int(val_str)

    pop_total = sum(valores.get((cod, "Total"), 0) for cod, _, _ in FAIXAS_QUINQUENAIS_9514)
    if pop_total <= 0:
        raise RuntimeError("SIDRA 9514 não trouxe população nas faixas quinquenais")

    macro_somas = {(f, s): 0 for f in FAIXAS_ESTRATEGICAS for s in SEXOS_VALIDOS}
    linhas_quinq = []
    for ordem, (cod, nome, macro) in enumerate(FAIXAS_QUINQUENAIS_9514, start=1):
        for sexo in SEXOS_VALIDOS:
            if (cod, sexo) not in valores:
                raise RuntimeError(f"SIDRA 9514 sem registro para faixa {cod} ({nome}) / {sexo}")
            qtd = valores[(cod, sexo)]
            macro_somas[(macro, sexo)] += qtd
            linhas_quinq.append({
                "codigo_ibge": MUNICIPIO_IBGE,
                "ano": str(ANO_CENSO),
                "granulacao": "quinquenal",
                "faixa_etaria": nome,
                "ordem": str(ordem),
                "sexo": sexo,
                "populacao": str(qtd),
                "percentual_populacao": f"{(100.0 * qtd / pop_total):.2f}",
                "fonte": fonte,
            })

    linhas_macro = []
    faixas_resumo = {}
    for ordem, macro in enumerate(FAIXAS_ESTRATEGICAS, start=1):
        for sexo in SEXOS_VALIDOS:
            qtd = macro_somas[(macro, sexo)]
            pct = round(100.0 * qtd / pop_total, 2)
            linhas_macro.append({
                "codigo_ibge": MUNICIPIO_IBGE,
                "ano": str(ANO_CENSO),
                "granulacao": "faixa_estrategica",
                "faixa_etaria": macro,
                "ordem": str(ordem),
                "sexo": sexo,
                "populacao": str(qtd),
                "percentual_populacao": f"{pct:.2f}",
                "fonte": fonte,
            })
            if sexo == "Total":
                faixas_resumo[macro] = {"populacao": qtd, "percentual": pct}

    return linhas_macro + linhas_quinq, faixas_resumo


def interpretar_renda_per_capita(sidra_10295):
    """Extrai rendimento domiciliar per capita nominal médio e mediano (SIDRA 10295)."""
    grade = {}
    for r in sidra_10295[1:]:
        var = r.get("D2C")
        sexo = _SEXOS_SIDRA.get(r.get("D4C"))
        if var and sexo:
            grade[(var, sexo)] = r.get("V")
    try:
        universo = int(grade[("13604", "Total")])
        media = round(float(grade[("13431", "Total")]), 2)
        mediana = round(float(grade[("13534", "Total")]), 2)
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("resposta incompleta na tabela SIDRA 10295") from exc

    por_sexo = {}
    for sexo in ("Homens", "Mulheres"):
        if ("13431", sexo) in grade and ("13534", sexo) in grade:
            por_sexo[sexo] = {
                "media": round(float(grade[("13431", sexo)]), 2),
                "mediana": round(float(grade[("13534", sexo)]), 2),
            }
    return {
        "universo_moradores": universo,
        "renda_domiciliar_per_capita_media": media,
        "renda_domiciliar_per_capita_mediana": mediana,
        "por_sexo": por_sexo,
    }


def interpretar_renda_faixas(sidra_10296):
    """Extrai moradores por classes de rendimento domiciliar per capita e limiares de vulnerabilidade."""
    fonte = "IBGE, Censo Demográfico 2022 (SIDRA 10296)"
    qtds, pcts = {}, {}
    for r in sidra_10296[1:]:
        var = r.get("D2C")
        cod = r.get("D6C")
        if var == "13604" and cod:
            qtds[cod] = r.get("V")
        elif var == "1013604" and cod:
            pcts[cod] = r.get("V")

    total_str, _ = _valor_ibge(qtds.get("9680"), "int")
    if not total_str or int(total_str) <= 0:
        raise RuntimeError("SIDRA 10296 sem total de moradores (código 9680)")
    total = int(total_str)

    linhas = []
    ate_meio, ate_quarto = 0, 0
    for ordem, (cod, nome, eh_meio, eh_quarto) in enumerate(CLASSES_RENDA_10296, start=1):
        if cod not in qtds:
            raise RuntimeError(f"SIDRA 10296 sem classe de rendimento {cod} ({nome})")
        mor_str, simb_q = _valor_ibge(qtds[cod], "int")
        pct_str, simb_p = _valor_ibge(pcts.get(cod, ""), "float")
        simbolo = simb_q or simb_p
        if mor_str != "":
            qtd = int(mor_str)
            if eh_meio:
                ate_meio += qtd
            if eh_quarto:
                ate_quarto += qtd
        linhas.append({
            "codigo_ibge": MUNICIPIO_IBGE,
            "ano": str(ANO_CENSO),
            "codigo_classe": cod,
            "classe_rendimento": nome,
            "ordem": str(ordem),
            "moradores": mor_str,
            "percentual": pct_str,
            "simbolo": simbolo,
            "vulneravel_ate_meio_sm": "sim" if eh_meio else "nao",
            "extrema_vulnerabilidade_ate_quarto_sm": "sim" if eh_quarto else "nao",
            "fonte": fonte,
        })

    resumo_vuln = {
        "moradores_ate_meio_sm_ou_sem_renda": ate_meio,
        "pct_moradores_ate_meio_sm_ou_sem_renda": round(100.0 * ate_meio / total, 2),
        "moradores_ate_quarto_sm_ou_sem_renda": ate_quarto,
        "pct_moradores_ate_quarto_sm_ou_sem_renda": round(100.0 * ate_quarto / total, 2),
    }
    return linhas, resumo_vuln


def _interpretar_dimensao_saneamento(sidra_rows, dimensao, tabela, cod_total, categorias):
    fonte = f"IBGE, Censo Demográfico 2022 (SIDRA {tabela})"
    qtds, pcts = {}, {}
    for r in sidra_rows[1:]:
        var = r.get("D2C")
        cod = r.get("D4C")
        if var == "381" and cod:
            qtds[cod] = r.get("V")
        elif var == "1000381" and cod:
            pcts[cod] = r.get("V")

    total_str, _ = _valor_ibge(qtds.get(cod_total), "int")
    if not total_str or int(total_str) <= 0:
        raise RuntimeError(f"SIDRA {tabela} sem total de domicílios ({cod_total})")
    total = int(total_str)

    linhas = []
    vuln_total = 0
    for cod, nome, eh_vuln in categorias:
        if cod not in qtds:
            raise RuntimeError(f"SIDRA {tabela} sem categoria {cod} ({nome})")
        dom_str, simb_q = _valor_ibge(qtds[cod], "int")
        pct_str, simb_p = _valor_ibge(pcts.get(cod, ""), "float")
        simbolo = simb_q or simb_p
        if dom_str != "" and eh_vuln:
            vuln_total += int(dom_str)
        linhas.append({
            "codigo_ibge": MUNICIPIO_IBGE,
            "ano": str(ANO_CENSO),
            "dimensao": dimensao,
            "codigo_categoria": cod,
            "categoria": nome,
            "domicilios": dom_str,
            "percentual": pct_str,
            "simbolo": simbolo,
            "vulneravel": "sim" if eh_vuln else "nao",
            "fonte": fonte,
        })
    return linhas, total, vuln_total


def interpretar_saneamento(sidra_6803, sidra_6805, sidra_6892):
    """Extrai indicadores de água, esgotamento sanitário e destino do lixo (Censo 2022)."""
    linhas_agua, tot_agua, vuln_agua = _interpretar_dimensao_saneamento(
        sidra_6803, "abastecimento_agua", "6803", "72129", CATEGORIAS_AGUA_6803
    )
    linhas_esg, tot_esg, vuln_esg = _interpretar_dimensao_saneamento(
        sidra_6805, "esgotamento_sanitario", "6805", "46292", CATEGORIAS_ESGOTO_6805
    )
    linhas_lixo, tot_lixo, vuln_lixo = _interpretar_dimensao_saneamento(
        sidra_6892, "destino_lixo", "6892", "10972", CATEGORIAS_LIXO_6892
    )
    if len({tot_agua, tot_esg, tot_lixo}) != 1:
        raise RuntimeError(f"totais de domicílios divergentes entre 6803/6805/6892: {tot_agua}/{tot_esg}/{tot_lixo}")

    total = tot_agua
    resumo = {
        "domicilios_particulares_permanentes_ocupados": total,
        "domicilios_sem_rede_agua": vuln_agua,
        "pct_domicilios_sem_rede_agua": round(100.0 * vuln_agua / total, 2),
        "domicilios_esgotamento_inadequado": vuln_esg,
        "pct_domicilios_esgotamento_inadequado": round(100.0 * vuln_esg / total, 2),
        "domicilios_sem_coleta_lixo": vuln_lixo,
        "pct_domicilios_sem_coleta_lixo": round(100.0 * vuln_lixo / total, 2),
    }
    return linhas_agua + linhas_esg + linhas_lixo, resumo


def _gravar_json(caminho, obj):
    tmp = caminho.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(caminho)


def executar_ingestao(saida=SAIDA, buscador=buscar_json, codigo_ibge=MUNICIPIO_IBGE):
    """Executa ingestão completa das APIs do IBGE, valida contratos e grava atomicamente."""
    endpoints = urls_ibge(codigo_ibge)

    localidade = interpretar_localidade(
        buscador(endpoints["localidades_municipio"]),
        buscador(endpoints["localidades_distritos"]),
        codigo_esperado=codigo_ibge,
    )
    demografia = interpretar_demografia_basica(
        buscador(endpoints["sidra_4714"]),
        buscador(endpoints["sidra_4709"]),
    )
    piramide, faixas_resumo = interpretar_piramide_etaria(buscador(endpoints["sidra_9514"]))
    demografia["faixas_etarias"] = faixas_resumo

    renda = interpretar_renda_per_capita(buscador(endpoints["sidra_10295"]))
    renda_faixas, vuln_renda = interpretar_renda_faixas(buscador(endpoints["sidra_10296"]))
    saneamento, vuln_dom = interpretar_saneamento(
        buscador(endpoints["sidra_6803"]),
        buscador(endpoints["sidra_6805"]),
        buscador(endpoints["sidra_6892"]),
    )

    resumo = {
        "codigo_ibge": codigo_ibge,
        "ano_censo": ANO_CENSO,
        "data_da_consulta": date.today().isoformat(),
        "localidade": localidade,
        "demografia": demografia,
        "renda": renda,
        "vulnerabilidade": {**vuln_renda, **vuln_dom},
    }

    problemas = (
        validar_piramide(piramide, populacao_esperada=demografia["populacao_total"])
        + validar_renda_faixas(renda_faixas, moradores_esperados=renda["universo_moradores"])
        + validar_saneamento(saneamento, domicilios_esperados=vuln_dom["domicilios_particulares_permanentes_ocupados"])
        + validar_resumo_demografico(resumo)
    )
    if problemas:
        raise ValueError("\n".join(problemas))

    saida = Path(saida)
    saida.mkdir(parents=True, exist_ok=True)
    gravar_csv(saida / "piramide_etaria.csv", COLUNAS_PIRAMIDE, [[r[c] for c in COLUNAS_PIRAMIDE] for r in piramide])
    gravar_csv(saida / "renda_faixas.csv", COLUNAS_RENDA_FAIXAS, [[r[c] for c in COLUNAS_RENDA_FAIXAS] for r in renda_faixas])
    gravar_csv(saida / "domicilios_saneamento.csv", COLUNAS_SANEAMENTO, [[r[c] for c in COLUNAS_SANEAMENTO] for r in saneamento])
    _gravar_json(saida / "demografia_resumo.json", resumo)
    _gravar_json(
        saida / "fontes_ibge.json",
        {
            "municipio": f"{localidade['municipio']} - {localidade['uf_sigla']}",
            "codigo_ibge": codigo_ibge,
            "ano_censo": ANO_CENSO,
            "data_da_consulta": date.today().isoformat(),
            "fontes": [{"nome": nome, "url": url} for nome, url in endpoints.items()],
        },
    )
    return resumo


def main(argv=None):
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Ingere dados demográficos e socioeconômicos de Guapó - GO via APIs oficiais do IBGE."
    )
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    parser.add_argument("--cache", action="store_true", help="usa cache local com fallback em erro de rede")
    parser.add_argument("--offline", action="store_true", help="usa apenas o cache local, sem rede")
    parser.add_argument("--ttl-horas", type=float, default=168.0, help="validade do cache em horas")
    args = parser.parse_args(argv)

    buscador = (
        criar_buscador_resiliente(pasta_cache=PASTA_CACHE, ttl_horas=args.ttl_horas, somente_cache=args.offline)
        if (args.cache or args.offline)
        else buscar_json
    )
    print("Consultando APIs oficiais do IBGE (Localidades + SIDRA Censo 2022)...", flush=True)
    try:
        resumo = executar_ingestao(args.saida, buscador=buscador)
    except (RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        print("Falha na ingestão/validação; nenhum arquivo foi gravado.", file=sys.stderr)
        return 1

    dem = resumo["demografia"]
    ren = resumo["renda"]
    vul = resumo["vulnerabilidade"]
    print(
        f"Concluído em {args.saida}: {dem['populacao_total']} hab. "
        f"({dem['densidade_demografica']:.2f} hab/km²), "
        f"renda per capita média R$ {ren['renda_domiciliar_per_capita_media']:.2f}, "
        f"{vul['pct_moradores_ate_meio_sm_ou_sem_renda']:.2f}% até 1/2 SM."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
