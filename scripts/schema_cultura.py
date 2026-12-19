"""Schema e validações geoespaciais/GeoJSON (RFC 7946) dos equipamentos de cultura e lazer de Guapó.

Reaproveita as primitivas geométricas de schema_escolas.py. Usa apenas a biblioteca padrão.
"""

import math
import re
from datetime import date

from schema_escolas import (
    BBOX_GUAPO,
    MUNICIPIO,
    ponto_no_poligono,
)

CATEGORIAS = {
    "praca_publica",
    "equipamento_esportivo",
    "centro_convivencia",
    "espaco_eventos_feira",
    "cultura_biblioteca",
}

ROTULOS_CATEGORIA = {
    "praca_publica": "Praça Pública",
    "equipamento_esportivo": "Equipamento Esportivo",
    "centro_convivencia": "Centro de Convivência / CRAS",
    "espaco_eventos_feira": "Espaço de Eventos / Feira",
    "cultura_biblioteca": "Cultura / Biblioteca / Museu",
}

GESTOES = {
    "Pública Municipal",
    "Pública Estadual",
    "Comunitária / Parceria",
    "Privada / Uso Comunitário",
}

CAMPOS_ESTRUTURA = (
    "quadra_poliesportiva",
    "campo_futebol",
    "pista_caminhada",
    "pista_skate",
    "parquinho_infantil",
    "academia_ar_livre",
    "espaco_eventos",
    "biblioteca_acervo",
)

CAMPOS_ENTORNO = (
    "domicilios_setor",
    "iluminacao_publica_pct",
    "pavimentacao_pct",
    "calcada_pct",
    "arborizacao_pct",
    "rampa_acessibilidade_pct",
)

ESTADOS_CONSERVACAO = {"bom", "regular", "precario", "nao_avaliado"}
NIVEIS_ILUMINACAO = {"adequada", "parcial", "inexistente", "nao_avaliado"}
NIVEIS_SEGURANCA = {"adequada", "atencao", "critica", "nao_avaliado"}

COLUNAS_EQUIPAMENTOS = [
    "id_equipamento",
    "codigo_ibge",
    "nome",
    "categoria",
    "subtipo",
    "gestao",
    "acesso_publico",
    "endereco",
    "cep",
    "bairro",
    "nucleo",
    "codigo_setor",
    "latitude",
    "longitude",
    "origem_coordenada",
    *CAMPOS_ESTRUTURA,
    *CAMPOS_ENTORNO,
    "estado_conservacao",
    "iluminacao_equipamento",
    "seguranca_entorno",
    "data_vistoria",
    "bairros_atendidos",
    "fonte",
]

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SETOR_RE = re.compile(rf"^{MUNICIPIO}\d{{8}}$")
_DATA_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _numero_finito(valor):
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) and math.isfinite(valor)


def _bool_ou_none(valor):
    return valor is None or isinstance(valor, bool)


def _data_iso_valida(texto):
    if not isinstance(texto, str) or not _DATA_RE.fullmatch(texto):
        return False
    try:
        date.fromisoformat(texto)
        return True
    except ValueError:
        return False


def _validar_bloco_avaliacao(aval, onde):
    problemas = []
    if not isinstance(aval, dict):
        return [f"{onde}: avaliacao_campo deve ser um dicionário"]
    chaves_esperadas = {
        "estado_conservacao",
        "iluminacao_equipamento",
        "seguranca_entorno",
        "data_vistoria",
        "observacoes",
    }
    if set(aval) != chaves_esperadas:
        return [f"{onde}: avaliacao_campo fora do schema esperado"]

    if aval["estado_conservacao"] not in ESTADOS_CONSERVACAO:
        problemas.append(f"{onde}: estado_conservacao inválido {aval['estado_conservacao']!r}")
    if aval["iluminacao_equipamento"] not in NIVEIS_ILUMINACAO:
        problemas.append(f"{onde}: iluminacao_equipamento inválido {aval['iluminacao_equipamento']!r}")
    if aval["seguranca_entorno"] not in NIVEIS_SEGURANCA:
        problemas.append(f"{onde}: seguranca_entorno inválido {aval['seguranca_entorno']!r}")
    if not isinstance(aval["observacoes"], str):
        problemas.append(f"{onde}: observacoes deve ser string")

    algum_avaliado = any(
        aval[c] != "nao_avaliado"
        for c in ("estado_conservacao", "iluminacao_equipamento", "seguranca_entorno")
    )
    data_v = aval["data_vistoria"]
    if algum_avaliado:
        if not _data_iso_valida(data_v):
            problemas.append(f"{onde}: data_vistoria obrigatória em formato YYYY-MM-DD quando avaliado ({data_v!r})")
    elif data_v != "" and not _data_iso_valida(data_v):
        problemas.append(f"{onde}: data_vistoria malformada ({data_v!r})")
    return problemas


