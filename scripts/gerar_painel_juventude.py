"""Gera o painel da juventude e dos desertos culturais de Guapó em painel/juventude.html.

Uso:
    python scripts/gerar_painel_juventude.py                  # lê dados/ e grava painel/
    python scripts/gerar_painel_juventude.py --saida teste    # grava em outra pasta

Não acessa a rede. Os números vêm de baixar_juventude.py; o desenho fica em
modelo_juventude.html; aqui fica a regra que define um deserto cultural.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

from baixar_juventude import CONTAM, DISTANCIAS, equipamentos_usados
from gerar_painel import gerar_html
from schema_cultura import ROTULOS_CATEGORIA

RAIZ = Path(__file__).resolve().parent.parent
CULTURA = RAIZ / "dados" / "cultura"
BAIRROS = RAIZ / "dados" / "educacao" / "bairros.geojson"
SAIDA = RAIZ / "painel"
MODELO = Path(__file__).resolve().parent / "modelo_juventude.html"
INDICE_MINIMO = 50  # abaixo disso, a maioria dos jovens mora longe
JOVENS_MINIMO = 30  # com menos jovens, a estimativa é frágil


def classificar(jovens, indice):
    """Situação de um bairro urbano: "deserto", "observar" ou None."""
    if indice is None or indice >= INDICE_MINIMO:
        return None
    return "deserto" if jovens >= JOVENS_MINIMO else "observar"


def _numero(texto):
    return float(texto) if texto != "" else None


def montar_dados(linhas, malha, fontes, equipamentos, bairros):
    if fontes["equipamentos_usados"] != equipamentos_usados(equipamentos):
        raise RuntimeError("os equipamentos mudaram: rode python scripts/baixar_juventude.py")
    lista = []
    for r in linhas:
        jovens = float(r["jovens_12_24"])
        urbano = r["nucleo"] != "Zona Rural"
        acesso = {}
        for d in DISTANCIAS:
            indice = _numero(r[f"indice_{d}m"])
            acesso[d] = {"perto": float(r[f"jovens_ate_{d}m"]), "indice": indice,
                         "situacao": classificar(jovens, indice) if urbano else None}
        lista.append({"bairro": r["bairro"], "nucleo": r["nucleo"], "jovens": jovens,
                      "distancia": _numero(r["distancia_media_m"]),
                      "cultura": _numero(r["distancia_media_cultura_m"]),
                      "acesso": acesso})
    return {
        "distancias": DISTANCIAS,
        "indiceMinimo": INDICE_MINIMO,
        "jovensMinimo": JOVENS_MINIMO,
        "total": fontes["jovens_12_24_no_municipio"],
        "consulta": fontes["data_da_consulta"],
        "bairros": lista,
        "malha": malha,
        "contornos": [
            {"bairro": f["properties"]["bairro"], "nucleo": f["properties"]["nucleo"],
             "aneis": f["geometry"]["coordinates"]}
            for f in bairros["features"]
            if f["geometry"]["type"] == "Polygon" and f["properties"]["nucleo"] != "Zona Rural"
        ],
        "equipamentos": [
            {"nome": p["nome"], "tipo": ROTULOS_CATEGORIA[p["categoria"]], "nucleo": p["nucleo"],
             "bairro": p["bairro"], "conta": p["categoria"] in CONTAM and p["acesso_publico"],
             "ponto": f["geometry"]["coordinates"]}
            for f in equipamentos["features"] for p in [f["properties"]]
        ],
    }


def carregar(pasta=CULTURA):
    with (pasta / "juventude_bairros.csv").open(encoding="utf-8-sig", newline="") as arquivo:
        linhas = list(csv.DictReader(arquivo))
    jsons = [json.loads(caminho.read_text(encoding="utf-8")) for caminho in (
        pasta / "juventude_malha.json", pasta / "fontes_juventude.json",
        pasta / "equipamentos.geojson", BAIRROS)]
    return montar_dados(linhas, *jsons)


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gera o painel da juventude de Guapó.")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()

    html = gerar_html(carregar(), MODELO)
    args.saida.mkdir(parents=True, exist_ok=True)
    (args.saida / "juventude.html").write_text(html, encoding="utf-8", newline="\n")
    print(f"Painel gravado em {args.saida / 'juventude.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
