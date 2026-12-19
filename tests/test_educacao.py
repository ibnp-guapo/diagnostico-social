"""Testes dos indicadores educacionais. Não acessam a rede."""

import csv
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import baixar_educacao as edu  # noqa: E402
from planilhas_inep import abrir_zip, ler_municipio  # noqa: E402
from schema_indicadores import COLUNAS, validar  # noqa: E402

ANOS_ESCOLARES = [f"{n}º Ano" for n in range(1, 10)]
SERIES = [f" {n}ª Série" for n in range(1, 5)]
ROTULOS = ["Total ", "Anos Iniciais", "Anos Finais", *ANOS_ESCOLARES, "Total  ", *SERIES]


def letra(numero):
    texto = ""
    while numero:
        numero, resto = divmod(numero - 1, 26)
        texto = chr(65 + resto) + texto
    return texto


def criar_zip(linhas):
    """Zip do INEP com um .xlsx mínimo: textos compartilhados e números diretos."""
    textos, xml = [], []
    for n, linha in enumerate(linhas, 1):
        celulas = []
        for c, valor in enumerate(linha, 1):
            if valor is None:
                continue
            if isinstance(valor, str):
                textos.append(valor)
                celulas.append(f'<c r="{letra(c)}{n}" t="s"><v>{len(textos) - 1}</v></c>')
            else:
                celulas.append(f'<c r="{letra(c)}{n}"><v>{valor!r}</v></c>')
        xml.append(f'<row r="{n}">{"".join(celulas)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    pasta = io.BytesIO()
    with zipfile.ZipFile(pasta, "w") as z:
        itens = "".join(f"<si><t>{escape(t)}</t></si>" for t in textos)
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>{itens}</sst>")
        z.writestr("xl/worksheets/sheet1.xml",
                   f"<worksheet {ns}><sheetData>{''.join(xml)}</sheetData></worksheet>")
    corpo = io.BytesIO()
    with zipfile.ZipFile(corpo, "w") as z:
        z.writestr("pasta/dados.xlsx", pasta.getvalue())
        z.writestr("pasta/dados.ods", b"")
    return corpo.getvalue()


def ler(fonte, linhas):
    return edu.interpretar(fonte, *ler_municipio(abrir_zip(criar_zip(linhas)), "5209200"))


def valor(registros, **filtros):
    achados = [r for r in registros if all(r[c] == v for c, v in filtros.items())]
    assert len(achados) == 1, f"{len(achados)} registros para {filtros}"
    return achados[0]["valor"], achados[0]["simbolo"]


TOPO = [["Ministério da Educação"], ["INEP"], [None], ["Taxa por Escola, Localização e Rede"]]
TITULOS = ["Ano", "Região", "UF", "Código do Município", "Nome do Município",
           "Código da Escola", "Nome da Escola", "Localização", "Dependência Administrativa"]
ESCOLA = ["Centro-Oeste", "GO", 5209200, "Guapó", 52038521, "COLEGIO DE TESTE", "Urbana",
          "Estadual"]


class Distorcao(unittest.TestCase):
    fonte = {"indicador": "distorcao", "nivel": "escola", "ano": 2025}

    def linhas(self, valores, ano=2025, rotulos=ROTULOS):
        outra = [ano, "Norte", "RO", 1100015, "Outra", 11000001, "OUTRA", "Rural", "Municipal"]
        return [*TOPO, [*TITULOS, "Ensino Fundamental"], [None] * 9 + rotulos,
                outra + [1] * 17, [ano, *ESCOLA, *valores]]

    def test_valores_e_ausencias(self):
        registros = ler(self.fonte, self.linhas([33.299999999999997, "--", 0] + ["--"] * 9
                                                + [7.1, "4,8", "ND", "-", "--"]))
        self.assertEqual(len(registros), 17)  # só a escola de Guapó
        self.assertEqual(valor(registros, etapa="Ensino fundamental"), ("33.3", ""))
        self.assertEqual(valor(registros, etapa="Anos iniciais"), ("", "--"))
        self.assertEqual(valor(registros, etapa="Anos finais"), ("0", ""))
        self.assertEqual(valor(registros, etapa="Ensino médio"), ("7.1", ""))
        self.assertEqual(valor(registros, etapa="1ª série"), ("4.8", ""))
        self.assertEqual(valor(registros, etapa="2ª série"), ("", "ND"))
        self.assertEqual(validar(registros), [])

    def test_rotulos_de_2012(self):
        rotulos = ["Total Fundamental", "1º ao 5º Ano", "6º ao 9º Ano", *ANOS_ESCOLARES,
                   "Total Médio", *SERIES]
        linhas = self.linhas(list(range(17)), rotulos=rotulos)
        linhas[4][8] = "Rede"  # depois virou "Dependência Administrativa"
        registros = ler(self.fonte, linhas)
        self.assertEqual({r["rede"] for r in registros}, {"Estadual"})
        self.assertEqual(valor(registros, etapa="Anos finais"), ("2", ""))
        self.assertEqual(valor(registros, etapa="1º ano"), ("3", ""))

    def test_identificacao_em_outra_ordem(self):
        linhas = self.linhas([5] * 17)
        for linha in (linhas[4], linhas[6], linhas[7]):  # nome antes do código, como em 2013
            linha[5], linha[6] = linha[6], linha[5]
        registros = ler(self.fonte, linhas)
        self.assertEqual({r["codigo_escola"] for r in registros}, {"52038521"})
        self.assertEqual({r["escola"] for r in registros}, {"COLEGIO DE TESTE"})

    def test_interrompe_em_vez_de_adivinhar(self):
        trocados = [ROTULOS[1], ROTULOS[0], *ROTULOS[2:]]
        casos = {
            "rótulos trocados": self.linhas([1] * 17, rotulos=trocados),
            "símbolo novo": self.linhas(["???"] + [1] * 16),
            "outro ano": self.linhas([1] * 17, ano=2024),
        }
        for nome, linhas in casos.items():
            with self.subTest(nome), self.assertRaises(RuntimeError):
                ler(self.fonte, linhas)

    def test_municipio_ausente(self):
        with self.assertRaises(RuntimeError):
            ler(self.fonte, self.linhas([1] * 17)[:-1])


class Rendimento(unittest.TestCase):
    def test_codigos_trocados_de_2018_e_2019(self):
        """tap_F04 aparece sobre Anos Finais: vale o rótulo visível."""
        blocos = ["Taxa de Aprovação", "Taxa de Reprovação", "Taxa de Abandono"]
        titulos = list(TITULOS)
        for bloco in blocos:
            titulos += [bloco] + [None] * 17
        rotulos = [None] * 9 + [*ROTULOS, "Não-Seriado"] * 3
        codigos = ["Ano", "NO_REGIAO", "SG_UF", "CO_MUNICIPIO", "NO_MUNICIPIO", "CO_ENTIDADE",
                   "NO_ENTIDADE", "TIPOLOCA", "Dependad", "tap_FUN", "tap_F14", "tap_F04",
                   "tap_F58"]
        taxas = [[90] * 18, [7] * 18, [3] * 18]
        taxas[0][2], taxas[1][2], taxas[2][2] = 80, 15, 5
        registros = ler({"indicador": "rendimento", "nivel": "escola", "ano": 2019},
                        [*TOPO, titulos, rotulos, codigos, [2019, *ESCOLA, *sum(taxas, [])]])
        for metrica, esperado in (("taxa_aprovacao", "80"), ("taxa_reprovacao", "15"),
                                  ("taxa_abandono", "5")):
            self.assertEqual(valor(registros, metrica=metrica, etapa="Anos finais"),
                             (esperado, ""))
        self.assertEqual(valor(registros, metrica="taxa_aprovacao", etapa="4º ano"), ("90", ""))
        self.assertEqual(validar(registros), [])


class Transicao(unittest.TestCase):
    fonte = {"indicador": "transicao", "nivel": "município", "ano": 2021}
    blocos = ["Taxa de Promoção", "Taxa de Repetência", "Taxa de Evasão", "Migração para EJA"]

    def linhas(self, taxas, periodo="2021/2022", blocos=blocos):
        titulos = ["Ano", "Região", "UF", "Código do Município", "Nome do Município",
                   "Localização", "Dependência Administrativa"]
        topo = [None] * 7
        for bloco in blocos:
            topo += [bloco] + [None] * 15
        valores = [v for taxa in taxas for v in [taxa] * 16]
        return [*TOPO, topo, titulos + ROTULOS[:-1] * 4,
                [periodo, "Centro-Oeste", "GO", 5209200, "Guapó", "Total", "Pública", *valores]]

    def test_quatro_blocos(self):
        registros = ler(self.fonte, self.linhas([80.5, 5, 12.7, 1.8]))
        self.assertEqual(len(registros), 64)
        self.assertEqual(valor(registros, metrica="taxa_evasao", etapa="9º ano"), ("12.7", ""))
        self.assertEqual(valor(registros, metrica="taxa_migracao_eja", etapa="3ª série"),
                         ("1.8", ""))
        self.assertNotIn("4ª série", {r["etapa"] for r in registros})
        self.assertEqual({(r["ano"], r["fonte"]) for r in registros},
                         {(2021, "INEP, Taxas de Transição 2021/2022")})
        self.assertEqual(validar(registros), [])

    def test_sem_dado_e_soma_errada(self):
        registros = ler(self.fonte, self.linhas(["***"] * 4))
        self.assertEqual({(r["valor"], r["simbolo"]) for r in registros}, {("", "***")})
        self.assertEqual(validar(registros), [])
        self.assertTrue(validar(ler(self.fonte, self.linhas([80, 5, 10, 1]))))

    def test_interrompe_em_vez_de_adivinhar(self):
        trocados = [self.blocos[0], self.blocos[2], self.blocos[1], self.blocos[3]]
        for nome, linhas in {"blocos trocados": self.linhas([25] * 4, blocos=trocados),
                             "outro período": self.linhas([25] * 4, "2020/2021")}.items():
            with self.subTest(nome), self.assertRaises(RuntimeError):
                ler(self.fonte, linhas)


class Ideb(unittest.TestCase):
    def linhas(self, titulo_ideb="IDEB 20212 (N x P)"):
        return [
            *TOPO,
            ["Sigla da UF", "Código do Município", "Nome do Município", "Rede",
             "Nota SAEB - 20212", None, None, titulo_ideb, "Metas do 1º ciclo do Ideb3,4"],
            [None] * 8 + ["2021"],
            ["SG_UF", "CO_MUNICIPIO", "NO_MUNICIPIO", "REDE", "VL_NOTA_MATEMATICA_2021",
             "VL_NOTA_PORTUGUES_2021", "VL_NOTA_MEDIA_2021", "VL_OBSERVADO_2021",
             "VL_PROJECAO_2021"],
            ["GO", 5209200, "Guapó", "Pública", "231,42", 211.49, 6.225738, 5.9, "-"],
        ]

    fonte = {"indicador": "ideb", "nivel": "município", "ano": 2025, "etapa": "Anos iniciais"}

    def test_nota_de_rodape_no_ano_e_virgula(self):
        registros = ler(self.fonte, self.linhas())
        self.assertEqual({r["ano"] for r in registros}, {2021})
        self.assertEqual(valor(registros, metrica="saeb_matematica"), ("231.42", ""))
        self.assertEqual(valor(registros, metrica="ideb"), ("5.9", ""))
        self.assertEqual(valor(registros, metrica="ideb_meta"), ("", "-"))
        self.assertEqual(validar(registros), [])

    def test_codigo_diferente_do_titulo(self):
        with self.assertRaises(RuntimeError):
            ler(self.fonte, self.linhas("IDEB 2019 (N x P)"))


class Schema(unittest.TestCase):
    def registro(self, **mudancas):
        base = dict(zip(COLUNAS, ["5209200", "", 2025, "Educação", "taxa_aprovacao", "90", "%",
                                  "INEP", "município", "", "", "Total", "Total", "1º ano", ""]))
        return base | mudancas

    def test_rejeita_dados_invalidos(self):
        casos = {
            "município": {"codigo_ibge": "5209201"},
            "taxa acima de 100": {"valor": "100.5"},
            "rede": {"rede": "Outra"},
            "valor com símbolo": {"simbolo": "--"},
            "escola de outro estado": {"nivel": "escola", "codigo_escola": "11000001",
                                       "escola": "X"},
        }
        self.assertEqual(validar([self.registro()]), [])
        for nome, mudancas in casos.items():
            with self.subTest(nome):
                self.assertTrue(validar([self.registro(**mudancas)]))

    def test_rejeita_duplicado_e_soma_errada(self):
        self.assertTrue(validar([self.registro(), self.registro()]))
        taxas = [self.registro(), self.registro(metrica="taxa_reprovacao", valor="5"),
                 self.registro(metrica="taxa_abandono", valor="2")]
        self.assertEqual(len(validar(taxas)), 1)


class CargaParcial(unittest.TestCase):
    def test_mantem_os_outros_indicadores(self):
        urls = {i: next(f["url"] for f in edu.montar_fontes() if f["indicador"] == i)
                for i in ("ideb", "transicao")}
        with tempfile.TemporaryDirectory() as pasta:
            pasta = Path(pasta)
            vazio = dict.fromkeys(COLUNAS, "") | {"ano": 2021}
            edu.gravar_csv(pasta / "indicadores.csv", COLUNAS,
                           [list((vazio | {"metrica": m}).values())
                            for m in ("ideb", "taxa_evasao", "taxa_promocao")])
            (pasta / "fontes.json").write_text(json.dumps({
                "data_da_consulta": "2026-01-02",
                "arquivos": [{"url": u, "registros": 1} for u in urls.values()]}))
            registros, arquivos = edu.ler_anteriores(pasta, "transicao")
        self.assertEqual([r["metrica"] for r in registros], ["ideb"])
        self.assertEqual(arquivos, [{"data_da_consulta": "2026-01-02", "url": urls["ideb"],
                                     "registros": 1}])


class Fontes(unittest.TestCase):
    def test_uma_url_por_fonte(self):
        fontes = edu.montar_fontes()
        self.assertEqual(len({f["url"] for f in fontes}), 77)

    def test_arquivo_publicado(self):
        caminho = RAIZ / "dados" / "educacao" / "indicadores.csv"
        if not caminho.exists():
            self.skipTest("carga ainda não gerada")
        with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
            leitor = csv.DictReader(arquivo)
            registros = list(leitor)
        self.assertEqual(leitor.fieldnames, COLUNAS)
        self.assertEqual(validar(registros)[:10], [])


if __name__ == "__main__":
    unittest.main()