def validar_vistorias(vistorias_doc, ids_validos=None):
    """Valida o arquivo vistorias.json de inspeções presenciais da IBNP."""
    problemas = []
    if not isinstance(vistorias_doc, dict):
        return ["vistorias.json deve ser um objeto JSON"]
    if vistorias_doc.get("versao_schema") != 1:
        problemas.append(f"versao_schema inesperada: {vistorias_doc.get('versao_schema')!r}")
    if vistorias_doc.get("codigo_ibge") != MUNICIPIO:
        problemas.append(f"codigo_ibge inesperado: {vistorias_doc.get('codigo_ibge')!r}")

    vistorias = vistorias_doc.get("vistorias")
    if not isinstance(vistorias, dict):
        return problemas + ["campo 'vistorias' deve ser um dicionário"]

    for eq_id, aval in vistorias.items():
        if not isinstance(eq_id, str) or not _SLUG_RE.fullmatch(eq_id):
            problemas.append(f"id de vistoria inválido: {eq_id!r}")
        elif ids_validos is not None and eq_id not in ids_validos:
            problemas.append(f"id de vistoria não existe no catálogo: {eq_id!r}")
        problemas.extend(_validar_bloco_avaliacao(aval, f"vistoria[{eq_id}]"))
    return problemas


def validar_geojson_equipamentos(geojson, malha_municipio=None):
    """Valida GeoJSON RFC 7946 dos equipamentos de cultura, lazer e esporte de Guapó."""
    problemas = []
    if not isinstance(geojson, dict) or geojson.get("type") != "FeatureCollection":
        return ["GeoJSON raiz deve ser um FeatureCollection"]

    features = geojson.get("features")
    if not isinstance(features, list) or not features:
        return ["FeatureCollection de equipamentos deve conter ao menos uma feature"]

    meta = geojson.get("metadata")
    if not isinstance(meta, dict):
        problemas.append("metadata ausente ou inválido")
    else:
        if meta.get("codigo_ibge") != MUNICIPIO:
            problemas.append(f"metadata.codigo_ibge inesperado: {meta.get('codigo_ibge')!r}")
        if meta.get("crs") != "EPSG:4326":
            problemas.append(f"metadata.crs inesperado: {meta.get('crs')!r}")
        if meta.get("total_equipamentos") != len(features):
            problemas.append("metadata.total_equipamentos diverge da quantidade de features")

    min_lon, min_lat, max_lon, max_lat = BBOX_GUAPO
    ids_vistos = set()
    coords_vistas = {}

    for idx, feat in enumerate(features):
        prefixo = f"feature[{idx}]"
        if not isinstance(feat, dict) or feat.get("type") != "Feature":
            problemas.append(f"{prefixo}: tipo inválido")
            continue
        props = feat.get("properties")
        geom = feat.get("geometry")
        if not isinstance(props, dict) or not isinstance(geom, dict):
            problemas.append(f"{prefixo}: properties ou geometry ausente")
            continue

        eq_id = props.get("id_equipamento", "")
        onde = eq_id or prefixo

        if not isinstance(eq_id, str) or not _SLUG_RE.fullmatch(eq_id):
            problemas.append(f"{onde}: id_equipamento deve ser slug ASCII válido ({eq_id!r})")
        else:
            if eq_id in ids_vistos:
                problemas.append(f"{onde}: id_equipamento duplicado")
            ids_vistos.add(eq_id)
        if feat.get("id") != eq_id:
            problemas.append(f"{onde}: feature.id diverge de properties.id_equipamento")
        if props.get("codigo_ibge") != MUNICIPIO:
            problemas.append(f"{onde}: codigo_ibge inesperado {props.get('codigo_ibge')!r}")

        # Geometria e geolocalização
        if geom.get("type") != "Point":
            problemas.append(f"{onde}: geometry.type deve ser 'Point'")
        coords = geom.get("coordinates")
        if (
            not isinstance(coords, list)
            or len(coords) != 2
            or not _numero_finito(coords[0])
            or not _numero_finito(coords[1])
        ):
            problemas.append(f"{onde}: geometry.coordinates inválido {coords!r}")
        else:
            lon, lat = float(coords[0]), float(coords[1])
            if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
                problemas.append(f"{onde}: coordenadas fora da faixa WGS84 ({lon}, {lat})")
            elif not (min_lon <= lon <= max_lon and min_lat <= lat <= max_lat):
                problemas.append(f"{onde}: coordenadas fora do BBOX de Guapó ({lon}, {lat})")
            elif malha_municipio is not None and not ponto_no_poligono(lon, lat, malha_municipio):
                problemas.append(f"{onde}: coordenadas fora do polígono oficial de Guapó ({lon}, {lat})")

            plat, plon = props.get("latitude"), props.get("longitude")
            if not (_numero_finito(plat) and _numero_finito(plon)):
                problemas.append(f"{onde}: properties.latitude/longitude inválidos")
            elif abs(float(plon) - lon) > 1e-6 or abs(float(plat) - lat) > 1e-6:
                problemas.append(f"{onde}: divergência entre geometry.coordinates e latitude/longitude")

            chave = (round(lon, 6), round(lat, 6))
            if chave in coords_vistas and coords_vistas[chave] != eq_id:
                problemas.append(f"{onde}: coordenadas duplicadas com {coords_vistas[chave]}")
            coords_vistas[chave] = eq_id

        # Campos textuais e classificações
        for campo in ("nome", "subtipo", "endereco", "bairro", "nucleo", "origem_coordenada", "fonte"):
            if not isinstance(props.get(campo), str) or not props[campo].strip():
                problemas.append(f"{onde}: {campo} vazio ou inválido")

        if props.get("categoria") not in CATEGORIAS:
            problemas.append(f"{onde}: categoria inválida {props.get('categoria')!r}")
        if props.get("gestao") not in GESTOES:
            problemas.append(f"{onde}: gestao inválida {props.get('gestao')!r}")
        if not isinstance(props.get("acesso_publico"), bool):
            problemas.append(f"{onde}: acesso_publico deve ser bool")

        cep = props.get("cep", "")
        if not isinstance(cep, str) or (cep != "" and not re.fullmatch(r"\d{5}-\d{3}", cep)):
            problemas.append(f"{onde}: cep malformado {cep!r}")

        setor = props.get("codigo_setor", "")
        if not isinstance(setor, str) or not _SETOR_RE.fullmatch(setor):
            problemas.append(f"{onde}: codigo_setor inválido {setor!r}")

        # Estrutura
        est = props.get("estrutura")
        if not isinstance(est, dict) or set(est) != set(CAMPOS_ESTRUTURA):
            problemas.append(f"{onde}: estrutura fora do schema esperado")
        else:
            for k, v in est.items():
                if not _bool_ou_none(v):
                    problemas.append(f"{onde}: estrutura.{k} deve ser bool ou None")

        # Entorno IBGE 2022
        ent = props.get("entorno_ibge_2022")
        if not isinstance(ent, dict) or set(ent) != set(CAMPOS_ENTORNO):
            problemas.append(f"{onde}: entorno_ibge_2022 fora do schema esperado")
        else:
            dom = ent["domicilios_setor"]
            if dom is not None and (not isinstance(dom, int) or isinstance(dom, bool) or dom < 0):
                problemas.append(f"{onde}: domicilios_setor inválido {dom!r}")
            for k in CAMPOS_ENTORNO[1:]:
                val = ent[k]
                if val is not None and (not _numero_finito(val) or not 0.0 <= float(val) <= 100.0):
                    problemas.append(f"{onde}: entorno_ibge_2022.{k} fora de 0 a 100 ({val!r})")

        # Avaliação de campo
        problemas.extend(_validar_bloco_avaliacao(props.get("avaliacao_campo"), onde))

        # Bairros atendidos
        atend = props.get("bairros_atendidos")
        if not isinstance(atend, list) or not all(isinstance(b, str) and b.strip() for b in atend):
            problemas.append(f"{onde}: bairros_atendidos inválido")

    return problemas


