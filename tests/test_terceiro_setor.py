"""Testes do painel do terceiro setor e cadastro de iniciativas culturais de Guapó. Sem rede."""

import csv
import json
import re
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import gerar_painel_terceiro_setor as painel_ts  # noqa: E402
from curadoria_terceiro_setor import (  # noqa: E402
    REVISAO_LGPD,
    classificar_eixo_osc,
    padronizar_bairro_osc,
    revisar_nome_osc,
)
from schema_terceiro_setor import (  # noqa: E402
    COLUNAS_INICIATIVAS,
    COLUNAS_OSCS_PADRONIZADAS,
    EIXOS_ATUACAO,
    PUBLICOS_ALVO,
    validar_iniciativas,
    validar_oscs_padronizadas,
)


def iniciativa_valida(**mudancas):
    base = {
        "id_iniciativa": "escolinha-futebol-posselandia",
        "nome": "Escolinha de Futebol Comunitária de Posselândia",
        "categoria": "esporte",
        "descricao": "Treinos semanais gratuitos para crianças e adolescentes.",
        "bairro": "Posselândia",
        "publico_alvo": ["criancas", "adolescentes"],
        "periodicidade": "Semanal",
        "status": "ativa",
        "potencial_parceria": "alta",
        "cnpj_osc": "",
        "data_registro": "2026-12-19",
    }
    return base | mudancas


class PadronizacaoELGPD(unittest.TestCase):
    def test_padroniza_variantes_bairros_da_receita(self):
        casos = {
            "SETOR CENTRO": ("Centro", "Sede de Guapó"),
            "SETOR CENTRAL": ("Centro", "Sede de Guapó"),
            "SEDE": ("Centro", "Sede de Guapó"),
            "CID NOVA DE GUAPO": ("Cidade Nova", "Sede de Guapó"),
            "BAIRRO CIDADE NOVA": ("Cidade Nova", "Sede de Guapó"),
            "CIDADE DE GUAPO 2": ("Cidade de Guapó", "Sede de Guapó"),
            "VL JOAO PEDRO": ("Vila João Pedro", "Sede de Guapó"),
            "PROGRESSO/POSSELANDIA": ("Posselândia", "Posselândia"),
            "LUCIENE": ("Vila Luciene", "Posselândia"),
            "RESIDENCIAL VALE DOS SONHOS": ("Vale dos Sonhos", "Posselândia"),
            "RESIDENCIAL BANDEIRA": ("Residencial Bandeiras", "Sede de Guapó"),
            "RESIDENCIAL BURITIS": ("Buritis", "Sede de Guapó"),
            "SETOR BOA VISTA": ("Boa Vista", "Sede de Guapó"),
            "FAZENDA SERRINHA": ("Zona Rural", "Zona Rural"),
            "RES RECANTO DA SERRA": ("Zona Rural", "Zona Rural"),
            "LOTEAMENTO MITRA": ("Zona Rural", "Zona Rural"),
        }
        for bruto, esperado in casos.items():
            with self.subTest(bruto):
                self.assertEqual(padronizar_bairro_osc(bruto), esperado)

    def test_interrompe_em_bairro_desconhecido(self):
        with self.assertRaises(RuntimeError):
            padronizar_bairro_osc("BAIRRO INVENTADO XYZ")

    def test_revisao_lgpd_aprovado_mascarado_e_bloqueio_de_novo_cnpj(self):
        # CNPJ aprovado na curadoria
        nome, status = revisar_nome_osc(
            "02.930.019/0001-62", "IGREJA BATISTA NACIONAL DA PAZ DE GUAPO"
        )
        self.assertEqual(status, "aprovado")
        self.assertEqual(nome, "IGREJA BATISTA NACIONAL DA PAZ DE GUAPO")

        # CNPJ mascarado com tabela customizada
        tabela = {
            "99.999.999/0001-99": {
                "status": "mascarado",
                "nome_publico": "Associação comunitária (nome ocultado - LGPD)",
            }
        }
        nome_m, status_m = revisar_nome_osc(
            "99.999.999/0001-99", "ASSOCIACAO JOAO DA SILVA", revisao=tabela
        )
        self.assertEqual(status_m, "mascarado")
        self.assertEqual(nome_m, "Associação comunitária (nome ocultado - LGPD)")

        # Novo CNPJ sem revisão LGPD deve falhar explicitamente
        with self.assertRaises(RuntimeError):
            revisar_nome_osc("11.111.111/0001-11", "NOVA ENTIDADE NAO REVISADA")

    def test_classificacao_eixos_de_sinergia(self):
        self.assertEqual(
            classificar_eixo_osc(
                "GUAPO FUTEBOL CLUBE", "Associação privada", "Clubes sociais, esportivos e similares"
            ),
            "Esporte e lazer",
        )
        self.assertEqual(
            classificar_eixo_osc(
                "ASSOCIACAO C.D.C. ARTE NEGRA",
                "Associação privada",
                "Atividades de organizações associativas ligadas à cultura e à arte",
            ),
            "Cultura e arte",
        )
        self.assertEqual(
            classificar_eixo_osc(
                "CONSELHO ESCOLAR ESCOLA MUNICIPAL DONA SANITA",
                "Associação privada",
                "Ensino fundamental",
            ),
            "Infância, educação e conselhos escolares",
        )
        self.assertEqual(
            classificar_eixo_osc(
                "IGREJA BATISTA NACIONAL DA PAZ DE GUAPO",
                "Associação privada",
                "Atividades de organizações religiosas ou filosóficas",
            ),
            "Organizações religiosas",
        )


