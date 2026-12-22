"""Mapeamento georreferenciado das escolas públicas e creches de Guapó - GO.

Uso:
    python scripts/baixar_escolas.py                  # baixa fontes, valida e grava em dados/educacao/
    python scripts/baixar_escolas.py --saida teste    # grava em pasta alternativa
    python scripts/baixar_escolas.py --apenas-mapa    # regenera mapa_escolas.html dos GeoJSONs locais

Fontes oficiais:
- INEP — Microdados do Censo Escolar 2025 (cadastro ativo, etapas e infraestrutura)
- INEP — Microdados do Censo Escolar 2024 (endereços oficiais omitidos em 2025)
- IBGE — CNEFE 2022 de Guapó (coordenadas oficiais NV_GEO_COORD=1 e bairros)
- IBGE — Malha Municipal de Guapó (5209200) para validação ponto-em-polígono

Usa apenas a biblioteca padrão do Python.
"""

import argparse
import csv
import io
import json
import struct
import sys
import unicodedata
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

from baixar_pnds import CABECALHOS, buscar, buscar_json, gravar_csv
from curadoria_escolas import CURADORIA_ESCOLAS, normalizar_bairro
from schema_escolas import (
    CAMPOS_INFRA,
    COLUNAS_ESCOLAS,
    MUNICIPIO,
    distancia_haversine_km,
    envoltoria_convexa,
    validar_consistencia_csv_geojson,
    validar_geojson_bairros,
    validar_geojson_escolas,
)

SAIDA = Path(__file__).resolve().parent.parent / "dados" / "educacao"
ANO_CENSO = 2025

URL_CENSO_2025 = "https://download.inep.gov.br/dados_abertos/microdados_censo_escolar_2025_.zip"
URL_CENSO_2024 = "https://download.inep.gov.br/dados_abertos/microdados_censo_escolar_2024.zip"
URL_CNEFE_GUAPO = (
    "https://ftp.ibge.gov.br/Cadastro_Nacional_de_Enderecos_para_Fins_Estatisticos/"
    "Censo_Demografico_2022/Arquivos_CNEFE/CSV/Municipio/52_GO/5209200_GUAPO.zip"
)
URL_MALHA_GUAPO = (
    f"https://servicodados.ibge.gov.br/api/v3/malhas/municipios/{MUNICIPIO}"
    "?formato=application/vnd.geo+json"
)

DEPENDENCIAS = {"1": "Federal", "2": "Estadual", "3": "Municipal", "4": "Privada"}
LOCALIZACOES = {"1": "Urbana", "2": "Rural"}
SITUACOES = {"1": "Em atividade", "2": "Paralisada", "3": "Extinta", "4": "Extinta em anos anteriores"}

ETAPAS_ATENDIMENTO = (
    ("creche", "Creche"),
    ("pre_escola", "Pré-escola"),
    ("fundamental_iniciais", "Ensino Fundamental - Anos Iniciais"),
    ("fundamental_finais", "Ensino Fundamental - Anos Finais"),
    ("ensino_medio", "Ensino Médio"),
)


def _simplificar(texto):
    decomposto = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in decomposto if not unicodedata.combining(c)).upper().strip()


def _flag_opcional(linha, coluna):
    """Interpreta indicador binário do Censo Escolar: '1'->True, '0'->False, ''->None."""
    bruto = (linha.get(coluna) or "").strip()
    if bruto == "":
        return None
    if bruto == "1":
        return True
    if bruto == "0":
        return False
    raise RuntimeError(f"valor inesperado em {coluna}: {bruto!r}")


def _flag_qualquer(linha, *colunas):
    valores = [_flag_opcional(linha, c) for c in colunas if c in linha]
    return any(v is True for v in valores)


def _formatar_cep(bruto):
    digitos = "".join(c for c in (bruto or "") if c.isdigit())
    if not digitos:
        return ""
    if len(digitos) != 8:
        raise RuntimeError(f"CEP inválido: {bruto!r}")
    return f"{digitos[:5]}-{digitos[5:]}"


def _montar_endereco_2024(linha_2024):
    rua = " ".join((linha_2024.get("DS_ENDERECO") or "").split())
    numero = " ".join((linha_2024.get("NU_ENDERECO") or "").split())
    complemento = " ".join((linha_2024.get("DS_COMPLEMENTO") or "").split())
    if not rua:
        return ""
    endereco = f"{rua}, {numero}" if numero else rua
    if complemento:
        endereco = f"{endereco} - {complemento}"
    return endereco


def _extrair_etapas(linha):
    etapas = []
    if _flag_qualquer(linha, "IN_COMUM_CRECHE", "IN_ESP_EXCLUSIVA_CRECHE"):
        etapas.append("Creche")
    if _flag_qualquer(linha, "IN_COMUM_PRE", "IN_ESP_EXCLUSIVA_PRE"):
        etapas.append("Pré-escola")
    if _flag_qualquer(linha, "IN_COMUM_FUND_AI", "IN_ESP_EXCLUSIVA_FUND_AI"):
        etapas.append("Ensino Fundamental - Anos Iniciais")
    if _flag_qualquer(linha, "IN_COMUM_FUND_AF", "IN_ESP_EXCLUSIVA_FUND_AF"):
        etapas.append("Ensino Fundamental - Anos Finais")
    if _flag_qualquer(
        linha,
        "IN_COMUM_MEDIO_MEDIO",
        "IN_COMUM_MEDIO_INTEGRADO",
        "IN_COMUM_MEDIO_NORMAL",
        "IN_COMUM_MEDIO_FIC",
        "IN_ESP_EXCLUSIVA_MEDIO_MEDIO",
        "IN_ESP_EXCLUSIVA_MEDIO_INTEGR",
        "IN_ESP_EXCLUSIVA_MEDIO_FIC",
        "IN_ESP_EXCLUSIVA_MEDIO_NORMAL",
    ):
        etapas.append("Ensino Médio")
    if _flag_qualquer(linha, "IN_COMUM_EJA_FUND", "IN_ESP_EXCLUSIVA_EJA_FUND"):
        etapas.append("EJA - Ensino Fundamental")
    if _flag_qualquer(linha, "IN_COMUM_EJA_MEDIO", "IN_ESP_EXCLUSIVA_EJA_MEDIO"):
        etapas.append("EJA - Ensino Médio")
    if _flag_qualquer(linha, "IN_PROFISSIONALIZANTE", "IN_COMUM_PROF", "IN_ESP_EXCLUSIVA_PROF"):
        etapas.append("Educação Profissional")
    if _flag_qualquer(linha, "IN_ESPECIAL_EXCLUSIVA") or (linha.get("TP_AEE") or "").strip() in ("1", "2"):
        etapas.append("Educação Especial")
    return etapas


