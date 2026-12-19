"""Curadoria territorial auditada das escolas públicas e bairros de Guapó - GO.

Concilia cada código INEP (CO_ENTIDADE) com o identificador único oficial do
IBGE CNEFE 2022 (COD_UNICO_ENDERECO, todos em nível de precisão NV_GEO_COORD=1,
coletados em campo sobre o prédio escolar) e normaliza as grafias de bairros
de Guapó. Não acessa a rede.
"""

import unicodedata

# Limite longitudinal aproximado que separa a Sede de Guapó (~ -49.53)
# do núcleo/povoado de Posselândia (~ -49.66).
_LIMITE_LON_POSSELANDIA = -49.60


def _simplificar(texto):
    decomposto = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return " ".join(sem_acento.upper().split())


# Grafia simplificada no CNEFE 2022 -> (Bairro normalizado, Núcleo territorial)
NORMALIZACAO_BAIRROS = {
    "CENTRO": ("Centro", "Sede de Guapó"),
    "CIDADE NOVA": ("Cidade Nova", "Sede de Guapó"),
    "CONJUNTO CIDADE NOVA": ("Cidade Nova", "Sede de Guapó"),
    "LOTEAMENTO CIDADE NOVA GUAPO": ("Cidade Nova", "Sede de Guapó"),
    "CIDADE NOVA GUAPO": ("Cidade Nova", "Sede de Guapó"),
    "RESIDENCIAL VALE DO SOL": ("Residencial Vale do Sol", "Sede de Guapó"),
    "VALE DO SOL": ("Residencial Vale do Sol", "Sede de Guapó"),
    "JARDIM IMPERIAL": ("Jardim Imperial", "Sede de Guapó"),
    "VILA JOAO PEDRO": ("Vila João Pedro", "Sede de Guapó"),
    "VILA BOA": ("Vila Boa", "Sede de Guapó"),
    "RESIDENCIAL BANDEIRAS": ("Residencial Bandeiras", "Sede de Guapó"),
    "BANDEIRA": ("Residencial Bandeiras", "Sede de Guapó"),
    "BAIRRO BANDEIRAS": ("Residencial Bandeiras", "Sede de Guapó"),
    "BANDEIRAS": ("Residencial Bandeiras", "Sede de Guapó"),
    "BURITIS": ("Buritis", "Sede de Guapó"),
    "RESIDENCIAL DONA ALICE": ("Residencial Dona Alice", "Sede de Guapó"),
    "RESIDENCIAL DAVID BARBOSA": ("Residencial David Barbosa", "Sede de Guapó"),
    "VITORIA": ("Vitória", "Sede de Guapó"),
    "JARDIM PRIMAVERA": ("Jardim Primavera", "Sede de Guapó"),
    "CIDADE DE GUAPO": ("Cidade de Guapó", "Sede de Guapó"),
    "LOTEAMENTO CIDADE DE GUAPO": ("Cidade de Guapó", "Sede de Guapó"),
    "RESIDENCIAL BOM JESUS": ("Residencial Bom Jesus", "Sede de Guapó"),
    "RESIDENCIAL OLIVEIRA": ("Residencial Oliveira", "Sede de Guapó"),
    "VILA HEITOR": ("Vila Heitor", "Sede de Guapó"),
    "VILA JOAO RASSI": ("Vila João Rassi", "Sede de Guapó"),
    "RESIDENCIAL MORADA DO SOL": ("Residencial Morada do Sol", "Sede de Guapó"),
    "BOA VISTA": ("Boa Vista", "Sede de Guapó"),
    "LOTEAMENTO SANTA TEREZINHA": ("Santa Terezinha", "Sede de Guapó"),
    "POSSELANDIA": ("Posselândia", "Posselândia"),
    "VILA LUCIENE": ("Vila Luciene", "Posselândia"),
    "VALE DOS SONHOS": ("Vale dos Sonhos", "Posselândia"),
    "JARDM DOS IPES": ("Jardim dos Ipês", "Posselândia"),
    "JARDIM DOS IPES": ("Jardim dos Ipês", "Posselândia"),
    "JARDIM BELA VISTA": ("Jardim Bela Vista", "Posselândia"),
    "CONDOMINIO TALISMA": ("Condomínio Talismã", "Zona Rural"),
    "LAGOINHA": ("Lagoinha", "Zona Rural"),
    "ZONA RURAL": ("Zona Rural", "Zona Rural"),
    "RURAL": ("Zona Rural", "Zona Rural"),
    "PROXIMO DA CIDADE": ("Zona Rural", "Zona Rural"),
    "SITIO": ("Zona Rural", "Zona Rural"),
    "GUAPO": ("Zona Rural", "Zona Rural"),
}


def normalizar_bairro(nome_cru, lat=None, lon=None):
    """Normaliza nome de bairro/localidade do CNEFE e desambigua Centro (Sede vs Posselândia)."""
    chave = _simplificar(nome_cru)
    if not chave:
        return ("Zona Rural", "Zona Rural")
    # O CNEFE registra "CENTRO" tanto na Sede de Guapó quanto no povoado de Posselândia
    if chave == "CENTRO" and lon is not None and float(lon) < _LIMITE_LON_POSSELANDIA:
        return ("Posselândia", "Posselândia")
    if chave in NORMALIZACAO_BAIRROS:
        return NORMALIZACAO_BAIRROS[chave]
    nucleo = "Posselândia" if (lon is not None and float(lon) < _LIMITE_LON_POSSELANDIA) else "Sede de Guapó"
    return (nome_cru.strip().title(), nucleo)


