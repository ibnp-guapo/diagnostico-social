"""Schema, classificações oficiais e validações de consistência do Novo CAGED e RAIS.

Sem acesso à rede. Usa apenas a biblioteca padrão do Python.
"""

import re

MUNICIPIO_IBGE = "5209200"  # Guapó - GO (7 dígitos IBGE)
MUNICIPIO_MTE = "520920"    # Guapó - GO (6 dígitos nos microdados do MTE)

GRANDES_SETORES = (
    "Agropecuária",
    "Indústria",
    "Construção",
    "Comércio",
    "Serviços",
    "Não identificado",
)

DIMENSOES_CAGED = ("cbo", "faixa_salarial", "grau_instrucao", "faixa_etaria")
DIMENSOES_RAIS = ("total_setor", "cbo", "faixa_salarial", "grau_instrucao", "faixa_etaria")

# Salário mínimo nacional de referência por ano (R$)
SALARIO_MINIMO_ANUAL = {
    2020: 1045.00,
    2021: 1100.00,
    2022: 1212.00,
    2023: 1320.00,
    2024: 1412.00,
    2025: 1518.00,
    2026: 1621.00,
}

LIMITE_OUTLIER_SM = 150.0  # exclui erros extremos de digitação salarial (> 150 SM)

GRAUS_INSTRUCAO = {
    "1": "Analfabeto",
    "2": "Até 5ª incompleto",
    "3": "5ª completo fundamental",
    "4": "6ª a 9ª fundamental",
    "5": "Fundamental completo",
    "6": "Médio incompleto",
    "7": "Médio completo",
    "8": "Superior incompleto",
    "9": "Superior completo",
    "10": "Mestrado",
    "11": "Doutorado",
    "80": "Pós-graduação completa",
    "99": "Não identificado",
}

FAIXAS_ETARIAS = (
    ("1", "Até 17 anos"),
    ("2", "18 a 24 anos"),
    ("3", "25 a 29 anos"),
    ("4", "30 a 39 anos"),
    ("5", "40 a 49 anos"),
    ("6", "50 a 64 anos"),
    ("7", "65 anos ou mais"),
    ("99", "Não identificado"),
)

FAIXAS_SALARIAIS = (
    ("1", "Até 1 SM"),
    ("2", "De 1 a 1,5 SM"),
    ("3", "De 1,5 a 2 SM"),
    ("4", "De 2 a 3 SM"),
    ("5", "De 3 a 5 SM"),
    ("6", "Acima de 5 SM"),
    ("99", "Não informado"),
)

COLUNAS_CAGED_MENSAL = [
    "codigo_ibge",
    "competencia",
    "ano",
    "mes",
    "grande_setor",
    "admissoes",
    "desligamentos",
    "saldo",
    "salario_medio_admissao",
    "salario_medio_desligamento",
    "fonte",
]

COLUNAS_CAGED_DETALHE = [
    "codigo_ibge",
    "ano",
    "grande_setor",
    "dimensao",
    "codigo_categoria",
    "categoria",
    "admissoes",
    "desligamentos",
    "saldo",
    "salario_medio_admissao",
    "fonte",
]

COLUNAS_RAIS_ESTOQUE = [
    "codigo_ibge",
    "ano",
    "grande_setor",
    "dimensao",
    "codigo_categoria",
    "categoria",
    "vinculos_ativos",
    "remuneracao_media_nominal",
    "remuneracao_media_sm",
    "fonte",
]

COLUNAS_CBO = ["codigo_cbo", "titulo_cbo"]

_IGNORADOS = {"", "-1", "99", "999", "{ñ class}", "{ñclass}", "{n class}", "ni"}


def _eh_ignorado(texto):
    bruto = (texto or "").strip().lower()
    if bruto in _IGNORADOS or bruto.startswith("{"):
        return True
    return bool(re.fullmatch(r"0*-1", bruto))


def secao_para_grande_setor(secao):
    """Converte seção CNAE 2.0 (A–U) no agrupamento oficial de 5 grandes setores do MTE."""
    s = (secao or "").strip().upper()
    if not s or _eh_ignorado(s):
        return "Não identificado"
    if s == "A":
        return "Agropecuária"
    if s in ("B", "C", "D", "E"):
        return "Indústria"
    if s == "F":
        return "Construção"
    if s == "G":
        return "Comércio"
    if "H" <= s <= "U" and len(s) == 1:
        return "Serviços"
    return "Não identificado"