def validar_cobertura_bairros(cobertura_geo, equipamentos_geo):
    """Valida GeoJSON RFC 7946 de cobertura cultural/esportiva por bairro."""
    problemas = []
    if not isinstance(cobertura_geo, dict) or cobertura_geo.get("type") != "FeatureCollection":
        return ["cobertura_bairros.geojson deve ser um FeatureCollection"]
    features = cobertura_geo.get("features")
    if not isinstance(features, list) or not features:
        return ["cobertura_bairros.geojson deve conter ao menos uma feature"]

    ids_eq = {f["properties"]["id_equipamento"] for f in equipamentos_geo.get("features", [])}
    vistos = set()

    for idx, feat in enumerate(features):
        props = feat.get("properties", {}) if isinstance(feat, dict) else {}
        geom = feat.get("geometry", {}) if isinstance(feat, dict) else {}
        nome = props.get("bairro") or f"bairro[{idx}]"

        if not isinstance(props.get("bairro"), str) or not props["bairro"].strip():
            problemas.append(f"{nome}: nome de bairro vazio")
        elif nome in vistos:
            problemas.append(f"{nome}: bairro duplicado")
        else:
            vistos.add(nome)

        tipo = geom.get("type")
        if tipo == "Polygon":
            aneis = geom.get("coordinates", [])
            if not aneis or len(aneis[0]) < 4 or aneis[0][0] != aneis[0][-1]:
                problemas.append(f"{nome}: polígono com anel aberto ou inválido")
        elif tipo == "Point":
            coords = geom.get("coordinates", [])
            if len(coords) != 2 or not (_numero_finito(coords[0]) and _numero_finito(coords[1])):
                problemas.append(f"{nome}: ponto inválido")
        else:
            problemas.append(f"{nome}: geometry.type inesperado {tipo!r}")

        eq_bairro = props.get("equipamentos_no_bairro", [])
        if not isinstance(eq_bairro, list) or props.get("total_equipamentos_no_bairro") != len(eq_bairro):
            problemas.append(f"{nome}: equipamentos_no_bairro inconsistente")
        else:
            for eq_id in eq_bairro:
                if eq_id not in ids_eq:
                    problemas.append(f"{nome}: id_equipamento desconhecido em equipamentos_no_bairro: {eq_id}")

        prox_id = props.get("equipamento_mais_proximo_id")
        if prox_id not in ids_eq:
            problemas.append(f"{nome}: equipamento_mais_proximo_id inválido {prox_id!r}")
        dist = props.get("distancia_equipamento_mais_proximo_km")
        if not _numero_finito(dist) or dist < 0:
            problemas.append(f"{nome}: distancia_equipamento_mais_proximo_km inválida")

        ilum = props.get("iluminacao_publica_media_pct")
        if ilum is not None and (not _numero_finito(ilum) or not 0.0 <= float(ilum) <= 100.0):
            problemas.append(f"{nome}: iluminacao_publica_media_pct inválida {ilum!r}")

    return problemas


