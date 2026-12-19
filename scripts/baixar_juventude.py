"""Estima quantos jovens de 12 a 24 anos moram perto de praça ou espaço esportivo em Guapó.

Uso:
    python scripts/baixar_juventude.py                  # grava em dados/cultura/
    python scripts/baixar_juventude.py --saida teste    # grava em outra pasta

O Censo 2022 publica as idades por setor censitário, e o CNEFE traz o setor e a posição de
cada residência. Os jovens de cada setor são divididos por igual entre as residências dele;
a distância é medida em linha reta, de cada residência ao equipamento mais próximo de
equipamentos.geojson. Rode de novo se os equipamentos mudarem. Nenhum endereço é gravado.
"""

import argparse
import io
import json
import math
import sys
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path

from baixar_escolas import URL_CNEFE_GUAPO, baixar_cnefe_2022
from baixar_pnds import buscar, buscar_json, gravar_csv
from curadoria_escolas import normalizar_bairro
from curadoria_juventude import (
    CONTORNO_BANDEIRAS, SETOR_ANTIGO, SETOR_BANDEIRAS, SETOR_RURAL,
)
from schema_escolas import distancia_haversine_km, ponto_no_poligono

MUNICIPIO = "5209200"
SAIDA = Path(__file__).resolve().parent.parent / "dados" / "cultura"
URL_IDADES = (
    "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/Agregados_por_Setores_Censitarios/"
    "Agregados_por_Setor_csv/Agregados_por_setores_demografia_BR.zip"
)
URL_MUNICIPIO = (
    f"https://apisidra.ibge.gov.br/values/t/9514/n6/{MUNICIPIO}/v/93/p/2022/c2/6794/c287/all"
    "/c286/113635"
)
FAIXAS = {"V01033": "10 a 14 anos", "V01034": "15 a 19 anos", "V01035": "20 a 24 anos"}
RESIDENCIAS = {"1", "2"}  # espécies do CNEFE: domicílio particular e coletivo
CONTAM = {"praca_publica", "equipamento_esportivo"}
CULTURA = {"cultura_biblioteca", "centro_convivencia"}
DISTANCIAS = (500, 800, 1000)  # metros em linha reta
QUADRADO = 150  # lado dos quadrados do mapa de calor, em metros
ORIGEM = (-49.70, -16.95)  # canto da malha do mapa de calor
GRAU = 111_195  # metros por grau de latitude
PASSO = (QUADRADO / (GRAU * math.cos(math.radians(-16.85))), QUADRADO / GRAU)
COLUNAS = [
    "codigo_ibge", "nucleo", "bairro", "residencias", "jovens_12_24",
    *(f"jovens_ate_{d}m" for d in DISTANCIAS), *(f"indice_{d}m" for d in DISTANCIAS),
    "distancia_media_m", "distancia_media_cultura_m",
]


def ler_idades(corpo):
    """{setor: {faixa: pessoas}} de Guapó; None quando o IBGE oculta o número ("X")."""
    with zipfile.ZipFile(io.BytesIO(corpo)) as pasta:
        nome = next(n for n in pasta.namelist() if n.lower().endswith(".csv"))
        with pasta.open(nome) as arquivo:
            linhas = ([c.strip('"') for c in bruta.decode("latin-1").strip().split(";")]
                      for bruta in arquivo)
            cabecalho = next(linhas)
            posicoes = {faixa: cabecalho.index(codigo) for codigo, faixa in FAIXAS.items()}
            return {
                linha[0][:15]: {f: None if linha[p] == "X" else int(linha[p])
                                for f, p in posicoes.items()}
                for linha in linhas if linha[0].startswith(MUNICIPIO)
            }


def ler_municipio(respostas):
    """(total de 12 a 24 anos, parcela de 12 a 14 entre os de 10 a 14)."""
    pessoas = {r["D5N"]: r["V"] for r in respostas[1:]}

    def somar(inicio, fim):
        return sum(int(pessoas[f"{idade} anos"]) for idade in range(inicio, fim + 1))

    return somar(12, 24), somar(12, 14) / somar(10, 14)


def jovens_por_setor(idades, parcela):
    """Estimativa de 12 a 24 anos por setor; número oculto fica de fora da soma."""
    return {
        setor: (faixas["10 a 14 anos"] or 0) * parcela
        + (faixas["15 a 19 anos"] or 0) + (faixas["20 a 24 anos"] or 0)
        for setor, faixas in idades.items()
    }


def achar_setor(codigo, longitude, latitude):
    setor = codigo[:15]
    if setor != SETOR_ANTIGO:
        return setor
    contorno = {"type": "Polygon", "coordinates": [CONTORNO_BANDEIRAS]}
    dentro = ponto_no_poligono(longitude, latitude, contorno)
    return SETOR_BANDEIRAS if dentro else SETOR_RURAL


def pontos_de_equipamentos(equipamentos, categorias):
    return [
        (f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0])
        for f in equipamentos["features"]
        if f["properties"]["categoria"] in categorias and f["properties"]["acesso_publico"]
    ]


def distribuir(enderecos, jovens):
    """Uma linha por residência: (bairro, núcleo, longitude, latitude, jovens estimados)."""
    casas = []
    for r in enderecos:
        if r["COD_ESPECIE"] in RESIDENCIAS:
            lon, lat = float(r["LONGITUDE"]), float(r["LATITUDE"])
            casas.append((achar_setor(r["COD_SETOR"], lon, lat), lon, lat, r["DSC_LOCALIDADE"]))
    por_setor = Counter(setor for setor, *_ in casas)
    diferentes = set(por_setor) ^ set(jovens)
    if diferentes:
        raise RuntimeError(f"setores sem par entre o Censo e o CNEFE: {sorted(diferentes)}")
    return [(*normalizar_bairro(nome, lat, lon), lon, lat, jovens[setor] / por_setor[setor])
            for setor, lon, lat, nome in casas]