class SchemaIniciativas(unittest.TestCase):
    bairros = {"Centro", "Cidade Nova", "Posselândia", "Residencial David Barbosa", "Zona Rural"}

    def test_aceita_lista_vazia_e_iniciativa_valida(self):
        doc_vazio = {"versao_schema": 1, "codigo_ibge": "5209200", "iniciativas": []}
        self.assertEqual(validar_iniciativas(doc_vazio, self.bairros), [])

        doc_com_item = {
            "versao_schema": 1,
            "codigo_ibge": "5209200",
            "iniciativas": [iniciativa_valida()],
        }
        self.assertEqual(validar_iniciativas(doc_com_item, self.bairros), [])

    def test_rejeita_iniciativas_invalidas_e_campos_pessoais_lgpd(self):
        casos = {
            "slug invalido": iniciativa_valida(id_iniciativa="Escolinha 1"),
            "categoria desconhecida": iniciativa_valida(categoria="politica"),
            "bairro fora do geojson": iniciativa_valida(bairro="Setor Inventado"),
            "publico alvo vazio": iniciativa_valida(publico_alvo=[]),
            "publico alvo desconhecido": iniciativa_valida(publico_alvo=["bebes"]),
            "publico alvo duplicado": iniciativa_valida(publico_alvo=["jovens", "jovens"]),
            "status invalido": iniciativa_valida(status="cancelada"),
            "parceria invalida": iniciativa_valida(potencial_parceria="maxima"),
            "data invalida": iniciativa_valida(data_registro="19/12/2026"),
            "cnpj malformado": iniciativa_valida(cnpj_osc="123456"),
            "campo pessoal telefone proibido (LGPD)": iniciativa_valida(telefone="62999999999"),
            "campo pessoal email proibido (LGPD)": iniciativa_valida(email="x@y.com"),
        }
        for nome, item in casos.items():
            with self.subTest(nome):
                doc = {"versao_schema": 1, "codigo_ibge": "5209200", "iniciativas": [item]}
                self.assertTrue(validar_iniciativas(doc, self.bairros))

        # Slug duplicado
        doc_dup = {
            "versao_schema": 1,
            "codigo_ibge": "5209200",
            "iniciativas": [iniciativa_valida(), iniciativa_valida()],
        }
        self.assertTrue(validar_iniciativas(doc_dup, self.bairros))


class MontagemESeguranca(unittest.TestCase):
    def test_texto_dos_dados_nao_fecha_o_script(self):
        html = painel_ts.gerar_html({"aviso": "</script><b>teste</b>", "oscs": []})
        self.assertNotIn("</script><b>teste</b>", html)

    def test_calcula_sinergias_e_lacunas_territoriais_e_etarias(self):
        oscs_csv = [
            {
                "CNPJ": "67.977.390/0001-25",
                "Razão social": "GUAPO FUTEBOL CLUBE",
                "Natureza jurídica": "Associação privada",
                "Atividade principal": "Clubes sociais, esportivos e similares",
                "Bairro": "JARDIM IMPERIAL",
            },
            {
                "CNPJ": "69.372.326/0001-46",
                "Razão social": "ASSOCIACAO C.D.C. ARTE NEGRA",
                "Natureza jurídica": "Associação privada",
                "Atividade principal": "Atividades de organizações associativas ligadas à cultura e à arte",
                "Bairro": "RESIDENCIAL VALE DO SOL",
            },
        ]
        bairros_geo = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Polygon", "coordinates": [[[-49.54, -16.84], [-49.53, -16.84], [-49.53, -16.83], [-49.54, -16.84]]]},
                    "properties": {"bairro": "Jardim Imperial", "nucleo": "Sede de Guapó", "total_enderecos_cnefe": 600},
                },
                {
                    "type": "Feature",
                    "geometry": {"type": "Polygon", "coordinates": [[[-49.53, -16.84], [-49.52, -16.84], [-49.52, -16.83], [-49.53, -16.84]]]},
                    "properties": {"bairro": "Residencial Vale do Sol", "nucleo": "Sede de Guapó", "total_enderecos_cnefe": 800},
                },
                {
                    "type": "Feature",
                    "geometry": {"type": "Polygon", "coordinates": [[[-49.55, -16.83], [-49.54, -16.83], [-49.54, -16.82], [-49.55, -16.83]]]},
                    "properties": {"bairro": "Residencial David Barbosa", "nucleo": "Sede de Guapó", "total_enderecos_cnefe": 226},
                },
            ],
        }
        fonte = {"data_da_consulta": "2026-12-19", "base_da_receita": "2026-12"}
        iniciativas_doc = {
            "versao_schema": 1,
            "codigo_ibge": "5209200",
            "iniciativas": [iniciativa_valida(bairro="Jardim Imperial", publico_alvo=["criancas"])],
        }
        dados = painel_ts.montar_dados(oscs_csv, fonte, bairros_geo, iniciativas_doc)
        self.assertEqual(len(dados["oscs"]), 2)
        self.assertEqual(len(dados["iniciativas"]), 1)
        # Residencial David Barbosa não tem OSC nem iniciativa -> aparece nas lacunas territoriais
        nomes_lacunas = [b["bairro"] for b in dados["lacunas"]["bairros_sem_cobertura"]]
        self.assertIn("Residencial David Barbosa", nomes_lacunas)
        self.assertNotIn("Jardim Imperial", nomes_lacunas)
        # Apenas "criancas" coberta -> demais públicos nas lacunas etárias
        self.assertNotIn("criancas", dados["lacunas"]["publicos_sem_iniciativa"])
        self.assertIn("melhor_idade", dados["lacunas"]["publicos_sem_iniciativa"])
        self.assertIn("jovens", dados["lacunas"]["publicos_sem_iniciativa"])


