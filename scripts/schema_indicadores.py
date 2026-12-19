"""Schema comum dos indicadores territoriais, uma linha por valor.

Serve a todos os monitores. Cada registro é um dicionário com as chaves de COLUNAS;
"valor" e "símbolo" são textos. Sem dado: valor vazio e o símbolo original da fonte
("--", "-", "ND", "***"), que nunca equivale a zero.
"""

import re

MUNICIPIO = "5209200"  # Guapó - GO
COLUNAS = [
    "codigo_ibge", "bairro", "ano", "dimensao", "metrica", "valor", "unidade", "fonte",
    "nivel", "codigo_escola", "escola", "rede", "localizacao", "etapa", "simbolo",
]
CHAVE = ["codigo_ibge", "bairro", "ano", "metrica", "nivel", "codigo_escola", "rede",
         "localizacao", "etapa"]
# métrica -> (unidade, mínimo, máximo)
METRICAS = {
    "ideb": ("índice de 0 a 10", 0, 10),
    "ideb_meta": ("índice de 0 a 10", 0, 10),
    "saeb_matematica": ("pontos na escala Saeb", 0, 500),
    "saeb_portugues": ("pontos na escala Saeb", 0, 500),
    "saeb_nota_media": ("nota padronizada de 0 a 10", 0, 10),
    "taxa_aprovacao": ("%", 0, 100),
    "taxa_reprovacao": ("%", 0, 100),
    "taxa_abandono": ("%", 0, 100),
    "distorcao_idade_serie": ("%", 0, 100),
    # o ano é o de partida: 2021 é a passagem de 2021 para 2022
    "taxa_promocao": ("%", 0, 100),
    "taxa_repetencia": ("%", 0, 100),
    "taxa_evasao": ("%", 0, 100),
    "taxa_migracao_eja": ("%", 0, 100),
}
NIVEIS = {"município", "escola"}
REDES = {"Total", "Pública", "Privada", "Federal", "Estadual", "Municipal"}
LOCALIZACOES = {"Total", "Urbana", "Rural"}
# grupos de taxas que, juntas, somam 100
SOMAM_100 = {
    "rendimento": ("taxa_aprovacao", "taxa_reprovacao", "taxa_abandono"),
    "transição": ("taxa_promocao", "taxa_repetencia", "taxa_evasao", "taxa_migracao_eja"),
}
TOLERANCIA = 0.2001  # até quatro taxas arredondadas em uma casa decimal


def validar(registros):
    """Devolve a lista de problemas encontrados; vazia quando está tudo certo."""
    problemas, vistos, somas = [], set(), {}
    for r in registros:
        chave = tuple(r.get(c, "") for c in CHAVE)
        onde = " / ".join(str(v) for v in chave if v)

        def problema(texto):
            problemas.append(f"{onde}: {texto}")

        if set(r) != set(COLUNAS):
            problema("colunas fora do schema")
            continue
        if chave in vistos:
            problema("registro duplicado")
        vistos.add(chave)

        if r["codigo_ibge"] != MUNICIPIO:
            problema(f"município inesperado {r['codigo_ibge']}")
        if not re.fullmatch(r"20\d\d", str(r["ano"])):
            problema(f"ano inválido {r['ano']}")
        for campo in ("dimensao", "fonte", "etapa"):
            if not r[campo]:
                problema(f"{campo} vazio")
        for campo, aceitos in (("nivel", NIVEIS), ("rede", REDES), ("localizacao", LOCALIZACOES)):
            if r[campo] not in aceitos:
                problema(f"{campo} inesperado {r[campo]!r}")
        if r["nivel"] == "escola":
            if not re.fullmatch(MUNICIPIO[:2] + r"\d{6}", r["codigo_escola"]) or not r["escola"]:
                problema("escola sem código ou nome válido")
        elif r["codigo_escola"] or r["escola"]:
            problema("escola preenchida em registro municipal")

        if r["metrica"] not in METRICAS:
            problema("métrica desconhecida")
            continue
        unidade, minimo, maximo = METRICAS[r["metrica"]]
        if r["unidade"] != unidade:
            problema(f"unidade inesperada {r['unidade']!r}")
        if r["valor"] == "":
            continue
        if r["simbolo"]:
            problema("tem valor e símbolo ao mesmo tempo")
        try:
            valor = float(r["valor"])
        except ValueError:
            problema(f"valor não numérico {r['valor']!r}")
            continue
        if not minimo <= valor <= maximo:
            problema(f"valor {valor} fora de {minimo} a {maximo}")
        for nome, metricas in SOMAM_100.items():
            if r["metrica"] in metricas:
                grupo = (nome, *(r[c] for c in CHAVE if c != "metrica"))
                somas.setdefault(grupo, {})[r["metrica"]] = valor

    for grupo, taxas in somas.items():
        completo = len(taxas) == len(SOMAM_100[grupo[0]])
        if completo and abs(sum(taxas.values()) - 100) > TOLERANCIA:
            onde = " / ".join(str(v) for v in grupo if v)
            problemas.append(f"{onde}: soma {sum(taxas.values()):.1f}, não 100")
    return problemas