def cnae_divisao_para_grande_setor(cnae, subsetor_ibge=""):
    """Converte código CNAE 2.0 (classe/subclasse) ou fallback Subsetor IBGE nos 5 grandes setores."""
    digitos = "".join(c for c in (cnae or "") if c.isdigit())
    if len(digitos) >= 2 and not _eh_ignorado(cnae):
        div = int(digitos[:2])
        if 1 <= div <= 3:
            return "Agropecuária"
        if 5 <= div <= 39:
            return "Indústria"
        if 41 <= div <= 43:
            return "Construção"
        if 45 <= div <= 47:
            return "Comércio"
        if 49 <= div <= 99:
            return "Serviços"

    sub_dig = "".join(c for c in (subsetor_ibge or "") if c.isdigit())
    if sub_dig and not _eh_ignorado(subsetor_ibge):
        sub = int(sub_dig)
        if sub == 25:
            return "Agropecuária"
        if 1 <= sub <= 14:
            return "Indústria"
        if sub == 15:
            return "Construção"
        if sub in (16, 17):
            return "Comércio"
        if 18 <= sub <= 24:
            return "Serviços"
    return "Não identificado"


def classificar_faixa_etaria(idade):
    """Classifica idade em anos completos para (código, rótulo)."""
    if _eh_ignorado(str(idade)):
        return ("99", "Não identificado")
    try:
        anos = int(float(str(idade).strip().replace(",", ".")))
    except ValueError:
        return ("99", "Não identificado")
    if anos < 10 or anos > 110:
        return ("99", "Não identificado")
    if anos <= 17:
        return ("1", "Até 17 anos")
    if anos <= 24:
        return ("2", "18 a 24 anos")
    if anos <= 29:
        return ("3", "25 a 29 anos")
    if anos <= 39:
        return ("4", "30 a 39 anos")
    if anos <= 49:
        return ("5", "40 a 49 anos")
    if anos <= 64:
        return ("6", "50 a 64 anos")
    return ("7", "65 anos ou mais")


def salario_valido(salario, ano):
    """Retorna float quando salário > 0 e <= 150 SM do ano; caso contrário None."""
    if salario is None:
        return None
    sm = SALARIO_MINIMO_ANUAL.get(int(ano))
    if not sm:
        return None
    if salario <= 0 or salario > sm * LIMITE_OUTLIER_SM:
        return None
    return float(salario)


def classificar_faixa_salarial(salario, ano):
    """Classifica salário nominal em faixas de Salários Mínimos do ano de referência."""
    val = salario_valido(salario, ano)
    if val is None:
        return ("99", "Não informado")
    sm = SALARIO_MINIMO_ANUAL[int(ano)]
    raz = val / sm
    if raz <= 1.0 + 1e-9:
        return ("1", "Até 1 SM")
    if raz <= 1.5 + 1e-9:
        return ("2", "De 1 a 1,5 SM")
    if raz <= 2.0 + 1e-9:
        return ("3", "De 1,5 a 2 SM")
    if raz <= 3.0 + 1e-9:
        return ("4", "De 2 a 3 SM")
    if raz <= 5.0 + 1e-9:
        return ("5", "De 3 a 5 SM")
    return ("6", "Acima de 5 SM")


def classificar_grau_instrucao(codigo):
    """Normaliza código oficial MTE de escolaridade/grau de instrução para (código, rótulo)."""
    bruto = str(codigo or "").strip()
    if _eh_ignorado(bruto):
        return ("99", GRAUS_INSTRUCAO["99"])
    norm = bruto.lstrip("0") or "0"
    if norm in GRAUS_INSTRUCAO:
        return (norm, GRAUS_INSTRUCAO[norm])
    return ("99", GRAUS_INSTRUCAO["99"])


