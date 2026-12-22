"""Schema e validações dos dados econômicos, densidade de MEIs e PIB de Guapó - GO.

Sem acesso à rede. Usa apenas a biblioteca padrão do Python.
"""

import re

from schema_profissao import GRANDES_SETORES, MUNICIPIO_IBGE

COLUNAS_EMPRESAS_CNAE = [
    "codigo_ibge",
    "grande_setor",
    "cnae_divisao",
    "cnae_codigo",
    "cnae_descricao",
    "ativas_total",
    "mei_ativas",
    "me_nao_mei_ativas",
    "epp_ativas",
    "demais_ativas",
    "mei_inaptas_suspensas",
    "mei_baixadas",
    "fonte",
]

COLUNAS_EMPRESAS_EVOLUCAO = [
    "codigo_ibge",
    "ano_abertura",
    "grande_setor",
    "aberturas_total",
    "aberturas_mei",
    "ativas_hoje_total",
    "ativas_hoje_mei",
    "fonte",
]

COLUNAS_EMPRESAS_BAIRROS = [
    "codigo_ibge",
    "bairro",
    "nucleo",
    "ativas_total",
    "mei_ativas",
    "nao_mei_ativas",
    "mei_inaptas_suspensas",
    "enderecos_cnefe",
    "mei_por_100_enderecos",
    "fonte",
]

COLUNAS_PIB = [
    "codigo_ibge",
    "ano",
    "pib_mil_reais",
    "vab_agropecuaria_mil",
    "vab_industria_mil",
    "vab_servicos_privados_mil",
    "vab_adm_publica_mil",
    "impostos_liquidos_mil",
    "fonte",
]


def _int_nao_neg(valor, onde, campo, problemas):
    try:
        n = int(valor)
    except (TypeError, ValueError):
        problemas.append(f"{onde}: {campo} não inteiro ({valor!r})")
        return None
    if n < 0:
        problemas.append(f"{onde}: {campo} negativo ({n})")
        return None
    return n


def validar_empresas_cnae(registros):
    """Valida schema e invariantes de empresas_cnae.csv."""
    problemas = []
    if not registros:
        return ["empresas_cnae está vazio"]

    vistos = set()
    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_EMPRESAS_CNAE):
            problemas.append(f"cnae[{idx}]: colunas fora do schema")
            continue
        onde = f"{r['grande_setor']}/{r['cnae_codigo']}"
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado")
        if r["grande_setor"] not in GRANDES_SETORES:
            problemas.append(f"{onde}: grande_setor inválido {r['grande_setor']!r}")
        if not re.fullmatch(r"\d{7}", r["cnae_codigo"]):
            problemas.append(f"{onde}: cnae_codigo inválido {r['cnae_codigo']!r}")
        if not (r["cnae_descricao"] or "").strip():
            problemas.append(f"{onde}: cnae_descricao vazia")

        chave = (r["grande_setor"], r["cnae_codigo"])
        if chave in vistos:
            problemas.append(f"{onde}: registro duplicado")
        vistos.add(chave)

        ativas = _int_nao_neg(r["ativas_total"], onde, "ativas_total", problemas)
        mei = _int_nao_neg(r["mei_ativas"], onde, "mei_ativas", problemas)
        me = _int_nao_neg(r["me_nao_mei_ativas"], onde, "me_nao_mei_ativas", problemas)
        epp = _int_nao_neg(r["epp_ativas"], onde, "epp_ativas", problemas)
        dem = _int_nao_neg(r["demais_ativas"], onde, "demais_ativas", problemas)
        _int_nao_neg(r["mei_inaptas_suspensas"], onde, "mei_inaptas_suspensas", problemas)
        _int_nao_neg(r["mei_baixadas"], onde, "mei_baixadas", problemas)

        if None not in (ativas, mei, me, epp, dem) and ativas != mei + me + epp + dem:
            problemas.append(f"{onde}: ativas_total ({ativas}) diverge da soma por porte")

    return problemas


