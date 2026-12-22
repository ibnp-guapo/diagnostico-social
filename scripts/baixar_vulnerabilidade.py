"""Estima renda, alfabetização e esgoto por bairro de Guapó com o Censo 2022.

Uso:
    python scripts/baixar_vulnerabilidade.py                  # grava em dados/vulnerabilidade/
    python scripts/baixar_vulnerabilidade.py --saida teste    # grava em outra pasta

O Censo publica esses números por setor censitário, e o CNEFE traz o setor de cada residência.
Os números de cada setor são divididos por igual entre as residências dele e somados por
bairro. São cerca de 240 MB lidos em memória; nenhum endereço é gravado.
"""

import argparse
import io
import json
import sys
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from baixar_escolas import URL_CNEFE_GUAPO, baixar_cnefe_2022
from baixar_juventude import MUNICIPIO, RESIDENCIAS, achar_setor
from baixar_pnds import buscar, gravar_csv
from curadoria_escolas import normalizar_bairro

DADOS = Path(__file__).resolve().parent.parent / "dados"
SAIDA = DADOS / "vulnerabilidade"
CENSO = "https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/"
SETORES = CENSO + "Agregados_por_Setores_Censitarios/Agregados_por_Setor_csv/Agregados_por_setores_"
SABE_LER, NAO_SABE_LER = "V00900", "V00901"  # pessoas de 15 anos ou mais
ESGOTO = [f"V{n:05d}" for n in range(309, 317)]  # casas por destino do esgoto
ESGOTO_INADEQUADO = ESGOTO[3:]  # fossa rudimentar, vala, rio, outra forma e sem banheiro
RESPONSAVEIS, MORADORES, RENDA_MEDIA, RENDA_MEDIANA = "V06001", "V06002", "V06004", "V06006"
ARQUIVOS = [
    ("alfabetização", SETORES + "alfabetizacao_BR.zip", [SABE_LER, NAO_SABE_LER]),
    ("esgoto", SETORES + "caracteristicas_domicilio2_BR_20250417.zip", ESGOTO),
    ("renda do responsável", CENSO + "Agregados_por_Setores_Censitarios_Rendimento_do_Responsavel/"
     "Agregados_por_setores_renda_responsavel_BR_20260508_csv.zip",
     [RESPONSAVEIS, MORADORES, RENDA_MEDIA, RENDA_MEDIANA]),
]
COLUNAS = [
    "codigo_ibge", "nucleo", "bairro", "residencias", "moradores", "pct_nao_alfabetizados",
    "renda_mediana_responsavel", "renda_media_responsavel", "pct_esgoto_inadequado",
    "parcela_propria",
]


def ler_setores(corpo, variaveis):
    """{setor: {variável: número}} de Guapó; None quando o IBGE oculta o número ("X")."""
    with zipfile.ZipFile(io.BytesIO(corpo)) as pasta:
        nome = next(n for n in pasta.namelist() if n.lower().endswith(".csv"))
        with pasta.open(nome) as arquivo:
            def separar(bruta):
                return [c.strip('"') for c in bruta.decode("latin-1").strip().split(";")]

            cabecalho = separar(next(arquivo))
            posicoes = {v: cabecalho.index(v) for v in variaveis}
            inicio = MUNICIPIO.encode()
            linhas = (separar(b) for b in arquivo if b.lstrip(b'"').startswith(inicio))
            return {
                linha[0][:15]: {
                    v: None if linha[p] == "X" else float(linha[p].replace(",", "."))
                    for v, p in posicoes.items()
                }
                for linha in linhas
            }


def resumir_setor(valores):
    """Parcelas que podem ser somadas entre setores; número oculto conta como zero."""
    v = {chave: valor or 0 for chave, valor in valores.items()}
    return {
        "moradores": v[MORADORES],
        "nao_leem": v[NAO_SABE_LER],
        "com_15_ou_mais": v[SABE_LER] + v[NAO_SABE_LER],
        "casas": sum(v[c] for c in ESGOTO),
        "esgoto_ruim": sum(v[c] for c in ESGOTO_INADEQUADO),
        "responsaveis": v[RESPONSAVEIS],
        "soma_mediana": v[RENDA_MEDIANA] * v[RESPONSAVEIS],
        "soma_media": v[RENDA_MEDIA] * v[RESPONSAVEIS],
    }