class PainelTerceiroSetorPublicado(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.caminho_html = RAIZ / "painel" / "terceiro_setor.html"
        if not cls.caminho_html.exists():
            raise unittest.SkipTest("painel/terceiro_setor.html ainda não gerado")
        cls.html = cls.caminho_html.read_text(encoding="utf-8")
        texto = re.search(r'id="dados">(.*?)</script>', cls.html, re.S).group(1)
        cls.dados = json.loads(texto)

    def test_em_dia_com_os_dados(self):
        """Se falhar, rode: python scripts/gerar_painel_terceiro_setor.py"""
        self.assertEqual(self.html, painel_ts.gerar_html(painel_ts.carregar()))

    def test_sem_recursos_externos(self):
        self.assertIn("default-src 'none'", self.html)
        self.assertEqual(re.findall(r'src="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r'<link[^>]+href="(?!data:)[^"]*"', self.html), [])
        self.assertEqual(re.findall(r"@import|url\((?!data:)|fetch\(", self.html), [])

    def test_oscs_revisadas_bairros_padronizados_e_aviso_obrigatorio(self):
        bairros_geo = json.loads(
            (RAIZ / "dados" / "educacao" / "bairros.geojson").read_text(encoding="utf-8")
        )
        bairros_validos = {f["properties"]["bairro"] for f in bairros_geo["features"]}

        with (RAIZ / "dados" / "oscs_guapo" / "oscs-ativas.csv").open(
            encoding="utf-8-sig", newline=""
        ) as f:
            oscs_originais = list(csv.DictReader(f))

        self.assertEqual(len(self.dados["oscs"]), len(oscs_originais))
        self.assertEqual(
            {o["cnpj"] for o in self.dados["oscs"]},
            {r["CNPJ"] for r in oscs_originais},
        )
        for osc in self.dados["oscs"]:
            self.assertIn(osc["bairro"], bairros_validos)
            self.assertIn(osc["eixo"], EIXOS_ATUACAO)
            self.assertIn(osc["cnpj"], REVISAO_LGPD)

        # CSV padronizado publicado consistente
        with (RAIZ / "dados" / "oscs_guapo" / "oscs-padronizadas.csv").open(
            encoding="utf-8-sig", newline=""
        ) as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_OSCS_PADRONIZADAS)
            linhas_pad = list(leitor)
        self.assertEqual(len(linhas_pad), len(oscs_originais))
        self.assertEqual(validar_oscs_padronizadas(linhas_pad, bairros_validos), [])

        # Iniciativas publicadas válidas
        iniciativas_doc = json.loads(
            (RAIZ / "dados" / "cultura" / "iniciativas.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            validar_iniciativas(
                iniciativas_doc, bairros_validos, {o["cnpj"] for o in self.dados["oscs"]}
            ),
            [],
        )
        with (RAIZ / "dados" / "cultura" / "iniciativas.csv").open(
            encoding="utf-8-sig", newline=""
        ) as f:
            self.assertEqual(csv.DictReader(f).fieldnames, COLUNAS_INICIATIVAS)

        # Aviso obrigatório da Issue #11 e públicos-alvo presentes na página
        html_lower = self.html.lower()
        self.assertIn("cnpj ativo", html_lower)
        self.assertIn("funcionando", html_lower)
        self.assertIn("cadastro", html_lower)
        for pub in PUBLICOS_ALVO:
            self.assertIn(pub, self.html)


if __name__ == "__main__":
    unittest.main()
