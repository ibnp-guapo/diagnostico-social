"""Testes do painel de educação. Não acessam a rede."""

import csv
import json
import re
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import gerar_painel as painel  # noqa: E402


class Regra(unittest.TestCase):
    referencia = {2023: 10, 2024: 10, 2025: 10}

    def test_classificacao(self):
        casos = [
            ({2023: 5, 2024: 12, 2025: 12}, "atenção"),
            ({2023: 12, 2024: 5, 2025: 12}, "atenção"),
            ({2023: 5, 2024: 5, 2025: 12}, None),  # acima em um só ano
            ({2023: 12, 2024: 12, 2025: 9}, None),  # já saiu
            ({2023: 12, 2024: 12, 2025: 10}, None),  # igual não é acima
            ({2025: 28.6}, "observar"),
            ({2024: 12, 2025: 12}, "observar"),
            ({2023: 12, 2024: 12}, None),  # sem dado no ano
        ]
        for serie, esperado in casos:
            with self.subTest(serie):
                self.assertEqual(painel.classificar(serie, self.referencia, 2025), esperado)


class Montagem(unittest.TestCase):
    def registro(self, **mudancas):
        base = {"nivel": "município", "localizacao": "Total", "codigo_escola": "", "ano": "2025",
                "rede": "Pública", "etapa": "Anos finais", "metrica": "taxa_evasao", "valor": "0"}
        return base | mudancas

    def test_sem_dado_nao_vira_zero(self):
        valores = painel.ler_valores([
            self.registro(), self.registro(ano="2024", valor=""),
            self.registro(ano="2023", valor="9", localizacao="Urbana"),
        ])
        self.assertEqual(valores, {("taxa_evasao", "Pública", "Anos finais"): {2025: 0.0}})

    def test_texto_dos_dados_nao_fecha_o_script(self):
        html = painel.gerar_html({"nome": "</script><b>"})
        self.assertNotIn("</script><b>", html)

    def test_nome_legivel(self):
        self.assertEqual(
            painel.formatar_nome("CENTRO DE ENSINO EM PERIODO INTEGRAL VALDIVINO SERAFIM"),
            "CEPI Valdivino Serafim")
        self.assertEqual(painel.formatar_nome("COLEGIO ESTADUAL DE POSSELANDIA"),
                         "Colégio Estadual de Posselândia")


class Publicado(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (RAIZ / "painel" / "educacao.html").read_text(encoding="utf-8")
        texto = re.search(r'id="dados">(.*?)</script>', cls.html, re.S).group(1)
        cls.dados = json.loads(texto)

    def test_em_dia_com_os_dados(self):
        """Se falhar, rode: python scripts/gerar_painel.py"""
        self.assertEqual(self.html, painel.gerar_html(painel.carregar()))
        self.assertEqual(
            (RAIZ / "painel" / "mapa.html").read_text(encoding="utf-8"),
            (painel.DADOS / "mapa_escolas.html").read_text(encoding="utf-8"))

    def test_sem_recursos_externos(self):
        self.assertIn("default-src 'none'", self.html)
        self.assertEqual(re.findall(r'src="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r'<link[^>]+href="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r"@import|url\((?!data:)|fetch\(", self.html), [])

    def test_numeros_iguais_aos_do_csv(self):
        with (painel.DADOS / "indicadores.csv").open(encoding="utf-8-sig", newline="") as arquivo:
            csv_valores = {
                (r["metrica"], r["codigo_escola"] or r["rede"], r["etapa"], r["ano"]): r["valor"]
                for r in csv.DictReader(arquivo)
                if r["nivel"] == "escola" or r["localizacao"] == "Total"}
        d, conferidos = self.dados, 0

        def conferir(serie, metrica, onde, etapa):
            nonlocal conferidos
            for ano, valor in serie.items():
                self.assertEqual(valor, float(csv_valores[metrica, onde, etapa, ano]))
                conferidos += 1

        for etapa in d["etapas"] + d["anosEscolares"]:
            conferir(d["evasao"][etapa], "taxa_evasao", "Pública", etapa)
            conferir(d["abandono"][etapa], "taxa_abandono", "Pública", etapa)
        for nome, metrica in (("ideb", "ideb"), ("meta", "ideb_meta"),
                              ("distorcao", "distorcao_idade_serie")):
            for etapa, redes in d[nome].items():
                for rede, serie in redes.items():
                    conferir(serie, metrica, rede, etapa)
        for escola in d["escolas"]:
            for etapa, conteudo in escola["etapas"].items():
                for metrica, serie in conteudo["valores"].items():
                    conferir(serie, metrica, escola["codigo"], etapa)
        self.assertGreater(conferidos, 1000)


if __name__ == "__main__":
    unittest.main()
