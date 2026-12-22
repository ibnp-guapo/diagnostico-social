"""Gera o painel de evasão e defasagem escolar de Guapó em painel/educacao.html.

Uso:
    python scripts/gerar_painel.py                  # lê dados/educacao/ e grava painel/
    python scripts/gerar_painel.py --saida teste    # grava em outra pasta

A página é um arquivo único, com os dados embutidos e sem nenhum recurso externo.
O desenho fica em modelo_painel.html; aqui ficam a seleção dos dados e a regra das
áreas de atenção. Não acessa a rede. Rode de novo sempre que os dados mudarem.
"""

import argparse
import base64
import csv
import json
import struct
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "dados" / "educacao"
SAIDA = RAIZ / "painel"
MODELO = Path(__file__).resolve().parent / "modelo_painel.html"
MARCA = Path(__file__).resolve().parent / "marca"  # logo e fonte da identidade da IBNP

ETAPAS = ["Anos iniciais", "Anos finais", "Ensino médio"]
ANOS_ESCOLARES = [f"{n}º ano" for n in range(1, 10)] + [f"{n}ª série" for n in range(1, 4)]
REDES = ["Pública", "Municipal", "Estadual"]
METRICAS_ESCOLA = ["ideb", "distorcao_idade_serie", "taxa_abandono", "taxa_aprovacao"]
JANELA = 3  # anos olhados na regra das áreas de atenção

# O INEP publica os nomes em maiúsculas e sem acento.
TRECHOS = {
    "CENTRO DE ENSINO EM PERIODO INTEGRAL": "CEPI",
    "COLEGIO ESTADUAL DA POLICIA MILITAR DE GOIAS": "CEPMG",
    "ESCOLA MUNICIPAL DE TEMPO INTEGRAL": "EMTI",
    "CENTRO MUNICIPAL DE EDUCACAO INFANTIL": "CMEI",
}
SIGLAS = {"CEPI", "CEPMG", "EMTI", "CMEI"}
ACENTOS = {"COLEGIO": "Colégio", "POSSELANDIA": "Posselândia", "JOSE": "José",
           "LIODOSIA": "Liodósia", "VERONICA": "Verônica"}
MINUSCULAS = {"de", "da", "do", "das", "dos", "e", "em"}


def formatar_nome(nome):
    for trecho, sigla in TRECHOS.items():
        nome = nome.replace(trecho, sigla)
    palavras = []
    for palavra in nome.split():
        if palavra in SIGLAS:
            palavras.append(palavra)
        elif palavra.lower() in MINUSCULAS:
            palavras.append(palavra.lower())
        else:
            palavras.append(ACENTOS.get(palavra, palavra.capitalize()))
    return " ".join(palavras)


def ler_valores(registros):
    """{(métrica, código da escola ou rede, etapa): {ano: valor}}, só com dado."""
    valores = {}
    for r in registros:
        if r["valor"] == "" or (r["nivel"] == "município" and r["localizacao"] != "Total"):
            continue
        onde = r["codigo_escola"] or r["rede"]
        serie = valores.setdefault((r["metrica"], onde, r["etapa"]), {})
        serie[int(r["ano"])] = float(r["valor"])
    return valores


def classificar(serie, referencia, ano):
    """Situação da escola no ano: "atenção", "observar" ou None.

    Atenção: acima da taxa da rede pública de Guapó no ano e em pelo menos 2 dos
    últimos 3. Observar: acima no ano, mas sem os 3 anos de dados.
    """
    if ano not in serie or ano not in referencia or serie[ano] <= referencia[ano]:
        return None
    com_dado = [a for a in range(ano - JANELA + 1, ano + 1) if a in serie and a in referencia]
    if len(com_dado) < JANELA:
        return "observar"
    acima = sum(serie[a] > referencia[a] for a in com_dado)
    return "atenção" if acima >= 2 else None