def situar_residencias(enderecos):
    """[(setor, (bairro, núcleo))], uma por residência."""
    lista = []
    for r in enderecos:
        if r["COD_ESPECIE"] in RESIDENCIAS:
            lon, lat = float(r["LONGITUDE"]), float(r["LATITUDE"])
            lista.append((achar_setor(r["COD_SETOR"], lon, lat),
                          normalizar_bairro(r["DSC_LOCALIDADE"], lat, lon)))
    return lista


def somar_por_bairro(residencias, setores):
    """{(bairro, núcleo): somas}. "propria" soma a parte do setor que é do próprio bairro."""
    por_setor = Counter(setor for setor, _ in residencias)
    diferentes = set(por_setor) ^ set(setores)
    if diferentes:
        raise RuntimeError(f"setores sem par entre o Censo e o CNEFE: {sorted(diferentes)}")
    bairros = {}
    for (setor, bairro), quantas in Counter(residencias).items():
        parte = quantas / por_setor[setor]
        soma = bairros.setdefault(bairro, Counter())
        soma.update({chave: valor * parte for chave, valor in setores[setor].items()})
        soma.update({"residencias": quantas, "propria": quantas * parte})
    return bairros


def montar_linhas(bairros):
    linhas = []
    for (bairro, nucleo), s in sorted(bairros.items(), key=lambda item: item[0][::-1]):
        linhas.append([
            MUNICIPIO, nucleo, bairro, s["residencias"], round(s["moradores"], 1),
            round(100 * s["nao_leem"] / s["com_15_ou_mais"], 2),
            round(s["soma_mediana"] / s["responsaveis"], 2),
            round(s["soma_media"] / s["responsaveis"], 2),
            round(100 * s["esgoto_ruim"] / s["casas"], 2),
            round(s["propria"] / s["residencias"], 3),
        ])
    return linhas


def conferir(bairros, resumo):
    """Diferenças acima de 1% entre a soma dos bairros e os totais do município."""
    total = Counter()
    for soma in bairros.values():
        total.update(soma)
    casos = [
        ("moradores", total["moradores"], resumo["renda"]["universo_moradores"]),
        ("esgoto inadequado (%)", 100 * total["esgoto_ruim"] / total["casas"],
         resumo["vulnerabilidade"]["pct_domicilios_esgotamento_inadequado"]),
    ]
    return [f"{nome}: {achado:.1f} aqui, {oficial:.1f} no município"
            for nome, achado, oficial in casos if abs(achado - oficial) > oficial / 100]


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Renda, alfabetização e esgoto por bairro.")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()

    with ThreadPoolExecutor(4) as grupo:
        partes = [grupo.submit(buscar, url, lambda corpo, v=variaveis: ler_setores(corpo, v), 180)
                  for _, url, variaveis in ARQUIVOS]
        enderecos = grupo.submit(baixar_cnefe_2022)
        partes = [p.result() for p in partes]
        residencias = situar_residencias(enderecos.result()[0])
    if len({frozenset(p) for p in partes}) != 1:
        raise RuntimeError("os arquivos do Censo não trazem os mesmos setores")
    brutos = {setor: {k: v for p in partes for k, v in p[setor].items()} for setor in partes[0]}
    bairros = somar_por_bairro(residencias, {s: resumir_setor(v) for s, v in brutos.items()})
    resumo = json.loads((DADOS / "ibge" / "demografia_resumo.json").read_text(encoding="utf-8"))
    diferencas = conferir(bairros, resumo)
    if diferencas:
        print("Nada foi gravado. Não bate: " + "; ".join(diferencas), file=sys.stderr)
        return 1

    args.saida.mkdir(parents=True, exist_ok=True)
    gravar_csv(args.saida / "bairros.csv", COLUNAS, montar_linhas(bairros))
    fontes = {
        "data_da_consulta": date.today().isoformat(),
        "setores": len(brutos),
        "valores_ocultos_contados_como_zero": sum(
            valor is None for v in brutos.values() for valor in v.values()),
        "fontes": [
            *({"nome": f"IBGE, Censo 2022: {nome} por setor censitário", "url": url}
              for nome, url, _ in ARQUIVOS),
            {"nome": "IBGE, CNEFE 2022 (Guapó)", "url": URL_CNEFE_GUAPO},
        ],
    }
    (args.saida / "fontes.json").write_text(
        json.dumps(fontes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(bairros)} bairros e {len(brutos)} setores gravados em {args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
