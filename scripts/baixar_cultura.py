"""Mapeamento georreferenciado de equipamentos de cultura, lazer e esporte de Guapó - GO.

Uso:
    python scripts/baixar_cultura.py                     # baixa fontes oficiais, valida e grava em dados/cultura/
    python scripts/baixar_cultura.py --aplicar-vistorias # aplica vistorias.json local e revalida (sem rede)
    python scripts/baixar_cultura.py --apenas-mapa       # regenera mapa_cultura.html dos GeoJSONs locais
    python scripts/baixar_cultura.py --saida teste       # grava em pasta alternativa

Fontes oficiais:
- IBGE — CNEFE 2022 de Guapó (coordenadas oficiais NV_GEO_COORD=1, setores e bairros)
- IBGE — Censo Demográfico 2022: Características Urbanísticas do Entorno dos Domicílios
- IBGE — Malha Municipal de Guapó (5209200) para validação ponto-em-polígono

Usa apenas a biblioteca padrão do Python.
"""

import argparse
import csv
import io
import json
import sys
import zipfile
from datetime import date
from pathlib import Path

from baixar_escolas import URL_CNEFE_GUAPO, URL_MALHA_GUAPO, baixar_cnefe_2022
from baixar_pnds import buscar, buscar_json, gravar_csv
from curadoria_cultura import CURADORIA_EQUIPAMENTOS, PENDENCIAS_CAMPO
from curadoria_escolas import normalizar_bairro
from schema_cultura import (
    CAMPOS_ENTORNO,
    CAMPOS_ESTRUTURA,
    CATEGORIAS,
    COLUNAS_EQUIPAMENTOS,
    ROTULOS_CATEGORIA,
    validar_cobertura_bairros,
    validar_consistencia_csv_geojson_cultura,
    validar_geojson_equipamentos,
    validar_vistorias,
)
from schema_escolas import (
    MUNICIPIO,
    distancia_haversine_km,
    envoltoria_convexa,
)

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "dados" / "cultura"
PASTA_EDUCACAO = RAIZ / "dados" / "educacao"

URL_ENTORNO_2022 = (
    "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/"
    "Agregados_por_Setores_Censitarios_Caracteristicas_urbanisticas_do_entorno_dos_domicilios/"
    "Agregados_por_Setor_csv/Agregados_por_setores_entorno_domic%c3%adlios_BR.zip"
)

_SEM_DADO_IBGE = {"", "-", "..", "...", "X"}


def _vistoria_padrao():
    return {
        "estado_conservacao": "nao_avaliado",
        "iluminacao_equipamento": "nao_avaliado",
        "seguranca_entorno": "nao_avaliado",
        "data_vistoria": "",
        "observacoes": "",
    }


def _ler_int_ibge(linha, coluna):
    bruto = (linha.get(coluna) or "").strip()
    if bruto in _SEM_DADO_IBGE:
        return None
    try:
        return int(bruto)
    except ValueError:
        raise RuntimeError(f"valor desconhecido em {coluna}: {bruto!r}") from None


def _percentual(numerador, denominador):
    if numerador is None or denominador is None or denominador <= 0:
        return None
    return round(100.0 * numerador / denominador, 1)


def interpretar_entorno_setor(linha):
    """Converte contagens V05000–V05033 do IBGE Entorno 2022 em percentuais do setor."""
    domicilios = _ler_int_ibge(linha, "V05000")

    def par_pct(col_sim, col_nao):
        sim = _ler_int_ibge(linha, col_sim)
        nao = _ler_int_ibge(linha, col_nao)
        if sim is None or nao is None:
            return None
        return _percentual(sim, sim + nao)

    arb_0 = _ler_int_ibge(linha, "V05030")
    arb_1 = _ler_int_ibge(linha, "V05031")
    arb_2 = _ler_int_ibge(linha, "V05032")
    arb_3 = _ler_int_ibge(linha, "V05033")
    if None in (arb_0, arb_1, arb_2, arb_3):
        arborizacao = None
    else:
        arborizacao = _percentual(arb_1 + arb_2 + arb_3, arb_0 + arb_1 + arb_2 + arb_3)

    return {
        "domicilios_setor": domicilios,
        "iluminacao_publica_pct": par_pct("V05012", "V05013"),
        "pavimentacao_pct": par_pct("V05006", "V05007"),
        "calcada_pct": par_pct("V05021", "V05022"),
        "arborizacao_pct": arborizacao,
        "rampa_acessibilidade_pct": par_pct("V05027", "V05028"),
    }


def _normalizar_setor(bruto):
    digitos = "".join(c for c in (bruto or "") if c.isdigit())
    if len(digitos) < 15:
        raise RuntimeError(f"código de setor inválido no CNEFE: {bruto!r}")
    return digitos[:15]


def _formatar_cep(bruto):
    digitos = "".join(c for c in (bruto or "") if c.isdigit())
    if not digitos:
        return ""
    if len(digitos) != 8:
        raise RuntimeError(f"CEP inválido: {bruto!r}")
    return f"{digitos[:5]}-{digitos[5:]}"


def _montar_endereco_cnefe(reg):
    partes = [
        (reg.get("NOM_TIPO_SEGLOGR") or "").strip(),
        (reg.get("NOM_TITULO_SEGLOGR") or "").strip(),
        (reg.get("NOM_SEGLOGR") or "").strip(),
    ]
    logradouro = " ".join(p for p in partes if p)
    numero = (reg.get("NUM_ENDERECO") or "").strip()
    if not logradouro:
        return "S/N"
    if not numero or numero == "0":
        return f"{logradouro}, S/N"
    return f"{logradouro}, {numero}"