def calcular(residencias, equipamentos):
    """(linhas por bairro, quadrados do mapa de calor por núcleo urbano)."""
    lazer = pontos_de_equipamentos(equipamentos, CONTAM)
    cultura = pontos_de_equipamentos(equipamentos, CULTURA)
    if not lazer or not cultura:
        raise RuntimeError("equipamentos.geojson sem praças, quadras ou espaços de cultura")
    bairros, malha, nomes = {}, {}, {}
    for bairro, nucleo, lon, lat, peso in residencias:
        perto, longe = (1000 * min(distancia_haversine_km(lat, lon, *p) for p in pontos)
                        for pontos in (lazer, cultura))
        soma = bairros.setdefault((nucleo, bairro), Counter())
        soma.update({"casas": 1, "jovens": peso, "lazer": peso * perto, "cultura": peso * longe})
        soma.update({d: peso for d in DISTANCIAS if perto <= d})
        if nucleo != "Zona Rural":
            quadrado = tuple(math.floor((v - o) / p) for v, o, p in zip((lon, lat), ORIGEM, PASSO))
            celula = malha.setdefault(nucleo, {}).setdefault(quadrado, Counter())
            celula["jovens"] += peso
            nomes.setdefault((nucleo, quadrado), Counter())[bairro] += peso
            celula.update({d: peso for d in DISTANCIAS if perto > d})

    linhas = []
    for (nucleo, bairro), s in sorted(bairros.items()):
        tem = s["jovens"] > 0
        linhas.append([
            MUNICIPIO, nucleo, bairro, s["casas"], round(s["jovens"], 1),
            *(round(s[d], 1) for d in DISTANCIAS),
            *(round(100 * s[d] / s["jovens"], 1) if tem else "" for d in DISTANCIAS),
            *(round(s[c] / s["jovens"]) if tem else "" for c in ("lazer", "cultura")),
        ])
    quadrados = {
        nucleo: [[*q, round(s["jovens"], 1), *(round(s[d], 1) for d in DISTANCIAS),
                  nomes[nucleo, q].most_common(1)[0][0]]
                 for q, s in sorted(celulas.items())]
        for nucleo, celulas in malha.items()
    }
    return linhas, quadrados


def equipamentos_usados(equipamentos):
    """O que entra no cálculo: serve para saber se ele ficou desatualizado."""
    return sorted(
        [p["id_equipamento"], p["categoria"], p["acesso_publico"], *f["geometry"]["coordinates"]]
        for f in equipamentos["features"] for p in [f["properties"]]
        if p["categoria"] in CONTAM | CULTURA
    )


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Acesso dos jovens de Guapó ao lazer.")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()

    equipamentos = json.loads((SAIDA / "equipamentos.geojson").read_text(encoding="utf-8"))
    total, parcela = ler_municipio(buscar_json(URL_MUNICIPIO))
    idades = buscar(URL_IDADES, ler_idades, espera=180)
    jovens = jovens_por_setor(idades, parcela)
    residencias = distribuir(baixar_cnefe_2022()[0], jovens)
    estimado = sum(r[-1] for r in residencias)
    if abs(estimado - total) > total / 100:
        print(f"soma de {estimado:.0f} jovens não bate com {total} do município", file=sys.stderr)
        return 1
    linhas, quadrados = calcular(residencias, equipamentos)

    args.saida.mkdir(parents=True, exist_ok=True)
    gravar_csv(args.saida / "juventude_bairros.csv", COLUNAS, linhas)
    documentos = {
        "juventude_malha.json": {
            "lado_m": QUADRADO, "origem": ORIGEM, "passo_graus": PASSO,
            "colunas": ["x", "y", "jovens", *(f"a_mais_de_{d}m" for d in DISTANCIAS),
                        "bairro"],
            "nucleos": quadrados,
        },
        "fontes_juventude.json": {
            "data_da_consulta": date.today().isoformat(),
            "jovens_12_24_no_municipio": total,
            "jovens_12_24_estimados": round(estimado, 1),
            "parcela_12_a_14": round(parcela, 4),
            "setores_com_faixa_oculta": sorted(s for s, f in idades.items() if None in f.values()),
            "fontes": [
                {"nome": "IBGE, Censo 2022: idades por setor censitário", "url": URL_IDADES},
                {"nome": "IBGE, Censo 2022: idades simples do município (SIDRA 9514)",
                 "url": URL_MUNICIPIO},
                {"nome": "IBGE, CNEFE 2022 (Guapó)", "url": URL_CNEFE_GUAPO},
            ],
            "equipamentos_usados": equipamentos_usados(equipamentos),
        },
    }
    for nome, conteudo in documentos.items():
        texto = json.dumps(conteudo, ensure_ascii=False, separators=(",", ":"))
        texto = texto.replace("],[", "],\n[").replace('","', '",\n"') + "\n"
        (args.saida / nome).write_text(texto, encoding="utf-8", newline="\n")
    print(f"{estimado:.0f} jovens estimados ({total} no Censo) em {len(linhas)} bairros")
    return 0


if __name__ == "__main__":
    sys.exit(main())
