"""Schema e validações do terceiro setor (OSCs) e cadastro de iniciativas culturais de Guapó.

Sem acesso à rede. Usa apenas a biblioteca padrão do Python.
"""

import re
from datetime import date

MUNICIPIO = "5209200"

CATEGORIAS_INICIATIVA = {
    "esporte",
    "musica",
    "cultura_artes",
    "artesanato",
    "acao_social",
    "educacao_contraturno",
    "juventude_convivencia",
}

ROTULOS_CATEGORIA_INICIATIVA = {
    "esporte": "Esporte e escolinhas",
    "musica": "Música e corais",
    "cultura_artes": "Cultura, teatro e artes",
    "artesanato": "Artesanato e economia criativa",
    "acao_social": "Ação social e acolhimento",
    "educacao_contraturno": "Reforço e contraturno",
    "juventude_convivencia": "Juventude e convivência",
}

PUBLICOS_ALVO = (
    "criancas",
    "adolescentes",
    "jovens",
    "adultos",
    "melhor_idade",
)

ROTULOS_PUBLICO_ALVO = {
    "criancas": "Crianças",
    "adolescentes": "Adolescentes",
    "jovens": "Jovens",
    "adultos": "Adultos",
    "melhor_idade": "Melhor idade",
}

STATUS_INICIATIVA = {"ativa", "sazonal", "planejada", "pausada"}
POTENCIAIS_PARCERIA = {"alta", "media", "baixa", "nao_avaliado"}
STATUS_LGPD = {"aprovado", "mascarado"}

EIXOS_ATUACAO = {
    "Esporte e lazer",
    "Cultura e arte",
    "Infância, educação e conselhos escolares",
    "Assistência, direitos sociais e melhor idade",
    "Organizações religiosas",
    "Associações de moradores e produtores",
    "Outras atividades associativas",
}

COLUNAS_OSCS_PADRONIZADAS = [
    "cnpj",
    "nome_publico",
    "natureza_juridica",
    "atividade_principal",
    "eixo_atuacao",
    "bairro",
    "nucleo",
    "bairro_cadastro",
    "revisao_lgpd",
]

COLUNAS_INICIATIVAS = [
    "id_iniciativa",
    "nome",
    "categoria",
    "descricao",
    "bairro",
    "nucleo",
    "publico_alvo",
    "periodicidade",
    "status",
    "potencial_parceria",
    "cnpj_osc",
    "data_registro",
]

_CAMPOS_INICIATIVA = {
    "id_iniciativa",
    "nome",
    "categoria",
    "descricao",
    "bairro",
    "publico_alvo",
    "periodicidade",
    "status",
    "potencial_parceria",
    "cnpj_osc",
    "data_registro",
}

_CAMPOS_PROIBIDOS_LGPD = {
    "telefone",
    "celular",
    "whatsapp",
    "email",
    "e_mail",
    "cpf",
    "rg",
    "responsavel",
    "dirigente",
    "endereco",
    "contato",
}

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_CNPJ_RE = re.compile(r"^\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}$")
_DATA_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _data_iso_valida(texto):
    if not isinstance(texto, str) or not _DATA_RE.fullmatch(texto):
        return False
    try:
        date.fromisoformat(texto)
        return True
    except ValueError:
        return False