def montar_equipamento(item_curadoria, cnefe_por_id, entorno_por_setor, vistoria=None):
    """Monta registro completo de um equipamento combinando CNEFE, IBGE Entorno e vistoria."""
    eq_id = item_curadoria["id_equipamento"]
    id_cnefe = item_curadoria["cod_unico_endereco_cnefe"]
    if id_cnefe not in cnefe_por_id:
        raise RuntimeError(
            f"{eq_id}: COD_UNICO_ENDERECO {id_cnefe!r} não encontrado no CNEFE 2022 de Guapó"
        )
    reg = cnefe_por_id[id_cnefe]
    lat = round(float(reg["LATITUDE"]), 6)
    lon = round(float(reg["LONGITUDE"]), 6)
    setor = _normalizar_setor(reg.get("COD_SETOR", ""))
    endereco = (item_curadoria.get("endereco_override") or _montar_endereco_cnefe(reg)).strip()
    cep = _formatar_cep(reg.get("CEP", ""))

    entorno = entorno_por_setor.get(setor) or {k: None for k in CAMPOS_ENTORNO}
    avaliacao = _vistoria_padrao() if vistoria is None else dict(vistoria)

    return {
        "id_equipamento": eq_id,
        "codigo_ibge": MUNICIPIO,
        "nome": item_curadoria["nome"],
        "categoria": item_curadoria["categoria"],
        "subtipo": item_curadoria["subtipo"],
        "gestao": item_curadoria["gestao"],
        "acesso_publico": bool(item_curadoria["acesso_publico"]),
        "endereco": endereco,
        "cep": cep,
        "bairro": item_curadoria["bairro"],
        "nucleo": item_curadoria["nucleo"],
        "codigo_setor": setor,
        "latitude": lat,
        "longitude": lon,
        "origem_coordenada": "IBGE CNEFE 2022",
        "cod_unico_endereco_cnefe": id_cnefe,
        "estrutura": {k: item_curadoria["estrutura"][k] for k in CAMPOS_ESTRUTURA},
        "entorno_ibge_2022": {k: entorno[k] for k in CAMPOS_ENTORNO},
        "avaliacao_campo": avaliacao,
        "bairros_atendidos": [item_curadoria["bairro"]],
        "fonte": "IBGE, CNEFE 2022; IBGE, Censo Demográfico 2022 (Entorno)",
    }


def _mais_proximo(lat, lon, candidatos):
    melhor = min(
        candidatos,
        key=lambda e: (distancia_haversine_km(lat, lon, e["latitude"], e["longitude"]), e["id_equipamento"]),
    )
    dist = round(distancia_haversine_km(lat, lon, melhor["latitude"], melhor["longitude"]), 3)
    return melhor, dist


def _media_ponderada_entorno(setores, entorno_por_setor, campo):
    soma_peso, soma_val = 0, 0.0
    for setor in setores:
        ent = entorno_por_setor.get(setor)
        if not ent or ent[campo] is None or not ent["domicilios_setor"]:
            continue
        peso = ent["domicilios_setor"]
        soma_peso += peso
        soma_val += ent[campo] * peso
    if soma_peso == 0:
        return None
    return round(soma_val / soma_peso, 1)


def construir_cobertura_bairros(enderecos_cnefe, equipamentos, entorno_por_setor):
    """Constrói GeoJSON de cobertura cultural/esportiva por bairro e bairros atendidos por equipamento."""
    grupos_pts = {}
    grupos_setores = {}
    for reg in enderecos_cnefe:
        try:
            lat = float(reg["LATITUDE"])
            lon = float(reg["LONGITUDE"])
        except (KeyError, TypeError, ValueError):
            continue
        bairro, nucleo = normalizar_bairro(reg.get("DSC_LOCALIDADE", ""), lat, lon)
        chave = (bairro, nucleo)
        grupos_pts.setdefault(chave, []).append((lon, lat))
        bruto_setor = reg.get("COD_SETOR", "")
        digitos = "".join(c for c in bruto_setor if c.isdigit())
        if len(digitos) >= 15:
            grupos_setores.setdefault(chave, set()).add(digitos[:15])

    for eq in equipamentos:
        chave = (eq["bairro"], eq["nucleo"])
        if chave not in grupos_pts:
            grupos_pts[chave] = [(eq["longitude"], eq["latitude"])]
        grupos_setores.setdefault(chave, set()).add(eq["codigo_setor"])

    atendidos_por_eq = {e["id_equipamento"]: {e["bairro"]} for e in equipamentos}
    features = []

    for (bairro, nucleo) in sorted(grupos_pts, key=lambda k: (k[1], k[0])):
        pontos = grupos_pts[(bairro, nucleo)]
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

        eq_no_bairro = sorted(e["id_equipamento"] for e in equipamentos if e["bairro"] == bairro)
        eq_mesmo_nucleo = [e for e in equipamentos if e["nucleo"] == nucleo]
        pool_base = eq_mesmo_nucleo or equipamentos

        prox, dist_km = _mais_proximo(cent_lat, cent_lon, pool_base)
        if nucleo == "Zona Rural" or prox["nucleo"] == nucleo:
            atendidos_por_eq[prox["id_equipamento"]].add(bairro)

        por_categoria = {}
        for cat in sorted(CATEGORIAS):
            pool_nuc = [e for e in eq_mesmo_nucleo if e["categoria"] == cat]
            pool_ger = [e for e in equipamentos if e["categoria"] == cat]
            pool = pool_nuc or pool_ger
            if not pool:
                por_categoria[cat] = None
                continue
            melhor, d_cat = _mais_proximo(cent_lat, cent_lon, pool)
            por_categoria[cat] = {
                "id_equipamento": melhor["id_equipamento"],
                "nome": melhor["nome"],
                "distancia_km": d_cat,
            }
            if melhor["nucleo"] == nucleo:
                atendidos_por_eq[melhor["id_equipamento"]].add(bairro)

        setores = grupos_setores.get((bairro, nucleo), set())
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
                "equipamentos_no_bairro": eq_no_bairro,
                "total_equipamentos_no_bairro": len(eq_no_bairro),
                "equipamento_mais_proximo_id": prox["id_equipamento"],
                "equipamento_mais_proximo_nome": prox["nome"],
                "distancia_equipamento_mais_proximo_km": dist_km,
                "iluminacao_publica_media_pct": _media_ponderada_entorno(
                    setores, entorno_por_setor, "iluminacao_publica_pct"
                ),
                "pavimentacao_media_pct": _media_ponderada_entorno(
                    setores, entorno_por_setor, "pavimentacao_pct"
                ),
                "arborizacao_media_pct": _media_ponderada_entorno(
                    setores, entorno_por_setor, "arborizacao_pct"
                ),
                "atendimento_por_categoria": por_categoria,
            },
        })

    cobertura_geo = {
        "type": "FeatureCollection",
        "name": "cobertura_cultura_bairros_guapo",
        "metadata": {
            "codigo_ibge": MUNICIPIO,
            "municipio": "Guapó",
            "uf": "GO",
            "crs": "EPSG:4326",
            "fonte": "IBGE, CNEFE 2022 e Censo Demográfico 2022 (Entorno)",
            "total_bairros": len(features),
        },
        "features": features,
    }
    return cobertura_geo, {k: sorted(v) for k, v in atendidos_por_eq.items()}