def _determinar_tipo_unidade(nome, dependencia, etapas):
    nome_s = _simplificar(nome)
    if (
        "CMEI" in nome_s
        or "EDUCACAO INFANTIL" in nome_s
        or "ENSINO INFANTIL" in nome_s
        or "CRECHE" in nome_s
        or (etapas and set(etapas) <= {"Creche", "Pré-escola"} and "Creche" in etapas)
    ):
        return "Creche / CMEI"
    return f"Escola {dependencia}"


def filtrar_escolas_publicas_ativas(linhas_censo):
    """Filtra apenas escolas públicas (Federal, Estadual, Municipal) em atividade em Guapó."""
    return [
        r
        for r in linhas_censo
        if (r.get("CO_MUNICIPIO") or "").strip() == MUNICIPIO
        and (r.get("TP_SITUACAO_FUNCIONAMENTO") or "").strip() == "1"
        and (r.get("TP_DEPENDENCIA") or "").strip() in ("1", "2", "3")
    ]


def interpretar_escola_censo(linha_2025, linha_2024, curadoria, cnefe_por_id):
    """Combina Censo 2025, endereço 2024, curadoria auditada e coordenadas do CNEFE 2022."""
    codigo = (linha_2025.get("CO_ENTIDADE") or "").strip()
    nome = " ".join((linha_2025.get("NO_ENTIDADE") or "").split())
    if not codigo or not nome:
        raise RuntimeError(f"escola sem código ou nome: {linha_2025!r}")

    dep_cod = (linha_2025.get("TP_DEPENDENCIA") or "").strip()
    if dep_cod not in ("1", "2", "3"):
        raise RuntimeError(f"{codigo}: dependência não pública ou desconhecida: {dep_cod!r}")
    dependencia = DEPENDENCIAS[dep_cod]

    loc_cod = (linha_2025.get("TP_LOCALIZACAO") or "").strip()
    if loc_cod not in LOCALIZACOES:
        raise RuntimeError(f"{codigo}: localização desconhecida: {loc_cod!r}")
    localizacao = LOCALIZACOES[loc_cod]

    sit_cod = (linha_2025.get("TP_SITUACAO_FUNCIONAMENTO") or "").strip()
    if sit_cod != "1":
        raise RuntimeError(f"{codigo}: situação inesperada: {sit_cod!r}")

    if codigo not in curadoria:
        raise RuntimeError(
            f"escola pública ativa sem curadoria territorial: {codigo} ({nome}). "
            "Atualize scripts/curadoria_escolas.py antes de publicar."
        )
    cura = curadoria[codigo]
    id_cnefe = cura["cod_unico_endereco_cnefe"]
    if id_cnefe not in cnefe_por_id:
        raise RuntimeError(
            f"{codigo}: COD_UNICO_ENDERECO {id_cnefe!r} não encontrado no CNEFE 2022 de Guapó"
        )
    reg_cnefe = cnefe_por_id[id_cnefe]
    lat = round(float(reg_cnefe["LATITUDE"]), 6)
    lon = round(float(reg_cnefe["LONGITUDE"]), 6)

    endereco = _montar_endereco_2024(linha_2024) if linha_2024 else ""
    cep = _formatar_cep(linha_2024.get("CO_CEP", "")) if linha_2024 else ""
    bairro_censo = " ".join((linha_2024.get("NO_BAIRRO") or "").split()) if linha_2024 else ""

    if not endereco:
        endereco = (cura.get("endereco_fallback") or "").strip()
    if not cep and cura.get("cep_fallback"):
        cep = _formatar_cep(cura["cep_fallback"])
    if not endereco:
        raise RuntimeError(f"{codigo}: endereço ausente no Censo 2024 e na curadoria")

    etapas = _extrair_etapas(linha_2025)
    if not etapas:
        raise RuntimeError(f"{codigo}: nenhuma etapa de ensino identificada no Censo")

    acess_inex = _flag_opcional(linha_2025, "IN_ACESSIBILIDADE_INEXISTENTE")
    acessibilidade_pcd = None if acess_inex is None else (not acess_inex)

    infraestrutura = {
        "biblioteca": _flag_opcional(linha_2025, "IN_BIBLIOTECA"),
        "sala_leitura": _flag_opcional(linha_2025, "IN_SALA_LEITURA"),
        "biblioteca_ou_sala_leitura": _flag_opcional(linha_2025, "IN_BIBLIOTECA_SALA_LEITURA"),
        "sala_informatica": _flag_opcional(linha_2025, "IN_LABORATORIO_INFORMATICA"),
        "quadra_esportes": _flag_opcional(linha_2025, "IN_QUADRA_ESPORTES"),
        "quadra_esportes_coberta": _flag_opcional(linha_2025, "IN_QUADRA_ESPORTES_COBERTA"),
        "quadra_esportes_descoberta": _flag_opcional(linha_2025, "IN_QUADRA_ESPORTES_DESCOBERTA"),
        "alimentacao_escolar": _flag_opcional(linha_2025, "IN_ALIMENTACAO"),
        "internet": _flag_opcional(linha_2025, "IN_INTERNET"),
        "internet_alunos": _flag_opcional(linha_2025, "IN_INTERNET_ALUNOS"),
        "refeitorio": _flag_opcional(linha_2025, "IN_REFEITORIO"),
        "parque_infantil": _flag_opcional(linha_2025, "IN_PARQUE_INFANTIL"),
        "acessibilidade_pcd": acessibilidade_pcd,
    }

    ano = int((linha_2025.get("NU_ANO_CENSO") or ANO_CENSO))
    return {
        "codigo_escola": codigo,
        "codigo_ibge": MUNICIPIO,
        "escola": nome,
        "tipo_unidade": _determinar_tipo_unidade(nome, dependencia, etapas),
        "dependencia": dependencia,
        "localizacao": localizacao,
        "situacao": SITUACOES[sit_cod],
        "endereco": endereco,
        "cep": cep,
        "bairro": cura["bairro"],
        "bairro_censo": bairro_censo,
        "nucleo": cura["nucleo"],
        "latitude": lat,
        "longitude": lon,
        "origem_coordenada": "IBGE CNEFE 2022",
        "cod_unico_endereco_cnefe": id_cnefe,
        "etapas_ensino": etapas,
        "oferece_creche": "Creche" in etapas,
        "infraestrutura": infraestrutura,
        "bairros_atendidos": [cura["bairro"]],
        "ano_censo": ano,
        "fonte": f"INEP, Censo Escolar {ano}; IBGE, CNEFE 2022",
    }