def montar_dados(registros, escolas, bairros, fontes):
    valores = ler_valores(registros)

    def serie(metrica, onde, etapa):
        return valores.get((metrica, onde, etapa), {})

    distorcao = "distorcao_idade_serie"
    anos = sorted({a for (m, _, _), s in valores.items() if m == distorcao for a in s})
    lista = []
    for f in escolas["features"]:
        p = f["properties"]
        codigo = p["codigo_escola"]
        etapas = {}
        for etapa in ETAPAS:
            metricas = {m: serie(m, codigo, etapa) for m in METRICAS_ESCOLA}
            if any(metricas.values()):
                referencia = serie(distorcao, "Pública", etapa)
                situacao = {a: s for a in anos
                            if (s := classificar(metricas[distorcao], referencia, a))}
                etapas[etapa] = {"valores": metricas, "situacao": situacao}
        if etapas:  # creches não têm esses indicadores
            longitude, latitude = f["geometry"]["coordinates"]
            lista.append({"codigo": codigo, "nome": formatar_nome(p["escola"]),
                          "rede": p["dependencia"], "bairro": p["bairro"], "nucleo": p["nucleo"],
                          "ponto": [longitude, latitude], "etapas": etapas})
    lista.sort(key=lambda e: e["nome"])

    nucleos = []
    for nucleo in sorted({e["nucleo"] for e in lista}, reverse=True):
        poligonos = [
            {"nome": f["properties"]["bairro"], "aneis": f["geometry"]["coordinates"]}
            for f in bairros["features"]
            if f["properties"]["nucleo"] == nucleo and f["geometry"]["type"] == "Polygon"
        ]
        nucleos.append({"nome": nucleo, "bairros": poligonos})

    return {
        "anos": anos,
        "etapas": ETAPAS,
        "anosEscolares": ANOS_ESCOLARES,
        "evasao": {e: serie("taxa_evasao", "Pública", e) for e in ETAPAS + ANOS_ESCOLARES},
        "abandono": {e: serie("taxa_abandono", "Pública", e) for e in ETAPAS + ANOS_ESCOLARES},
        "ideb": {e: {r: serie("ideb", r, e) for r in REDES} for e in ETAPAS},
        "meta": {e: {r: serie("ideb_meta", r, e) for r in REDES} for e in ETAPAS},
        "distorcao": {e: {r: serie(distorcao, r, e) for r in REDES} for e in ETAPAS},
        "taxaPublica": {m: {e: serie(m, "Pública", e) for e in ETAPAS} for m in METRICAS_ESCOLA},
        "escolas": lista,
        "nucleos": nucleos,
        "consulta": max(a.get("data_da_consulta", fontes["data_da_consulta"])
                        for a in fontes["arquivos"]),
    }


def _base64(conteudo):
    return base64.b64encode(conteudo).decode("ascii")


def gerar_html(dados, modelo=MODELO):
    # "<" escapado: um texto dos dados nunca fecha a tag <script>
    texto = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html = modelo.read_text(encoding="utf-8")
    logo = (MARCA / "logo-ibnp.png").read_bytes()
    largura, altura = struct.unpack(">II", logo[16:24])  # cabeçalho do PNG
    trocas = {"__LOGO__": _base64(logo), "__LOGO_L__": str(largura), "__LOGO_A__": str(altura),
              "__ICONE__": _base64((MARCA / "icone.png").read_bytes())}
    for peso in (400, 700, 800):
        fonte = MARCA / f"plus-jakarta-sans-latin-{peso}-normal.woff2"
        trocas[f"__FONTE_{peso}__"] = _base64(fonte.read_bytes())
    trocas["__DADOS__"] = texto
    for marcador, conteudo in trocas.items():
        if html.count(marcador) != 1:
            raise RuntimeError(f"o modelo precisa ter um único marcador {marcador}")
        html = html.replace(marcador, conteudo)
    return html


def carregar(pasta=DADOS):
    with (pasta / "indicadores.csv").open(encoding="utf-8-sig", newline="") as arquivo:
        registros = list(csv.DictReader(arquivo))
    jsons = [json.loads((pasta / nome).read_text(encoding="utf-8"))
             for nome in ("escolas.geojson", "bairros.geojson", "fontes.json")]
    return montar_dados(registros, *jsons)


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gera o painel de educação de Guapó.")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args()

    paginas = {
        "educacao.html": gerar_html(carregar()),
        "mapa.html": (DADOS / "mapa_escolas.html").read_text(encoding="utf-8"),
    }
    args.saida.mkdir(parents=True, exist_ok=True)
    for nome, conteudo in paginas.items():
        (args.saida / nome).write_text(conteudo, encoding="utf-8", newline="\n")
    print(f"Painel gravado em {args.saida / 'educacao.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