def construir_geojson_equipamentos(equipamentos, data_geracao):
    """Monta o FeatureCollection GeoJSON RFC 7946 dos equipamentos de cultura e lazer."""
    ordenados = sorted(equipamentos, key=lambda e: e["id_equipamento"])
    features = [
        {
            "type": "Feature",
            "id": e["id_equipamento"],
            "geometry": {"type": "Point", "coordinates": [e["longitude"], e["latitude"]]},
            "properties": dict(e),
        }
        for e in ordenados
    ]
    return {
        "type": "FeatureCollection",
        "name": "equipamentos_cultura_lazer_guapo",
        "metadata": {
            "codigo_ibge": MUNICIPIO,
            "municipio": "Guapó",
            "uf": "GO",
            "crs": "EPSG:4326",
            "data_geracao": data_geracao,
            "total_equipamentos": len(features),
        },
        "features": features,
    }


def _bool_texto(valor):
    if valor is None:
        return ""
    return "sim" if valor else "não"


def _num_texto(valor):
    return "" if valor is None else str(valor)


def geojson_para_linhas_csv(equipamentos_geo):
    linhas = []
    for feat in equipamentos_geo["features"]:
        p = feat["properties"]
        est = p["estrutura"]
        ent = p["entorno_ibge_2022"]
        aval = p["avaliacao_campo"]
        reg = {
            "id_equipamento": p["id_equipamento"],
            "codigo_ibge": p["codigo_ibge"],
            "nome": p["nome"],
            "categoria": p["categoria"],
            "subtipo": p["subtipo"],
            "gestao": p["gestao"],
            "acesso_publico": _bool_texto(p["acesso_publico"]),
            "endereco": p["endereco"],
            "cep": p["cep"],
            "bairro": p["bairro"],
            "nucleo": p["nucleo"],
            "codigo_setor": p["codigo_setor"],
            "latitude": f"{p['latitude']:.6f}",
            "longitude": f"{p['longitude']:.6f}",
            "origem_coordenada": p["origem_coordenada"],
            **{k: _bool_texto(est[k]) for k in CAMPOS_ESTRUTURA},
            **{k: _num_texto(ent[k]) for k in CAMPOS_ENTORNO},
            "estado_conservacao": aval["estado_conservacao"],
            "iluminacao_equipamento": aval["iluminacao_equipamento"],
            "seguranca_entorno": aval["seguranca_entorno"],
            "data_vistoria": aval["data_vistoria"],
            "bairros_atendidos": " | ".join(p["bairros_atendidos"]),
            "fonte": p["fonte"],
        }
        linhas.append([reg[c] for c in COLUNAS_EQUIPAMENTOS])
    return linhas


def baixar_entorno_2022():
    """Baixa os agregados de entorno dos domicílios (IBGE 2022) filtrados para Guapó."""
    def _ler(corpo):
        with zipfile.ZipFile(io.BytesIO(corpo)) as z:
            alvo = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            with z.open(alvo) as f:
                leitor = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"), delimiter=";")
                return {
                    r["CD_setor"].strip(): interpretar_entorno_setor(r)
                    for r in leitor
                    if (r.get("CD_setor") or "").strip().startswith(MUNICIPIO)
                }

    return buscar(URL_ENTORNO_2022, _ler, espera=180)


