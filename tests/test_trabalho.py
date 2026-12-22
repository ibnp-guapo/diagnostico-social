"""Testes do painel do trabalho. Não acessam a rede."""

import csv
import json
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import baixar_trabalho as trab  # noqa: E402
import gerar_painel_trabalho as painel  # noqa: E402
from curadoria_trabalho import FORMACAO  # noqa: E402

ANTES, AGORA = "2024-11 a 2025-10", "2025-11 a 2026-10"
BLOCOS = {"2025-10": ANTES, "2025-11": AGORA}
REGIAO = {"520920", "520870"}


def movimento(**campos):
    return {"municipio": "520920", "competenciamov": "202511", "saldomovimentacao": "1",
            "salario": "2000,00", "cbo2002ocupacao": "521110", "tipomovimentacao": "97",
            "secao": "G", "graudeinstrucao": "7", **campos}


def somar(*movimentos):
    total = trab.novo_total()
    for origem, linha in movimentos:
        trab.somar_movimento(total, linha, origem, BLOCOS, REGIAO)
    return total


def linha(bloco, cbo, admissoes=1000, desligamentos=900, pedidos=450, salario="2000.00"):
    return {"bloco": bloco, "codigo_cbo": cbo, "ocupacao": "X", "admissoes": str(admissoes),
            "desligamentos": str(desligamentos), "pedidos_demissao": str(pedidos),
            "salario_mediano_admissao": salario, "admissoes_guapo": "3"}


class Coleta(unittest.TestCase):
    def test_blocos_de_doze_meses(self):
        meses = [f"{ano}-{mes:02d}" for ano in (2024, 2025, 2026) for mes in range(1, 13)][:34]
        blocos = trab.dividir_em_blocos(meses)
        self.assertEqual(len(blocos), 24)
        self.assertEqual(Counter(blocos.values()), {ANTES: 12, AGORA: 12})
        with self.assertRaises(RuntimeError):
            trab.dividir_em_blocos(meses[:23])

    def test_registro_excluido_desfaz_o_original(self):
        total = somar(("MOV", movimento()), ("FOR", movimento(salario="3000,00")),
                      ("EXC", movimento()))
        self.assertEqual(total["ocupacoes"][AGORA, "521110"]["admissoes"], 1)
        self.assertEqual(trab.mediana(total["salarios"][AGORA, "521110"]), 3000)
        escolaridade = total["escolaridade"][AGORA, "Comércio", "7", "Médio completo"]
        self.assertEqual(escolaridade["salarios"], 3000)

    def test_so_o_pedido_de_demissao_conta_como_pedido(self):
        total = somar(*(("MOV", movimento(saldomovimentacao="-1", tipomovimentacao=tipo))
                        for tipo in ("40", "31", "43")))
        soma = total["ocupacoes"][AGORA, "521110"]
        self.assertEqual((soma["desligamentos"], soma["pedidos"]), (3, 1))

    def test_regiao_e_guapo_nao_se_misturam(self):
        total = somar(("MOV", movimento()), ("MOV", movimento(municipio="520870")),
                      ("MOV", movimento(municipio="355030")),  # fora da região
                      ("MOV", movimento(competenciamov="202401")))  # fora do período
        soma = total["ocupacoes"][AGORA, "total"]
        self.assertEqual((soma["admissoes"], soma["guapo"]), (2, 1))
        self.assertEqual(total["mensal"]["2025-11", "Comércio"]["admissoes"], 1)

    def test_juntar_preserva_subtracoes(self):
        """Um arquivo só com exclusões precisa abater do total dos outros."""
        total = trab.juntar([somar(("MOV", movimento()), ("MOV", movimento())),
                             somar(("EXC", movimento()))])
        self.assertEqual(total["ocupacoes"][AGORA, "total"]["admissoes"], 1)

    def test_mediana(self):
        self.assertEqual(trab.mediana(Counter({10: 1, 20: 1, 90: 1})), 20)
        self.assertEqual(trab.mediana(Counter({10: 2, 20: 2, 5: 0})), 15)
        self.assertIsNone(trab.mediana(Counter({10: 0})))

    def test_acusa_diferenca_com_a_serie_publicada(self):
        serie = [{"competencia": "2025-11", "grande_setor": "Comércio", "admissoes": "1",
                  "desligamentos": "0"}]
        mensal = somar(("MOV", movimento()))["mensal"]
        self.assertEqual(trab.conferir_com_a_serie(mensal, serie, BLOCOS), [])
        serie[0]["admissoes"] = "2"
        self.assertEqual(len(trab.conferir_com_a_serie(mensal, serie, BLOCOS)), 1)