def _escola_mais_proxima(lat, lon, candidatas):
    melhor = min(
        candidatas,
        key=lambda e: (distancia_haversine_km(lat, lon, e["latitude"], e["longitude"]), e["codigo_escola"]),
    )
    dist = round(distancia_haversine_km(lat, lon, melhor["latitude"], melhor["longitude"]), 3)
    return melhor, dist


def construir_geojson_bairros(enderecos_cnefe, escolas):
    """Constrói camada GeoJSON de bairros de Guapó e o mapa de bairros atendidos por escola."""
    grupos = {}
    for reg in enderecos_cnefe:
        try:
            lat = float(reg["LATITUDE"])
            lon = float(reg["LONGITUDE"])
        except (KeyError, TypeError, ValueError):
            continue
        bairro, nucleo = normalizar_bairro(reg.get("DSC_LOCALIDADE", ""), lat, lon)
        grupos.setdefault((bairro, nucleo), []).append((lon, lat))

    for e in escolas:
        chave = (e["bairro"], e["nucleo"])
        if chave not in grupos:
            grupos[chave] = [(e["longitude"], e["latitude"])]

    atendidos_por_escola = {e["codigo_escola"]: {e["bairro"]} for e in escolas}
    features = []

    for (bairro, nucleo) in sorted(grupos, key=lambda k: (k[1], k[0])):
        pontos = grupos[(bairro, nucleo)]
        cent_lon = round(sum(p[0] for p in pontos) / len(pontos), 6)
        cent_lat = round(sum(p[1] for p in pontos) / len(pontos), 6)

        anel = envoltoria_convexa(pontos)
        if anel:
            geometria = {
                "type": "Polygon",
                "coordinates": [[[round(p[0], 6), round(p[1], 6)] for p in anel]],
            }
        else:
            geometria = {"type": "Point", "coordinates": [cent_lon, cent_lat]}

        escolas_no_bairro = sorted(
            e["codigo_escola"] for e in escolas if e["bairro"] == bairro
        )
        escolas_mesmo_nucleo = [e for e in escolas if e["nucleo"] == nucleo]
        candidatas_base = escolas_mesmo_nucleo or escolas

        prox, dist_km = _escola_mais_proxima(cent_lat, cent_lon, candidatas_base)
        if nucleo == "Zona Rural" or prox["nucleo"] == nucleo:
            atendidos_por_escola[prox["codigo_escola"]].add(bairro)

        atendimento_por_etapa = {}
        for chave_etapa, rotulo_etapa in ETAPAS_ATENDIMENTO:
            com_etapa_nucleo = [e for e in escolas_mesmo_nucleo if rotulo_etapa in e["etapas_ensino"]]
            com_etapa_geral = [e for e in escolas if rotulo_etapa in e["etapas_ensino"]]
            pool = com_etapa_nucleo or com_etapa_geral
            if not pool:
                atendimento_por_etapa[chave_etapa] = None
                continue
            esc_etapa, dist_etapa = _escola_mais_proxima(cent_lat, cent_lon, pool)
            atendimento_por_etapa[chave_etapa] = {
                "codigo_escola": esc_etapa["codigo_escola"],
                "escola": esc_etapa["escola"],
                "distancia_km": dist_etapa,
            }
            if esc_etapa["nucleo"] == nucleo:
                atendidos_por_escola[esc_etapa["codigo_escola"]].add(bairro)

        features.append({
            "type": "Feature",
            "id": f"{nucleo}:{bairro}",
            "geometry": geometria,
            "properties": {
                "bairro": bairro,
                "nucleo": nucleo,
                "total_enderecos_cnefe": len(pontos),
                "centroide_latitude": cent_lat,
                "centroide_longitude": cent_lon,
                "escolas_no_bairro": escolas_no_bairro,
                "total_escolas_no_bairro": len(escolas_no_bairro),
                "escola_mais_proxima_codigo": prox["codigo_escola"],
                "escola_mais_proxima_nome": prox["escola"],
                "distancia_escola_mais_proxima_km": dist_km,
                "atendimento_por_etapa": atendimento_por_etapa,
            },
        })

    bairros_geojson = {
        "type": "FeatureCollection",
        "name": "bairros_guapo",
        "metadata": {
            "codigo_ibge": MUNICIPIO,
            "municipio": "Guapó",
            "uf": "GO",
            "crs": "EPSG:4326",
            "fonte": "IBGE, CNEFE 2022 (agrupamento territorial por envoltória convexa)",
            "total_bairros": len(features),
        },
        "features": features,
    }
    mapa_atendidos = {cod: sorted(bairros) for cod, bairros in atendidos_por_escola.items()}
    return bairros_geojson, mapa_atendidos


def construir_geojson_escolas(escolas, ano_censo, data_geracao):
    """Monta o FeatureCollection GeoJSON RFC 7946 das escolas públicas de Guapó."""
    ordenadas = sorted(escolas, key=lambda e: e["codigo_escola"])
    features = []
    for e in ordenadas:
        features.append({
            "type": "Feature",
            "id": e["codigo_escola"],
            "geometry": {
                "type": "Point",
                "coordinates": [e["longitude"], e["latitude"]],
            },
            "properties": dict(e),
        })
    return {
        "type": "FeatureCollection",
        "name": "escolas_publicas_guapo",
        "metadata": {
            "codigo_ibge": MUNICIPIO,
            "municipio": "Guapó",
            "uf": "GO",
            "ano_censo": ano_censo,
            "crs": "EPSG:4326",
            "data_geracao": data_geracao,
            "total_escolas": len(features),
        },
        "features": features,
    }


def _bool_texto(valor):
    if valor is None:
        return ""
    return "sim" if valor else "não"


