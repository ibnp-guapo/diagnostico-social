"""Schema e validações geoespaciais/GeoJSON (RFC 7946) das escolas de Guapó.

Usa apenas a biblioteca padrão do Python (sem acesso à rede).
"""

import math
import re

MUNICIPIO = "5209200"  # Guapó - GO
# Envelope de sanidade [min_lon, min_lat, max_lon, max_lat] do município de Guapó - GO
BBOX_GUAPO = (-49.85, -17.05, -49.35, -16.70)

DEPENDENCIAS_PUBLICAS = {"Federal", "Estadual", "Municipal"}
LOCALIZACOES = {"Urbana", "Rural"}
TIPOS_UNIDADE = {"Creche / CMEI", "Escola Municipal", "Escola Estadual", "Escola Federal"}
ETAPAS_ACEITAS = {
    "Creche",
    "Pré-escola",
    "Ensino Fundamental - Anos Iniciais",
    "Ensino Fundamental - Anos Finais",
    "Ensino Médio",
    "EJA - Ensino Fundamental",
    "EJA - Ensino Médio",
    "Educação Profissional",
    "Educação Especial",
}
CAMPOS_INFRA = (
    "biblioteca",
    "sala_leitura",
    "biblioteca_ou_sala_leitura",
    "sala_informatica",
    "quadra_esportes",
    "quadra_esportes_coberta",
    "quadra_esportes_descoberta",
    "alimentacao_escolar",
    "internet",
    "internet_alunos",
    "refeitorio",
    "parque_infantil",
    "acessibilidade_pcd",
)
COLUNAS_ESCOLAS = [
    "codigo_escola",
    "codigo_ibge",
    "escola",
    "tipo_unidade",
    "dependencia",
    "localizacao",
    "situacao",
    "endereco",
    "cep",
    "bairro",
    "bairro_censo",
    "nucleo",
    "latitude",
    "longitude",
    "origem_coordenada",
    "etapas_ensino",
    "oferece_creche",
    *CAMPOS_INFRA,
    "bairros_atendidos",
    "ano_censo",
    "fonte",
]

_RAIO_TERRA_KM = 6371.0088
_EPS = 1e-12


def _numero_finito(valor):
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) and math.isfinite(valor)


def _ponto_no_segmento(px, py, ax, ay, bx, by):
    cruzado = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
    if abs(cruzado) > _EPS:
        return False
    return (
        min(ax, bx) - _EPS <= px <= max(ax, bx) + _EPS
        and min(ay, by) - _EPS <= py <= max(ay, by) + _EPS
    )


def _ponto_no_anel(lon, lat, anel):
    if len(anel) < 4:
        return False
    dentro = False
    for i in range(len(anel) - 1):
        ax, ay = anel[i][0], anel[i][1]
        bx, by = anel[i + 1][0], anel[i + 1][1]
        if _ponto_no_segmento(lon, lat, ax, ay, bx, by):
            return True
        cruza_y = (ay > lat) != (by > lat)
        if cruza_y:
            x_intersecao = ax + (lat - ay) * (bx - ax) / (by - ay)
            if lon < x_intersecao:
                dentro = not dentro
    return dentro


def _ponto_em_poligono_coords(lon, lat, aneis):
    if not aneis or not _ponto_no_anel(lon, lat, aneis[0]):
        return False
    for buraco in aneis[1:]:
        if _ponto_no_anel(lon, lat, buraco):
            # Se está estritamente dentro do buraco, está fora do polígono
            if not any(
                _ponto_no_segmento(lon, lat, buraco[i][0], buraco[i][1], buraco[i + 1][0], buraco[i + 1][1])
                for i in range(len(buraco) - 1)
            ):
                return False
    return True


def _extrair_geometrias(obj):
    if not isinstance(obj, dict):
        return []
    tipo = obj.get("type")
    if tipo == "FeatureCollection":
        geoms = []
        for feat in obj.get("features", []):
            geoms.extend(_extrair_geometrias(feat))
        return geoms
    if tipo == "Feature":
        return _extrair_geometrias(obj.get("geometry"))
    if tipo in ("Polygon", "MultiPolygon"):
        return [obj]
    return []


