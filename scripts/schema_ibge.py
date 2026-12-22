"""Schema e validações dos dados demográficos e socioeconômicos do IBGE para Guapó - GO.

Sem acesso à rede. Usa apenas a biblioteca padrão do Python.
"""

import re

MUNICIPIO_IBGE = "5209200"

FAIXAS_ESTRATEGICAS = ("0-14", "15-29", "30-59", "60+")
SEXOS_VALIDOS = ("Total", "Homens", "Mulheres")
GRANULACOES_VALIDAS = ("faixa_estrategica", "quinquenal")
DIMENSOES_SANEAMENTO = ("abastecimento_agua", "esgotamento_sanitario", "destino_lixo")
SIMBOLOS_INDISPONIVEIS = ("..", "...", "X")
SIMBOLOS_VALIDOS = ("", "-", "..", "...", "X")

COLUNAS_PIRAMIDE = [
    "codigo_ibge",
    "ano",
    "granulacao",
    "faixa_etaria",
    "ordem",
    "sexo",
    "populacao",
    "percentual_populacao",
    "fonte",
]

COLUNAS_RENDA_FAIXAS = [
    "codigo_ibge",
    "ano",
    "codigo_classe",
    "classe_rendimento",
    "ordem",
    "moradores",
    "percentual",
    "simbolo",
    "vulneravel_ate_meio_sm",
    "extrema_vulnerabilidade_ate_quarto_sm",
    "fonte",
]

COLUNAS_SANEAMENTO = [
    "codigo_ibge",
    "ano",
    "dimensao",
    "codigo_categoria",
    "categoria",
    "domicilios",
    "percentual",
    "simbolo",
    "vulneravel",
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


def _pct_valido(valor, onde, campo, problemas):
    try:
        p = float(valor)
    except (TypeError, ValueError):
        problemas.append(f"{onde}: {campo} não numérico ({valor!r})")
        return None
    if not 0.0 <= p <= 100.0:
        problemas.append(f"{onde}: {campo} fora de [0, 100] ({p})")
        return None
    return p


def validar_piramide(registros, populacao_esperada=None):
    """Valida schema, soma por sexo e conservação de população da pirâmide etária."""
    problemas = []
    if not registros:
        return ["piramide_etaria está vazio"]

    vistos = set()
    por_faixa = {}
    totais_gran = {}
    pcts_gran = {}

    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_PIRAMIDE):
            problemas.append(f"piramide[{idx}]: colunas fora do schema")
            continue
        onde = f"{r['granulacao']}/{r['faixa_etaria']}/{r['sexo']}"
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado")
        if not re.fullmatch(r"20\d\d", str(r["ano"])):
            problemas.append(f"{onde}: ano inválido")
        if r["granulacao"] not in GRANULACOES_VALIDAS:
            problemas.append(f"{onde}: granulacao inválida")
        if r["sexo"] not in SEXOS_VALIDOS:
            problemas.append(f"{onde}: sexo inválido")
        _int_nao_neg(r["ordem"], onde, "ordem", problemas)

        chave = (r["granulacao"], r["faixa_etaria"], r["sexo"])
        if chave in vistos:
            problemas.append(f"{onde}: registro duplicado")
        vistos.add(chave)

        pop = _int_nao_neg(r["populacao"], onde, "populacao", problemas)
        pct = _pct_valido(r["percentual_populacao"], onde, "percentual_populacao", problemas)
        if pop is not None:
            por_faixa.setdefault((r["granulacao"], r["faixa_etaria"]), {})[r["sexo"]] = pop
            if r["sexo"] == "Total":
                totais_gran[r["granulacao"]] = totais_gran.get(r["granulacao"], 0) + pop
        if pct is not None and r["sexo"] == "Total":
            pcts_gran[r["granulacao"]] = pcts_gran.get(r["granulacao"], 0.0) + pct

    for (gran, faixa), sexos in por_faixa.items():
        if set(sexos) != set(SEXOS_VALIDOS):
            problemas.append(f"{gran}/{faixa}: faltam recortes de sexo")
        elif sexos["Homens"] + sexos["Mulheres"] != sexos["Total"]:
            problemas.append(
                f"{gran}/{faixa}: Homens ({sexos['Homens']}) + Mulheres ({sexos['Mulheres']}) != Total ({sexos['Total']})"
            )

    estrategicas = {f for g, f in por_faixa if g == "faixa_estrategica"}
    if estrategicas != set(FAIXAS_ESTRATEGICAS):
        problemas.append(f"faixas estratégicas incompletas: {sorted(estrategicas)}")

    for gran in GRANULACOES_VALIDAS:
        if gran not in totais_gran:
            problemas.append(f"granulacao ausente: {gran}")
            continue
        if populacao_esperada is not None and totais_gran[gran] != populacao_esperada:
            problemas.append(
                f"{gran}: soma Total ({totais_gran[gran]}) diverge da população esperada ({populacao_esperada})"
            )
        if abs(pcts_gran.get(gran, 0.0) - 100.0) > 0.25:
            problemas.append(f"{gran}: soma de percentuais ({pcts_gran.get(gran, 0.0):.2f}%) distante de 100%")

    if all(g in totais_gran for g in GRANULACOES_VALIDAS):
        if totais_gran["faixa_estrategica"] != totais_gran["quinquenal"]:
            problemas.append("soma das faixas estratégicas diverge da soma quinquenal")

    return problemas


