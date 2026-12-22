"""Baixa os indicadores educacionais de Guapó publicados pelo INEP.

Uso:
    python scripts/baixar_educacao.py                                # carga completa
    python scripts/baixar_educacao.py --anos 2025 --saida teste      # só um ano
    python scripts/baixar_educacao.py --indicador transicao          # atualiza só a evasão

Traz IDEB e Saeb (2005 a 2025) e, de 2012 a 2025, aprovação, reprovação, abandono e
distorção idade-série, por município e por escola. Traz ainda a evasão e as outras taxas
de transição (2007 a 2021), que o INEP só publica por município. O INEP não tem API para isso: cada
fonte é uma planilha nacional em zip, lida em memória. A carga completa baixa cerca de
2 GB. Grava indicadores.csv (schema em schema_indicadores.py) e fontes.json em
dados/educacao/, e só se todas as fontes forem lidas e validadas. Usa só a biblioteca
padrão do Python.
"""

import argparse
import csv
import json
import re
import sys
import unicodedata
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date
from pathlib import Path

from baixar_pnds import buscar, gravar_csv
from planilhas_inep import abrir_zip, ler_municipio
from schema_indicadores import COLUNAS, METRICAS, MUNICIPIO, validar

DOWNLOAD = "https://download.inep.gov.br"
INDICADORES = f"{DOWNLOAD}/informacoes_estatisticas/indicadores_educacionais"
SAIDA = Path(__file__).resolve().parent.parent / "dados" / "educacao"
ANOS = range(2012, 2026)
ANOS_TRANSICAO = range(2007, 2022)  # ano de partida: 2021 é a passagem 2021/2022
IDEB_EDICAO = 2025
IDEB_ETAPAS = {
    "anos_iniciais": "Anos iniciais",
    "anos_finais": "Anos finais",
    "ensino_medio": "Ensino médio",
}
NIVEIS = {"municipios": "município", "escolas": "escola"}
PARALELO = 3  # cada planilha ocupa centenas de MB de memória

# Ordem das colunas em todos os anos; o rendimento tem ainda o médio não seriado.
ETAPAS = (
    ["Ensino fundamental", "Anos iniciais", "Anos finais"]
    + [f"{n}º ano" for n in range(1, 10)]
    + ["Ensino médio"]
    + [f"{n}ª série" for n in range(1, 5)]
)
NAO_SERIADO = "Ensino médio não seriado"
SEM_DADO = {"--", "-", "ND", "***"}
# indicador -> (fonte, etapas de cada bloco, [(métrica, trecho do título do bloco)])
TAXAS = {
    "distorcao": ("INEP, Taxas de Distorção Idade-Série", ETAPAS,
                  [("distorcao_idade_serie", "")]),
    "rendimento": ("INEP, Taxas de Rendimento Escolar", ETAPAS + [NAO_SERIADO],
                   [("taxa_aprovacao", "taxa de aprov"), ("taxa_reprovacao", "reprov"),
                    ("taxa_abandono", "abandono")]),
    "transicao": ("INEP, Taxas de Transição", ETAPAS[:-1],  # médio só até a 3ª série
                  [("taxa_promocao", "promocao"), ("taxa_repetencia", "repetencia"),
                   ("taxa_evasao", "evasao"), ("taxa_migracao_eja", "eja")]),
}
REDES = {
    "total": "Total", "publica": "Pública", "publico": "Pública", "privada": "Privada",
    "particular": "Privada", "federal": "Federal", "estadual": "Estadual",
    "municipal": "Municipal",
}
LOCALIZACOES = {"total": "Total", "urbana": "Urbana", "rural": "Rural"}


def montar_fontes():
    """Os nomes e as pastas mudam de um ano para outro no site do INEP."""
    fontes = []
    for ano in ANOS:
        pasta = f"{INDICADORES}/{ano}"
        for recorte in NIVEIS:
            maiusculo = recorte.upper()
            if ano <= 2015:
                tdi = f"distorcao_idade_serie/tdi_{recorte}_{ano}"
                subpasta = "taxas_rendimento" if ano == 2012 else "taxa_rendimento"
                rendimento = f"{subpasta}/tx_rendimento_{recorte}_{ano}"
            else:
                tdi = f"TDI_{ano}_{maiusculo}"
                if ano <= 2017:
                    rendimento = f"TAXA_REND_{ano}_{maiusculo}"
                elif ano == 2018:
                    rendimento = f"TX_REND_{maiusculo}_{ano}"
                else:
                    rendimento = f"tx_rend_{recorte}_{ano}"
            for indicador, arquivo in (("distorcao", tdi), ("rendimento", rendimento)):
                fontes.append({"indicador": indicador, "nivel": NIVEIS[recorte], "ano": ano,
                               "url": f"{pasta}/{arquivo}.zip"})
    for ano in ANOS_TRANSICAO:
        arquivo = f"tx_transicao_municipios_{ano}_{ano + 1}"
        fontes.append({"indicador": "transicao", "nivel": "município", "ano": ano,
                       "url": f"{INDICADORES}/taxa_transicao/{arquivo}.zip"})
    for arquivo, etapa in IDEB_ETAPAS.items():
        for recorte, nivel in NIVEIS.items():
            url = f"{DOWNLOAD}/ideb/resultados/divulgacao_{arquivo}_{recorte}_{IDEB_EDICAO}.zip"
            fontes.append({"indicador": "ideb", "nivel": nivel, "ano": IDEB_EDICAO,
                           "etapa": etapa, "url": url})
    return fontes