def _json_seguro_html(obj):
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def gerar_mapa_cultura_html(equipamentos_geo, cobertura_bairros_geo, municipio_geo, escolas_geo=None):
    """Gera mapa territorial interativo autocontido na identidade visual da IBNP."""
    eq_js = _json_seguro_html(equipamentos_geo)
    bai_js = _json_seguro_html(cobertura_bairros_geo)
    mun_js = _json_seguro_html(municipio_geo)
    esc_js = _json_seguro_html(escolas_geo or {"type": "FeatureCollection", "features": []})
    rotulos_js = _json_seguro_html(ROTULOS_CATEGORIA)

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Mapa de Cultura, Lazer e Esporte — Guapó (GO) | IBNP</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
        integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin="">
  <style>
    :root {{
      --bg: #fbf8f3;
      --panel: #ffffff;
      --ink: #111c2d;
      --muted: #475569;
      --border: #ece6dc;
      --surface: #f7f1e6;
      --esporte: #111c2d;
      --praca: #2f6f5e;
      --convivencia: #b7791f;
      --eventos: #64748b;
      --cultura: #7c2d12;
      --alerta: #b61800;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: "Plus Jakarta Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      color: var(--ink); background: var(--bg); display: flex; flex-direction: column; height: 100vh;
    }}
    header {{
      background: var(--ink); color: var(--bg); padding: 12px 20px;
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
      width: 380px; max-width: 100%; background: var(--panel); border-right: 1px solid var(--border);
      display: flex; flex-direction: column; overflow: hidden;
    }}
    .kpis {{
      display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px;
      padding: 12px; border-bottom: 1px solid var(--border); background: var(--surface);
    }}
    .kpi {{ background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 8px 6px; text-align: center; }}
    .kpi strong {{ display: block; font-size: 1.15rem; }}
    .kpi span {{ font-size: 0.69rem; color: var(--muted); }}
    .filtros {{ padding: 12px; border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }}
    .filtros input[type="search"], .filtros select {{
      width: 100%; padding: 7px 9px; border: 1px solid var(--border); border-radius: 6px; font-size: 0.83rem;
    }}
    .linha-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }}
    .checks {{ display: flex; flex-wrap: wrap; gap: 8px; font-size: 0.76rem; color: var(--muted); }}
    .checks label {{ display: flex; align-items: center; gap: 5px; cursor: pointer; }}
    .lista {{ flex: 1; overflow-y: auto; padding: 8px 12px; }}
    .card {{
      border: 1px solid var(--border); border-radius: 8px; padding: 10px; margin-bottom: 8px;
      cursor: pointer; transition: border-color 0.15s, background 0.15s;
    }}
    .card:hover {{ border-color: #94a3b8; background: var(--bg); }}
    .card h3 {{ margin: 0 0 4px; font-size: 0.85rem; line-height: 1.25; }}
    .card .meta {{ font-size: 0.76rem; color: var(--muted); margin-bottom: 5px; }}
    .badges {{ display: flex; flex-wrap: wrap; gap: 4px; }}
    .badge {{
      display: inline-block; font-size: 0.68rem; font-weight: 600; padding: 2px 6px;
      border-radius: 999px; color: #fff;
    }}
    .b-off {{ background: var(--border); color: #334155; }}
    .b-warn {{ background: #fef3c7; color: #92400e; }}
    main {{ flex: 1; position: relative; min-height: 360px; }}
    #mapa {{ width: 100%; height: 100%; }}
    .legenda {{
      background: rgba(255,255,255,0.96); padding: 10px 12px; border-radius: 8px;
      border: 1px solid var(--border); font-size: 0.75rem; line-height: 1.5;
      box-shadow: 0 2px 8px rgba(17,28,45,0.12);
    }}
    .legenda i {{
      display: inline-block; width: 11px; height: 11px; border-radius: 50%;
      margin-right: 6px; vertical-align: middle;
    }}
    .legenda .swatch {{ border-radius: 2px; border: 1.5px solid; }}
    .popup-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 3px 10px; margin: 6px 0; font-size: 0.77rem; }}
    .ok {{ color: #2f6f5e; font-weight: 600; }}
    .warn {{ color: #b7791f; font-weight: 600; }}
    .no {{ color: var(--alerta); font-weight: 600; }}
    .offline-fallback {{ padding: 20px; overflow: auto; height: 100%; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.81rem; background: #fff; }}
    th, td {{ border: 1px solid var(--border); padding: 6px 8px; text-align: left; }}
    th {{ background: var(--surface); }}
    @media (max-width: 820px) {{
      .layout {{ flex-direction: column; }}
      aside {{ width: 100%; height: 46vh; border-right: 0; border-bottom: 1px solid var(--border); }}
    }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Equipamentos Públicos de Cultura, Lazer e Esporte — Guapó (GO)</h1>
      <p>Diagnóstico Social IBNP · IBGE CNEFE 2022 + Censo 2022 (Entorno dos Domicílios) &amp; Vistorias de Campo</p>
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
        <input type="search" id="f-busca" placeholder="Buscar equipamento, bairro ou endereço...">
        <div class="linha-2">
          <select id="f-categoria">
            <option value="">Todas as categorias</option>
            <option value="praca_publica">Praças Públicas</option>
            <option value="equipamento_esportivo">Esporte / Quadras / Campos</option>
            <option value="centro_convivencia">Convivência / CRAS</option>
            <option value="espaco_eventos_feira">Eventos / Feiras</option>
            <option value="cultura_biblioteca">Cultura / Museu / Bibl.</option>
          </select>
          <select id="f-nucleo">
            <option value="">Todos os núcleos</option>
            <option value="Sede de Guapó">Sede de Guapó</option>
            <option value="Posselândia">Posselândia</option>
            <option value="Zona Rural">Zona Rural</option>
          </select>
        </div>
        <div class="linha-2">
          <select id="f-iluminacao">
            <option value="">Iluminação entorno (todas)</option>
            <option value="lt95">Abaixo de 95% (atenção)</option>
            <option value="lt90">Abaixo de 90% (crítica)</option>
            <option value="sem">Sem dado / Setor rural</option>
          </select>
          <select id="f-conservacao">
            <option value="">Conservação (todas)</option>
            <option value="nao_avaliado">Aguardando vistoria</option>
            <option value="bom">Bom</option>
            <option value="regular">Regular</option>
            <option value="precario">Precário</option>
          </select>
        </div>
        <div class="checks">
          <label><input type="checkbox" id="chk-escolas"> Mostrar quadras/bibliotecas escolares (ref.)</label>
        </div>
      </div>
      <div class="lista" id="lista-equipamentos"></div>
    </aside>
    <main>
      <div id="mapa"></div>
    </main>
  </div>

  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"
          integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin=""></script>
  <script>
    const EQUIPAMENTOS_GEOJSON = {eq_js};
    const BAIRROS_GEOJSON = {bai_js};
    const MUNICIPIO_GEOJSON = {mun_js};
    const ESCOLAS_REF_GEOJSON = {esc_js};
    const ROTULOS = {rotulos_js};

    const CORES = {{
      equipamento_esportivo: "#111c2d",
      praca_publica: "#2f6f5e",
      centro_convivencia: "#b7791f",
      espaco_eventos_feira: "#64748b",
      cultura_biblioteca: "#7c2d12"
    }};

    const ROTULO_AVAL = {{
      bom: "Bom", regular: "Regular", precario: "Precário",
      adequada: "Adequada", parcial: "Parcial", inexistente: "Inexistente",
      atencao: "Atenção", critica: "Crítica", nao_avaliado: "Não avaliado"
    }};

    function pct(v) {{
      return v === null || v === undefined ? "N/D (rural)" : `${{v.toFixed(1)}}%`;
    }}

    function popupEquipamento(p) {{
      const ent = p.entorno_ibge_2022 || {{}};
      const aval = p.avaliacao_campo || {{}};
      const ilum = ent.iluminacao_publica_pct;
      const clsIlum = ilum === null ? "" : (ilum >= 95 ? "ok" : (ilum >= 90 ? "warn" : "no"));
      return `
        <div style="min-width:270px">
          <strong style="font-size:0.92rem">${{p.nome}}</strong><br>
          <small style="color:#475569">${{ROTULOS[p.categoria] || p.categoria}} · ${{p.subtipo}} · ${{p.gestao}}</small>
          <hr style="border:0;border-top:1px solid #ece6dc;margin:6px 0">
          <div style="font-size:0.8rem">
            <b>Endereço:</b> ${{p.endereco}}${{p.cep ? " — CEP " + p.cep : ""}}<br>
            <b>Bairro:</b> ${{p.bairro}} (${{p.nucleo}}) · Setor ${{p.codigo_setor}}
          </div>
          <div style="margin-top:6px;font-size:0.78rem"><b>Entorno urbano (IBGE Censo 2022):</b></div>
          <div class="popup-grid">
            <div>Iluminação: <span class="${{clsIlum}}">${{pct(ent.iluminacao_publica_pct)}}</span></div>
            <div>Pavimentação: ${{pct(ent.pavimentacao_pct)}}</div>
            <div>Calçada: ${{pct(ent.calcada_pct)}}</div>
            <div>Arborização: ${{pct(ent.arborizacao_pct)}}</div>
          </div>
          <div style="margin-top:6px;font-size:0.78rem"><b>Vistoria de campo (IBNP):</b></div>
          <div class="popup-grid">
            <div>Conservação: <b>${{ROTULO_AVAL[aval.estado_conservacao] || aval.estado_conservacao}}</b></div>
            <div>Ilum. local: <b>${{ROTULO_AVAL[aval.iluminacao_equipamento] || aval.iluminacao_equipamento}}</b></div>
            <div>Segurança: <b>${{ROTULO_AVAL[aval.seguranca_entorno] || aval.seguranca_entorno}}</b></div>
            <div>Data: ${{aval.data_vistoria || "Pendente"}}</div>
          </div>
          ${{aval.observacoes ? `<div style="font-size:0.75rem;color:#334155"><b>Obs.:</b> ${{aval.observacoes}}</div>` : ""}}
          <div style="font-size:0.75rem;color:#334155;margin-top:4px">
            <b>Bairros atendidos:</b> ${{(p.bairros_atendidos || []).join(", ")}}
          </div>
        </div>
      `;
    }}

    function popupBairro(p) {{
      const status = p.total_equipamentos_no_bairro > 0
        ? `<span class="ok">${{p.total_equipamentos_no_bairro}} equipamento(s) no bairro</span>`
        : `<span class="no">Sem equipamento público de cultura/lazer próprio</span>`;
      return `
        <div style="min-width:240px;font-size:0.8rem">
          <strong style="font-size:0.92rem">${{p.bairro}}</strong> (${{p.nucleo}})<br>
          ${{status}} · ${{p.total_enderecos_cnefe}} endereços (CNEFE 2022)<br>
          <b>Iluminação média do entorno:</b> ${{pct(p.iluminacao_publica_media_pct)}}<br>
          <b>Equipamento mais próximo:</b> ${{p.equipamento_mais_proximo_nome}} (${{p.distancia_equipamento_mais_proximo_km.toFixed(2)}} km)
        </div>
      `;
    }}

    function renderizarKpis(filtrados) {{
      const esp = filtrados.filter(f => f.properties.categoria === "equipamento_esportivo").length;
      const pracas = filtrados.filter(f => f.properties.categoria === "praca_publica").length;
      const bairrosSem = BAIRROS_GEOJSON.features.filter(
        f => f.properties.nucleo !== "Zona Rural" && f.properties.total_equipamentos_no_bairro === 0
      ).length;
      document.getElementById("kpis").innerHTML = `
        <div class="kpi"><strong>${{filtrados.length}}</strong><span>Equipamentos</span></div>
        <div class="kpi"><strong style="color:var(--esporte)">${{esp}}</strong><span>Esportivos</span></div>
        <div class="kpi"><strong style="color:var(--praca)">${{pracas}}</strong><span>Praças</span></div>
        <div class="kpi"><strong style="color:var(--alerta)">${{bairrosSem}}</strong><span>Bairros s/ eq.</span></div>
      `;
    }}

    function iniciarFallbackOffline() {{
      const linhas = EQUIPAMENTOS_GEOJSON.features.map(f => {{
        const p = f.properties;
        const ent = p.entorno_ibge_2022 || {{}};
        const aval = p.avaliacao_campo || {{}};
        return `<tr>
          <td>${{p.nome}}</td><td>${{ROTULOS[p.categoria] || p.categoria}}</td>
          <td>${{p.bairro}} (${{p.nucleo}})</td><td>${{p.endereco}}</td>
          <td>${{pct(ent.iluminacao_publica_pct)}}</td><td>${{pct(ent.pavimentacao_pct)}}</td>
          <td>${{ROTULO_AVAL[aval.estado_conservacao]}}</td>
        </tr>`;
      }}).join("");
      document.getElementById("mapa").innerHTML = `
        <div class="offline-fallback">
          <h2>Visualização em modo offline</h2>
          <p>Mapa base (Leaflet/OpenStreetMap) indisponível sem conexão. Dados georreferenciados completos abaixo:</p>
          <table>
            <thead><tr><th>Equipamento</th><th>Categoria</th><th>Bairro</th><th>Endereço</th><th>Iluminação Entorno</th><th>Pavimentação</th><th>Conservação</th></tr></thead>
            <tbody>${{linhas}}</tbody>
          </table>
        </div>
      `;
    }}

    let mapa = null, camadaEq = null, camadaBairros = null, camadaMun = null, camadaEscolas = null;
    const marcadores = new Map();

    if (typeof L !== "undefined") {{
      mapa = L.map("mapa", {{ zoomControl: true }}).setView([-16.835, -49.535], 14);
      L.tileLayer("https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png", {{
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap | Dados: IBGE &amp; IBNP"
      }}).addTo(mapa);

      camadaMun = L.geoJSON(MUNICIPIO_GEOJSON, {{
        style: {{ color: "#111c2d", weight: 2, fillOpacity: 0.03, dashArray: "6 4" }}
      }}).addTo(mapa);

      camadaBairros = L.geoJSON(BAIRROS_GEOJSON, {{
        filter: f => f.properties.nucleo !== "Zona Rural",
        style: f => {{
          const tem = f.properties.total_equipamentos_no_bairro > 0;
          return {{
            color: tem ? "#64748b" : "#b61800",
            weight: 1.5,
            dashArray: tem ? null : "4 4",
            fillColor: tem ? "#94a3b8" : "#e08a7a",
            fillOpacity: tem ? 0.13 : 0.18
          }};
        }},
        pointToLayer: (f, latlng) => L.circleMarker(latlng, {{
          radius: 6, color: "#b61800", fillColor: "#e08a7a", fillOpacity: 0.5
        }}),
        onEachFeature: (f, layer) => layer.bindPopup(popupBairro(f.properties))
      }}).addTo(mapa);

      camadaEscolas = L.geoJSON(ESCOLAS_REF_GEOJSON, {{
        filter: f => {{
          const inf = (f.properties && f.properties.infraestrutura) || {{}};
          return inf.quadra_esportes === true || inf.biblioteca_ou_sala_leitura === true;
        }},
        pointToLayer: (f, latlng) => L.circleMarker(latlng, {{
          radius: 5, color: "#111c2d", weight: 1.5, fillColor: "#fbf8f3", fillOpacity: 0.9
        }}),
        onEachFeature: (f, layer) => {{
          const p = f.properties;
          const inf = p.infraestrutura || {{}};
          const itens = [
            inf.quadra_esportes ? "Quadra escolar" : null,
            inf.biblioteca ? "Biblioteca" : (inf.biblioteca_ou_sala_leitura ? "Sala de leitura" : null)
          ].filter(Boolean).join(" · ");
          layer.bindPopup(`<strong>${{p.escola}}</strong><br><small>Referência escolar · ${{p.bairro}}<br>${{itens}}</small>`);
        }}
      }});

      camadaEq = L.layerGroup().addTo(mapa);

      const legenda = L.control({{ position: "bottomright" }});
      legenda.onAdd = () => {{
        const div = L.DomUtil.create("div", "legenda");
        div.innerHTML = `
          <div><i style="background:#111c2d"></i> Equipamento Esportivo</div>
          <div><i style="background:#2f6f5e"></i> Praça Pública</div>
          <div><i style="background:#b7791f"></i> Centro de Convivência / CRAS</div>
          <div><i style="background:#64748b"></i> Espaço de Eventos / Feira</div>
          <div><i style="background:#7c2d12"></i> Cultura / Museu / Biblioteca</div>
          <div><i class="swatch" style="background:rgba(148,163,184,0.3);border-color:#64748b"></i> Bairro com equipamento</div>
          <div><i class="swatch" style="background:rgba(224,138,122,0.35);border-color:#b61800"></i> Bairro sem equipamento próprio</div>
        `;
        return div;
      }};
      legenda.addTo(mapa);

      document.getElementById("btn-municipio").onclick = () => mapa.fitBounds(camadaMun.getBounds());
      document.getElementById("btn-sede").onclick = () => mapa.setView([-16.835, -49.535], 14);
      document.getElementById("btn-posselandia").onclick = () => mapa.setView([-16.913, -49.662], 15);
      document.getElementById("btn-bairros").onclick = () => {{
        if (mapa.hasLayer(camadaBairros)) mapa.removeLayer(camadaBairros);
        else camadaBairros.addTo(mapa);
      }};
      document.getElementById("chk-escolas").onchange = (ev) => {{
        if (ev.target.checked) camadaEscolas.addTo(mapa);
        else if (mapa.hasLayer(camadaEscolas)) mapa.removeLayer(camadaEscolas);
      }};
    }} else {{
      iniciarFallbackOffline();
    }}

    function aplicarFiltros() {{
      const busca = document.getElementById("f-busca").value.trim().toLowerCase();
      const cat = document.getElementById("f-categoria").value;
      const nucleo = document.getElementById("f-nucleo").value;
      const ilumF = document.getElementById("f-iluminacao").value;
      const consF = document.getElementById("f-conservacao").value;

      const filtrados = EQUIPAMENTOS_GEOJSON.features.filter(f => {{
        const p = f.properties;
        const ilum = p.entorno_ibge_2022 ? p.entorno_ibge_2022.iluminacao_publica_pct : null;
        if (cat && p.categoria !== cat) return false;
        if (nucleo && p.nucleo !== nucleo) return false;
        if (ilumF === "lt95" && !(ilum !== null && ilum < 95)) return false;
        if (ilumF === "lt90" && !(ilum !== null && ilum < 90)) return false;
        if (ilumF === "sem" && ilum !== null) return false;
        if (consF && p.avaliacao_campo.estado_conservacao !== consF) return false;
        if (busca) {{
          const txt = `${{p.nome}} ${{p.subtipo}} ${{p.bairro}} ${{p.endereco}} ${{p.id_equipamento}}`.toLowerCase();
          if (!txt.includes(busca)) return false;
        }}
        return true;
      }});

      renderizarKpis(filtrados);
      if (camadaEq) {{
        camadaEq.clearLayers();
        marcadores.clear();
        for (const f of filtrados) {{
          const p = f.properties;
          const m = L.circleMarker([p.latitude, p.longitude], {{
            radius: 8, color: "#ffffff", weight: 2,
            fillColor: CORES[p.categoria] || "#111c2d", fillOpacity: 0.95
          }}).bindPopup(popupEquipamento(p));
          m.addTo(camadaEq);
          marcadores.set(p.id_equipamento, m);
        }}
      }}

      const lista = document.getElementById("lista-equipamentos");
      lista.innerHTML = filtrados.map(f => {{
        const p = f.properties;
        const ilum = p.entorno_ibge_2022 ? p.entorno_ibge_2022.iluminacao_publica_pct : null;
        const cor = CORES[p.categoria] || "#111c2d";
        return `
          <div class="card" data-id="${{p.id_equipamento}}">
            <h3>${{p.nome}}</h3>
            <div class="meta">${{p.bairro}} (${{p.nucleo}}) · ${{p.endereco}}</div>
            <div class="badges">
              <span class="badge" style="background:${{cor}}">${{ROTULOS[p.categoria] || p.categoria}}</span>
              <span class="badge b-off">Ilum. entorno: ${{pct(ilum)}}</span>
              <span class="badge b-warn">${{ROTULO_AVAL[p.avaliacao_campo.estado_conservacao]}}</span>
            </div>
          </div>
        `;
      }}).join("") || '<p style="font-size:0.84rem;color:#64748b">Nenhum equipamento corresponde aos filtros.</p>';

      for (const card of lista.querySelectorAll(".card")) {{
        card.onclick = () => {{
          const m = marcadores.get(card.dataset.id);
          if (m && mapa) {{
            mapa.setView(m.getLatLng(), 16);
            m.openPopup();
          }}
        }};
      }}
    }}

    for (const el of document.querySelectorAll("#f-busca, #f-categoria, #f-nucleo, #f-iluminacao, #f-conservacao")) {{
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


def _carregar_escolas_ref():
    caminho = PASTA_EDUCACAO / "escolas.geojson"
    if caminho.exists():
        return json.loads(caminho.read_text(encoding="utf-8"))
    return None


def _carregar_ou_baixar_malha():
    caminho = PASTA_EDUCACAO / "municipio_guapo.geojson"
    if caminho.exists():
        return json.loads(caminho.read_text(encoding="utf-8"))
    return buscar_json(URL_MALHA_GUAPO)


def _aplicar_vistorias_local(saida):
    eq_geo = json.loads((saida / "equipamentos.geojson").read_text(encoding="utf-8"))
    cob_geo = json.loads((saida / "cobertura_bairros.geojson").read_text(encoding="utf-8"))
    vist_doc = json.loads((saida / "vistorias.json").read_text(encoding="utf-8"))
    mun_geo = _carregar_ou_baixar_malha()

    ids = {f["properties"]["id_equipamento"] for f in eq_geo["features"]}
    problemas = validar_vistorias(vist_doc, ids)
    if problemas:
        print("\n".join(problemas[:30]), file=sys.stderr)
        return 1

    vistorias = vist_doc["vistorias"]
    for feat in eq_geo["features"]:
        eq_id = feat["properties"]["id_equipamento"]
        if eq_id in vistorias:
            feat["properties"]["avaliacao_campo"] = dict(vistorias[eq_id])

    linhas_csv = geojson_para_linhas_csv(eq_geo)
    problemas = (
        validar_geojson_equipamentos(eq_geo, mun_geo)
        + validar_cobertura_bairros(cob_geo, eq_geo)
        + validar_consistencia_csv_geojson_cultura(
            [dict(zip(COLUNAS_EQUIPAMENTOS, linha)) for linha in linhas_csv], eq_geo
        )
    )
    if problemas:
        print("\n".join(problemas[:30]), file=sys.stderr)
        return 1

    _gravar_json(saida / "equipamentos.geojson", eq_geo)
    gravar_csv(saida / "equipamentos.csv", COLUNAS_EQUIPAMENTOS, linhas_csv)
    _gravar_texto(
        saida / "mapa_cultura.html",
        gerar_mapa_cultura_html(eq_geo, cob_geo, mun_geo, _carregar_escolas_ref()),
    )
    print(f"Vistorias aplicadas e validadas em {saida}")
    return 0


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Mapeia equipamentos públicos de cultura, lazer e esporte de Guapó - GO."
    )
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    parser.add_argument(
        "--aplicar-vistorias",
        action="store_true",
        help="aplica vistorias.json editado localmente sem baixar dados da rede",
    )
    parser.add_argument(
        "--apenas-mapa",
        action="store_true",
        help="regenera mapa_cultura.html usando os GeoJSONs locais",
    )
    args = parser.parse_args()

    if args.aplicar_vistorias:
        return _aplicar_vistorias_local(args.saida)

    if args.apenas_mapa:
        eq_geo = json.loads((args.saida / "equipamentos.geojson").read_text(encoding="utf-8"))
        cob_geo = json.loads((args.saida / "cobertura_bairros.geojson").read_text(encoding="utf-8"))
        mun_geo = _carregar_ou_baixar_malha()
        _gravar_texto(
            args.saida / "mapa_cultura.html",
            gerar_mapa_cultura_html(eq_geo, cob_geo, mun_geo, _carregar_escolas_ref()),
        )
        print(f"Mapa regenerado em {args.saida / 'mapa_cultura.html'}")
        return 0

    print("Baixando CNEFE 2022 de Guapó (IBGE)...", flush=True)
    enderecos_cnefe, cnefe_por_id = baixar_cnefe_2022()
    print(f"  {len(enderecos_cnefe)} endereços georreferenciados no CNEFE 2022", flush=True)

    print("Baixando IBGE Censo 2022 — Características Urbanísticas do Entorno...", flush=True)
    entorno_por_setor = baixar_entorno_2022()
    print(f"  {len(entorno_por_setor)} setores urbanos de Guapó com dados de entorno", flush=True)

    mun_geo = _carregar_ou_baixar_malha()

    # Preserva vistorias já registradas em disco (merge não-destrutivo)
    vistorias_existentes = {}
    arq_vistorias = args.saida / "vistorias.json"
    if arq_vistorias.exists():
        doc_antigo = json.loads(arq_vistorias.read_text(encoding="utf-8"))
        vistorias_existentes = doc_antigo.get("vistorias", {})

    equipamentos = [
        montar_equipamento(
            item,
            cnefe_por_id,
            entorno_por_setor,
            vistoria=vistorias_existentes.get(item["id_equipamento"]),
        )
        for item in CURADORIA_EQUIPAMENTOS
    ]

    cobertura_geo, atendidos = construir_cobertura_bairros(enderecos_cnefe, equipamentos, entorno_por_setor)
    for eq in equipamentos:
        eq["bairros_atendidos"] = atendidos[eq["id_equipamento"]]

    hoje = date.today().isoformat()
    eq_geo = construir_geojson_equipamentos(equipamentos, hoje)
    linhas_csv = geojson_para_linhas_csv(eq_geo)

    vistorias_doc = {
        "versao_schema": 1,
        "codigo_ibge": MUNICIPIO,
        "instrucoes": (
            "Preencha após vistoria presencial da equipe IBNP e execute: "
            "python scripts/baixar_cultura.py --aplicar-vistorias"
        ),
        "vistorias": {
            f["properties"]["id_equipamento"]: f["properties"]["avaliacao_campo"]
            for f in eq_geo["features"]
        },
    }

    ids = {f["properties"]["id_equipamento"] for f in eq_geo["features"]}
    problemas = (
        validar_geojson_equipamentos(eq_geo, mun_geo)
        + validar_cobertura_bairros(cobertura_geo, eq_geo)
        + validar_vistorias(vistorias_doc, ids)
        + validar_consistencia_csv_geojson_cultura(
            [dict(zip(COLUNAS_EQUIPAMENTOS, linha)) for linha in linhas_csv], eq_geo
        )
    )
    if problemas:
        print("\n".join(problemas[:30]), file=sys.stderr)
        print(f"{len(problemas)} problemas de validação; nada foi gravado.", file=sys.stderr)
        return 1

    args.saida.mkdir(parents=True, exist_ok=True)
    _gravar_json(args.saida / "equipamentos.geojson", eq_geo)
    _gravar_json(args.saida / "cobertura_bairros.geojson", cobertura_geo)
    _gravar_json(args.saida / "vistorias.json", vistorias_doc)
    gravar_csv(args.saida / "equipamentos.csv", COLUNAS_EQUIPAMENTOS, linhas_csv)
    _gravar_texto(
        args.saida / "mapa_cultura.html",
        gerar_mapa_cultura_html(eq_geo, cobertura_geo, mun_geo, _carregar_escolas_ref()),
    )

    fontes = {
        "municipio": "Guapó - GO",
        "codigo_ibge": MUNICIPIO,
        "data_da_consulta": hoje,
        "total_equipamentos": len(equipamentos),
        "total_bairros": len(cobertura_geo["features"]),
        "setores_com_entorno_ibge": len(entorno_por_setor),
        "fontes": [
            {"nome": "IBGE - CNEFE 2022 (Guapó)", "url": URL_CNEFE_GUAPO},
            {"nome": "IBGE - Censo 2022 Características Urbanísticas do Entorno", "url": URL_ENTORNO_2022},
            {"nome": "IBGE - Malha Municipal de Guapó", "url": URL_MALHA_GUAPO},
        ],
        "pendencias_georreferenciamento_campo": PENDENCIAS_CAMPO,
    }
    _gravar_json(args.saida / "fontes_cultura.json", fontes)
    print(
        f"{len(equipamentos)} equipamentos e {len(cobertura_geo['features'])} bairros gravados em {args.saida}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
