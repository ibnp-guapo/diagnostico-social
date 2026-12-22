"""Gera o painel do terceiro setor e iniciativas culturais em painel/terceiro_setor.html.

Uso:
    python scripts/gerar_painel_terceiro_setor.py                  # lê dados locais e grava painel/terceiro_setor.html
    python scripts/gerar_painel_terceiro_setor.py --saida teste    # grava em outra pasta

A página é um arquivo único, com os dados embutidos e sem nenhum recurso externo,
na mesma identidade visual do painel de educação (painel/educacao.html). Não acessa a rede.
"""

import argparse
import base64
import csv
import json
import struct
import sys
from pathlib import Path

from baixar_pnds import gravar_csv
from curadoria_terceiro_setor import (
    classificar_eixo_osc,
    padronizar_bairro_osc,
    revisar_nome_osc,
)
from schema_terceiro_setor import (
    CATEGORIAS_INICIATIVA,
    COLUNAS_INICIATIVAS,
    COLUNAS_OSCS_PADRONIZADAS,
    MUNICIPIO,
    PUBLICOS_ALVO,
    ROTULOS_CATEGORIA_INICIATIVA,
    ROTULOS_PUBLICO_ALVO,
    validar_iniciativas,
    validar_oscs_padronizadas,
)

RAIZ = Path(__file__).resolve().parent.parent
PASTA_OSCS = RAIZ / "dados" / "oscs_guapo"
PASTA_EDUCACAO = RAIZ / "dados" / "educacao"
PASTA_CULTURA = RAIZ / "dados" / "cultura"
SAIDA = RAIZ / "painel"
MODELO = Path(__file__).resolve().parent / "modelo_terceiro_setor.html"
MARCA = Path(__file__).resolve().parent / "marca"


def _base64(conteudo):
    return base64.b64encode(conteudo).decode("ascii")


def montar_dados(oscs_csv, fonte_osc, bairros_geo, iniciativas_doc):
    """Processa OSCs, padroniza bairros com bairros.geojson, valida LGPD e calcula sinergias/lacunas."""
    bairros_por_nome = {
        f["properties"]["bairro"]: f["properties"]
        for f in bairros_geo["features"]
    }
    bairros_validos = set(bairros_por_nome)

    oscs = []
    for linha in oscs_csv:
        cnpj = (linha.get("CNPJ") or "").strip()
        razao = (linha.get("Razão social") or "").strip()
        natureza = (linha.get("Natureza jurídica") or "").strip()
        atividade = (linha.get("Atividade principal") or "").strip()
        bairro_cadastro = (linha.get("Bairro") or "").strip()

        nome_publico, revisao_lgpd = revisar_nome_osc(cnpj, razao)
        bairro, nucleo = padronizar_bairro_osc(bairro_cadastro)
        if bairro not in bairros_validos:
            raise RuntimeError(
                f"{cnpj}: bairro padronizado {bairro!r} não existe em dados/educacao/bairros.geojson"
            )
        eixo = classificar_eixo_osc(nome_publico, natureza, atividade)
        oscs.append({
            "cnpj": cnpj,
            "nome": nome_publico,
            "natureza": natureza,
            "atividade": atividade,
            "eixo": eixo,
            "bairro": bairro,
            "nucleo": nucleo,
            "bairro_cadastro": bairro_cadastro,
            "revisao_lgpd": revisao_lgpd,
        })
    oscs.sort(key=lambda o: (o["nome"], o["cnpj"]))

    cnpjs_ativos = {o["cnpj"] for o in oscs}
    problemas_ini = validar_iniciativas(iniciativas_doc, bairros_validos, cnpjs_ativos)
    if problemas_ini:
        raise RuntimeError("iniciativas.json inválido: " + "; ".join(problemas_ini[:10]))

    iniciativas = []
    for item in iniciativas_doc.get("iniciativas", []):
        props_b = bairros_por_nome[item["bairro"]]
        iniciativas.append({
            **item,
            "nucleo": props_b["nucleo"],
        })
    iniciativas.sort(key=lambda i: (i["nome"], i["id_iniciativa"]))

    # Polígonos urbanos por núcleo (mesmo padrão de painel/educacao.html)
    nucleos = []
    for nome_nucleo in ("Sede de Guapó", "Posselândia"):
        poligonos = [
            {
                "nome": f["properties"]["bairro"],
                "enderecos": f["properties"].get("total_enderecos_cnefe", 0),
                "aneis": f["geometry"]["coordinates"],
            }
            for f in bairros_geo["features"]
            if f["properties"]["nucleo"] == nome_nucleo and f["geometry"]["type"] == "Polygon"
        ]
        if poligonos:
            nucleos.append({"nome": nome_nucleo, "bairros": poligonos})

    # Cálculo de sinergias e lacunas
    bairros_com_osc = {o["bairro"] for o in oscs}
    bairros_com_ini = {i["bairro"] for i in iniciativas}
    bairros_sem_cobertura = sorted(
        [
            {
                "bairro": props["bairro"],
                "nucleo": props["nucleo"],
                "enderecos": props.get("total_enderecos_cnefe", 0),
            }
            for props in bairros_por_nome.values()
            if props["nucleo"] != "Zona Rural"
            and props["bairro"] not in bairros_com_osc
            and props["bairro"] not in bairros_com_ini
        ],
        key=lambda x: (-x["enderecos"], x["bairro"]),
    )

    publicos_cobertos = {p for i in iniciativas for p in i["publico_alvo"]}
    publicos_sem_iniciativa = [p for p in PUBLICOS_ALVO if p not in publicos_cobertos]

    eixos_parceria = (
        "Esporte e lazer",
        "Cultura e arte",
        "Assistência, direitos sociais e melhor idade",
        "Infância, educação e conselhos escolares",
        "Organizações religiosas",
    )
    sinergias = []
    for eixo in eixos_parceria:
        grupo = [o for o in oscs if o["eixo"] == eixo]
        if grupo:
            sinergias.append({
                "eixo": eixo,
                "total": len(grupo),
                "exemplos": [
                    {"nome": o["nome"], "bairro": o["bairro"], "cnpj": o["cnpj"]}
                    for o in grupo[:5]
                ],
            })

    return {
        "municipio": "Guapó - GO",
        "codigo_ibge": MUNICIPIO,
        "consulta_receita": fonte_osc.get("data_da_consulta", ""),
        "base_receita": fonte_osc.get("base_da_receita", ""),
        "bairros": sorted(bairros_validos),
        "publicos": [{"id": p, "rotulo": ROTULOS_PUBLICO_ALVO[p]} for p in PUBLICOS_ALVO],
        "categorias": [
            {"id": c, "rotulo": ROTULOS_CATEGORIA_INICIATIVA[c]}
            for c in sorted(CATEGORIAS_INICIATIVA)
        ],
        "oscs": oscs,
        "iniciativas": iniciativas,
        "nucleos": nucleos,
        "sinergias": sinergias,
        "lacunas": {
            "bairros_sem_cobertura": bairros_sem_cobertura,
            "publicos_sem_iniciativa": publicos_sem_iniciativa,
        },
    }


