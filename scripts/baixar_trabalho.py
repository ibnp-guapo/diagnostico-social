"""Reúne sinais de falta de mão de obra na região de Goiânia e o perfil de quem trabalha em Guapó.

Uso:
    python scripts/baixar_trabalho.py                   # grava em dados/profissao/
    python scripts/baixar_trabalho.py --saida teste     # grava em outra pasta
    python scripts/baixar_trabalho.py --cache-dir pasta # guarda os .7z (cerca de 1,2 GB)

Lê os últimos 24 meses do Novo CAGED (os mesmos de caged_mensal_setor.csv) nos 21 municípios
da Região Metropolitana de Goiânia, em dois blocos de 12 meses, e tabelas do Censo 2022.
Rode baixar_profissao.py antes. Só grava totais; nenhum registro individual é guardado.
"""

import argparse
import csv
import json
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from baixar_pnds import buscar_json, gravar_csv
from baixar_profissao import (
    FTP_CAGED_LAYOUT, PARALELO, SAIDA, _baixar_ftp_bytes, _comando_extrator_7z, _ler_float_br,
    _listar_arquivos_caged, _normalizar_cbo, _obter_arquivo_ftp, _simplificar,
    extrair_dicionario_cbo_xlsx,
)
from schema_profissao import (
    MUNICIPIO_IBGE, MUNICIPIO_MTE, classificar_grau_instrucao, salario_valido,
    secao_para_grande_setor,
)

URL_REGIAO = "https://servicodados.ibge.gov.br/api/v1/localidades/regioes-metropolitanas/07701"
SIDRA = "https://apisidra.ibge.gov.br/values"
LOCAIS = "n1/all/n3/52/n6/5209200,5208707"  # Brasil, Goiás, Guapó e Goiânia
URLS_CENSO = {
    "forca": f"{SIDRA}/t/9517/{LOCAIS}/v/1641/p/2022/c629/32386,32446/c2/all/c86/95251/c1568/all",
    "instrucao": f"{SIDRA}/t/10061/{LOCAIS}/v/2667/p/2022/c1568/all/c58/100052,100754/c2/6794"
                 "/c86/95251",  # 18 a 24 e 25 a 64 anos: idosos quase não são contratados
    "local": f"{SIDRA}/t/10329/n6/{MUNICIPIO_IBGE}/v/13373/p/2022/c469/79176,12167,12188,12190"
             "/c2/6794/c386/9680/c2087/79177",
}
MESES = 24
PEDIDO_DE_DEMISSAO = "40"  # tipo de movimentação do CAGED: desligamento a pedido
MINIMO_GRAVADO = 100  # contratações em 12 meses; abaixo disso a mediana oscila demais
COLUNAS_OCUPACOES = [
    "bloco", "codigo_cbo", "ocupacao", "admissoes", "desligamentos", "pedidos_demissao",
    "salario_mediano_admissao", "admissoes_guapo",
]
COLUNAS_ESCOLARIDADE = [
    "bloco", "grande_setor", "codigo_grau", "grau_instrucao", "admissoes", "desligamentos",
    "admissoes_com_salario", "soma_salarios",
]


