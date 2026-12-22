"""Testes da página inicial e do índice de vulnerabilidade. Não acessam a rede."""

import csv
import io
import json
import re
import sys
import unittest
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import baixar_vulnerabilidade as vul  # noqa: E402
import gerar_painel_inicio as inicio  # noqa: E402

SETOR = {"moradores": 100, "nao_leem": 5, "com_15_ou_mais": 80, "casas": 40, "esgoto_ruim": 10,
         "responsaveis": 40, "soma_mediana": 40 * 1500, "soma_media": 40 * 2000}


def ler_csv(caminho):
    with (inicio.DADOS / caminho).open(encoding="utf-8-sig", newline="") as arquivo:
        return list(csv.DictReader(arquivo))


def bairro(nome, moradores=500, nao_leem=5, renda=1500, propria=1):
    return {"bairro": nome, "nucleo": "Sede de Guapó", "moradores": str(moradores),
            "pct_nao_alfabetizados": str(nao_leem), "renda_mediana_responsavel": str(renda),
            "pct_esgoto_inadequado": "0", "parcela_propria": str(propria)}


def montar(*bairros, lazer=100):
    juventude = [{"bairro": b["bairro"], "indice_800m": str(lazer)} for b in bairros]
    return {b["nome"]: b for b in inicio.montar_bairros(bairros, juventude)}


class Coleta(unittest.TestCase):
    def test_le_so_guapo_e_marca_valor_oculto(self):
        memoria = io.BytesIO()
        with zipfile.ZipFile(memoria, "w") as pasta:
            pasta.writestr("a.csv", '"CD";"V1";"V2"\n"230520920000001";"9";"9"\n'
                                    '"520920005000001";"X";"3442,7"\n')
        self.assertEqual(vul.ler_setores(memoria.getvalue(), ["V1", "V2"]),
                         {"520920005000001": {"V1": None, "V2": 3442.7}})

    def test_valor_oculto_conta_como_zero(self):
        chaves = [vul.SABE_LER, vul.NAO_SABE_LER, *vul.ESGOTO, vul.RESPONSAVEIS, vul.MORADORES,
                  vul.RENDA_MEDIA, vul.RENDA_MEDIANA]
        setor = vul.resumir_setor({**dict.fromkeys(chaves, 2), vul.NAO_SABE_LER: None})
        self.assertEqual((setor["nao_leem"], setor["com_15_ou_mais"]), (0, 2))
        self.assertEqual((setor["casas"], setor["esgoto_ruim"]), (16, 10))
        self.assertEqual(setor["soma_mediana"], 4)

    def test_setor_dividido_conserva_o_total(self):
        a, b = ("A", "Sede"), ("B", "Sede")
        bairros = vul.somar_por_bairro([("1", a)] * 3 + [("1", b)] + [("2", b)] * 4,
                                       {"1": SETOR, "2": SETOR})
        self.assertEqual((bairros[a]["moradores"], bairros[b]["moradores"]), (75, 125))
        linhas = {r[2]: dict(zip(vul.COLUNAS, r)) for r in vul.montar_linhas(bairros)}
        self.assertEqual(linhas["A"]["parcela_propria"], 0.75)
        self.assertEqual(linhas["B"]["parcela_propria"], 0.85)  # (1 x 1/4 + 4 x 1) / 5
        self.assertEqual(linhas["A"]["renda_mediana_responsavel"], 1500)
        with self.assertRaises(RuntimeError):
            vul.somar_por_bairro([("1", a)], {"1": SETOR, "2": SETOR})

    def test_confere_com_o_municipio(self):
        def resumo(moradores, esgoto):
            return {"renda": {"universo_moradores": moradores},
                    "vulnerabilidade": {"pct_domicilios_esgotamento_inadequado": esgoto}}

        self.assertEqual(vul.conferir({"a": SETOR}, resumo(100.5, 25)), [])
        self.assertEqual(len(vul.conferir({"a": SETOR}, resumo(102, 26))), 2)


