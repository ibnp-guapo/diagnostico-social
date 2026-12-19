"""Atualiza a lista pública de OSCs ativas de Guapó pela API Minha Receita.

Uso:
    python scripts/atualizar_oscs.py              # grava a lista para revisão
    python scripts/atualizar_oscs.py --conferir   # só compara, sem gravar

Grava em dados/oscs_guapo/ só entidades ativas e só os campos de COLUNAS. Telefone,
e-mail, endereço e dirigentes ficam de fora por causa da LGPD. Revise os nomes antes
de publicar: a razão social pode conter o nome de uma pessoa.

As mensagens trazem só quantidades, porque os logs do GitHub Actions são públicos.
Saída de --conferir: 0 sem mudanças, 3 com mudanças, 1 em caso de erro.
"""

import argparse
import csv
import json
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

from baixar_pnds import buscar_json, gravar_csv

API = "https://minhareceita.org"
MUNICIPIO = "5209200"  # Guapó - GO
NATUREZAS = {
    "3999": "Associação privada",
    "3220": "Organização religiosa",
    "3069": "Fundação privada",
}
ATIVA = 2
COLUNAS = ["CNPJ", "Razão social", "Natureza jurídica", "Atividade principal", "Bairro"]
PASTA = Path(__file__).resolve().parent.parent / "dados" / "oscs_guapo"
QUEDA_MAXIMA = 0.3  # queda maior que esta indica falha na fonte, não mudança real
MUDOU = 3


def consultar(natureza):
    parametros = {"municipio": MUNICIPIO, "natureza_juridica": natureza}
    registros = []
    while True:
        pagina = buscar_json(f"{API}/?{urlencode(parametros)}")
        registros += pagina["data"]
        if not pagina.get("cursor"):
            break
        parametros["cursor"] = pagina["cursor"]
    if not registros:
        raise RuntimeError(f"a API não devolveu nada para a natureza {natureza}")
    return registros


def montar_lista():
    linhas = {}
    for natureza, nome in NATUREZAS.items():
        for r in consultar(natureza):
            if r["situacao_cadastral"] != ATIVA:
                continue
            c = r["cnpj"]
            cnpj = f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
            campos = [r["razao_social"], nome, r["cnae_fiscal_descricao"], r["bairro"]]
            linhas[cnpj] = [cnpj] + [" ".join((v or "").split()) for v in campos]
    return sorted(linhas.values(), key=lambda linha: (linha[1], linha[0]))


def ler_lista(caminho):
    if not caminho.exists():
        return []
    with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
        return list(csv.reader(arquivo))[1:]


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Atualiza a lista de OSCs ativas de Guapó.")
    parser.add_argument("--conferir", action="store_true", help="só compara, sem gravar")
    parser.add_argument("--aceitar-queda", action="store_true",
                        help="aceita uma redução grande, depois de conferida")
    parser.add_argument("--saida", type=Path, default=PASTA, help="pasta de destino")
    args = parser.parse_args()
    caminho = args.saida / "oscs-ativas.csv"

    try:
        antigas = {linha[0]: linha for linha in ler_lista(caminho)}
        if args.conferir and not antigas:
            raise RuntimeError("ainda não há lista publicada para comparar")
        lista = montar_lista()
        base = buscar_json(f"{API}/updated")["message"]
        if len(lista) < len(antigas) * (1 - QUEDA_MAXIMA) and not args.aceitar_queda:
            raise RuntimeError(
                f"a lista cairia de {len(antigas)} para {len(lista)}; nada foi gravado. "
                "Se a queda for real, use --aceitar-queda"
            )
    except (RuntimeError, KeyError, TypeError) as erro:
        print(f"ERRO: {type(erro).__name__}: {erro}", file=sys.stderr)
        return 1

    novas = {linha[0]: linha for linha in lista}
    entraram = len(novas.keys() - antigas.keys())
    sairam = len(antigas.keys() - novas.keys())
    alteradas = sum(novas[c] != antigas[c] for c in novas.keys() & antigas.keys())
    print(f"Entidades ativas: {len(lista)} (base da Receita: {base})")
    print(f"Entraram: {entraram}. Saíram: {sairam}. Alteradas: {alteradas}.")

    if args.conferir:
        return MUDOU if entraram or sairam or alteradas else 0

    args.saida.mkdir(parents=True, exist_ok=True)
    gravar_csv(caminho, COLUNAS, lista)
    fonte = {
        "fonte": "Receita Federal (CNPJ), via Minha Receita",
        "url": API,
        "base_da_receita": base,
        "data_da_consulta": date.today().isoformat(),
        "entidades_ativas": len(lista),
    }
    (args.saida / "fonte.json").write_text(
        json.dumps(fonte, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Lista gravada em {caminho}. Revise os nomes antes de publicar.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
