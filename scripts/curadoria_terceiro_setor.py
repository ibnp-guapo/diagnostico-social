"""Curadoria territorial e auditoria LGPD do terceiro setor de Guapó - GO.

Padroniza os nomes de bairros vindos da Receita Federal (dados/oscs_guapo/oscs-ativas.csv)
com os 28 bairros oficiais de dados/educacao/bairros.geojson, exige revisão explícita de
LGPD por CNPJ antes da publicação e classifica os eixos de atuação para sinergias.
"""

import unicodedata


def _simplificar(texto):
    decomposto = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return " ".join(sem_acento.upper().split())


# Bairro bruto na Receita Federal (simplificado) -> (bairro em bairros.geojson, núcleo)
BAIRROS_RECEITA = {
    "CENTRO": ("Centro", "Sede de Guapó"),
    "SETOR CENTRO": ("Centro", "Sede de Guapó"),
    "SETOR CENTRAL": ("Centro", "Sede de Guapó"),
    "SEDE": ("Centro", "Sede de Guapó"),
    "CIDADE NOVA": ("Cidade Nova", "Sede de Guapó"),
    "CIDADE NOVA DE GUAPO": ("Cidade Nova", "Sede de Guapó"),
    "CONJ CIDADE NOVA": ("Cidade Nova", "Sede de Guapó"),
    "CONJUNTO CIDADE NOVA": ("Cidade Nova", "Sede de Guapó"),
    "CID NOVA DE GUAPO": ("Cidade Nova", "Sede de Guapó"),
    "SETOR CIDADE NOVA": ("Cidade Nova", "Sede de Guapó"),
    "BAIRRO CIDADE NOVA": ("Cidade Nova", "Sede de Guapó"),
    "CIDADE DE GUAPO": ("Cidade de Guapó", "Sede de Guapó"),
    "CIDADE DE GUAPO 2": ("Cidade de Guapó", "Sede de Guapó"),
    "CIDADE GUAPO": ("Cidade de Guapó", "Sede de Guapó"),
    "RESIDENCIAL VALE DO SOL": ("Residencial Vale do Sol", "Sede de Guapó"),
    "VALE DO SOL": ("Residencial Vale do Sol", "Sede de Guapó"),
    "VILA JOAO PEDRO": ("Vila João Pedro", "Sede de Guapó"),
    "VL JOAO PEDRO": ("Vila João Pedro", "Sede de Guapó"),
    "RESIDENCIAL DONA ALICE": ("Residencial Dona Alice", "Sede de Guapó"),
    "RESIDENCIAL BANDEIRA": ("Residencial Bandeiras", "Sede de Guapó"),
    "RESIDENCIAL BANDEIRAS": ("Residencial Bandeiras", "Sede de Guapó"),
    "BANDEIRA": ("Residencial Bandeiras", "Sede de Guapó"),
    "BANDEIRAS": ("Residencial Bandeiras", "Sede de Guapó"),
    "RESIDENCIAL BURITIS": ("Buritis", "Sede de Guapó"),
    "BURITIS": ("Buritis", "Sede de Guapó"),
    "VILA BOA": ("Vila Boa", "Sede de Guapó"),
    "SETOR BOA VISTA": ("Boa Vista", "Sede de Guapó"),
    "BOA VISTA": ("Boa Vista", "Sede de Guapó"),
    "JARDIM IMPERIAL": ("Jardim Imperial", "Sede de Guapó"),
    "RESIDENCIAL DAVID BARBOSA": ("Residencial David Barbosa", "Sede de Guapó"),
    "VITORIA": ("Vitória", "Sede de Guapó"),
    "JARDIM PRIMAVERA": ("Jardim Primavera", "Sede de Guapó"),
    "RESIDENCIAL BOM JESUS": ("Residencial Bom Jesus", "Sede de Guapó"),
    "RESIDENCIAL OLIVEIRA": ("Residencial Oliveira", "Sede de Guapó"),
    "VILA HEITOR": ("Vila Heitor", "Sede de Guapó"),
    "VILA JOAO RASSI": ("Vila João Rassi", "Sede de Guapó"),
    "RESIDENCIAL MORADA DO SOL": ("Residencial Morada do Sol", "Sede de Guapó"),
    "SANTA TEREZINHA": ("Santa Terezinha", "Sede de Guapó"),
    "POSSELANDIA": ("Posselândia", "Posselândia"),
    "PROGRESSO/POSSELANDIA": ("Posselândia", "Posselândia"),
    "LUCIENE": ("Vila Luciene", "Posselândia"),
    "VILA LUCIENE": ("Vila Luciene", "Posselândia"),
    "VALE DOS SONHOS": ("Vale dos Sonhos", "Posselândia"),
    "RESIDENCIAL VALE DOS SONHOS": ("Vale dos Sonhos", "Posselândia"),
    "JARDIM DOS IPES": ("Jardim dos Ipês", "Posselândia"),
    "JARDIM BELA VISTA": ("Jardim Bela Vista", "Posselândia"),
    "CONDOMINIO TALISMA": ("Condomínio Talismã", "Zona Rural"),
    "LAGOINHA": ("Lagoinha", "Zona Rural"),
    "ZONA RURAL": ("Zona Rural", "Zona Rural"),
    "FAZENDA SERRINHA": ("Zona Rural", "Zona Rural"),
    "RES RECANTO DA SERRA": ("Zona Rural", "Zona Rural"),
    "LOTEAMENTO MITRA": ("Zona Rural", "Zona Rural"),
}