def validar_iniciativas(doc, bairros_validos, cnpjs_validos=None):
    """Valida o cadastro versionado de iniciativas comunitárias (iniciativas.json)."""
    problemas = []
    if not isinstance(doc, dict):
        return ["iniciativas.json deve ser um objeto JSON"]
    if doc.get("versao_schema") != 1:
        problemas.append(f"versao_schema inesperada: {doc.get('versao_schema')!r}")
    if doc.get("codigo_ibge") != MUNICIPIO:
        problemas.append(f"codigo_ibge inesperado: {doc.get('codigo_ibge')!r}")

    itens = doc.get("iniciativas")
    if not isinstance(itens, list):
        return problemas + ["campo 'iniciativas' deve ser uma lista"]

    ids_vistos = set()
    publicos_set = set(PUBLICOS_ALVO)

    for idx, item in enumerate(itens):
        if not isinstance(item, dict):
            problemas.append(f"iniciativa[{idx}]: item deve ser dicionário")
            continue

        proibidos = {k.lower() for k in item} & _CAMPOS_PROIBIDOS_LGPD
        if proibidos:
            problemas.append(f"iniciativa[{idx}]: campos pessoais proibidos (LGPD): {sorted(proibidos)}")

        chaves_extras = set(item) - _CAMPOS_INICIATIVA
        chaves_faltando = _CAMPOS_INICIATIVA - set(item)
        if chaves_faltando:
            problemas.append(f"iniciativa[{idx}]: campos obrigatórios ausentes: {sorted(chaves_faltando)}")
            continue
        if chaves_extras and not proibidos:
            problemas.append(f"iniciativa[{idx}]: campos não previstos no schema: {sorted(chaves_extras)}")

        id_ini = item["id_iniciativa"]
        onde = id_ini if isinstance(id_ini, str) and id_ini else f"iniciativa[{idx}]"

        if not isinstance(id_ini, str) or not _SLUG_RE.fullmatch(id_ini):
            problemas.append(f"{onde}: id_iniciativa deve ser slug ASCII válido")
        elif id_ini in ids_vistos:
            problemas.append(f"{onde}: id_iniciativa duplicado")
        else:
            ids_vistos.add(id_ini)

        for campo in ("nome", "descricao", "periodicidade"):
            if not isinstance(item[campo], str) or not item[campo].strip():
                problemas.append(f"{onde}: {campo} vazio ou inválido")

        if item["categoria"] not in CATEGORIAS_INICIATIVA:
            problemas.append(f"{onde}: categoria inválida {item['categoria']!r}")
        if item["bairro"] not in bairros_validos:
            problemas.append(f"{onde}: bairro fora de bairros.geojson ({item['bairro']!r})")

        pubs = item["publico_alvo"]
        if not isinstance(pubs, list) or not pubs:
            problemas.append(f"{onde}: publico_alvo deve ser lista não-vazia")
        else:
            invalidos = [p for p in pubs if p not in publicos_set]
            if invalidos:
                problemas.append(f"{onde}: publico_alvo inválido {invalidos}")
            if len(pubs) != len(set(pubs)):
                problemas.append(f"{onde}: publico_alvo com duplicatas")

        if item["status"] not in STATUS_INICIATIVA:
            problemas.append(f"{onde}: status inválido {item['status']!r}")
        if item["potencial_parceria"] not in POTENCIAIS_PARCERIA:
            problemas.append(f"{onde}: potencial_parceria inválido {item['potencial_parceria']!r}")

        cnpj = item["cnpj_osc"]
        if not isinstance(cnpj, str) or (cnpj != "" and not _CNPJ_RE.fullmatch(cnpj)):
            problemas.append(f"{onde}: cnpj_osc malformado {cnpj!r}")
        elif cnpj and cnpjs_validos is not None and cnpj not in cnpjs_validos:
            problemas.append(f"{onde}: cnpj_osc não consta em oscs-ativas.csv ({cnpj})")

        if not _data_iso_valida(item["data_registro"]):
            problemas.append(f"{onde}: data_registro inválida {item['data_registro']!r}")

    return problemas


def validar_oscs_padronizadas(registros, bairros_validos):
    """Valida os registros padronizados das OSCs ativas de Guapó."""
    problemas = []
    if not registros:
        return ["lista de OSCs padronizadas está vazia"]

    vistos = set()
    for idx, r in enumerate(registros):
        if set(r) != set(COLUNAS_OSCS_PADRONIZADAS):
            problemas.append(f"osc[{idx}]: colunas fora do schema esperado")
            continue
        cnpj = r["cnpj"]
        onde = cnpj or f"osc[{idx}]"
        if not _CNPJ_RE.fullmatch(cnpj):
            problemas.append(f"{onde}: CNPJ malformado")
        elif cnpj in vistos:
            problemas.append(f"{onde}: CNPJ duplicado")
        vistos.add(cnpj)

        for campo in ("nome_publico", "natureza_juridica", "atividade_principal", "nucleo"):
            if not (r[campo] or "").strip():
                problemas.append(f"{onde}: {campo} vazio")
        if r["bairro"] not in bairros_validos:
            problemas.append(f"{onde}: bairro não consta em bairros.geojson ({r['bairro']!r})")
        if r["eixo_atuacao"] not in EIXOS_ATUACAO:
            problemas.append(f"{onde}: eixo_atuacao inválido {r['eixo_atuacao']!r}")
        if r["revisao_lgpd"] not in STATUS_LGPD:
            problemas.append(f"{onde}: revisao_lgpd inválida {r['revisao_lgpd']!r}")
    return problemas