def geojson_para_linhas_csv(escolas_geojson):
    linhas = []
    for feat in escolas_geojson["features"]:
        p = feat["properties"]
        infra = p["infraestrutura"]
        registro = {
            "codigo_escola": p["codigo_escola"],
            "codigo_ibge": p["codigo_ibge"],
            "escola": p["escola"],
            "tipo_unidade": p["tipo_unidade"],
            "dependencia": p["dependencia"],
            "localizacao": p["localizacao"],
            "situacao": p["situacao"],
            "endereco": p["endereco"],
            "cep": p["cep"],
            "bairro": p["bairro"],
            "bairro_censo": p["bairro_censo"],
            "nucleo": p["nucleo"],
            "latitude": f"{p['latitude']:.6f}",
            "longitude": f"{p['longitude']:.6f}",
            "origem_coordenada": p["origem_coordenada"],
            "etapas_ensino": " | ".join(p["etapas_ensino"]),
            "oferece_creche": _bool_texto(p["oferece_creche"]),
            **{k: _bool_texto(infra[k]) for k in CAMPOS_INFRA},
            "bairros_atendidos": " | ".join(p["bairros_atendidos"]),
            "ano_censo": str(p["ano_censo"]),
            "fonte": p["fonte"],
        }
        linhas.append([registro[c] for c in COLUNAS_ESCOLAS])
    return linhas


def _buscar_range(url, faixa, espera=60):
    pedido = urllib.request.Request(url, headers={**CABECALHOS, "Range": f"bytes={faixa}"})
    with urllib.request.urlopen(pedido, timeout=espera) as resp:
        if resp.status != 206:
            raise ValueError(f"servidor não retornou HTTP 206 para Range ({resp.status})")
        return resp.read()


def baixar_censo_2025():
    """Extrai as linhas de Guapó de Tabela_Escola_2025_V2.csv via HTTP Range + busca binária."""
    try:
        rodape = _buscar_range(URL_CENSO_2025, "-65536")
        pos = 0
        alvo = None
        while True:
            idx = rodape.find(b"PK\x01\x02", pos)
            if idx == -1:
                break
            method, _, _, comp_sz, uncomp_sz, fname_len, extra_len, comment_len = struct.unpack_from(
                "<HIIIIHHH", rodape, idx + 10
            )
            (local_offset,) = struct.unpack_from("<I", rodape, idx + 42)
            fname = rodape[idx + 46 : idx + 46 + fname_len].decode("utf-8", "replace")
            if "Tabela_Escola" in fname and fname.lower().endswith(".csv"):
                alvo = (method, uncomp_sz, local_offset)
                break
            pos = idx + 46 + fname_len + extra_len + comment_len

        if alvo and alvo[0] == 0:
            _, uncomp_sz, local_offset = alvo
            cab = _buscar_range(URL_CENSO_2025, f"{local_offset}-{local_offset + 8191}")
            lh_fname_len, lh_extra_len = struct.unpack_from("<HH", cab, 26)
            data_start = local_offset + 30 + lh_fname_len + lh_extra_len
            data_end = data_start + uncomp_sz
            colunas = cab[30 + lh_fname_len + lh_extra_len :].split(b"\n", 1)[0].decode("latin-1").strip().split(";")
            idx_muni = colunas.index("CO_MUNICIPIO")

            def espiar_muni(byte_pos):
                bloco = _buscar_range(URL_CENSO_2025, f"{byte_pos}-{min(byte_pos + 4095, data_end - 1)}")
                partes = bloco.split(b"\n")
                if len(partes) < 2:
                    return None
                campos = partes[1].decode("latin-1", "replace").split(";")
                return campos[idx_muni] if len(campos) > idx_muni else None

            lo, hi = data_start, data_end
            for _ in range(25):
                mid = (lo + hi) // 2
                m = espiar_muni(mid)
                if m is None or m >= MUNICIPIO:
                    hi = mid
                else:
                    lo = mid

            inicio = max(data_start, hi - 131072)
            fim = min(data_end - 1, hi + 1048576)
            fatia = _buscar_range(URL_CENSO_2025, f"{inicio}-{fim}", espera=120)
            linhas_txt = fatia.decode("latin-1", "replace").splitlines()[1:-1]
            munis = sorted({
                linha.split(";")[idx_muni]
                for linha in linhas_txt
                if len(linha.split(";")) > idx_muni
            })
            if munis and munis[0] < MUNICIPIO < munis[-1]:
                return [
                    dict(zip(colunas, linha.split(";")))
                    for linha in linhas_txt
                    if f";{MUNICIPIO};" in linha
                ]
    except Exception:
        pass

    # Fallback completo se o servidor não suportar Range ou o arquivo estiver comprimido
    def _ler_zip_completo(corpo):
        with zipfile.ZipFile(io.BytesIO(corpo)) as z:
            alvo_csv = next(
                n for n in z.namelist() if "tabela_escola" in n.lower() and n.lower().endswith(".csv")
            )
            with z.open(alvo_csv) as f:
                leitor = csv.DictReader(io.TextIOWrapper(f, encoding="latin-1"), delimiter=";")
                return [r for r in leitor if r.get("CO_MUNICIPIO") == MUNICIPIO]

    return buscar(URL_CENSO_2025, _ler_zip_completo, espera=600)


def baixar_censo_2024():
    """Baixa microdados_ed_basica_2024.csv e devolve {CO_ENTIDADE: linha} de Guapó."""
    def _ler(corpo):
        with zipfile.ZipFile(io.BytesIO(corpo)) as z:
            alvo_csv = next(
                n for n in z.namelist() if "microdados_ed_basica" in n.lower() and n.lower().endswith(".csv")
            )
            with z.open(alvo_csv) as f:
                leitor = csv.DictReader(io.TextIOWrapper(f, encoding="latin-1"), delimiter=";")
                return {r["CO_ENTIDADE"]: r for r in leitor if r.get("CO_MUNICIPIO") == MUNICIPIO}

    return buscar(URL_CENSO_2024, _ler, espera=300)


def baixar_cnefe_2022():
    """Baixa o CNEFE 2022 de Guapó e devolve (enderecos, cnefe_por_id)."""
    def _ler(corpo):
        with zipfile.ZipFile(io.BytesIO(corpo)) as z:
            alvo_csv = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            with z.open(alvo_csv) as f:
                leitor = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"), delimiter=";")
                enderecos = list(leitor)
        por_id = {r["COD_UNICO_ENDERECO"]: r for r in enderecos if r.get("COD_UNICO_ENDERECO")}
        return enderecos, por_id

    return buscar(URL_CNEFE_GUAPO, _ler, espera=120)