def padronizar_bairro_osc(bairro_bruto):
    """Mapeia o bairro da Receita para (bairro de bairros.geojson, núcleo)."""
    chave = _simplificar(bairro_bruto)
    if chave in BAIRROS_RECEITA:
        return BAIRROS_RECEITA[chave]
    raise RuntimeError(
        f"bairro desconhecido em oscs-ativas.csv: {bairro_bruto!r}. "
        "Atualize BAIRROS_RECEITA em scripts/curadoria_terceiro_setor.py."
    )


# Auditoria LGPD explícita de todos os 72 CNPJs da consulta de 19/12/2026.
# Nenhuma razão social expõe dado pessoal de cidadão privado; nomes próprios
# presentes são patronos de escolas públicas, bairros, figuras religiosas ou
# homenagens institucionais históricas (ex.: CREID Antonio Cardoso Neto, Loja João Racy).
# Para mascarar um futuro CNPJ que exponha nome pessoal:
#   "XX.XXX.XXX/0001-XX": {"status": "mascarado", "nome_publico": "Associação comunitária (nome ocultado - LGPD)"}
_CNPJS_APROVADOS_2026_12_19 = (
    "19.787.252/0001-30", "01.569.466/0040-81", "03.676.522/0001-04", "00.265.942/0001-00",
    "63.793.195/0001-94", "00.681.372/0001-20", "69.372.326/0001-46", "51.232.234/0001-03",
    "30.785.055/0001-15", "58.174.205/0001-73", "37.589.416/0001-05", "65.123.233/0001-27",
    "23.592.185/0001-76", "58.380.715/0001-05", "32.143.379/0001-85", "55.254.099/0001-40",
    "49.161.340/0001-93", "45.503.407/0001-70", "18.665.044/0001-04", "58.540.868/0001-64",
    "37.948.041/0001-14", "20.045.760/0001-22", "13.842.527/0001-05", "21.397.318/0001-28",
    "06.056.674/0001-94", "47.463.481/0001-35", "00.666.312/0001-39", "00.661.912/0001-04",
    "26.523.263/0001-79", "00.683.630/0001-08", "41.945.231/0001-55", "00.666.256/0001-32",
    "00.668.875/0001-66", "00.772.935/0001-96", "63.890.251/0001-09", "00.681.371/0001-86",
    "00.693.387/0001-09", "18.253.605/0001-50", "34.304.377/0001-56", "03.020.337/0001-59",
    "21.470.904/0001-50", "00.098.152/0001-79", "67.977.390/0001-25", "63.508.316/0001-09",
    "32.419.432/0001-28", "02.930.019/0001-62", "62.955.505/8852-58", "28.460.701/0001-22",
    "09.598.654/0001-33", "06.217.229/0001-69", "14.400.805/0001-37", "01.178.474/0013-24",
    "01.178.474/0015-96", "27.839.481/0001-80", "17.869.505/0001-90", "02.415.583/1912-28",
    "02.739.205/0002-08", "24.102.183/0001-14", "12.127.386/0001-86", "47.346.423/0001-21",
    "07.444.210/0002-07", "29.744.778/4584-52", "07.785.676/0001-87", "14.210.531/0001-13",
    "01.839.141/0001-65", "25.041.971/0003-72", "00.904.276/0001-02", "12.256.366/0001-05",
    "20.371.090/0001-34", "15.305.978/0001-39", "02.263.085/0001-26", "18.848.562/0001-55",
)