def simplificar(texto):
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower().strip()


def traduzir(texto, opcoes, campo):
    try:
        return opcoes[simplificar(texto)]
    except KeyError:
        raise RuntimeError(f"{campo} desconhecida: {texto!r}") from None


def ler_valor(texto):
    """Devolve (valor, símbolo). Sem dado não é zero."""
    if texto == "":
        return "", ""
    if texto in SEM_DADO:
        return "", texto
    try:
        numero = float(texto.replace(",", "."))
    except ValueError:
        raise RuntimeError(f"valor desconhecido: {texto!r}") from None
    # o Excel guarda 33.3 como 33.299999999999997
    return f"{numero:.6f}".rstrip("0").rstrip("."), ""


def ler_etapa(rotulo):
    """Etapa de um rótulo visível, ou None. "Total" depende da posição."""
    t = simplificar(rotulo)
    if "seriado" in t:
        return NAO_SERIADO
    if "iniciais" in t or re.search(r"\b1o? ?ao? 5", t):
        return "Anos iniciais"
    if "finais" in t or re.search(r"\b6o? ?ao? 9", t):
        return "Anos finais"
    if achado := re.search(r"\b([1-4])a? serie", t):
        return f"{achado.group(1)}ª série"
    if achado := re.search(r"\b([1-9])o? ano", t):
        return f"{achado.group(1)}º ano"
    return "Total" if t.startswith("total") else None


def achar_etapas(cabecalho, blocos, por_bloco):
    """Devolve (índice da linha de rótulos, primeira coluna de cada bloco).

    Usa os rótulos visíveis, e não os códigos internos: em 2018 e 2019 os códigos
    do rendimento estão trocados (tap_F04 aparece sobre Anos Finais).
    """
    esperadas = ["Total" if e in ("Ensino fundamental", "Ensino médio") else e
                 for e in por_bloco]
    for indice, linha in enumerate(cabecalho):
        etapas = {c: e for c, texto in linha.items() if (e := ler_etapa(texto))}
        if len(etapas) < len(esperadas):
            continue
        colunas = sorted(etapas)
        contiguas = colunas == list(range(colunas[0], colunas[0] + len(colunas)))
        if not contiguas or [etapas[c] for c in colunas] != esperadas * blocos:
            raise RuntimeError(f"rótulos de etapa fora do esperado: {list(linha.values())}")
        return indice, colunas[:: len(esperadas)]
    raise RuntimeError("linha com os rótulos de etapa não encontrada")


def achar_identificacao(cabecalho, indice, primeira, nivel):
    """Colunas de escola, rede e localização, pelos títulos acima dos rótulos."""
    titulos = {}
    for linha in cabecalho[: indice + 1]:
        if len(linha) >= 5:  # ignora o título da planilha
            for coluna, texto in linha.items():
                if coluna < primeira:
                    titulos[coluna] = f"{titulos.get(coluna, '')} {simplificar(texto)}"
    # até 2015 a dependência administrativa se chamava "Rede"
    titulos = {c: "dependencia" if t.strip() == "rede" else t for c, t in titulos.items()}
    procurados = {"localizacao": ("localiza",), "rede": ("depend",)}
    if nivel == "escola":
        procurados |= {"codigo_escola": ("codigo", "escola"), "escola": ("nome", "escola")}
    achados = {}
    for campo, palavras in procurados.items():
        colunas = [c for c, t in titulos.items() if all(p in t for p in palavras)]
        if len(colunas) != 1:
            raise RuntimeError(f"coluna de {campo} não identificada em {titulos}")
        achados[campo] = colunas[0]
    return achados


