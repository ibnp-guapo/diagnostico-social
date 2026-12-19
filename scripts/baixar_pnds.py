"""Baixa as tabelas da PNDS 2023 (IBGE) pela API pública do SIDRA.

Uso:
    python scripts/baixar_pnds.py                  # todas as tabelas
    python scripts/baixar_pnds.py 10871 10939      # só estas tabelas
    python scripts/baixar_pnds.py --todas-ufs      # todas as regiões, UFs e capitais
    python scripts/baixar_pnds.py --listar         # mostra o catálogo

Por padrão traz Brasil, Centro-Oeste, Goiás e, nas poucas tabelas com nível
municipal (só capitais), Goiânia. A PNDS não publica dados de Guapó. Grava um CSV por tabela, mais
catalogo.csv, em dados/pnds_2023/. Usa só a biblioteca padrão do Python.
"""

import argparse
import csv
import gzip
import http.client
import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CATALOGO = "https://servicodados.ibge.gov.br/api/v3/agregados"
VALORES = "https://apisidra.ibge.gov.br/values"
PESQUISA = "DY"  # código da PNDS no catálogo do IBGE
PERIODO = "2023"
SAIDA = Path(__file__).resolve().parent.parent / "dados" / "pnds_2023"
# nível territorial -> localidades do recorte padrão
# Brasil, Centro-Oeste, Goiás, Goiânia
RECORTE = {"N1": "all", "N2": "5", "N3": "52", "N6": "5208707"}
# a Minha Receita recusa o User-Agent padrão do Python
CABECALHOS = {"Accept-Encoding": "gzip", "User-Agent": "coletor-dados-publicos/1.0"}
TENTATIVAS = 4
PARALELO = 4


def buscar(url, interpretar, espera=60):
    """Baixa a URL e devolve interpretar(corpo), repetindo em falhas passageiras."""
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            pedido = urllib.request.Request(url, headers=CABECALHOS)
            with urllib.request.urlopen(pedido, timeout=espera) as resposta:
                corpo = resposta.read()
                if resposta.headers.get("Content-Encoding") == "gzip":
                    corpo = gzip.decompress(corpo)
            return interpretar(corpo)
        except urllib.error.HTTPError as erro:
            # 4xx é erro na consulta: repetir não resolve (exceto 429)
            if erro.code < 500 and erro.code != 429:
                detalhe = erro.read().decode("utf-8", "replace")[:200]
                raise RuntimeError(f"HTTP {erro.code} em {url}: {detalhe}") from erro
            falha = erro
        except (OSError, EOFError, ValueError, http.client.HTTPException) as erro:
            falha = erro
        if tentativa < TENTATIVAS:
            time.sleep(2**tentativa)
    raise RuntimeError(f"falhou após {TENTATIVAS} tentativas em {url}: {falha}")


def buscar_json(url):
    return buscar(url, json.loads)


def listar_tabelas():
    for pesquisa in buscar_json(CATALOGO):
        if pesquisa["id"] == PESQUISA:
            return {str(t["id"]): t["nome"] for t in pesquisa["agregados"]}
    raise RuntimeError(f"pesquisa {PESQUISA} não encontrada no catálogo do IBGE")


def baixar_tabela(tabela, todas_ufs):
    """Devolve (colunas, linhas, níveis territoriais publicados)."""
    meta = buscar_json(f"{CATALOGO}/{tabela}/metadados")
    publicados = meta["nivelTerritorial"]["Administrativo"]
    classes = "".join(f"/c{c['id']}/all" for c in meta["classificacoes"])
    colunas, linhas = None, []
    for nivel, locais in RECORTE.items():
        if nivel not in publicados:
            continue
        locais = "all" if todas_ufs else locais
        cabecalho, *registros = buscar_json(
            f"{VALORES}/t/{tabela}/{nivel.lower()}/{locais}/v/all/p/{PERIODO}{classes}"
        )
        # O título de D1 muda com o nível ("Brasil", "Unidade da Federação"...)
        cabecalho["D1C"], cabecalho["D1N"] = "Localidade (Código)", "Localidade"
        campos = [k for k in cabecalho if k != "V"]
        nomes = [cabecalho[k] for k in campos] + ["Valor", "Símbolo"]
        if colunas is None:
            colunas = nomes
        elif nomes != colunas:
            raise RuntimeError(f"colunas diferentes entre níveis na tabela {tabela}")
        for registro in registros:
            valor = registro["V"]
            try:
                float(valor)
                numero, simbolo = valor, ""
            except ValueError:  # "-", "..", "...", "X": convenções do IBGE
                numero, simbolo = "", valor
            linhas.append([registro[k] for k in campos] + [numero, simbolo])
    if not linhas:
        raise RuntimeError(f"nenhum dado devolvido para a tabela {tabela}")
    return colunas, linhas, publicados


def gravar_csv(caminho, colunas, linhas):
    temporario = caminho.with_suffix(".tmp")  # não deixa CSV pela metade
    with temporario.open("w", encoding="utf-8-sig", newline="") as arquivo:
        escritor = csv.writer(arquivo)
        escritor.writerow(colunas)
        escritor.writerows(linhas)
    temporario.replace(caminho)


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Baixa as tabelas da PNDS 2023 (IBGE).")
    parser.add_argument("tabelas", nargs="*", help="códigos das tabelas (padrão: todas)")
    parser.add_argument("--todas-ufs", action="store_true", help="todas as regiões, UFs e capitais")
    parser.add_argument("--listar", action="store_true", help="só mostra o catálogo")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()

    catalogo = listar_tabelas()
    if args.listar:
        for codigo, nome in catalogo.items():
            print(codigo, nome)
        return 0
    desconhecidas = [t for t in args.tabelas if t not in catalogo]
    if desconhecidas:
        parser.error(f"não são tabelas da PNDS: {', '.join(desconhecidas)}")
    escolhidas = list(dict.fromkeys(args.tabelas)) or list(catalogo)

    args.saida.mkdir(parents=True, exist_ok=True)
    gravar_csv(args.saida / "catalogo.csv", ["Tabela", "Nome"], catalogo.items())

    def processar(tabela):
        try:
            colunas, linhas, niveis = baixar_tabela(tabela, args.todas_ufs)
            gravar_csv(args.saida / f"{tabela}.csv", colunas, linhas)
            print(f"{tabela}: {len(linhas)} linhas (níveis: {', '.join(niveis)})", flush=True)
            return True
        except Exception as erro:  # uma tabela com erro não interrompe as demais
            print(f"{tabela}: ERRO: {erro}", file=sys.stderr, flush=True)
            return False

    with ThreadPoolExecutor(PARALELO) as executor:
        resultados = list(executor.map(processar, escolhidas))
    print(f"{sum(resultados)} de {len(resultados)} tabelas gravadas em {args.saida}")
    return 0 if all(resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