REVISAO_LGPD = {
    cnpj: {"status": "aprovado", "nome_publico": None}
    for cnpj in _CNPJS_APROVADOS_2026_12_19
}


def revisar_nome_osc(cnpj, razao_social, revisao=None):
    """Aplica trava LGPD: exige CNPJ previamente revisado e retorna (nome_publico, status)."""
    tabela = REVISAO_LGPD if revisao is None else revisao
    if cnpj not in tabela:
        raise RuntimeError(
            f"CNPJ sem revisão LGPD: {cnpj}. Revise a razão social antes de publicar "
            "e registre em REVISAO_LGPD (scripts/curadoria_terceiro_setor.py)."
        )
    item = tabela[cnpj]
    status = item.get("status")
    if status == "aprovado":
        nome = item.get("nome_publico") or " ".join((razao_social or "").split())
        return nome, "aprovado"
    if status == "mascarado":
        nome = (item.get("nome_publico") or "").strip()
        if not nome:
            raise RuntimeError(f"CNPJ {cnpj} marcado como mascarado sem nome_publico substituto")
        return nome, "mascarado"
    raise RuntimeError(f"status LGPD inválido para {cnpj}: {status!r}")


def classificar_eixo_osc(razao_social, natureza, atividade):
    """Classifica a OSC em eixo temático de atuação para leitura de sinergias e parcerias."""
    r = _simplificar(razao_social)
    a = _simplificar(atividade)
    n = _simplificar(natureza)

    if "RELIGIOS" in n or "RELIGIOS" in a or any(k in r for k in ("IGREJA", "ARQUIDIOCESE", "CENTRO CRISTAO")):
        return "Organizações religiosas"
    if any(k in a for k in ("CULTURA", "ARTE", "SONORIZACAO")) or "ARTE NEGRA" in r:
        return "Cultura e arte"
    if any(k in a for k in ("ESPORTIV", "RECREACAO E LAZER")) or any(
        k in r for k in ("FUTEBOL", "ESPORTIV", "TUPA CLUBE", "CLUBE DE TIRO")
    ):
        return "Esporte e lazer"
    if any(k in a for k in ("CAIXAS ESCOLARES", "EDUCACAO INFANTIL", "ENSINO FUNDAMENTAL")) or any(
        k in r
        for k in (
            "CONSELHO ESCOLAR",
            "CONSELHO ESOLAR",
            "CONSELHO DO CMEI",
            "CMEI -",
            "PAIS, MESTRES",
            "APOIO A CRIANCA",
            "EDUCACAO A INFANTES",
            "DIDATICO",
        )
    ):
        return "Infância, educação e conselhos escolares"
    if any(
        k in r
        for k in (
            "MORADORES",
            "PROPRIETARIOS",
            "PRODUTORES RURAIS",
            "TRABALHADORES RURAIS",
            "COMERCIAL RURAL",
            "SITIOS DE LAZER",
        )
    ) or "CONDOMINIOS" in a:
        return "Associações de moradores e produtores"
    if any(
        k in r
        for k in (
            "MELHOR IDADE",
            "REABILITACAO",
            "VICENTINA",
            "OBRAS SOCIAIS",
            "MAOS VOLUNTARIAS",
            "COISAS DO CORACAO",
            "SOCORRO MUTUO",
            "COMUNITARIA",
            "DEFESA SOCIAL",
            "COMARCA",
        )
    ) or "DIREITOS SOCIAIS" in a:
        return "Assistência, direitos sociais e melhor idade"
    return "Outras atividades associativas"