def montar_registro(nivel, metrica, texto, **campos):
    valor, simbolo = ler_valor(texto)
    return {
        "codigo_ibge": MUNICIPIO, "bairro": "", "dimensao": "Educação", "metrica": metrica,
        "valor": valor, "unidade": METRICAS[metrica][0], "nivel": nivel,
        "codigo_escola": "", "escola": "", "simbolo": simbolo, **campos,
    }


def interpretar_taxas(fonte, cabecalho, linhas):
    """Distorção (um bloco de etapas), rendimento (três) e transição (quatro)."""
    nome, etapas, blocos = TAXAS[fonte["indicador"]]
    indice, inicios = achar_etapas(cabecalho, len(blocos), etapas)
    for (metrica, trecho), coluna in zip(blocos, inicios):
        titulo = simplificar(" ".join(linha.get(coluna, "") for linha in cabecalho[: indice + 1]))
        if trecho not in titulo:
            raise RuntimeError(f"bloco de {metrica} fora do esperado: {titulo!r}")
    periodo = str(fonte["ano"])
    if fonte["indicador"] == "transicao":
        periodo += f"/{fonte['ano'] + 1}"

    onde = achar_identificacao(cabecalho, indice, inicios[0], fonte["nivel"])
    registros = []
    for linha in linhas:
        if periodo not in [v for c, v in linha.items() if c < inicios[0]]:
            raise RuntimeError(f"a planilha não é do período {periodo}")
        campos = {
            "ano": fonte["ano"], "fonte": f"{nome} {periodo}",
            "rede": traduzir(linha.get(onde["rede"], ""), REDES, "rede"),
            "localizacao": traduzir(linha.get(onde["localizacao"], ""), LOCALIZACOES,
                                    "localização"),
        }
        if fonte["nivel"] == "escola":
            campos |= {c: linha.get(onde[c], "") for c in ("codigo_escola", "escola")}
        for (metrica, _), inicio in zip(blocos, inicios):
            for deslocamento, etapa in enumerate(etapas):
                texto = linha.get(inicio + deslocamento, "")
                registros.append(
                    montar_registro(fonte["nivel"], metrica, texto, etapa=etapa, **campos))
    return registros


# código interno -> (métrica, trecho que o título visível precisa conter)
IDEB_COLUNAS = {
    "VL_NOTA_MATEMATICA": ("saeb_matematica", "saeb"),
    "VL_NOTA_PORTUGUES": ("saeb_portugues", "saeb"),
    "VL_NOTA_MEDIA": ("saeb_nota_media", "saeb"),
    "VL_OBSERVADO": ("ideb", "ideb"),
    "VL_PROJECAO": ("ideb_meta", "meta"),
}


def interpretar_ideb(fonte, cabecalho, linhas):
    """Série histórica do IDEB: um grupo de colunas por edição."""
    indice = next((i for i, linha in enumerate(cabecalho) if "CO_MUNICIPIO" in linha.values()), None)
    if indice is None:
        raise RuntimeError("linha de códigos do IDEB não encontrada")
    codigos = {texto: coluna for coluna, texto in cabecalho[indice].items()}
    grupos = next((linha for linha in cabecalho[:indice]
                   if any("saeb" in simplificar(t) for t in linha.values()) and len(linha) > 5), {})

    colunas = []
    for codigo, coluna in codigos.items():
        achado = re.fullmatch(r"(VL_\w+?)_(20\d\d)", codigo)
        if not achado or achado.group(1) not in IDEB_COLUNAS:
            continue
        metrica, trecho = IDEB_COLUNAS[achado.group(1)]
        # confere com o título visível; os anos podem ter nota colada ("20212")
        titulo = simplificar(grupos[max(c for c in grupos if c <= coluna)])
        visivel = " ".join(linha.get(coluna, "") for linha in cabecalho[:indice])
        ano = achado.group(2)
        if trecho not in titulo or ano not in f"{titulo} {visivel}":
            raise RuntimeError(f"{codigo} não corresponde ao título {titulo!r}")
        colunas.append((coluna, metrica, int(ano)))
    if {m for _, m, _ in colunas} != {m for m, _ in IDEB_COLUNAS.values()}:
        raise RuntimeError("faltam colunas do IDEB na planilha")

    registros = []
    for linha in linhas:
        campos = {
            "fonte": f"INEP, IDEB {IDEB_EDICAO}", "etapa": fonte["etapa"], "localizacao": "Total",
            "rede": traduzir(linha.get(codigos["REDE"], ""), REDES, "rede"),
        }
        if fonte["nivel"] == "escola":
            campos |= {"codigo_escola": linha.get(codigos["ID_ESCOLA"], ""),
                       "escola": linha.get(codigos["NO_ESCOLA"], "")}
        for coluna, metrica, ano in colunas:
            registros.append(
                montar_registro(fonte["nivel"], metrica, linha.get(coluna, ""), ano=ano,
                                **campos))
    return registros