def _validar_media_opcional(texto, onde, campo, problemas):
    if texto == "":
        return
    try:
        val = float(texto)
    except ValueError:
        problemas.append(f"{onde}: {campo} não numérico ({texto!r})")
        return
    if val <= 0:
        problemas.append(f"{onde}: {campo} deve ser positivo ou vazio ({val})")


def validar_caged_mensal(registros):
    """Valida schema, equilíbrio saldo == admissoes - desligamentos e continuidade mensal."""
    problemas = []
    if not registros:
        return ["caged_mensal_setor está vazio"]

    vistos = set()
    competencias = set()
    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_CAGED_MENSAL):
            problemas.append(f"mensal[{idx}]: colunas fora do schema")
            continue
        comp = r["competencia"]
        setor = r["grande_setor"]
        onde = f"{comp}/{setor}"

        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado {r['codigo_ibge']!r}")
        if not re.fullmatch(r"20\d\d-(?:0[1-9]|1[0-2])", comp):
            problemas.append(f"{onde}: competencia inválida")
        else:
            ano_c, mes_c = comp.split("-")
            if str(r["ano"]) != ano_c or f"{int(r['mes']):02d}" != mes_c:
                problemas.append(f"{onde}: ano/mes divergem de competencia")
            competencias.add((int(ano_c), int(mes_c)))

        if setor not in GRANDES_SETORES:
            problemas.append(f"{onde}: grande_setor inválido {setor!r}")

        chave = (r["codigo_ibge"], comp, setor)
        if chave in vistos:
            problemas.append(f"{onde}: registro duplicado")
        vistos.add(chave)

        try:
            adm = int(r["admissoes"])
            desl = int(r["desligamentos"])
            saldo = int(r["saldo"])
        except ValueError:
            problemas.append(f"{onde}: admissoes/desligamentos/saldo não inteiros")
            continue
        if saldo != adm - desl:
            problemas.append(f"{onde}: saldo ({saldo}) != admissoes ({adm}) - desligamentos ({desl})")

        _validar_media_opcional(r["salario_medio_admissao"], onde, "salario_medio_admissao", problemas)
        _validar_media_opcional(r["salario_medio_desligamento"], onde, "salario_medio_desligamento", problemas)
        if not (r["fonte"] or "").strip():
            problemas.append(f"{onde}: fonte vazia")

    # Continuidade temporal: não pode haver mês faltando entre o primeiro e o último
    if len(competencias) >= 2:
        ordenadas = sorted(competencias)
        atual_ano, atual_mes = ordenadas[0]
        fim_ano, fim_mes = ordenadas[-1]
        esperadas = []
        while (atual_ano, atual_mes) <= (fim_ano, fim_mes):
            esperadas.append((atual_ano, atual_mes))
            atual_mes += 1
            if atual_mes == 13:
                atual_mes = 1
                atual_ano += 1
        faltantes = [f"{a:04d}-{m:02d}" for a, m in esperadas if (a, m) not in competencias]
        if faltantes:
            problemas.append(f"lacuna na série temporal mensal: faltam {faltantes}")

    return problemas