def oscs_para_registros_csv(oscs):
    return [
        {
            "cnpj": o["cnpj"],
            "nome_publico": o["nome"],
            "natureza_juridica": o["natureza"],
            "atividade_principal": o["atividade"],
            "eixo_atuacao": o["eixo"],
            "bairro": o["bairro"],
            "nucleo": o["nucleo"],
            "bairro_cadastro": o["bairro_cadastro"],
            "revisao_lgpd": o["revisao_lgpd"],
        }
        for o in oscs
    ]


def iniciativas_para_linhas_csv(iniciativas):
    linhas = []
    for i in iniciativas:
        reg = {
            "id_iniciativa": i["id_iniciativa"],
            "nome": i["nome"],
            "categoria": i["categoria"],
            "descricao": i["descricao"],
            "bairro": i["bairro"],
            "nucleo": i["nucleo"],
            "publico_alvo": " | ".join(i["publico_alvo"]),
            "periodicidade": i["periodicidade"],
            "status": i["status"],
            "potencial_parceria": i["potencial_parceria"],
            "cnpj_osc": i["cnpj_osc"],
            "data_registro": i["data_registro"],
        }
        linhas.append([reg[c] for c in COLUNAS_INICIATIVAS])
    return linhas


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


def carregar(pasta_oscs=PASTA_OSCS, pasta_educacao=PASTA_EDUCACAO, pasta_cultura=PASTA_CULTURA):
    with (pasta_oscs / "oscs-ativas.csv").open(encoding="utf-8-sig", newline="") as f:
        oscs_csv = list(csv.DictReader(f))
    fonte_osc = json.loads((pasta_oscs / "fonte.json").read_text(encoding="utf-8"))
    bairros_geo = json.loads((pasta_educacao / "bairros.geojson").read_text(encoding="utf-8"))
    arq_ini = pasta_cultura / "iniciativas.json"
    if arq_ini.exists():
        iniciativas_doc = json.loads(arq_ini.read_text(encoding="utf-8"))
    else:
        iniciativas_doc = {"versao_schema": 1, "codigo_ibge": MUNICIPIO, "iniciativas": []}
    return montar_dados(oscs_csv, fonte_osc, bairros_geo, iniciativas_doc)


def _gravar_texto(caminho, conteudo):
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_text(conteudo, encoding="utf-8", newline="\n")
    temporario.replace(caminho)


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Gera o painel do terceiro setor e iniciativas culturais de Guapó."
    )
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de saída do HTML")
    args = parser.parse_args()

    dados = carregar()
    bairros_validos = set(dados["bairros"])
    registros_oscs = oscs_para_registros_csv(dados["oscs"])
    problemas = validar_oscs_padronizadas(registros_oscs, bairros_validos)
    if problemas:
        print("\n".join(problemas[:30]), file=sys.stderr)
        return 1

    html = gerar_html(dados)

    args.saida.mkdir(parents=True, exist_ok=True)
    _gravar_texto(args.saida / "terceiro_setor.html", html)

    if args.saida.resolve() == SAIDA.resolve():
        gravar_csv(
            PASTA_OSCS / "oscs-padronizadas.csv",
            COLUNAS_OSCS_PADRONIZADAS,
            [[r[c] for c in COLUNAS_OSCS_PADRONIZADAS] for r in registros_oscs],
        )
        PASTA_CULTURA.mkdir(parents=True, exist_ok=True)
        gravar_csv(
            PASTA_CULTURA / "iniciativas.csv",
            COLUNAS_INICIATIVAS,
            iniciativas_para_linhas_csv(dados["iniciativas"]),
        )

    print(
        f"Painel gravado em {args.saida / 'terceiro_setor.html'} "
        f"({len(dados['oscs'])} OSCs e {len(dados['iniciativas'])} iniciativas)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