# Vinculação auditada: CO_ENTIDADE (INEP) -> COD_UNICO_ENDERECO (IBGE CNEFE 2022)
CURADORIA_ESCOLAS = {
    "52038483": {
        "cod_unico_endereco_cnefe": "88870795",
        "bairro": "Centro",
        "nucleo": "Sede de Guapó",
        "nota": "CEPI Profª Liodósia Serra Ramos — Rua Padre Vicente esq. Rua Osvaldo Cruz, Centro (CNEFE NV_GEO_COORD=1).",
    },
    "52038491": {
        "cod_unico_endereco_cnefe": "80337928",
        "bairro": "Posselândia",
        "nucleo": "Posselândia",
        "nota": "EM Manoel Ribeiro Rosa — Rua São José S/N, núcleo de Posselândia (CNEFE NV_GEO_COORD=1).",
    },
    "52038521": {
        "cod_unico_endereco_cnefe": "80337901",
        "bairro": "Vila Luciene",
        "nucleo": "Posselândia",
        "nota": "Colégio Estadual de Posselândia — Rua Padre João Bosco Pereira S/N, Vila Luciene / Posselândia (CNEFE NV_GEO_COORD=1).",
    },
    "52038530": {
        "cod_unico_endereco_cnefe": "88871395",
        "bairro": "Vila João Pedro",
        "nucleo": "Sede de Guapó",
        "nota": "Colégio Estadual Deputado José de Assis — Rua 6 esq. Rua São João, Vila João Pedro (CNEFE NV_GEO_COORD=1).",
    },
    "52038548": {
        "cod_unico_endereco_cnefe": "80335399",
        "bairro": "Cidade Nova",
        "nucleo": "Sede de Guapó",
        "nota": "EM Dona Sanita — Rua 07 S/N, Conjunto Cidade Nova (CNEFE NV_GEO_COORD=1).",
    },
    "52038556": {
        "cod_unico_endereco_cnefe": "88870182",
        "bairro": "Centro",
        "nucleo": "Sede de Guapó",
        "nota": "CEPMG Dr. José Feliciano Ferreira — Av. Palmeiras 341 esq. Rua Itumbiara, Centro (CNEFE NV_GEO_COORD=1).",
    },
    "52038564": {
        "cod_unico_endereco_cnefe": "80333865",
        "bairro": "Centro",
        "nucleo": "Sede de Guapó",
        "nota": "EM Padre Conrado — Av. Abel de Oliveira 416, Centro (CNEFE NV_GEO_COORD=1).",
    },
    "52038572": {
        "cod_unico_endereco_cnefe": "80336476",
        "bairro": "Vila Boa",
        "nucleo": "Sede de Guapó",
        "nota": "CEPI Valdivino Serafim — Av. Brasília Qd 57, Vila Boa (CNEFE NV_GEO_COORD=1).",
    },
    "52098281": {
        "cod_unico_endereco_cnefe": "219894233",
        "bairro": "Buritis",
        "nucleo": "Sede de Guapó",
        "nota": "EMTI Verônica Moreira de Souza — Rua RB 02 Qd 5 S/N, Buritis (CNEFE NV_GEO_COORD=1).",
    },
    "52098460": {
        "cod_unico_endereco_cnefe": "103923130",
        "bairro": "Cidade Nova",
        "nucleo": "Sede de Guapó",
        "nota": "CMEI Floripes Maria de Jesus (Tia Lipinha) — Rua Odílio Ávila / Rua 4 B S/N, Cidade Nova (CNEFE NV_GEO_COORD=1).",
    },
    "52105032": {
        "cod_unico_endereco_cnefe": "211996845",
        "bairro": "Residencial Dona Alice",
        "nucleo": "Sede de Guapó",
        "nota": "EM Profª Juliana Maria de Sousa — Rua Filomena Francisca da Silva S/N, Residencial Dona Alice (CNEFE NV_GEO_COORD=1).",
    },
    "52107205": {
        "cod_unico_endereco_cnefe": "88870859",
        "bairro": "Jardim Imperial",
        "nucleo": "Sede de Guapó",
        "nota": "CMEI Geralda Rodrigues Novantino — Rua Alfa 06, Jardim Imperial (CNEFE NV_GEO_COORD=1).",
    },
    "52107647": {
        "cod_unico_endereco_cnefe": "211328653",
        "bairro": "Residencial Vale do Sol",
        "nucleo": "Sede de Guapó",
        "nota": "CMEI Marinete Benta de Paula Ribeiro (Tia Dodô) — Rua C 4 S/N, Residencial Vale do Sol (CNEFE NV_GEO_COORD=1).",
    },
    "52109925": {
        "cod_unico_endereco_cnefe": "212291624",
        "bairro": "Residencial Bandeiras",
        "nucleo": "Sede de Guapó",
        "endereco_fallback": "RUA 11 ESQ C/ RUA 06, QUADRA 08, S/N",
        "cep_fallback": "75354-000",
        "nota": "EM Vicentina Fortunata de Oliveira — escola ativa a partir do Censo 2025; prédio municipal na Rua 11, Residencial Bandeiras (CNEFE NV_GEO_COORD=1).",
    },
}