def validar_caged_detalhamento(registros, registros_mensais=None):
    """Valida caged_detalhamento e verifica conservação exata de totais contra caged_mensal_setor."""
    problemas = []
    if not registros:
        return ["caged_detalhamento está vazio"]

    vistos = set()
    somas_det = {}
    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_CAGED_DETALHE):
            problemas.append(f"detalhe[{idx}]: colunas fora do schema")
            continue
        onde = f"{r['ano']}/{r['grande_setor']}/{r['dimensao']}/{r['codigo_categoria']}"
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado")
        if r["grande_setor"] not in GRANDES_SETORES:
            problemas.append(f"{onde}: grande_setor inválido")
        if r["dimensao"] not in DIMENSOES_CAGED:
            problemas.append(f"{onde}: dimensao inválida {r['dimensao']!r}")
        if not (r["codigo_categoria"] or "").strip() or not (r["categoria"] or "").strip():
            problemas.append(f"{onde}: codigo_categoria ou categoria vazio")

        chave = (r["codigo_ibge"], str(r["ano"]), r["grande_setor"], r["dimensao"], r["codigo_categoria"])
        if chave in vistos:
            problemas.append(f"{onde}: registro duplicado")
        vistos.add(chave)

        try:
            adm = int(r["admissoes"])
            desl = int(r["desligamentos"])
            saldo = int(r["saldo"])
        except ValueError:
            problemas.append(f"{onde}: contagens não inteiras")
            continue
        if saldo != adm - desl:
            problemas.append(f"{onde}: saldo ({saldo}) != admissoes ({adm}) - desligamentos ({desl})")

        _validar_media_opcional(r["salario_medio_admissao"], onde, "salario_medio_admissao", problemas)

        grupo = (str(r["ano"]), r["grande_setor"], r["dimensao"])
        a0, d0, s0 = somas_det.get(grupo, (0, 0, 0))
        somas_det[grupo] = (a0 + adm, d0 + desl, s0 + saldo)

    if registros_mensais is not None:
        somas_mensais = {}
        for r in registros_mensais:
            g = (str(r["ano"]), r["grande_setor"])
            a0, d0, s0 = somas_mensais.get(g, (0, 0, 0))
            somas_mensais[g] = (a0 + int(r["admissoes"]), d0 + int(r["desligamentos"]), s0 + int(r["saldo"]))

        for (ano, setor, dim), tot_det in somas_det.items():
            tot_m = somas_mensais.get((ano, setor))
            if tot_m != tot_det:
                problemas.append(
                    f"{ano}/{setor}/{dim}: soma do detalhamento {tot_det} diverge do mensal {tot_m}"
                )
        for (ano, setor) in somas_mensais:
            for dim in DIMENSOES_CAGED:
                if (ano, setor, dim) not in somas_det:
                    problemas.append(f"{ano}/{setor}: dimensão {dim!r} ausente no detalhamento")

    return problemas


def validar_rais_estoque(registros):
    """Valida rais_estoque e garante conservação de vínculos ativos entre total_setor e dimensões."""
    problemas = []
    if not registros:
        return ["rais_estoque está vazio"]

    vistos = set()
    totais_setor = {}
    somas_dim = {}

    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_RAIS_ESTOQUE):
            problemas.append(f"rais[{idx}]: colunas fora do schema")
            continue
        onde = f"{r['ano']}/{r['grande_setor']}/{r['dimensao']}/{r['codigo_categoria']}"
        if r["codigo_ibge"] != MUNICIPIO_IBGE:
            problemas.append(f"{onde}: codigo_ibge inesperado")
        if not re.fullmatch(r"20\d\d", str(r["ano"])):
            problemas.append(f"{onde}: ano inválido {r['ano']!r}")
        if r["grande_setor"] not in GRANDES_SETORES:
            problemas.append(f"{onde}: grande_setor inválido")
        if r["dimensao"] not in DIMENSOES_RAIS:
            problemas.append(f"{onde}: dimensao inválida {r['dimensao']!r}")

        chave = (r["codigo_ibge"], str(r["ano"]), r["grande_setor"], r["dimensao"], r["codigo_categoria"])
        if chave in vistos:
            problemas.append(f"{onde}: registro duplicado")
        vistos.add(chave)

        try:
            vinc = int(r["vinculos_ativos"])
        except ValueError:
            problemas.append(f"{onde}: vinculos_ativos não inteiro")
            continue
        if vinc < 0:
            problemas.append(f"{onde}: vinculos_ativos negativo ({vinc})")

        _validar_media_opcional(r["remuneracao_media_nominal"], onde, "remuneracao_media_nominal", problemas)
        _validar_media_opcional(r["remuneracao_media_sm"], onde, "remuneracao_media_sm", problemas)

        if r["dimensao"] == "total_setor":
            totais_setor[(str(r["ano"]), r["grande_setor"])] = vinc
        else:
            g = (str(r["ano"]), r["grande_setor"], r["dimensao"])
            somas_dim[g] = somas_dim.get(g, 0) + vinc

    for (ano, setor), esperado in totais_setor.items():
        for dim in DIMENSOES_CAGED:
            obtido = somas_dim.get((ano, setor, dim))
            if obtido != esperado:
                problemas.append(
                    f"RAIS {ano}/{setor}/{dim}: soma {obtido} diverge de total_setor {esperado}"
                )

    return problemas