def _bool_texto(valor):
    if valor is None:
        return ""
    return "sim" if valor else "não"


def _num_texto(valor):
    if valor is None:
        return ""
    return str(valor)


def validar_consistencia_csv_geojson_cultura(linhas_csv, geojson):
    """Garante paridade 1:1 entre equipamentos.csv e equipamentos.geojson."""
    problemas = []
    features = geojson.get("features", [])
    if len(linhas_csv) != len(features):
        problemas.append(f"quantidade diverge: CSV={len(linhas_csv)} vs GeoJSON={len(features)}")

    por_id_geo = {f["properties"]["id_equipamento"]: f["properties"] for f in features}
    por_id_csv = {r["id_equipamento"]: r for r in linhas_csv}
    if set(por_id_csv) != set(por_id_geo):
        return problemas + ["conjunto de id_equipamento diverge entre CSV e GeoJSON"]

    for eq_id, prop in por_id_geo.items():
        linha = por_id_csv[eq_id]
        for campo in ("nome", "categoria", "subtipo", "gestao", "endereco", "cep", "bairro", "nucleo", "codigo_setor"):
            if linha.get(campo) != prop.get(campo):
                problemas.append(f"{eq_id}: campo {campo!r} diverge entre CSV e GeoJSON")
        if abs(float(linha["latitude"]) - float(prop["latitude"])) > 1e-6:
            problemas.append(f"{eq_id}: latitude diverge entre CSV e GeoJSON")
        if abs(float(linha["longitude"]) - float(prop["longitude"])) > 1e-6:
            problemas.append(f"{eq_id}: longitude diverge entre CSV e GeoJSON")
        if linha["acesso_publico"] != _bool_texto(prop["acesso_publico"]):
            problemas.append(f"{eq_id}: acesso_publico diverge entre CSV e GeoJSON")
        for k in CAMPOS_ESTRUTURA:
            if linha[k] != _bool_texto(prop["estrutura"][k]):
                problemas.append(f"{eq_id}: estrutura {k!r} diverge entre CSV e GeoJSON")
        for k in CAMPOS_ENTORNO:
            if linha[k] != _num_texto(prop["entorno_ibge_2022"][k]):
                problemas.append(f"{eq_id}: entorno {k!r} diverge entre CSV e GeoJSON")
        aval = prop["avaliacao_campo"]
        for k in ("estado_conservacao", "iluminacao_equipamento", "seguranca_entorno", "data_vistoria"):
            if linha[k] != aval[k]:
                problemas.append(f"{eq_id}: avaliacao_campo {k!r} diverge entre CSV e GeoJSON")

    return problemas
