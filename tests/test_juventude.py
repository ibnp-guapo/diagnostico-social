"""Testes do painel da juventude. Não acessam a rede."""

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

import baixar_juventude as juv  # noqa: E402
import gerar_painel_juventude as painel  # noqa: E402

METRO = 1 / juv.GRAU  # em graus de latitude


def equipamento(nome, categoria, latitude, publico=True):
    return {"geometry": {"coordinates": [-49.53, latitude]}, "properties": {
        "id_equipamento": nome, "categoria": categoria, "acesso_publico": publico}}


class Calculo(unittest.TestCase):
    def test_leitura_das_idades(self):
        corpo = io.BytesIO()
        with zipfile.ZipFile(corpo, "w") as z:
            z.writestr("a.csv", '"CD_setor";"V01033";"V01034";"V01035"\n'
                                '"520920005000001";"10";"20";"30"\n'
                                '"520920005000002";"5";"X";"7"\n'
                                '"230520920000001";"99";"99";"99"\n')  # outra cidade
        idades = juv.ler_idades(corpo.getvalue())
        self.assertEqual(set(idades), {"520920005000001", "520920005000002"})
        self.assertIsNone(idades["520920005000002"]["15 a 19 anos"])  # oculto não é zero
        self.assertEqual(juv.jovens_por_setor(idades, 0.6),
                         {"520920005000001": 56, "520920005000002": 10})

    def test_total_e_parcela_do_municipio(self):
        respostas = [{}] + [{"D5N": f"{i} anos", "V": "10"} for i in range(10, 25)]
        self.assertEqual(juv.ler_municipio(respostas), (130, 0.6))

    def test_setor_dividido(self):
        self.assertEqual(juv.achar_setor("520920005000001P", 0, 0), "520920005000001")
        contorno = juv.CONTORNO_BANDEIRAS
        lon, lat = (sum(p[i] for p in contorno) / len(contorno) for i in (0, 1))
        self.assertEqual(juv.achar_setor(juv.SETOR_ANTIGO, lon, lat), juv.SETOR_BANDEIRAS)
        self.assertEqual(juv.achar_setor(juv.SETOR_ANTIGO, -49.7, -16.9), juv.SETOR_RURAL)

    def test_jovens_divididos_entre_as_casas(self):
        casa = {"COD_ESPECIE": "1", "COD_SETOR": "520920005000001", "LONGITUDE": "-49.53",
                "LATITUDE": "-16.83", "DSC_LOCALIDADE": "CENTRO"}
        linhas = juv.distribuir([casa, casa, casa | {"COD_ESPECIE": "6"}], {"520920005000001": 9})
        self.assertEqual([r[-1] for r in linhas], [4.5, 4.5])
        with self.assertRaises(RuntimeError):  # setor do Censo sem nenhuma casa
            juv.distribuir([casa], {"520920005000001": 9, "520920005000002": 1})

    def test_distancia_conta_so_lazer_publico(self):
        equipamentos = {"features": [
            equipamento("praca", "praca_publica", -16.83),
            equipamento("feira", "espaco_eventos_feira", -16.83 + 900 * METRO),
            equipamento("clube", "equipamento_esportivo", -16.83 + 900 * METRO, publico=False),
            equipamento("cras", "centro_convivencia", -16.83),
        ]}
        casas = [("Centro", "Sede de Guapó", -49.53, -16.83 + m * METRO, 10) for m in (798, 802)]
        linhas, malha = juv.calcular(casas, equipamentos)
        linha = dict(zip(juv.COLUNAS, linhas[0]))
        self.assertEqual((linha["indice_500m"], linha["indice_800m"], linha["indice_1000m"]),
                         (0, 50, 100))
        self.assertEqual(linha["distancia_media_m"], 800)
        self.assertEqual(sum(q[2] for q in malha["Sede de Guapó"]), 20)
        self.assertEqual(sum(q[4] for q in malha["Sede de Guapó"]), 10)


class Regra(unittest.TestCase):
    def test_limites(self):
        casos = [((30, 49.9), "deserto"), ((29.9, 49.9), "observar"), ((300, 50), None),
                 ((300, 0), "deserto"), ((0, None), None)]
        for entrada, esperado in casos:
            with self.subTest(entrada):
                self.assertEqual(painel.classificar(*entrada), esperado)

    def test_avisa_quando_os_equipamentos_mudam(self):
        novo = {"features": [equipamento("praca", "praca_publica", -16.83)]}
        with self.assertRaisesRegex(RuntimeError, "baixar_juventude"):
            painel.montar_dados([], {}, {"equipamentos_usados": []}, novo, {"features": []})


class Publicado(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (RAIZ / "painel" / "juventude.html").read_text(encoding="utf-8")
        cls.dados = json.loads(re.search(r'id="dados">(.*?)</script>', cls.html, re.S).group(1))
        with (painel.CULTURA / "juventude_bairros.csv").open(
                encoding="utf-8-sig", newline="") as arquivo:
            cls.linhas = list(csv.DictReader(arquivo))

    def test_em_dia_com_os_dados(self):
        """Se falhar, rode: python scripts/gerar_painel_juventude.py"""
        self.assertEqual(self.html, painel.gerar_html(painel.carregar(), painel.MODELO))

    def test_sem_recursos_externos(self):
        self.assertIn("default-src 'none'", self.html)
        self.assertEqual(re.findall(r'src="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r'<link[^>]+href="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r"@import|url\((?!data:)|fetch\(", self.html), [])

    def test_somas_fecham(self):
        total = sum(float(r["jovens_12_24"]) for r in self.linhas)
        self.assertAlmostEqual(total, self.dados["total"], delta=self.dados["total"] / 100)
        for nucleo, quadrados in self.dados["malha"]["nucleos"].items():
            jovens = sum(float(r["jovens_12_24"]) for r in self.linhas if r["nucleo"] == nucleo)
            self.assertAlmostEqual(sum(q[2] for q in quadrados), jovens, delta=jovens / 50)

    def test_numeros_iguais_aos_do_csv(self):
        self.assertEqual(len(self.dados["bairros"]), len(self.linhas))
        for b, r in zip(self.dados["bairros"], self.linhas):
            self.assertEqual((b["bairro"], b["jovens"]), (r["bairro"], float(r["jovens_12_24"])))
            for d, acesso in b["acesso"].items():
                self.assertEqual(acesso["perto"], float(r[f"jovens_ate_{d}m"]))
                self.assertEqual(acesso["indice"], float(r[f"indice_{d}m"]))

    def test_paineis_ligados_entre_si(self):
        paginas = {"index.html", "educacao.html", "terceiro_setor.html", "juventude.html"}
        for pagina in paginas:
            html = (RAIZ / "painel" / pagina).read_text(encoding="utf-8")
            for outra in paginas - {pagina}:
                self.assertIn(f'href="{outra}"', html)


if __name__ == "__main__":
    unittest.main()