def validar_empresas_evolucao(registros, registros_cnae=None):
    """Valida evolução anual de aberturas e conservação de ativas contra empresas_cnae."""
    problemas = []
    if not registros:
        return ["empresas_evolucao_anual está vazio"]

    vistos = set()
    soma_ativas, soma_mei = 0, 0
    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_EMPRESAS_EVOLUCAO):
            problemas.append(f"evolucao[{idx}]: colunas fora do schema")
            continue
        onde = f"{r['ano_abertura']}/{r['grande_setor']}"
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado")
        if r["ano_abertura"] != "Não informado" and not re.fullmatch(r"(?:19|20)\d\d", str(r["ano_abertura"])):
            problemas.append(f"{onde}: ano_abertura inválido {r['ano_abertura']!r}")
        if r["grande_setor"] not in GRANDES_SETORES:
            problemas.append(f"{onde}: grande_setor inválido")

        chave = (str(r["ano_abertura"]), r["grande_setor"])
        if chave in vistos:
            problemas.append(f"{onde}: registro duplicado")
        vistos.add(chave)

        ab_tot = _int_nao_neg(r["aberturas_total"], onde, "aberturas_total", problemas)
        ab_mei = _int_nao_neg(r["aberturas_mei"], onde, "aberturas_mei", problemas)
        at_tot = _int_nao_neg(r["ativas_hoje_total"], onde, "ativas_hoje_total", problemas)
        at_mei = _int_nao_neg(r["ativas_hoje_mei"], onde, "ativas_hoje_mei", problemas)
        if None not in (ab_tot, ab_mei, at_tot, at_mei):
            if ab_mei > ab_tot:
                problemas.append(f"{onde}: aberturas_mei ({ab_mei}) > aberturas_total ({ab_tot})")
            if at_tot > ab_tot:
                problemas.append(f"{onde}: ativas_hoje_total ({at_tot}) > aberturas_total ({ab_tot})")
            if at_mei > ab_mei:
                problemas.append(f"{onde}: ativas_hoje_mei ({at_mei}) > aberturas_mei ({ab_mei})")
            if at_mei > at_tot:
                problemas.append(f"{onde}: ativas_hoje_mei ({at_mei}) > ativas_hoje_total ({at_tot})")
            soma_ativas += at_tot
            soma_mei += at_mei

    if registros_cnae is not None:
        esp_ativas = sum(int(r["ativas_total"]) for r in registros_cnae)
        esp_mei = sum(int(r["mei_ativas"]) for r in registros_cnae)
        if soma_ativas != esp_ativas:
            problemas.append(f"evolucao soma ativas ({soma_ativas}) diverge de cnae ({esp_ativas})")
        if soma_mei != esp_mei:
            problemas.append(f"evolucao soma MEI ativas ({soma_mei}) diverge de cnae ({esp_mei})")

    return problemas


def validar_empresas_bairros(registros, registros_cnae=None):
    """Valida distribuição por bairro e conservação de totais contra empresas_cnae."""
    problemas = []
    if not registros:
        return ["empresas_bairros está vazio"]

    vistos = set()
    soma_ativas, soma_mei = 0, 0
    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_EMPRESAS_BAIRROS):
            problemas.append(f"bairros[{idx}]: colunas fora do schema")
            continue
        onde = r["bairro"] or f"bairros[{idx}]"
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado")
        if not (r["bairro"] or "").strip() or not (r["nucleo"] or "").strip():
            problemas.append(f"{onde}: bairro ou nucleo vazio")
        if r["bairro"] in vistos:
            problemas.append(f"{onde}: bairro duplicado")
        vistos.add(r["bairro"])

        ativas = _int_nao_neg(r["ativas_total"], onde, "ativas_total", problemas)
        mei = _int_nao_neg(r["mei_ativas"], onde, "mei_ativas", problemas)
        nao_mei = _int_nao_neg(r["nao_mei_ativas"], onde, "nao_mei_ativas", problemas)
        _int_nao_neg(r["mei_inaptas_suspensas"], onde, "mei_inaptas_suspensas", problemas)
        _int_nao_neg(r["enderecos_cnefe"], onde, "enderecos_cnefe", problemas)
        if None not in (ativas, mei, nao_mei):
            if ativas != mei + nao_mei:
                problemas.append(f"{onde}: ativas_total ({ativas}) != mei ({mei}) + nao_mei ({nao_mei})")
            soma_ativas += ativas
            soma_mei += mei

        if r["mei_por_100_enderecos"] != "":
            try:
                if float(r["mei_por_100_enderecos"]) < 0:
                    problemas.append(f"{onde}: mei_por_100_enderecos negativo")
            except ValueError:
                problemas.append(f"{onde}: mei_por_100_enderecos não numérico")

    if registros_cnae is not None:
        esp_ativas = sum(int(r["ativas_total"]) for r in registros_cnae)
        esp_mei = sum(int(r["mei_ativas"]) for r in registros_cnae)
        if soma_ativas != esp_ativas:
            problemas.append(f"bairros soma ativas ({soma_ativas}) diverge de cnae ({esp_ativas})")
        if soma_mei != esp_mei:
            problemas.append(f"bairros soma MEI ativas ({soma_mei}) diverge de cnae ({esp_mei})")

    return problemas