def interpretar(fonte, cabecalho, linhas):
    funcao = interpretar_ideb if fonte["indicador"] == "ideb" else interpretar_taxas
    return funcao(fonte, cabecalho, linhas)


def processar(fonte):
    """Roda em outro processo: baixa e interpreta uma fonte."""
    arquivo = buscar(fonte["url"], abrir_zip, espera=300)
    return interpretar(fonte, *ler_municipio(arquivo, MUNICIPIO))


def ler_anteriores(saida, indicador):
    """Registros e fontes já gravados dos outros indicadores."""
    if not (saida / "indicadores.csv").exists():
        return [], []
    trocadas = ({m for m, _ in IDEB_COLUNAS.values()} if indicador == "ideb"
                else {m for m, _ in TAXAS[indicador][2]})
    with (saida / "indicadores.csv").open(encoding="utf-8-sig", newline="") as arquivo:
        registros = [r | {"ano": int(r["ano"])} for r in csv.DictReader(arquivo)
                     if r["metrica"] not in trocadas]
    resumo = json.loads((saida / "fontes.json").read_text(encoding="utf-8"))
    urls = {f["url"] for f in montar_fontes() if f["indicador"] == indicador}
    arquivos = [{"data_da_consulta": resumo["data_da_consulta"], **a}
                for a in resumo["arquivos"] if a["url"] not in urls]
    return registros, arquivos


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Baixa indicadores educacionais de Guapó (INEP).")
    parser.add_argument("--anos", nargs="+", type=int, choices=ANOS, metavar="ANO",
                        help="só estes anos de rendimento e distorção (2012 a 2025)")
    parser.add_argument("--indicador", choices=["ideb", *TAXAS],
                        help="atualiza só este indicador e mantém os demais")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()
    if args.anos and args.saida.resolve() == SAIDA:
        parser.error("carga de alguns anos apagaria a série completa; escolha outra pasta com --saida")

    fontes = [
        f for f in montar_fontes()
        if (not args.indicador or f["indicador"] == args.indicador)
        and (not args.anos or (f["indicador"] != "ideb" and f["ano"] in args.anos)
             or (f["indicador"] == "ideb" and args.indicador == "ideb"))
    ]
    resultados, falhas = {}, 0
    with ProcessPoolExecutor(PARALELO) as executor:
        tarefas = {executor.submit(processar, f): f for f in fontes}
        for tarefa in as_completed(tarefas):
            fonte = tarefas[tarefa]
            nome = fonte["url"].rsplit("/", 1)[-1]
            try:
                resultados[fonte["url"]] = tarefa.result()
                print(f"{nome}: {len(resultados[fonte['url']])} registros", flush=True)
            except Exception as erro:  # segue para relatar todas as falhas de uma vez
                falhas += 1
                print(f"{nome}: ERRO: {erro}", file=sys.stderr, flush=True)
    if falhas:
        print(f"{falhas} de {len(fontes)} fontes falharam; nada foi gravado.", file=sys.stderr)
        return 1

    hoje = date.today().isoformat()
    registros = [r for f in fontes for r in resultados[f["url"]]]
    arquivos = [{"data_da_consulta": hoje, "url": f["url"],
                 "registros": len(resultados[f["url"]])} for f in fontes]
    if args.indicador and not args.anos:
        anteriores, arquivos_anteriores = ler_anteriores(args.saida, args.indicador)
        registros += anteriores
        arquivos += arquivos_anteriores
    problemas = validar(registros)
    if problemas:
        print("\n".join(problemas[:30]), file=sys.stderr)
        print(f"{len(problemas)} problemas de validação; nada foi gravado.", file=sys.stderr)
        return 1

    registros.sort(key=lambda r: (r["metrica"], r["nivel"], r["codigo_escola"], r["rede"],
                                  r["localizacao"], r["ano"]))
    args.saida.mkdir(parents=True, exist_ok=True)
    gravar_csv(args.saida / "indicadores.csv", COLUNAS,
               [[r[c] for c in COLUNAS] for r in registros])
    resumo = {
        "fonte": "INEP",
        "data_da_consulta": hoje,
        "registros": len(registros),
        "arquivos": sorted(arquivos, key=lambda a: a["url"]),
    }
    (args.saida / "fontes.json").write_text(
        json.dumps(resumo, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(registros)} registros gravados em {args.saida / 'indicadores.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