def ponto_no_poligono(lon, lat, geometria):
    """Verifica por Ray Casting se (lon, lat) está dentro ou na borda da geometria."""
    if not (_numero_finito(lon) and _numero_finito(lat)):
        return False
    for geom in _extrair_geometrias(geometria):
        tipo = geom.get("type")
        coords = geom.get("coordinates", [])
        if tipo == "Polygon":
            if _ponto_em_poligono_coords(lon, lat, coords):
                return True
        elif tipo == "MultiPolygon":
            if any(_ponto_em_poligono_coords(lon, lat, poly) for poly in coords):
                return True
    return False


def distancia_haversine_km(lat1, lon1, lat2, lon2):
    """Distância geodésica em quilômetros entre dois pontos WGS84."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * _RAIO_TERRA_KM * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def envoltoria_convexa(pontos):
    """Envoltória convexa (Andrew's Monotone Chain) como anel fechado CCW (RFC 7946).

    Devolve [] quando há menos de 3 pontos não-colineares.
    """
    unicos = sorted({(float(p[0]), float(p[1])) for p in pontos})
    if len(unicos) < 3:
        return []

    def produto_vetorial(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    inferior = []
    for p in unicos:
        while len(inferior) >= 2 and produto_vetorial(inferior[-2], inferior[-1], p) <= _EPS:
            inferior.pop()
        inferior.append(p)

    superior = []
    for p in reversed(unicos):
        while len(superior) >= 2 and produto_vetorial(superior[-2], superior[-1], p) <= _EPS:
            superior.pop()
        superior.append(p)

    casco = inferior[:-1] + superior[:-1]
    if len(casco) < 3:
        return []
    # Área orientada > 0 confirma não-colinearidade e sentido anti-horário (CCW)
    anel = casco + [casco[0]]
    area2 = sum(
        anel[i][0] * anel[i + 1][1] - anel[i + 1][0] * anel[i][1]
        for i in range(len(anel) - 1)
    )
    if abs(area2) <= _EPS:
        return []
    return anel


def _validar_bool_ou_none(valor):
    return valor is None or isinstance(valor, bool)


def validar_geojson_escolas(geojson, malha_municipio=None):
    """Valida GeoJSON RFC 7946 das escolas públicas de Guapó; devolve lista de problemas."""
    problemas = []
    if not isinstance(geojson, dict) or geojson.get("type") != "FeatureCollection":
        return ["GeoJSON raiz deve ser um FeatureCollection"]

    features = geojson.get("features")
    if not isinstance(features, list) or not features:
        return ["FeatureCollection de escolas deve conter ao menos uma feature"]

    meta = geojson.get("metadata")
    if not isinstance(meta, dict):
        problemas.append("metadata ausente ou inválido no FeatureCollection")
    else:
        if meta.get("codigo_ibge") != MUNICIPIO:
            problemas.append(f"metadata.codigo_ibge inesperado: {meta.get('codigo_ibge')!r}")
        if meta.get("crs") != "EPSG:4326":
            problemas.append(f"metadata.crs inesperado: {meta.get('crs')!r}")
        if meta.get("total_escolas") != len(features):
            problemas.append("metadata.total_escolas diverge da quantidade de features")

    min_lon, min_lat, max_lon, max_lat = BBOX_GUAPO
    codigos_vistos = set()
    coords_vistas = {}

    for idx, feat in enumerate(features):
        prefixo = f"feature[{idx}]"
        if not isinstance(feat, dict) or feat.get("type") != "Feature":
            problemas.append(f"{prefixo}: tipo inválido (esperado 'Feature')")
            continue

        props = feat.get("properties")
        geom = feat.get("geometry")
        if not isinstance(props, dict) or not isinstance(geom, dict):
            problemas.append(f"{prefixo}: properties ou geometry ausente")
            continue

        codigo = props.get("codigo_escola", "")
        onde = codigo or prefixo

        if not isinstance(codigo, str) or not re.fullmatch(MUNICIPIO[:2] + r"\d{6}", codigo):
            problemas.append(f"{onde}: codigo_escola inválido {codigo!r}")
        else:
            if codigo in codigos_vistos:
                problemas.append(f"{onde}: codigo_escola duplicado")
            codigos_vistos.add(codigo)
        if feat.get("id") != codigo:
            problemas.append(f"{onde}: feature.id diverge de properties.codigo_escola")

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

            prop_lat, prop_lon = props.get("latitude"), props.get("longitude")
            if not (_numero_finito(prop_lat) and _numero_finito(prop_lon)):
                problemas.append(f"{onde}: properties.latitude/longitude inválidos")
            elif abs(float(prop_lon) - lon) > 1e-6 or abs(float(prop_lat) - lat) > 1e-6:
                problemas.append(f"{onde}: divergência entre geometry.coordinates e latitude/longitude")

            chave_coord = (round(lon, 6), round(lat, 6))
            if chave_coord in coords_vistas and coords_vistas[chave_coord] != codigo:
                problemas.append(
                    f"{onde}: coordenadas duplicadas com escola {coords_vistas[chave_coord]}"
                )
            coords_vistas[chave_coord] = codigo

        # Atributos cadastrais
        for campo in ("escola", "endereco", "bairro", "nucleo", "origem_coordenada", "fonte"):
            if not isinstance(props.get(campo), str) or not props[campo].strip():
                problemas.append(f"{onde}: {campo} vazio ou inválido")

        cep = props.get("cep", "")
        if not isinstance(cep, str) or (cep != "" and not re.fullmatch(r"\d{5}-\d{3}", cep)):
            problemas.append(f"{onde}: cep malformado {cep!r}")

        if props.get("dependencia") not in DEPENDENCIAS_PUBLICAS:
            problemas.append(f"{onde}: dependencia inválida {props.get('dependencia')!r}")
        if props.get("localizacao") not in LOCALIZACOES:
            problemas.append(f"{onde}: localizacao inválida {props.get('localizacao')!r}")
        if props.get("tipo_unidade") not in TIPOS_UNIDADE:
            problemas.append(f"{onde}: tipo_unidade inválido {props.get('tipo_unidade')!r}")

        # Etapas de ensino
        etapas = props.get("etapas_ensino")
        if not isinstance(etapas, list) or not etapas:
            problemas.append(f"{onde}: etapas_ensino deve ser lista não-vazia")
        else:
            invalidas = [e for e in etapas if e not in ETAPAS_ACEITAS]
            if invalidas:
                problemas.append(f"{onde}: etapas_ensino desconhecidas {invalidas}")
            if len(etapas) != len(set(etapas)):
                problemas.append(f"{onde}: etapas_ensino com duplicatas")
            if not isinstance(props.get("oferece_creche"), bool) or props["oferece_creche"] != (
                "Creche" in etapas
            ):
                problemas.append(f"{onde}: oferece_creche inconsistente com etapas_ensino")

        # Infraestrutura básica
        infra = props.get("infraestrutura")
        if not isinstance(infra, dict) or set(infra) != set(CAMPOS_INFRA):
            problemas.append(f"{onde}: infraestrutura fora do schema esperado")
        else:
            for k, v in infra.items():
                if not _validar_bool_ou_none(v):
                    problemas.append(f"{onde}: infraestrutura.{k} deve ser bool ou None, obtido {v!r}")
            if (infra.get("biblioteca") is True or infra.get("sala_leitura") is True) and infra.get(
                "biblioteca_ou_sala_leitura"
            ) is not True:
                problemas.append(
                    f"{onde}: invariante violado (biblioteca/sala_leitura sem biblioteca_ou_sala_leitura)"
                )
            if (
                infra.get("quadra_esportes_coberta") is True
                or infra.get("quadra_esportes_descoberta") is True
            ) and infra.get("quadra_esportes") is not True:
                problemas.append(
                    f"{onde}: invariante violado (quadra coberta/descoberta sem quadra_esportes)"
                )

        # Bairros atendidos
        atendidos = props.get("bairros_atendidos")
        if not isinstance(atendidos, list) or not all(
            isinstance(b, str) and b.strip() for b in atendidos
        ):
            problemas.append(f"{onde}: bairros_atendidos inválido")

    return problemas


def validar_geojson_bairros(geojson, escolas_geojson):
    """Valida GeoJSON RFC 7946 dos bairros/localidades e consistência com escolas."""
    problemas = []
    if not isinstance(geojson, dict) or geojson.get("type") != "FeatureCollection":
        return ["GeoJSON de bairros deve ser um FeatureCollection"]

    features = geojson.get("features")
    if not isinstance(features, list) or not features:
        return ["FeatureCollection de bairros deve conter ao menos uma feature"]

    codigos_escolas = {
        f["properties"]["codigo_escola"]
        for f in escolas_geojson.get("features", [])
        if isinstance(f, dict) and isinstance(f.get("properties"), dict)
    }

    bairros_vistos = set()
    for idx, feat in enumerate(features):
        props = feat.get("properties", {}) if isinstance(feat, dict) else {}
        geom = feat.get("geometry", {}) if isinstance(feat, dict) else {}
        nome = props.get("bairro") or f"bairro[{idx}]"

        if not isinstance(props.get("bairro"), str) or not props["bairro"].strip():
            problemas.append(f"{nome}: nome de bairro vazio")
        elif nome in bairros_vistos:
            problemas.append(f"{nome}: bairro duplicado")
        else:
            bairros_vistos.add(nome)

        tipo = geom.get("type")
        if tipo == "Polygon":
            aneis = geom.get("coordinates", [])
            if not aneis or len(aneis[0]) < 4 or aneis[0][0] != aneis[0][-1]:
                problemas.append(f"{nome}: polígono com anel aberto ou inválido")
        elif tipo == "Point":
            coords = geom.get("coordinates", [])
            if len(coords) != 2 or not (_numero_finito(coords[0]) and _numero_finito(coords[1])):
                problemas.append(f"{nome}: ponto de bairro inválido")
        else:
            problemas.append(f"{nome}: geometry.type inesperado {tipo!r}")

        if not (
            _numero_finito(props.get("centroide_latitude"))
            and _numero_finito(props.get("centroide_longitude"))
        ):
            problemas.append(f"{nome}: centróide inválido")

        escolas_bairro = props.get("escolas_no_bairro", [])
        if not isinstance(escolas_bairro, list):
            problemas.append(f"{nome}: escolas_no_bairro deve ser lista")
        else:
            if props.get("total_escolas_no_bairro") != len(escolas_bairro):
                problemas.append(f"{nome}: total_escolas_no_bairro inconsistente")
            for cod in escolas_bairro:
                if cod not in codigos_escolas:
                    problemas.append(f"{nome}: codigo_escola desconhecido em escolas_no_bairro: {cod}")

        prox_cod = props.get("escola_mais_proxima_codigo")
        if prox_cod not in codigos_escolas:
            problemas.append(f"{nome}: escola_mais_proxima_codigo inválido {prox_cod!r}")
        if not _numero_finito(props.get("distancia_escola_mais_proxima_km")) or props[
            "distancia_escola_mais_proxima_km"
        ] < 0:
            problemas.append(f"{nome}: distancia_escola_mais_proxima_km inválida")

    return problemas


def _bool_para_texto(valor):
    if valor is None:
        return ""
    return "sim" if valor else "não"


def validar_consistencia_csv_geojson(linhas_csv, geojson):
    """Garante paridade 1:1 entre escolas.csv e escolas.geojson."""
    problemas = []
    features = geojson.get("features", [])
    if len(linhas_csv) != len(features):
        problemas.append(
            f"quantidade de registros diverge: CSV={len(linhas_csv)} vs GeoJSON={len(features)}"
        )

    por_codigo_geo = {f["properties"]["codigo_escola"]: f["properties"] for f in features}
    por_codigo_csv = {r["codigo_escola"]: r for r in linhas_csv}

    if set(por_codigo_csv) != set(por_codigo_geo):
        problemas.append("conjunto de codigo_escola diverge entre CSV e GeoJSON")
        return problemas

    for cod, prop in por_codigo_geo.items():
        linha = por_codigo_csv[cod]
        for campo in ("escola", "tipo_unidade", "dependencia", "localizacao", "endereco", "cep", "bairro", "nucleo"):
            if linha.get(campo) != prop.get(campo):
                problemas.append(f"{cod}: campo {campo!r} diverge entre CSV e GeoJSON")
        if abs(float(linha["latitude"]) - float(prop["latitude"])) > 1e-6:
            problemas.append(f"{cod}: latitude diverge entre CSV e GeoJSON")
        if abs(float(linha["longitude"]) - float(prop["longitude"])) > 1e-6:
            problemas.append(f"{cod}: longitude diverge entre CSV e GeoJSON")
        if linha["etapas_ensino"] != " | ".join(prop["etapas_ensino"]):
            problemas.append(f"{cod}: etapas_ensino diverge entre CSV e GeoJSON")
        if linha["oferece_creche"] != _bool_para_texto(prop["oferece_creche"]):
            problemas.append(f"{cod}: oferece_creche diverge entre CSV e GeoJSON")
        for k in CAMPOS_INFRA:
            if linha[k] != _bool_para_texto(prop["infraestrutura"][k]):
                problemas.append(f"{cod}: infraestrutura {k!r} diverge entre CSV e GeoJSON")

    return problemas