def validar_renda_faixas(registros, moradores_esperados=None):
    """Valida distribuição por classes de rendimento domiciliar per capita (SIDRA 10296)."""
    problemas = []
    if not registros:
        return ["renda_faixas está vazio"]

    vistos = set()
    soma_moradores = 0
    tem_indisponivel = False

    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_RENDA_FAIXAS):
            problemas.append(f"renda[{idx}]: colunas fora do schema")
            continue
        onde = f"classe/{r['codigo_classe']}"
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado")
        if not re.fullmatch(r"20\d\d", str(r["ano"])):
            problemas.append(f"{onde}: ano inválido")
        if r["codigo_classe"] in vistos:
            problemas.append(f"{onde}: classe duplicada")
        vistos.add(r["codigo_classe"])
        _int_nao_neg(r["ordem"], onde, "ordem", problemas)

        if r["vulneravel_ate_meio_sm"] not in ("sim", "nao"):
            problemas.append(f"{onde}: vulneravel_ate_meio_sm inválido")
        if r["extrema_vulnerabilidade_ate_quarto_sm"] not in ("sim", "nao"):
            problemas.append(f"{onde}: extrema_vulnerabilidade_ate_quarto_sm inválido")
        if r["simbolo"] not in SIMBOLOS_VALIDOS:
            problemas.append(f"{onde}: simbolo inválido ({r['simbolo']!r})")

        if r["simbolo"] in SIMBOLOS_INDISPONIVEIS:
            tem_indisponivel = True
            if r["moradores"] != "" or r["percentual"] != "":
                problemas.append(f"{onde}: dado indisponível não pode ter valor preenchido")
        else:
            mor = _int_nao_neg(r["moradores"], onde, "moradores", problemas)
            _pct_valido(r["percentual"], onde, "percentual", problemas)
            if mor is not None:
                soma_moradores += mor

    if not tem_indisponivel and moradores_esperados is not None:
        # Amostra do Censo pode diferir em +/- 1..3 pessoas pela soma de pesos arredondados
        if abs(soma_moradores - moradores_esperados) > 5:
            problemas.append(
                f"renda_faixas: soma ({soma_moradores}) diverge do universo ({moradores_esperados})"
            )

    return problemas


