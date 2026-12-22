"""Gera o painel do trabalho e da qualificação em Guapó em painel/trabalho.html.

Uso:
    python scripts/gerar_painel_trabalho.py                  # lê dados/ e grava painel/
    python scripts/gerar_painel_trabalho.py --saida teste    # grava em outra pasta

Não acessa a rede. Os números vêm de baixar_profissao.py e baixar_trabalho.py; o desenho fica
em modelo_trabalho.html; aqui fica a regra dos sinais de falta de mão de obra.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

from curadoria_trabalho import FORMACAO, NOMES
from gerar_painel import gerar_html

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "dados" / "profissao"
SAIDA = RAIZ / "painel"
MODELO = Path(__file__).resolve().parent / "modelo_trabalho.html"
CONTRATACOES_MINIMAS = 500  # na região, em 12 meses
NIVEIS = [  # níveis do Censo e os códigos do CAGED que cabem em cada um
    ("Sem instrução e fundamental incompleto", {"1", "2", "3", "4"}),
    ("Fundamental completo e médio incompleto", {"5", "6"}),
    ("Médio completo e superior incompleto", {"7", "8"}),
    ("Superior completo", {"9", "10", "11", "80"}),
]


def medir(recente, anterior):
    """Indicadores de uma ocupação (ou do total) a partir das linhas dos dois blocos."""
    admissoes, desligamentos = int(recente["admissoes"]), int(recente["desligamentos"])
    agora = float(recente["salario_mediano_admissao"] or 0)
    antes = float(anterior["salario_mediano_admissao"] or 0) if anterior else 0
    return {
        "contratacoes": admissoes,
        "saldo": admissoes - desligamentos,
        "pedidos": 100 * int(recente["pedidos_demissao"]) / desligamentos if desligamentos else 0,
        "salario": agora,
        "alta": 100 * (agora / antes - 1) if agora and antes else None,
        "guapo": int(recente["admissoes_guapo"]),
    }


def sinais(medida, media):
    """[pedidos de demissão acima da média, salário subindo mais, mais contratações]."""
    return [
        medida["pedidos"] > media["pedidos"],
        medida["alta"] is not None and medida["alta"] > media["alta"],
        medida["saldo"] > 0,
    ]


def situar(contratacoes, quantos):
    """"forte", "observar" ou None."""
    if contratacoes < CONTRATACOES_MINIMAS:
        return None
    return {3: "forte", 2: "observar"}.get(quantos)


def montar_ocupacoes(linhas):
    """(média da região, ocupações com sinais de falta, quantas foram avaliadas)."""
    anterior, recente = sorted({r["bloco"] for r in linhas})
    por_chave = {(r["bloco"], r["codigo_cbo"]): r for r in linhas}
    media = medir(por_chave[recente, "total"], por_chave[anterior, "total"])
    achadas, avaliadas = [], 0
    for (bloco, cbo), linha in por_chave.items():
        if bloco != recente or cbo == "total":
            continue
        medida = medir(linha, por_chave.get((anterior, cbo)))
        avaliadas += medida["contratacoes"] >= CONTRATACOES_MINIMAS
        lista = sinais(medida, media)
        situacao = situar(medida["contratacoes"], sum(lista))
        if situacao:
            if cbo not in FORMACAO:
                raise RuntimeError(f"classifique {cbo} ({linha['ocupacao']}) em "
                                   "scripts/curadoria_trabalho.py")
            achadas.append({"nome": NOMES.get(cbo, linha["ocupacao"]), "cbo": cbo, **medida,
                            "sinais": lista, "situacao": situacao, "formacao": FORMACAO[cbo]})
    achadas.sort(key=lambda o: (o["situacao"] != "forte", -o["contratacoes"]))
    return media, achadas, avaliadas


def montar_dados(serie, escolaridade, ocupacoes, censo, fontes):
    blocos = sorted(fontes["blocos"])
    if {r["bloco"] for r in ocupacoes} != set(blocos):
        raise RuntimeError("os blocos não batem: rode python scripts/baixar_trabalho.py")
    inicio, fim = blocos[0][:7], blocos[1][-7:]
    if max(r["competencia"] for r in serie) != fim:
        raise RuntimeError("o CAGED de Guapó mudou: rode python scripts/baixar_trabalho.py")
    media, achadas, avaliadas = montar_ocupacoes(ocupacoes)
    nivel = {codigo: i for i, (_, codigos) in enumerate(NIVEIS) for codigo in codigos}
    return {
        "blocos": blocos,
        "consulta": fontes["data_da_consulta"],
        "municipios": len(fontes["regiao"]),
        "minimo": CONTRATACOES_MINIMAS,
        "niveis": [nome for nome, _ in NIVEIS],
        "serie": [[r["competencia"], r["grande_setor"], int(r["admissoes"]),
                   int(r["desligamentos"])]
                  for r in serie if inicio <= r["competencia"] <= fim],
        # bloco, setor, nível (-1 quando o CAGED não informa), contratados, com salário, soma
        "contratados": [[blocos.index(r["bloco"]), r["grande_setor"],
                         nivel.get(r["codigo_grau"], -1), int(r["admissoes"]),
                         int(r["admissoes_com_salario"]), float(r["soma_salarios"])]
                        for r in escolaridade],
        "censo": censo,
        "media": media,
        "ocupacoes": achadas,
        "avaliadas": avaliadas,
    }


def _ler_csv(caminho):
    with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
        return list(csv.DictReader(arquivo))


def carregar(pasta=DADOS):
    tabelas = [_ler_csv(pasta / nome) for nome in (
        "caged_mensal_setor.csv", "guapo_escolaridade.csv", "regiao_ocupacoes.csv")]
    jsons = [json.loads((pasta / nome).read_text(encoding="utf-8")) for nome in (
        "forca_trabalho.json", "fontes_trabalho.json")]
    return montar_dados(*tabelas, *jsons)


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gera o painel do trabalho em Guapó.")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()

    html = gerar_html(carregar(), MODELO)
    args.saida.mkdir(parents=True, exist_ok=True)
    (args.saida / "trabalho.html").write_text(html, encoding="utf-8", newline="\n")
    print(f"Painel gravado em {args.saida / 'trabalho.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
