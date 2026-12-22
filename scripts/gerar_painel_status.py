"""Gera o painel estático de status, frescor e fallback offline em painel/status_dados.html.

Uso:
    python scripts/gerar_painel_status.py                  # grava painel/status_dados.html
    python scripts/gerar_painel_status.py --saida teste    # grava em outra pasta

Página estática sem recursos externos (CSP default-src 'none'). Não acessa a rede.
"""

import argparse
import base64
import json
import struct
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "painel"
MODELO = Path(__file__).resolve().parent / "modelo_status_dados.html"
MARCA = Path(__file__).resolve().parent / "marca"


def _base64(conteudo):
    return base64.b64encode(conteudo).decode("ascii")


def carregar(raiz=RAIZ):
    """Carrega snapshot offline e verifica disponibilidade das camadas locais."""
    raiz = Path(raiz)
    doc = json.loads((raiz / "dados" / "snapshot_offline.json").read_text(encoding="utf-8"))
    return {
        "municipio": doc["municipio"],
        "codigo_ibge": doc["codigo_ibge"],
        "ultima_extracao": doc["ultima_extracao"],
        "extracao_mais_antiga": doc["extracao_mais_antiga"],
        "fontes": doc["fontes"],
        "total_metricas": doc["resumo_territorial"]["total_metricas"],
        "por_dimensao": doc["resumo_territorial"]["por_dimensao"],
        "camadas_fallback": {
            "json_snapshot": (raiz / "dados" / "snapshot_offline.json").exists(),
            "csv_consolidado": (raiz / "dados" / "metricas_territoriais.csv").exists(),
            "migrations_sql": (raiz / "banco" / "migrations" / "sqlite" / "001_schema_inicial.sql").exists(),
        },
    }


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


def main(argv=None):
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gera o painel de status e resiliência offline.")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de destino")
    args = parser.parse_args(argv)

    html = gerar_html(carregar())
    args.saida.mkdir(parents=True, exist_ok=True)
    destino = args.saida / "status_dados.html"
    tmp = destino.with_suffix(".html.tmp")
    tmp.write_text(html, encoding="utf-8", newline="\n")
    tmp.replace(destino)
    print(f"Painel gravado em {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