class Regra(unittest.TestCase):
    def test_limites(self):
        casos = [((500, 3), "forte"), ((499, 3), None), ((500, 2), "observar"), ((9999, 1), None)]
        for entrada, esperado in casos:
            with self.subTest(entrada):
                self.assertEqual(painel.situar(*entrada), esperado)

    def test_sinais_comparam_com_a_media(self):
        media = painel.medir(linha(AGORA, "total", salario="2100.00"), linha(ANTES, "total"))
        self.assertEqual((media["pedidos"], media["saldo"]), (50, 100))
        self.assertEqual(painel.sinais(media, media), [False, False, True])  # igual não passa
        melhor = painel.medir(linha(AGORA, "1", pedidos=451, salario="2101.00"), linha(ANTES, "1"))
        self.assertEqual(painel.sinais(melhor, media), [True, True, True])
        sem_passado = painel.medir(linha(AGORA, "1", desligamentos=1000), None)
        self.assertEqual(painel.sinais(sem_passado, media), [False, False, False])

    def test_profissao_nova_precisa_de_classificacao(self):
        linhas = [linha(b, c, pedidos=p, salario=s) for b, c, p, s in (
            (ANTES, "total", 1, "2000"), (AGORA, "total", 1, "2000"),
            (ANTES, "000000", 9, "2000"), (AGORA, "000000", 9, "2500"))]
        with self.assertRaisesRegex(RuntimeError, "curadoria_trabalho"):
            painel.montar_ocupacoes(linhas)


class Publicado(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (RAIZ / "painel" / "trabalho.html").read_text(encoding="utf-8")
        cls.dados = json.loads(re.search(r'id="dados">(.*?)</script>', cls.html, re.S).group(1))

    def ler(self, nome):
        with (painel.DADOS / nome).open(encoding="utf-8-sig", newline="") as arquivo:
            return list(csv.DictReader(arquivo))

    def test_em_dia_com_os_dados(self):
        """Se falhar, rode: python scripts/gerar_painel_trabalho.py"""
        self.assertEqual(self.html, painel.gerar_html(painel.carregar(), painel.MODELO))

    def test_sem_recursos_externos(self):
        self.assertIn("default-src 'none'", self.html)
        self.assertEqual(re.findall(r'src="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r'<link[^>]+href="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r"@import|url\((?!data:)|fetch\(", self.html), [])

    def test_contratados_fecham_com_a_serie_mensal(self):
        serie, detalhe = Counter(), Counter()
        for competencia, setor, entrou, _ in self.dados["serie"]:
            serie[int(competencia > ANTES[-7:]), setor] += entrou
        for bloco, setor, _, total, _, _ in self.dados["contratados"]:
            detalhe[bloco, setor] += total
        self.assertEqual(serie, detalhe)
        self.assertEqual(len({m[0] for m in self.dados["serie"]}), 24)

    def test_ocupacoes_iguais_as_do_csv(self):
        csvs = {r["codigo_cbo"]: r for r in self.ler("regiao_ocupacoes.csv")
                if r["bloco"] == self.dados["blocos"][1]}
        self.assertTrue(self.dados["ocupacoes"])
        for o in self.dados["ocupacoes"]:
            r = csvs[o["cbo"]]
            self.assertEqual((o["contratacoes"], o["guapo"], o["salario"]),
                             (int(r["admissoes"]), int(r["admissoes_guapo"]),
                              float(r["salario_mediano_admissao"])))
            self.assertGreaterEqual(o["contratacoes"], painel.CONTRATACOES_MINIMAS)
            self.assertEqual(sum(o["sinais"]), 3 if o["situacao"] == "forte" else 2)

    def test_formacoes_validas(self):
        self.assertLessEqual(set(FORMACAO.values()), {"nenhuma", "curto", "tecnico", "superior"})

    def test_desemprego_do_censo(self):
        guapo = {d["recorte"]: d for d in self.dados["censo"]["desemprego"]
                 if d["local"] == "Guapó (GO)"}
        self.assertEqual((guapo["Total"]["desocupados"], guapo["Total"]["forca_de_trabalho"]),
                         (298, 8866))
        for campo in ("desocupados", "forca_de_trabalho"):
            self.assertAlmostEqual(guapo["Homens"][campo] + guapo["Mulheres"][campo],
                                   guapo["Total"][campo], delta=2)

    def test_paineis_ligados_entre_si(self):
        paginas = {"index.html", "educacao.html", "terceiro_setor.html", "juventude.html", "economia.html",
                   "trabalho.html"}
        for pagina in paginas:
            html = (RAIZ / "painel" / pagina).read_text(encoding="utf-8")
            for outra in paginas - {pagina}:
                with self.subTest(pagina=pagina, link=outra):
                    self.assertIn(f'href="{outra}"', html)


if __name__ == "__main__":
    unittest.main()