def validar_pib(registros):
    """Valida série histórica do PIB e VAB setorial de Guapó (IBGE 5938)."""
    problemas = []
    if not registros:
        return ["pib_guapo está vazio"]

    vistos = set()
    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_PIB):
            problemas.append(f"pib[{idx}]: colunas fora do schema")
            continue
        onde = str(r["ano"])
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado")
        if not re.fullmatch(r"20\d\d", onde):
            problemas.append(f"{onde}: ano inválido")
        if onde in vistos:
            problemas.append(f"{onde}: ano duplicado")
        vistos.add(onde)

        try:
            pib = float(r["pib_mil_reais"])
        except ValueError:
            problemas.append(f"{onde}: pib_mil_reais não numérico")
            continue
        if pib <= 0:
            problemas.append(f"{onde}: PIB deve ser positivo ({pib})")

        campos_vab = [
            r["vab_agropecuaria_mil"],
            r["vab_industria_mil"],
            r["vab_servicos_privados_mil"],
            r["vab_adm_publica_mil"],
            r["impostos_liquidos_mil"],
        ]
        if all(v == "" for v in campos_vab):
            continue
        try:
            componentes = [float(v) for v in campos_vab]
        except ValueError:
            problemas.append(f"{onde}: valores de VAB/impostos incompletos ou não numéricos")
            continue
        if abs(sum(componentes) - pib) > 5.0:
            problemas.append(f"{onde}: soma dos VABs + impostos ({sum(componentes):.1f}) diverge do PIB ({pib:.1f})")

    if not any(r.get("vab_servicos_privados_mil", "") != "" for r in registros):
        problemas.append("pib_guapo: nenhum ano possui abertura de VAB setorial")

    return problemas


def validar_informalidade_contexto(doc):
    """Valida o JSON de indicadores secundários de densidade MEI e informalidade."""
    problemas = []
    if not isinstance(doc, dict):
        return ["informalidade_contexto deve ser objeto JSON"]
    if doc.get("codigo_ibge") != MUNICIPIO_IBGE:
        problemas.append(f"codigo_ibge inesperado: {doc.get('codigo_ibge')!r}")
    for campo in ("populacao_total", "populacao_15_64", "mei_ativas", "empresas_ativas"):
        val = doc.get(campo)
        if not isinstance(val, int) or isinstance(val, bool) or val < 0:
            problemas.append(f"{campo} inválido: {val!r}")
    if (doc.get("populacao_total") or 0) <= 0 or (doc.get("populacao_15_64") or 0) <= 0:
        problemas.append("população deve ser positiva")
    pnad = doc.get("pnad_goias")
    if not isinstance(pnad, dict):
        problemas.append("pnad_goias ausente")
    else:
        taxa = pnad.get("taxa_informalidade_pct")
        if not isinstance(taxa, (int, float)) or not 0 <= taxa <= 100:
            problemas.append(f"pnad_goias.taxa_informalidade_pct inválida: {taxa!r}")
        if not (pnad.get("abrangencia") or "").strip():
            problemas.append("pnad_goias.abrangencia obrigatória")
    return problemas