class Regra(unittest.TestCase):
    def test_limites_dos_niveis(self):
        self.assertEqual([inicio.classificar(v) for v in (50, 49, 30, 29)],
                         ["alta", "media", "media", "baixa"])
        self.assertEqual(inicio.situar("alta", True), "atencao")
        self.assertEqual(inicio.situar("alta", False), "confirmar")
        self.assertIsNone(inicio.situar("media", True))

    def test_notas_vao_do_melhor_ao_pior(self):
        b = montar(bairro("pior", nao_leem=15, renda=1000), bairro("meio", nao_leem=10, renda=1500),
                   bairro("melhor", nao_leem=5, renda=2000), lazer=40)
        self.assertEqual([b[n]["educacao"] for n in ("pior", "meio", "melhor")], [100, 50, 0])
        self.assertEqual([b[n]["profissao"] for n in ("pior", "meio", "melhor")], [100, 50, 0])
        self.assertEqual({x["cultura"] for x in b.values()}, {60})
        self.assertEqual([b[n]["indice"] for n in ("pior", "meio", "melhor")], [87, 53, 20])

    def test_bairro_pequeno_fica_sem_nota_e_nao_muda_a_escala(self):
        b = montar(bairro("a", nao_leem=10), bairro("b", nao_leem=5),
                   bairro("99", moradores=99.9, nao_leem=90), bairro("100", moradores=100))
        self.assertIsNone(b["99"]["indice"])
        self.assertNotIn("renda", b["99"])
        self.assertEqual(b["a"]["educacao"], 100)
        self.assertIsNotNone(b["100"]["indice"])

    def test_estimativa_fragil(self):
        b = montar(bairro("firme", propria=0.5), bairro("fragil", propria=0.499))
        self.assertTrue(b["firme"]["firme"])
        self.assertFalse(b["fragil"]["firme"])

    def test_bairros_precisam_ser_os_mesmos(self):
        with self.assertRaises(RuntimeError):
            inicio.montar_bairros([bairro("a")], [{"bairro": "b", "indice_800m": "1"}])


class Publicado(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (RAIZ / "painel" / "index.html").read_text(encoding="utf-8")
        cls.dados = json.loads(re.search(r'id="dados">(.*?)</script>', cls.html, re.S).group(1))

    def test_em_dia_com_os_dados(self):
        """Se falhar, rode: python scripts/gerar_painel_inicio.py"""
        self.assertEqual(self.html, inicio.gerar_html(inicio.carregar(), inicio.MODELO))

    def test_sem_recursos_externos(self):
        self.assertIn("default-src 'none'", self.html)
        self.assertEqual(re.findall(r'src="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r'<link[^>]+href="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r"@import|url\((?!data:)|fetch\(", self.html), [])

    def test_indicadores_iguais_aos_das_fontes(self):
        i = self.dados["indicadores"]
        ideb = {(r["ano"], r["etapa"]): r["valor"] for r in ler_csv("educacao/indicadores.csv")
                if (r["metrica"], r["nivel"], r["rede"]) == ("ideb", "município", "Pública")}
        self.assertEqual(i["ideb"]["notas"], [float(ideb[i["ideb"]["ano"], e])
                                              for e in ("Anos iniciais", "Anos finais", "Ensino médio")])
        e = i["empregos"]
        caged = [r for r in ler_csv("profissao/caged_mensal_setor.csv")
                 if e["inicio"] <= r["competencia"] <= e["fim"]]
        self.assertEqual(len({r["competencia"] for r in caged}), 12)
        self.assertEqual(e["saldo"], sum(int(r["admissoes"]) - int(r["desligamentos"]) for r in caged))
        resumo = json.loads((inicio.DADOS / "ibge/demografia_resumo.json").read_text(encoding="utf-8"))
        self.assertEqual(i["vulneraveis"],
                         resumo["vulnerabilidade"]["moradores_ate_meio_sm_ou_sem_renda"])

    def test_dados_por_bairro(self):
        linhas = ler_csv("vulnerabilidade/bairros.csv")
        self.assertEqual({r["bairro"] for r in linhas}, {b["nome"] for b in self.dados["bairros"]})
        self.assertAlmostEqual(sum(float(r["moradores"]) for r in linhas), 19514, delta=195)
        for b in self.dados["bairros"]:
            if b["indice"] is None:
                self.assertEqual(set(b), {"nome", "nucleo", "indice"})
                continue
            self.assertAlmostEqual(b["indice"], (b["educacao"] + b["cultura"] + b["profissao"]) / 3,
                                   delta=1)

    def test_paineis_ligados_entre_si(self):
        paginas = {f"{n}.html" for n in ("index", "educacao", "terceiro_setor", "juventude",
                                         "economia", "trabalho", "status_dados")}
        for pagina in paginas:
            html = (RAIZ / "painel" / pagina).read_text(encoding="utf-8")
            for outra in paginas - {pagina}:
                with self.subTest(pagina=pagina, link=outra):
                    self.assertIn(f'href="{outra}"', html)


if __name__ == "__main__":
    unittest.main()
