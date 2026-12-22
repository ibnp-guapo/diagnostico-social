"""Gera o painel de setores econômicos e densidade de MEIs em painel/economia.html.

Uso:
    python scripts/gerar_painel_economia.py                  # lê dados locais e grava painel/economia.html
    python scripts/gerar_painel_economia.py --saida teste    # grava em outra pasta

Página estática em arquivo único sem recursos externos (mesma identidade visual da IBNP).
Não acessa a rede.
"""

import argparse
import base64
import csv
import json
import struct
import sys
from pathlib import Path

from schema_profissao import MUNICIPIO_IBGE

RAIZ = Path(__file__).resolve().parent.parent
PASTA_PROFISSAO = RAIZ / "dados" / "profissao"
PASTA_EDUCACAO = RAIZ / "dados" / "educacao"
SAIDA = RAIZ / "painel"
MODELO = Path(__file__).resolve().parent / "modelo_economia.html"
MARCA = Path(__file__).resolve().parent / "marca"


def _base64(conteudo):
    return base64.b64encode(conteudo).decode("ascii")


def _ler_csv(caminho):
    with caminho.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def montar_dados(cnae_rows, evol_rows, bairros_rows, pib_rows, contexto, bairros_geo, rais_rows=None):
    """Prepara estrutura compacta e validada para o painel painel/economia.html."""
    cnaes = [
        {
            "setor": r["grande_setor"],
            "divisao": r["cnae_divisao"],
            "codigo": r["cnae_codigo"],
            "descricao": r["cnae_descricao"],
            "ativas": int(r["ativas_total"]),
            "mei": int(r["mei_ativas"]),
            "me": int(r["me_nao_mei_ativas"]),
            "epp": int(r["epp_ativas"]),
            "demais": int(r["demais_ativas"]),
            "mei_inaptas": int(r["mei_inaptas_suspensas"]),
            "mei_baixadas": int(r["mei_baixadas"]),
        }
        for r in cnae_rows
    ]

    evolucao = [
        {
            "ano": r["ano_abertura"],
            "setor": r["grande_setor"],
            "aberturas": int(r["aberturas_total"]),
            "aberturas_mei": int(r["aberturas_mei"]),
            "ativas": int(r["ativas_hoje_total"]),
            "ativas_mei": int(r["ativas_hoje_mei"]),
        }
        for r in evol_rows
        if r["ano_abertura"].isdigit() and int(r["ano_abertura"]) >= 2010
    ]

    bairros = [
        {
            "bairro": r["bairro"],
            "nucleo": r["nucleo"],
            "ativas": int(r["ativas_total"]),
            "mei": int(r["mei_ativas"]),
            "nao_mei": int(r["nao_mei_ativas"]),
            "mei_inaptas": int(r["mei_inaptas_suspensas"]),
            "enderecos": int(r["enderecos_cnefe"]),
            "densidade": float(r["mei_por_100_enderecos"]) if r["mei_por_100_enderecos"] else None,
        }
        for r in bairros_rows
    ]

    def _float_opc(v):
        return float(v) if v not in ("", None) else None

    pib = [
        {
            "ano": int(r["ano"]),
            "pib": float(r["pib_mil_reais"]),
            "agro": _float_opc(r["vab_agropecuaria_mil"]),
            "ind": _float_opc(r["vab_industria_mil"]),
            "serv_priv": _float_opc(r["vab_servicos_privados_mil"]),
            "adm_pub": _float_opc(r["vab_adm_publica_mil"]),
            "impostos": _float_opc(r["impostos_liquidos_mil"]),
        }
        for r in pib_rows
    ]

    rais_setores = []
    if rais_rows:
        totais = [r for r in rais_rows if r["dimensao"] == "total_setor"]
        if totais:
            ultimo_ano = max(int(r["ano"]) for r in totais)
            for r in totais:
                if int(r["ano"]) == ultimo_ano:
                    rais_setores.append({
                        "ano": ultimo_ano,
                        "setor": r["grande_setor"],
                        "vinculos": int(r["vinculos_ativos"]),
                        "rem_nom": float(r["remuneracao_media_nominal"]) if r["remuneracao_media_nominal"] else None,
                        "rem_sm": float(r["remuneracao_media_sm"]) if r["remuneracao_media_sm"] else None,
                    })
            rais_setores.sort(key=lambda x: -x["vinculos"])

    nucleos = []
    for nome_nucleo in ("Sede de Guapó", "Posselândia"):
        poligonos = [
            {
                "nome": f["properties"]["bairro"],
                "aneis": f["geometry"]["coordinates"],
            }
            for f in bairros_geo.get("features", [])
            if f["properties"]["nucleo"] == nome_nucleo and f["geometry"]["type"] == "Polygon"
        ]
        if poligonos:
            nucleos.append({"nome": nome_nucleo, "bairros": poligonos})

    return {
        "municipio": "Guapó - GO",
        "codigo_ibge": MUNICIPIO_IBGE,
        "contexto": contexto,
        "cnaes": cnaes,
        "evolucao": evolucao,
        "bairros": bairros,
        "pib": pib,
        "rais_setores": rais_setores,
        "nucleos": nucleos,
    }


def gerar_html(dados):
    """Embute marca IBNP, fontes woff2 e JSON seguro (< escapado) no modelo HTML."""
    texto = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html = MODELO.read_text(encoding="utf-8")
    logo = (MARCA / "logo-ibnp.png").read_bytes()
    largura, altura = struct.unpack(">II", logo[16:24])
    trocas = {
        "__LOGO__": _base64(logo),
        "__LOGO_L__": str(largura),
        "__LOGO_A__": str(altura),
        "__ICONE__": _base64((MARCA / "icone.png").read_bytes()),
    }
    for peso in (400, 700, 800):
        fonte = MARCA / f"plus-jakarta-sans-latin-{peso}-normal.woff2"
        trocas[f"__FONTE_{peso}__"] = _base64(fonte.read_bytes())
    trocas["__DADOS__"] = texto
    for marcador, conteudo in trocas.items():
        if html.count(marcador) != 1:
            raise RuntimeError(f"o modelo precisa ter um único marcador {marcador}")
        html = html.replace(marcador, conteudo)
    return html


def carregar(pasta_profissao=PASTA_PROFISSAO, pasta_educacao=PASTA_EDUCACAO):
    cnae = _ler_csv(pasta_profissao / "empresas_cnae.csv")
    evol = _ler_csv(pasta_profissao / "empresas_evolucao_anual.csv")
    bairros = _ler_csv(pasta_profissao / "empresas_bairros.csv")
    pib = _ler_csv(pasta_profissao / "pib_guapo.csv")
    contexto = json.loads((pasta_profissao / "informalidade_contexto.json").read_text(encoding="utf-8"))
    bairros_geo = json.loads((pasta_educacao / "bairros.geojson").read_text(encoding="utf-8"))
    arq_rais = pasta_profissao / "rais_estoque.csv"
    rais = _ler_csv(arq_rais) if arq_rais.exists() else None
    return montar_dados(cnae, evol, bairros, pib, contexto, bairros_geo, rais)


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gera o painel econômico e de MEIs de Guapó.")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()

    html = gerar_html(carregar())
    args.saida.mkdir(parents=True, exist_ok=True)
    destino = args.saida / "economia.html"
    tmp = destino.with_suffix(".html.tmp")
    tmp.write_text(html, encoding="utf-8", newline="\n")
    tmp.replace(destino)
    print(f"Painel gravado em {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