def validar_saneamento(registros, domicilios_esperados=None):
    """Valida distribuição de domicílios por água, esgotamento e coleta de lixo."""
    problemas = []
    if not registros:
        return ["domicilios_saneamento está vazio"]

    vistos = set()
    somas = {}
    indisp_dim = set()

    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_SANEAMENTO):
            problemas.append(f"saneamento[{idx}]: colunas fora do schema")
            continue
        onde = f"{r['dimensao']}/{r['codigo_categoria']}"
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado")
        if r["dimensao"] not in DIMENSOES_SANEAMENTO:
            problemas.append(f"{onde}: dimensao inválida")
        if r["vulneravel"] not in ("sim", "nao"):
            problemas.append(f"{onde}: vulneravel inválido")
        if r["simbolo"] not in SIMBOLOS_VALIDOS:
            problemas.append(f"{onde}: simbolo inválido ({r['simbolo']!r})")

        chave = (r["dimensao"], r["codigo_categoria"])
        if chave in vistos:
            problemas.append(f"{onde}: categoria duplicada")
        vistos.add(chave)

        if r["simbolo"] in SIMBOLOS_INDISPONIVEIS:
            indisp_dim.add(r["dimensao"])
            if r["domicilios"] != "" or r["percentual"] != "":
                problemas.append(f"{onde}: dado indisponível não pode ter valor preenchido")
        else:
            dom = _int_nao_neg(r["domicilios"], onde, "domicilios", problemas)
            _pct_valido(r["percentual"], onde, "percentual", problemas)
            if dom is not None:
                somas[r["dimensao"]] = somas.get(r["dimensao"], 0) + dom

    for dim in DIMENSOES_SANEAMENTO:
        if dim not in somas and dim not in indisp_dim:
            problemas.append(f"dimensao ausente: {dim}")
        elif dim not in indisp_dim and domicilios_esperados is not None:
            if somas[dim] != domicilios_esperados:
                problemas.append(f"{dim}: soma ({somas[dim]}) diverge dos domicílios ({domicilios_esperados})")

    return problemas


def validar_resumo_demografico(doc):
    """Valida o JSON consolidado demografia_resumo.json."""
    problemas = []
    if not isinstance(doc, dict):
        return ["demografia_resumo deve ser objeto JSON"]
    if doc.get("codigo_ibge") != MUNICIPIO_IBGE:
        problemas.append(f"codigo_ibge inesperado: {doc.get('codigo_ibge')!r}")

    loc = doc.get("localidade") or {}
    if not loc.get("municipio") or not loc.get("uf_sigla"):
        problemas.append("localidade incompleta")

    dem = doc.get("demografia") or {}
    pop = dem.get("populacao_total")
    if not isinstance(pop, int) or pop <= 0:
        problemas.append(f"populacao_total inválida: {pop!r}")
    for campo in ("area_km2", "densidade_demografica"):
        val = dem.get(campo)
        if not isinstance(val, (int, float)) or val <= 0:
            problemas.append(f"demografia.{campo} inválido: {val!r}")
    faixas = dem.get("faixas_etarias") or {}
    if set(faixas) != set(FAIXAS_ESTRATEGICAS):
        problemas.append("demografia.faixas_etarias deve conter exatamente 0-14, 15-29, 30-59 e 60+")
    elif isinstance(pop, int) and sum(f["populacao"] for f in faixas.values()) != pop:
        problemas.append("soma de demografia.faixas_etarias diverge de populacao_total")

    renda = doc.get("renda") or {}
    for campo in ("universo_moradores", "renda_domiciliar_per_capita_media", "renda_domiciliar_per_capita_mediana"):
        val = renda.get(campo)
        if not isinstance(val, (int, float)) or val <= 0:
            problemas.append(f"renda.{campo} inválido: {val!r}")

    vuln = doc.get("vulnerabilidade") or {}
    for campo in (
        "pct_moradores_ate_meio_sm_ou_sem_renda",
        "pct_moradores_ate_quarto_sm_ou_sem_renda",
        "pct_domicilios_sem_rede_agua",
        "pct_domicilios_esgotamento_inadequado",
        "pct_domicilios_sem_coleta_lixo",
    ):
        val = vuln.get(campo)
        if not isinstance(val, (int, float)) or not 0.0 <= val <= 100.0:
            problemas.append(f"vulnerabilidade.{campo} fora de [0, 100]: {val!r}")

    return problemas
