"""Lê, só com a biblioteca padrão, as planilhas .xlsx nacionais do INEP.

As planilhas têm mais de 100 mil linhas. Aqui ficam só o cabeçalho e as linhas
do município pedido, cada uma como {número da coluna: texto}.
"""

import io
import re
import zipfile
from xml.etree.ElementTree import iterparse

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
CABECALHO = 12  # linhas do topo guardadas para achar os rótulos
IDENTIFICACAO = 8  # o código do município está sempre nas primeiras células


def abrir_zip(corpo):
    """Abre o zip do INEP; ValueError (que faz repetir o download) se veio truncado."""
    try:
        return zipfile.ZipFile(io.BytesIO(corpo))
    except zipfile.BadZipFile as erro:
        raise ValueError("zip inválido ou incompleto") from erro


def numero_coluna(referencia):
    numero = 0
    for letra in re.match(r"[A-Z]+", referencia).group():
        numero = numero * 26 + ord(letra) - ord("A") + 1
    return numero


def _textos(pasta):
    if "xl/sharedStrings.xml" not in pasta.namelist():
        return []
    textos = []
    with pasta.open("xl/sharedStrings.xml") as arquivo:
        for _, elemento in iterparse(arquivo):
            if elemento.tag == NS + "si":
                textos.append("".join(t.text or "" for t in elemento.iter(NS + "t")))
                elemento.clear()
    return textos


def _valor(celula, textos):
    if celula.get("t") == "inlineStr":
        return "".join(t.text or "" for t in celula.iter(NS + "t"))
    valor = celula.find(NS + "v")
    if valor is None or valor.text is None:
        return ""
    return textos[int(valor.text)] if celula.get("t") == "s" else valor.text


def _ler_aba(pasta, aba, textos, municipio):
    cabecalho, linhas = [], []
    with pasta.open(aba) as arquivo:
        posicao = 0
        for _, elemento in iterparse(arquivo):
            if elemento.tag != NS + "row":
                continue
            posicao += 1
            celulas = elemento.findall(NS + "c")
            inicio = [_valor(c, textos).strip() for c in celulas[:IDENTIFICACAO]]
            do_municipio = municipio in inicio
            if do_municipio or posicao <= CABECALHO:
                linha = {}
                for celula in celulas:
                    texto = " ".join(_valor(celula, textos).split())
                    if texto:
                        linha[numero_coluna(celula.get("r"))] = texto
                (linhas if do_municipio else cabecalho).append(linha)
            elemento.clear()
    return cabecalho, linhas


def ler_municipio(arquivo_zip, municipio):
    """Devolve (cabeçalho, linhas do município) da primeira aba que o contém."""
    planilhas = [
        n for n in arquivo_zip.namelist()
        if n.lower().endswith(".xlsx") and not n.split("/")[-1].startswith("~$")
    ]
    if len(planilhas) != 1:
        raise RuntimeError(f"esperava uma planilha .xlsx no zip, achei {len(planilhas)}")
    pasta = zipfile.ZipFile(io.BytesIO(arquivo_zip.read(planilhas[0])))
    textos = _textos(pasta)
    abas = [n for n in pasta.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)]
    for aba in sorted(abas, key=lambda n: int(re.search(r"\d+", n).group())):
        cabecalho, linhas = _ler_aba(pasta, aba, textos, municipio)
        if linhas:
            return cabecalho, linhas
    raise RuntimeError(f"a planilha não tem linhas do município {municipio}")