def _json_seguro_html(obj):
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def gerar_mapa_html(escolas_geojson, bairros_geojson, municipio_geojson):
    """Gera mapa territorial interativo autocontido (abre via file:// ou HTTP sem CORS)."""
    escolas_js = _json_seguro_html(escolas_geojson)
    bairros_js = _json_seguro_html(bairros_geojson)
    municipio_js = _json_seguro_html(municipio_geojson)
    ano = escolas_geojson.get("metadata", {}).get("ano_censo", ANO_CENSO)

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Mapa Territorial das Escolas Públicas de Guapó - GO | IBNP</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
        integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin="">
  <style>
    :root {{
      --bg: #fbf8f3;
      --panel: #ffffff;
      --ink: #111c2d;
      --muted: #475569;
      --border: #ece6dc;
      --municipal: #111c2d;
      --estadual: #b7791f;
      --creche: #64748b;
      --alerta: #b61800;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: "Plus Jakarta Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      color: var(--ink); background: var(--bg); display: flex; flex-direction: column; height: 100vh;
    }}
    header {{
      background: #111c2d; color: #fbf8f3; padding: 12px 20px;
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px;
    }}
    header h1 {{ margin: 0; font-size: 1.05rem; font-weight: 700; }}
    header p {{ margin: 2px 0 0; font-size: 0.8rem; color: #cbd5e1; }}
    .nav-btns {{ display: flex; gap: 6px; flex-wrap: wrap; }}
    .nav-btns button {{
      background: #1e293b; color: #ece6dc; border: 1px solid #334155;
      border-radius: 6px; padding: 6px 10px; font-size: 0.78rem; cursor: pointer;
    }}
    .nav-btns button:hover {{ background: #334155; }}
    .layout {{ display: flex; flex: 1; min-height: 0; }}
    aside {{
      width: 370px; max-width: 100%; background: var(--panel); border-right: 1px solid var(--border);
      display: flex; flex-direction: column; overflow: hidden;
    }}
    .kpis {{
      display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px;
      padding: 12px; border-bottom: 1px solid var(--border); background: #f7f1e6;
    }}
    .kpi {{ background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 8px 6px; text-align: center; }}
    .kpi strong {{ display: block; font-size: 1.15rem; }}
    .kpi span {{ font-size: 0.7rem; color: var(--muted); }}
    .filtros {{ padding: 12px; border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }}
    .filtros input[type="search"], .filtros select {{
      width: 100%; padding: 7px 9px; border: 1px solid var(--border); border-radius: 6px; font-size: 0.84rem;
    }}
    .linha-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }}
    .infra-checks {{ display: grid; grid-template-columns: 1fr 1fr; gap: 4px 8px; font-size: 0.78rem; color: var(--muted); }}
    .infra-checks label {{ display: flex; align-items: center; gap: 5px; cursor: pointer; }}
    .lista {{ flex: 1; overflow-y: auto; padding: 8px 12px; }}
    .card {{
      border: 1px solid var(--border); border-radius: 8px; padding: 10px; margin-bottom: 8px;
      cursor: pointer; transition: border-color 0.15s, background 0.15s;
    }}
    .card:hover {{ border-color: #94a3b8; background: #fbf8f3; }}
    .card h3 {{ margin: 0 0 4px; font-size: 0.85rem; line-height: 1.25; }}
    .card .meta {{ font-size: 0.76rem; color: var(--muted); margin-bottom: 5px; }}
    .badges {{ display: flex; flex-wrap: wrap; gap: 4px; }}
    .badge {{
      display: inline-block; font-size: 0.68rem; font-weight: 600; padding: 2px 6px;
      border-radius: 999px; color: #fff;
    }}
    .b-mun {{ background: var(--municipal); }}
    .b-est {{ background: var(--estadual); }}
    .b-cre {{ background: var(--creche); }}
    .b-off {{ background: #ece6dc; color: #334155; }}
    main {{ flex: 1; position: relative; min-height: 360px; }}
    #mapa {{ width: 100%; height: 100%; }}
    .legenda {{
      background: rgba(255,255,255,0.95); padding: 10px 12px; border-radius: 8px;
      border: 1px solid var(--border); font-size: 0.76rem; line-height: 1.5;
      box-shadow: 0 2px 8px rgba(15,23,42,0.12);
    }}
    .legenda i {{
      display: inline-block; width: 11px; height: 11px; border-radius: 50%;
      margin-right: 6px; vertical-align: middle;
    }}
    .legenda .swatch {{ border-radius: 2px; border: 1.5px solid; }}
    .popup-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 3px 10px; margin: 6px 0; font-size: 0.78rem; }}
    .ok {{ color: #64748b; font-weight: 600; }}
    .no {{ color: #b61800; font-weight: 600; }}
    .offline-fallback {{ padding: 20px; overflow: auto; height: 100%; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.82rem; background: #fff; }}
    th, td {{ border: 1px solid var(--border); padding: 6px 8px; text-align: left; }}
    th {{ background: #f7f1e6; }}
    @media (max-width: 820px) {{
      .layout {{ flex-direction: column; }}
      aside {{ width: 100%; height: 46vh; border-right: 0; border-bottom: 1px solid var(--border); }}
    }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Mapa Territorial das Unidades Escolares Públicas — Guapó (GO)</h1>
      <p>Diagnóstico Social IBNP · INEP Censo Escolar {ano} + IBGE CNEFE 2022 &amp; Malha Municipal (5209200)</p>
    </div>
    <div class="nav-btns">
      <button type="button" id="btn-municipio">Município todo</button>
      <button type="button" id="btn-sede">Sede de Guapó</button>
      <button type="button" id="btn-posselandia">Posselândia</button>
      <button type="button" id="btn-bairros">Alternar bairros</button>
    </div>
  </header>

  <div class="layout">
    <aside>
      <div class="kpis" id="kpis"></div>
      <div class="filtros">
        <input type="search" id="f-busca" placeholder="Buscar escola, bairro ou endereço...">
        <div class="linha-2">
          <select id="f-rede">
            <option value="">Todas as redes</option>
            <option value="Municipal">Municipal</option>
            <option value="Estadual">Estadual</option>
          </select>
          <select id="f-nucleo">
            <option value="">Todos os núcleos</option>
            <option value="Sede de Guapó">Sede de Guapó</option>
            <option value="Posselândia">Posselândia</option>
          </select>
        </div>
        <select id="f-etapa">
          <option value="">Todas as etapas de ensino</option>
          <option value="Creche">Creche</option>
          <option value="Pré-escola">Pré-escola</option>
          <option value="Ensino Fundamental - Anos Iniciais">Fundamental - Anos Iniciais</option>
          <option value="Ensino Fundamental - Anos Finais">Fundamental - Anos Finais</option>
          <option value="Ensino Médio">Ensino Médio</option>
        </select>
        <div class="infra-checks">
          <label><input type="checkbox" class="f-infra" value="biblioteca"> Biblioteca</label>
          <label><input type="checkbox" class="f-infra" value="biblioteca_ou_sala_leitura"> Bibl. / Sala Leitura</label>
          <label><input type="checkbox" class="f-infra" value="sala_informatica"> Sala de Informática</label>
          <label><input type="checkbox" class="f-infra" value="quadra_esportes"> Quadra de Esportes</label>
          <label><input type="checkbox" class="f-infra" value="alimentacao_escolar"> Alimentação Escolar</label>
          <label><input type="checkbox" class="f-infra" value="internet_alunos"> Internet p/ Alunos</label>
        </div>
      </div>
      <div class="lista" id="lista-escolas"></div>
    </aside>
    <main>
      <div id="mapa"></div>
    </main>
  </div>

  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"
          integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin=""></script>
  <script>
    const ESCOLAS_GEOJSON = {escolas_js};
    const BAIRROS_GEOJSON = {bairros_js};
    const MUNICIPIO_GEOJSON = {municipio_js};

    function corEscola(p) {{
      if (p.tipo_unidade === "Creche / CMEI") return "#64748b";
      if (p.dependencia === "Estadual") return "#b7791f";
      return "#111c2d";
    }}

    function simNao(v) {{
      if (v === true) return '<span class="ok">Sim</span>';
      if (v === false) return '<span class="no">Não</span>';
      return '<span>N/I</span>';
    }}

    function popupEscola(p) {{
      const inf = p.infraestrutura;
      const quadraDetalhe = inf.quadra_esportes
        ? (inf.quadra_esportes_coberta ? "Sim (coberta)" : "Sim (descoberta)")
        : "Não";
      return `
        <div style="min-width:260px">
          <strong style="font-size:0.92rem">${{p.escola}}</strong><br>
          <small style="color:#475569">INEP ${{p.codigo_escola}} · ${{p.tipo_unidade}} · ${{p.dependencia}} (${{p.localizacao}})</small>
          <hr style="border:0;border-top:1px solid #ece6dc;margin:6px 0">
          <div style="font-size:0.8rem">
            <b>Endereço:</b> ${{p.endereco}}${{p.cep ? " — CEP " + p.cep : ""}}<br>
            <b>Bairro:</b> ${{p.bairro}} (${{p.nucleo}})<br>
            <b>Etapas:</b> ${{p.etapas_ensino.join(", ")}}
          </div>
          <div class="popup-grid">
            <div>Biblioteca: ${{simNao(inf.biblioteca)}}</div>
            <div>Bibl./Leitura: ${{simNao(inf.biblioteca_ou_sala_leitura)}}</div>
            <div>Informática: ${{simNao(inf.sala_informatica)}}</div>
            <div>Quadra: <span class="${{inf.quadra_esportes ? 'ok' : 'no'}}">${{quadraDetalhe}}</span></div>
            <div>Alimentação: ${{simNao(inf.alimentacao_escolar)}}</div>
            <div>Internet alunos: ${{simNao(inf.internet_alunos)}}</div>
          </div>
          <div style="font-size:0.76rem;color:#334155">
            <b>Bairros atendidos (proximidade):</b> ${{p.bairros_atendidos.join(", ")}}
          </div>
        </div>
      `;
    }}

    function popupBairro(p) {{
      const atend = p.atendimento_por_etapa || {{}};
      const linha = (rotulo, chave) => {{
        const a = atend[chave];
        return a ? `<li><b>${{rotulo}}:</b> ${{a.escola}} (${{a.distancia_km.toFixed(2)}} km)</li>` : "";
      }};
      const status = p.total_escolas_no_bairro > 0
        ? `<span class="ok">${{p.total_escolas_no_bairro}} unidade(s) no bairro</span>`
        : `<span style="color:#b61800;font-weight:600">Sem unidade escolar própria</span>`;
      return `
        <div style="min-width:250px;font-size:0.8rem">
          <strong style="font-size:0.92rem">${{p.bairro}}</strong> (${{p.nucleo}})<br>
          ${{status}} · ${{p.total_enderecos_cnefe}} endereços (CNEFE 2022)<br>
          <b>Escola mais próxima:</b> ${{p.escola_mais_proxima_nome}} (${{p.distancia_escola_mais_proxima_km.toFixed(2)}} km)
          <ul style="margin:6px 0 0;padding-left:16px;font-size:0.75rem">
            ${{linha("Creche", "creche")}}
            ${{linha("Pré-escola", "pre_escola")}}
            ${{linha("Fund. Anos Iniciais", "fundamental_iniciais")}}
            ${{linha("Fund. Anos Finais", "fundamental_finais")}}
            ${{linha("Ensino Médio", "ensino_medio")}}
          </ul>
        </div>
      `;
    }}

    function renderizarKpis(filtradas) {{
      const mun = filtradas.filter(f => f.properties.dependencia === "Municipal").length;
      const est = filtradas.filter(f => f.properties.dependencia === "Estadual").length;
      const creches = filtradas.filter(f => f.properties.oferece_creche).length;
      const bairrosSem = BAIRROS_GEOJSON.features.filter(
        f => f.properties.nucleo !== "Zona Rural" && f.properties.total_escolas_no_bairro === 0
      ).length;
      document.getElementById("kpis").innerHTML = `
        <div class="kpi"><strong>${{filtradas.length}}</strong><span>Escolas</span></div>
        <div class="kpi"><strong style="color:var(--municipal)">${{mun}}</strong><span>Municipais</span></div>
        <div class="kpi"><strong style="color:var(--estadual)">${{est}}</strong><span>Estaduais</span></div>
        <div class="kpi"><strong style="color:var(--alerta)">${{bairrosSem}}</strong><span>Bairros s/ esc.</span></div>
      `;
    }}

    function iniciarFallbackOffline() {{
      const linhas = ESCOLAS_GEOJSON.features.map(f => {{
        const p = f.properties;
        const inf = p.infraestrutura;
        return `<tr>
          <td>${{p.codigo_escola}}</td><td>${{p.escola}}</td><td>${{p.dependencia}}</td>
          <td>${{p.bairro}} (${{p.nucleo}})</td><td>${{p.etapas_ensino.join(", ")}}</td>
          <td>${{inf.biblioteca ? "Sim" : "Não"}}</td><td>${{inf.sala_informatica ? "Sim" : "Não"}}</td>
          <td>${{inf.quadra_esportes ? "Sim" : "Não"}}</td><td>${{inf.alimentacao_escolar ? "Sim" : "Não"}}</td>
        </tr>`;
      }}).join("");
      document.getElementById("mapa").innerHTML = `
        <div class="offline-fallback">
          <h2>Visualização em modo offline</h2>
          <p>Não foi possível carregar o mapa base (Leaflet/OpenStreetMap) sem conexão à internet. Todos os dados georreferenciados permanecem disponíveis abaixo:</p>
          <table>
            <thead><tr><th>INEP</th><th>Escola</th><th>Rede</th><th>Bairro</th><th>Etapas</th><th>Biblioteca</th><th>Informática</th><th>Quadra</th><th>Alimentação</th></tr></thead>
            <tbody>${{linhas}}</tbody>
          </table>
        </div>
      `;
    }}

    let mapa = null;
    let camadaEscolas = null;
    let camadaBairros = null;
    let camadaMunicipio = null;
    const marcadores = new Map();

    if (typeof L !== "undefined") {{
      mapa = L.map("mapa", {{ zoomControl: true }}).setView([-16.835, -49.536], 14);
      L.tileLayer("https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png", {{
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap | Dados: INEP &amp; IBGE"
      }}).addTo(mapa);

      camadaMunicipio = L.geoJSON(MUNICIPIO_GEOJSON, {{
        style: {{ color: "#111c2d", weight: 2, fillOpacity: 0.03, dashArray: "6 4" }}
      }}).addTo(mapa);

      camadaBairros = L.geoJSON(BAIRROS_GEOJSON, {{
        filter: f => f.properties.nucleo !== "Zona Rural",
        style: f => {{
          const tem = f.properties.total_escolas_no_bairro > 0;
          return {{
            color: tem ? "#64748b" : "#b61800",
            weight: 1.5,
            dashArray: tem ? null : "4 4",
            fillColor: tem ? "#94a3b8" : "#e08a7a",
            fillOpacity: tem ? 0.14 : 0.18
          }};
        }},
        pointToLayer: (f, latlng) => L.circleMarker(latlng, {{
          radius: 6, color: "#b61800", fillColor: "#e08a7a", fillOpacity: 0.5
        }}),
        onEachFeature: (f, layer) => layer.bindPopup(popupBairro(f.properties))
      }}).addTo(mapa);

      camadaEscolas = L.layerGroup().addTo(mapa);

      const legenda = L.control({{ position: "bottomright" }});
      legenda.onAdd = () => {{
        const div = L.DomUtil.create("div", "legenda");
        div.innerHTML = `
          <div><i style="background:#111c2d"></i> Escola Municipal</div>
          <div><i style="background:#64748b"></i> Creche / CMEI</div>
          <div><i style="background:#b7791f"></i> Escola Estadual</div>
          <div><i class="swatch" style="background:rgba(148,163,184,0.3);border-color:#64748b"></i> Bairro com escola</div>
          <div><i class="swatch" style="background:rgba(224,138,122,0.35);border-color:#b61800"></i> Bairro sem escola própria</div>
        `;
        return div;
      }};
      legenda.addTo(mapa);

      document.getElementById("btn-municipio").onclick = () => mapa.fitBounds(camadaMunicipio.getBounds());
      document.getElementById("btn-sede").onclick = () => mapa.setView([-16.835, -49.535], 14);
      document.getElementById("btn-posselandia").onclick = () => mapa.setView([-16.915, -49.661], 15);
      document.getElementById("btn-bairros").onclick = () => {{
        if (mapa.hasLayer(camadaBairros)) mapa.removeLayer(camadaBairros);
        else camadaBairros.addTo(mapa);
      }};
    }} else {{
      iniciarFallbackOffline();
    }}

    function aplicarFiltros() {{
      const busca = document.getElementById("f-busca").value.trim().toLowerCase();
      const rede = document.getElementById("f-rede").value;
      const nucleo = document.getElementById("f-nucleo").value;
      const etapa = document.getElementById("f-etapa").value;
      const infras = [...document.querySelectorAll(".f-infra:checked")].map(el => el.value);

      const filtradas = ESCOLAS_GEOJSON.features.filter(f => {{
        const p = f.properties;
        if (rede && p.dependencia !== rede) return false;
        if (nucleo && p.nucleo !== nucleo) return false;
        if (etapa && !p.etapas_ensino.includes(etapa)) return false;
        if (infras.some(k => p.infraestrutura[k] !== true)) return false;
        if (busca) {{
          const texto = `${{p.escola}} ${{p.bairro}} ${{p.endereco}} ${{p.codigo_escola}}`.toLowerCase();
          if (!texto.includes(busca)) return false;
        }}
        return true;
      }});

      renderizarKpis(filtradas);
      if (camadaEscolas) {{
        camadaEscolas.clearLayers();
        marcadores.clear();
        for (const f of filtradas) {{
          const p = f.properties;
          const m = L.circleMarker([p.latitude, p.longitude], {{
            radius: 8, color: "#ffffff", weight: 2,
            fillColor: corEscola(p), fillOpacity: 0.95
          }}).bindPopup(popupEscola(p));
          m.addTo(camadaEscolas);
          marcadores.set(p.codigo_escola, m);
        }}
      }}

      const lista = document.getElementById("lista-escolas");
      lista.innerHTML = filtradas.map(f => {{
        const p = f.properties;
        const cls = p.tipo_unidade === "Creche / CMEI" ? "b-cre" : (p.dependencia === "Estadual" ? "b-est" : "b-mun");
        return `
          <div class="card" data-codigo="${{p.codigo_escola}}">
            <h3>${{p.escola}}</h3>
            <div class="meta">${{p.bairro}} (${{p.nucleo}}) · ${{p.endereco}}</div>
            <div class="badges">
              <span class="badge ${{cls}}">${{p.tipo_unidade}}</span>
              <span class="badge b-off">${{p.etapas_ensino.length}} etapa(s)</span>
              ${{p.infraestrutura.biblioteca_ou_sala_leitura ? '<span class="badge b-off">Leitura</span>' : ''}}
              ${{p.infraestrutura.sala_informatica ? '<span class="badge b-off">Informática</span>' : ''}}
              ${{p.infraestrutura.quadra_esportes ? '<span class="badge b-off">Quadra</span>' : ''}}
            </div>
          </div>
        `;
      }}).join("") || '<p style="font-size:0.84rem;color:#64748b">Nenhuma unidade corresponde aos filtros.</p>';

      for (const card of lista.querySelectorAll(".card")) {{
        card.onclick = () => {{
          const m = marcadores.get(card.dataset.codigo);
          if (m && mapa) {{
            mapa.setView(m.getLatLng(), 16);
            m.openPopup();
          }}
        }};
      }}
    }}

    for (const el of document.querySelectorAll("#f-busca, #f-rede, #f-nucleo, #f-etapa, .f-infra")) {{
      el.addEventListener("input", aplicarFiltros);
      el.addEventListener("change", aplicarFiltros);
    }}
    aplicarFiltros();
  </script>
</body>
</html>
"""


def _gravar_texto(caminho, conteudo):
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_text(conteudo, encoding="utf-8")
    temporario.replace(caminho)


def _gravar_json(caminho, dados):
    _gravar_texto(caminho, json.dumps(dados, ensure_ascii=False, indent=2) + "\n")


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Mapeia georreferencialmente as escolas públicas e creches de Guapó - GO."
    )
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    parser.add_argument(
        "--apenas-mapa",
        action="store_true",
        help="regenera mapa_escolas.html usando os GeoJSONs já existentes na pasta de saída",
    )
    args = parser.parse_args()

    if args.apenas_mapa:
        escolas_geo = json.loads((args.saida / "escolas.geojson").read_text(encoding="utf-8"))
        bairros_geo = json.loads((args.saida / "bairros.geojson").read_text(encoding="utf-8"))
        municipio_geo = json.loads((args.saida / "municipio_guapo.geojson").read_text(encoding="utf-8"))
        _gravar_texto(args.saida / "mapa_escolas.html", gerar_mapa_html(escolas_geo, bairros_geo, municipio_geo))
        print(f"Mapa regenerado em {args.saida / 'mapa_escolas.html'}")
        return 0

    print("Baixando Censo Escolar 2025 (INEP)...", flush=True)
    linhas_2025 = filtrar_escolas_publicas_ativas(baixar_censo_2025())
    print(f"  {len(linhas_2025)} unidades públicas ativas em Guapó (Censo 2025)", flush=True)

    print("Baixando Censo Escolar 2024 (INEP) para endereços oficiais...", flush=True)
    censo_2024 = baixar_censo_2024()
    print(f"  {len(censo_2024)} registros de Guapó no Censo 2024", flush=True)

    print("Baixando CNEFE 2022 de Guapó (IBGE)...", flush=True)
    enderecos_cnefe, cnefe_por_id = baixar_cnefe_2022()
    print(f"  {len(enderecos_cnefe)} endereços georreferenciados no CNEFE 2022", flush=True)

    print("Baixando malha municipal de Guapó (IBGE)...", flush=True)
    municipio_geo = buscar_json(URL_MALHA_GUAPO)

    escolas = [
        interpretar_escola_censo(linha, censo_2024.get(linha["CO_ENTIDADE"]), CURADORIA_ESCOLAS, cnefe_por_id)
        for linha in linhas_2025
    ]

    bairros_geo, atendidos = construir_geojson_bairros(enderecos_cnefe, escolas)
    for e in escolas:
        e["bairros_atendidos"] = atendidos[e["codigo_escola"]]

    hoje = date.today().isoformat()
    escolas_geo = construir_geojson_escolas(escolas, ANO_CENSO, hoje)
    linhas_csv = geojson_para_linhas_csv(escolas_geo)

    problemas = (
        validar_geojson_escolas(escolas_geo, municipio_geo)
        + validar_geojson_bairros(bairros_geo, escolas_geo)
        + validar_consistencia_csv_geojson(
            [dict(zip(COLUNAS_ESCOLAS, linha)) for linha in linhas_csv], escolas_geo
        )
    )
    if problemas:
        print("\n".join(problemas[:30]), file=sys.stderr)
        print(f"{len(problemas)} problemas de validação; nada foi gravado.", file=sys.stderr)
        return 1

    args.saida.mkdir(parents=True, exist_ok=True)
    _gravar_json(args.saida / "escolas.geojson", escolas_geo)
    _gravar_json(args.saida / "bairros.geojson", bairros_geo)
    _gravar_json(args.saida / "municipio_guapo.geojson", municipio_geo)
    gravar_csv(args.saida / "escolas.csv", COLUNAS_ESCOLAS, linhas_csv)
    _gravar_texto(
        args.saida / "mapa_escolas.html",
        gerar_mapa_html(escolas_geo, bairros_geo, municipio_geo),
    )

    fontes = {
        "municipio": "Guapó - GO",
        "codigo_ibge": MUNICIPIO,
        "data_da_consulta": hoje,
        "ano_censo": ANO_CENSO,
        "total_escolas": len(escolas),
        "total_bairros": len(bairros_geo["features"]),
        "fontes": [
            {"nome": "INEP - Microdados do Censo Escolar 2025", "url": URL_CENSO_2025},
            {"nome": "INEP - Microdados do Censo Escolar 2024 (endereços)", "url": URL_CENSO_2024},
            {"nome": "IBGE - CNEFE 2022 (Guapó)", "url": URL_CNEFE_GUAPO},
            {"nome": "IBGE - Malha Municipal de Guapó", "url": URL_MALHA_GUAPO},
        ],
    }
    _gravar_json(args.saida / "fontes_escolas.json", fontes)
    print(f"{len(escolas)} escolas e {len(bairros_geo['features'])} bairros gravados em {args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