def dividir_em_blocos(competencias):
    """{competência: bloco} dos últimos 24 meses; o bloco é o intervalo de 12 meses."""
    ultimas = sorted(set(competencias))[-MESES:]
    if len(ultimas) < MESES:
        raise RuntimeError(f"são precisos {MESES} meses de CAGED; há {len(ultimas)}")
    metades = ultimas[:MESES // 2], ultimas[MESES // 2:]
    return {c: f"{metade[0]} a {metade[-1]}" for metade in metades for c in metade}


def novo_total():
    return {"ocupacoes": defaultdict(Counter), "salarios": defaultdict(Counter),
            "escolaridade": defaultdict(Counter), "mensal": defaultdict(Counter)}


def somar_movimento(total, linha, origem, blocos, municipios):
    """Soma uma linha do CAGED; EXC desfaz um registro anterior e por isso subtrai."""
    municipio = linha["municipio"]
    mes = linha["competenciamov"]
    competencia = f"{mes[:4]}-{mes[4:]}"
    if municipio not in municipios or competencia not in blocos:
        return
    if linha["saldomovimentacao"] not in ("1", "-1"):
        return
    peso = -1 if origem == "EXC" else 1
    admissao = linha["saldomovimentacao"] == "1"
    bloco, guapo = blocos[competencia], municipio == MUNICIPIO_MTE
    salario = salario_valido(_ler_float_br(linha["salario"]), int(mes[:4])) if admissao else None
    tipo = "admissoes" if admissao else "desligamentos"

    cbo = _normalizar_cbo(linha["cbo2002ocupacao"])
    for codigo in (cbo, "total"):
        soma = total["ocupacoes"][bloco, codigo]
        soma[tipo] += peso
        if not admissao and linha["tipomovimentacao"] == PEDIDO_DE_DEMISSAO:
            soma["pedidos"] += peso
        if admissao and guapo:
            soma["guapo"] += peso
        if salario is not None:
            total["salarios"][bloco, codigo][salario] += peso
    if guapo:
        setor = secao_para_grande_setor(linha["secao"])
        total["mensal"][competencia, setor][tipo] += peso
        grau = classificar_grau_instrucao(linha["graudeinstrucao"])
        soma = total["escolaridade"][(bloco, setor, *grau)]
        soma[tipo] += peso
        if salario is not None:
            soma["com_salario"] += peso
            soma["salarios"] += peso * salario


def mediana(contagem):
    """Mediana de um Counter {valor: quantas vezes}; None se vazio."""
    valores = sorted((v, n) for v, n in contagem.items() if n > 0)
    total = sum(n for _, n in valores)
    if not total:
        return None

    def na_posicao(posicao):
        for valor, vezes in valores:
            if posicao < vezes:
                return valor
            posicao -= vezes

    return (na_posicao((total - 1) // 2) + na_posicao(total // 2)) / 2


def ler_arquivo(remoto, origem, extrator, blocos, municipios, cache):
    local, temporaria = _obter_arquivo_ftp(remoto, remoto.rsplit("/", 1)[-1], cache)
    total = novo_total()
    try:
        with subprocess.Popen(extrator(local), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as processo:
            cabecalho = processo.stdout.readline().decode("utf-8-sig").strip().split(";")
            colunas = [_simplificar(c) for c in cabecalho]
            for bruta in processo.stdout:
                if b";52;" in bruta:  # código de Goiás: descarta cedo a maioria das linhas
                    valores = bruta.decode("utf-8").strip().split(";")
                    somar_movimento(total, dict(zip(colunas, valores)), origem, blocos, municipios)
        if processo.returncode or "municipio" not in colunas:
            raise RuntimeError(f"não foi possível extrair {remoto}")
    finally:
        if temporaria is not None:
            temporaria.cleanup()
    print(f"  {remoto.rsplit('/', 1)[-1]}", flush=True)
    return total


def juntar(partes):
    total = novo_total()
    for parte in partes:
        for nome, grupos in parte.items():
            for chave, soma in grupos.items():
                for campo, valor in soma.items():  # Counter.update manteria só o que existe
                    total[nome][chave][campo] += valor
    return total


def linhas_de_ocupacoes(total, dicionario):
    """Total da região e as ocupações com contratações suficientes no bloco mais recente."""
    recente = max(bloco for bloco, _ in total["ocupacoes"])
    grandes = {cbo for (bloco, cbo), s in total["ocupacoes"].items()
               if bloco == recente and s["admissoes"] >= MINIMO_GRAVADO and cbo != "999999"}
    linhas = []
    for (bloco, cbo), s in sorted(total["ocupacoes"].items()):
        if cbo in grandes:
            nome = "Todas as ocupações" if cbo == "total" else dicionario.get(cbo, f"CBO {cbo}")
            meio = mediana(total["salarios"][bloco, cbo])
            linhas.append([bloco, cbo, nome, s["admissoes"], s["desligamentos"], s["pedidos"],
                           "" if meio is None else f"{meio:.2f}", s["guapo"]])
    return linhas


def linhas_de_escolaridade(total):
    return [[bloco, setor, codigo, grau, s["admissoes"], s["desligamentos"], s["com_salario"],
             f"{s['salarios']:.2f}"]
            for (bloco, setor, codigo, grau), s in sorted(total["escolaridade"].items())]


def conferir_com_a_serie(mensal, serie, blocos):
    """Diferenças entre o que foi lido agora e caged_mensal_setor.csv."""
    esperado = {(r["competencia"], r["grande_setor"]):
                (int(r["admissoes"]), int(r["desligamentos"]))
                for r in serie if r["competencia"] in blocos}
    lido = {chave: (s["admissoes"], s["desligamentos"]) for chave, s in mensal.items()}
    vazio = (0, 0)
    return [f"{chave}: lido {lido.get(chave, vazio)}, publicado {esperado.get(chave, vazio)}"
            for chave in sorted(set(esperado) | set(lido))
            if lido.get(chave, vazio) != esperado.get(chave, vazio)]


def _pessoas(valor):
    return int(valor) if valor.isdigit() else 0  # o SIDRA usa "-" para zero


def montar_censo(respostas):
    """Desemprego, escolaridade de 18 a 64 anos e local de trabalho, do Censo 2022."""
    grupos = defaultdict(dict)
    for r in respostas["forca"][1:]:
        sexo, instrucao = r["D5N"], r["D7N"]
        if "Total" in (sexo, instrucao):
            recorte = instrucao if sexo == "Total" else sexo
            campo = "desocupados" if "desocupada" in r["D4N"] else "forca_de_trabalho"
            grupos[r["D1N"], recorte][campo] = _pessoas(r["V"])
    adultos = Counter()
    for r in respostas["instrucao"][1:]:  # soma as duas faixas de idade
        adultos[r["D1N"], r["D4N"]] += _pessoas(r["V"])
    return {
        "ano": 2022,
        "desemprego": [{"local": local, "recorte": recorte, **valores}
                       for (local, recorte), valores in grupos.items()],
        "escolaridade_adultos": [
            {"local": local, "nivel": nivel, "pessoas": pessoas}
            for (local, nivel), pessoas in adultos.items()],
        "local_de_trabalho": {r["D4N"]: _pessoas(r["V"]) for r in respostas["local"][1:]},
    }


def _gravar_json(caminho, conteudo):
    texto = json.dumps(conteudo, ensure_ascii=False, indent=1) + "\n"
    caminho.write_text(texto, encoding="utf-8", newline="\n")


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Trabalho em Guapó e na região de Goiânia.")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    parser.add_argument("--cache-dir", type=Path, help="pasta para guardar os .7z")
    args = parser.parse_args()

    with (SAIDA / "caged_mensal_setor.csv").open(encoding="utf-8-sig", newline="") as arquivo:
        serie = list(csv.DictReader(arquivo))
    blocos = dividir_em_blocos(r["competencia"] for r in serie)
    regiao = buscar_json(URL_REGIAO)
    regiao = regiao[0] if isinstance(regiao, list) else regiao
    municipios = {str(m["id"])[:6]: m["nome"] for m in regiao["municipios"]}
    if MUNICIPIO_MTE not in municipios:
        raise RuntimeError("a lista do IBGE não traz Guapó na região metropolitana")
    censo = montar_censo({nome: buscar_json(url) for nome, url in URLS_CENSO.items()})

    extrator = _comando_extrator_7z()
    dicionario = extrair_dicionario_cbo_xlsx(_baixar_ftp_bytes(FTP_CAGED_LAYOUT))
    primeiro, ultimo = min(blocos).replace("-", ""), max(blocos).replace("-", "")
    # o nome termina em AAAAMM.7z; correções de um mês só aparecem dele em diante
    arquivos = [(a, o) for a, o in _listar_arquivos_caged({int(c[:4]) for c in blocos})
                if primeiro <= a[-9:-3] <= ultimo]
    print(f"Lendo {len(arquivos)} arquivos do CAGED, {min(blocos)} a {max(blocos)}", flush=True)
    with ThreadPoolExecutor(PARALELO) as executor:
        total = juntar(executor.map(
            lambda a: ler_arquivo(*a, extrator, blocos, municipios, args.cache_dir), arquivos))

    diferencas = conferir_com_a_serie(total["mensal"], serie, blocos)
    if diferencas:
        print("\n".join(diferencas[:20]), file=sys.stderr)
        print("Guapó não bate com caged_mensal_setor.csv; nada foi gravado.", file=sys.stderr)
        return 1

    ocupacoes = linhas_de_ocupacoes(total, dicionario)
    args.saida.mkdir(parents=True, exist_ok=True)
    gravar_csv(args.saida / "regiao_ocupacoes.csv", COLUNAS_OCUPACOES, ocupacoes)
    gravar_csv(args.saida / "guapo_escolaridade.csv", COLUNAS_ESCOLARIDADE,
               linhas_de_escolaridade(total))
    _gravar_json(args.saida / "forca_trabalho.json", censo)
    _gravar_json(args.saida / "fontes_trabalho.json", {
        "data_da_consulta": date.today().isoformat(),
        "blocos": sorted(set(blocos.values())),
        "arquivos_do_caged": len(arquivos),
        "regiao": sorted(municipios.values()),
        "fontes": [
            {"nome": "MTE, Novo CAGED (série com ajustes)", "url": "ftp://ftp.mtps.gov.br/pdet"},
            {"nome": "IBGE, municípios da Região Metropolitana de Goiânia", "url": URL_REGIAO},
            {"nome": "IBGE, Censo 2022: força de trabalho (SIDRA 9517)", "url": URLS_CENSO["forca"]},
            {"nome": "IBGE, Censo 2022: instrução (SIDRA 10061)", "url": URLS_CENSO["instrucao"]},
            {"nome": "IBGE, Censo 2022: local de trabalho (SIDRA 10329)",
             "url": URLS_CENSO["local"]},
        ],
    })
    print(f"Gravadas {len(ocupacoes)} linhas de ocupações em {args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
