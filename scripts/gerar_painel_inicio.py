"""Gera a página inicial, com o índice de vulnerabilidade por bairro, em painel/index.html.

Uso:
    python scripts/gerar_painel_inicio.py                  # lê dados/ e grava painel/
    python scripts/gerar_painel_inicio.py --saida teste    # grava em outra pasta

Não acessa a rede. O desenho fica em modelo_inicio.html; aqui fica a regra do índice: a média
de três notas de 0 a 100, uma por monitor, em que 100 é a pior situação.
"""

import argparse
import csv
import json
import math
import sys
from collections import Counter
from pathlib import Path

from gerar_painel import gerar_html

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "dados"
SAIDA = RAIZ / "painel"
MODELO = Path(__file__).resolve().parent / "modelo_inicio.html"
MORADORES_MINIMO = 100  # com menos gente, o bairro fica sem nota
ALTA, MEDIA = 50, 30  # índice a partir do qual o nível é alto ou médio
PARCELA_FIRME = 0.5  # abaixo disso, os setores são mais dos vizinhos que do bairro
DISTANCIA = 800  # metros até a praça ou o espaço esportivo
MONITORES = ("educacao", "cultura", "profissao")
ETAPAS = ("Anos iniciais", "Anos finais", "Ensino médio")


def escalar(valor, melhor, pior):
    """Nota de 0 (igual ao melhor bairro) a 100 (igual ao pior)."""
    return 100 * (valor - melhor) / (pior - melhor) if pior != melhor else 0


def classificar(indice):
    return "alta" if indice >= ALTA else "media" if indice >= MEDIA else "baixa"


def situar(nivel, firme):
    """"atencao", "confirmar" ou None."""
    if nivel != "alta":
        return None
    return "atencao" if firme else "confirmar"


def arredondar(valor):
    """Meio para cima, como no painel da juventude; o round do Python vai para o par."""
    return math.floor(round(valor, 4) + 0.5)


def recortar(malha):
    """{núcleo: [oeste, sul, leste, norte]} da parte habitada, com uma folga de 150 m."""
    (oeste, sul), (dx, dy) = malha["origem"], malha["passo_graus"]
    recortes = {}
    for nucleo, quadrados in malha["nucleos"].items():
        x, y = zip(*(q[:2] for q in quadrados if q[2] >= 1))
        recortes[nucleo] = [round(v, 6) for v in (
            oeste + (min(x) - 1) * dx, sul + (min(y) - 1) * dy,
            oeste + (max(x) + 2) * dx, sul + (max(y) + 2) * dy)]
    return recortes


def montar_bairros(vulnerabilidade, juventude):
    lazer = {r["bairro"]: r[f"indice_{DISTANCIA}m"] for r in juventude}
    faltam = {r["bairro"] for r in vulnerabilidade} ^ set(lazer)
    if faltam:
        raise RuntimeError(f"bairros diferentes entre os arquivos: {sorted(faltam)}")
    grandes = [r for r in vulnerabilidade if float(r["moradores"]) >= MORADORES_MINIMO]
    nao_leem = [float(r["pct_nao_alfabetizados"]) for r in grandes]
    rendas = [float(r["renda_mediana_responsavel"]) for r in grandes]
    lista = []
    for r in vulnerabilidade:
        bairro = {"nome": r["bairro"], "nucleo": r["nucleo"], "indice": None}
        if r in grandes:
            naoleem, renda = float(r["pct_nao_alfabetizados"]), float(r["renda_mediana_responsavel"])
            longe = 100 - float(lazer[r["bairro"]])
            exatas = (escalar(naoleem, min(nao_leem), max(nao_leem)), longe,
                      escalar(renda, max(rendas), min(rendas)))
            indice = round(sum(exatas) / 3)
            firme = float(r["parcela_propria"]) >= PARCELA_FIRME
            bairro.update({
                "moradores": round(float(r["moradores"])), "naoLeem": naoleem, "renda": renda,
                "longe": round(longe, 1), "esgoto": float(r["pct_esgoto_inadequado"]),
                "firme": firme, "indice": indice, "nivel": classificar(indice),
                "situacao": situar(classificar(indice), firme),
                **{m: round(nota) for m, nota in zip(MONITORES, exatas)},
            })
        lista.append(bairro)
    return sorted(lista, key=lambda b: (b["indice"] is None, -(b["indice"] or 0), b["nome"]))


def montar_indicadores(demografia, educacao, caged, juventude):
    ideb = [r for r in educacao if r["metrica"] == "ideb" and r["nivel"] == "município"
            and r["rede"] == "Pública" and r["valor"]]
    ano = max(r["ano"] for r in ideb)
    notas = {r["etapa"]: float(r["valor"]) for r in ideb if r["ano"] == ano}
    saldos = Counter()
    for r in caged:
        saldos[r["competencia"]] += int(r["saldo"])
    meses = sorted(saldos)[-12:]
    urbanos = [r for r in juventude if r["nucleo"] != "Zona Rural"]
    jovens = sum(float(r["jovens_12_24"]) for r in urbanos)
    longe = jovens - sum(float(r[f"jovens_ate_{DISTANCIA}m"]) for r in urbanos)
    vulneravel = demografia["vulnerabilidade"]
    return {
        "vulneraveis": vulneravel["moradores_ate_meio_sm_ou_sem_renda"],
        "pctVulneraveis": vulneravel["pct_moradores_ate_meio_sm_ou_sem_renda"],
        "ideb": {"ano": ano, "notas": [notas[etapa] for etapa in ETAPAS]},
        "empregos": {"inicio": meses[0], "fim": meses[-1], "saldo": sum(saldos[m] for m in meses)},
        "lazer": {"jovens": arredondar(jovens), "longe": arredondar(longe)},
    }


def montar_dados(vulnerabilidade, juventude, educacao, caged, demografia, fontes, contornos,
                 malha):
    return {
        "consulta": fontes["data_da_consulta"],
        "minimo": MORADORES_MINIMO,
        "alta": ALTA,
        "media": MEDIA,
        "distancia": DISTANCIA,
        "indicadores": montar_indicadores(demografia, educacao, caged, juventude),
        "bairros": montar_bairros(vulnerabilidade, juventude),
        "recortes": recortar(malha),
        "contornos": [
            {"nome": f["properties"]["bairro"], "nucleo": f["properties"]["nucleo"],
             "aneis": f["geometry"]["coordinates"]}
            for f in contornos["features"]
            if f["geometry"]["type"] == "Polygon" and f["properties"]["nucleo"] != "Zona Rural"
        ],
    }


def _ler_csv(caminho):
    with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
        return list(csv.DictReader(arquivo))


def carregar(pasta=DADOS):
    tabelas = [_ler_csv(pasta / nome) for nome in (
        "vulnerabilidade/bairros.csv", "cultura/juventude_bairros.csv",
        "educacao/indicadores.csv", "profissao/caged_mensal_setor.csv")]
    jsons = [json.loads((pasta / nome).read_text(encoding="utf-8")) for nome in (
        "ibge/demografia_resumo.json", "vulnerabilidade/fontes.json", "educacao/bairros.geojson",
        "cultura/juventude_malha.json")]
    return montar_dados(*tabelas, *jsons)


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gera a página inicial dos painéis de Guapó.")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()

    html = gerar_html(carregar(), MODELO)
    args.saida.mkdir(parents=True, exist_ok=True)
    (args.saida / "index.html").write_text(html, encoding="utf-8", newline="\n")
    print(f"Painel gravado em {args.saida / 'index.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
