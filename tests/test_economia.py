"""Testes do mapeamento econômico e densidade de MEIs de Guapó. Não acessam a rede."""

import csv
import json
import re
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import baixar_economia as eco  # noqa: E402
import gerar_painel_economia as painel_eco  # noqa: E402
from schema_economia import (  # noqa: E402
    COLUNAS_EMPRESAS_BAIRROS,
    COLUNAS_EMPRESAS_CNAE,
    COLUNAS_EMPRESAS_EVOLUCAO,
    COLUNAS_PIB,
    validar_empresas_bairros,
    validar_empresas_cnae,
    validar_empresas_evolucao,
    validar_informalidade_contexto,
    validar_pib,
)
from schema_profissao import MUNICIPIO_IBGE  # noqa: E402


def estabelecimento_bruto(**mudancas):
    base = {
        "cnpj": "12345678000199",
        "razao_social": "JOAO DA SILVA 12345678900",  # dado pessoal que DEVE ser descartado
        "nome_fantasia": "LOJA DO JOAO",
        "ddd_telefone_1": "62999999999",
        "email": "joao@exemplo.com",
        "logradouro": "RUA A",
        "situacao_cadastral": 2,
        "opcao_pelo_mei": True,
        "porte": "MICRO EMPRESA",
        "cnae_fiscal": 4781400,
        "cnae_fiscal_descricao": "Comércio varejista de artigos do vestuário e acessórios",
        "data_inicio_atividade": "2023-05-10",
        "bairro": "ST CENTRO",
    }
    return base | mudancas


BAIRROS_GEO_TESTE = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[[-49.54, -16.84], [-49.53, -16.84], [-49.53, -16.83], [-49.54, -16.84]]]},
            "properties": {"bairro": "Centro", "nucleo": "Sede de Guapó", "total_enderecos_cnefe": 2500},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[[-49.55, -16.84], [-49.54, -16.84], [-49.54, -16.83], [-49.55, -16.84]]]},
            "properties": {"bairro": "Cidade Nova", "nucleo": "Sede de Guapó", "total_enderecos_cnefe": 1700},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[[-49.67, -16.92], [-49.66, -16.92], [-49.66, -16.91], [-49.67, -16.92]]]},
            "properties": {"bairro": "Posselândia", "nucleo": "Posselândia", "total_enderecos_cnefe": 311},
        },
    ],
}


class ClassificacaoELGPD(unittest.TestCase):
    def test_descarta_dados_pessoais_e_classifica_porte_mei(self):
        c = eco.classificar_estabelecimento(estabelecimento_bruto())
        # Nenhum dado pessoal pode sobreviver
        for proibido in ("cnpj", "razao_social", "nome_fantasia", "email", "ddd_telefone_1", "logradouro"):
            self.assertNotIn(proibido, c)
        self.assertEqual(c["situacao"], "Ativa")
        self.assertEqual(c["tipo_empresa"], "MEI")
        self.assertEqual(c["grande_setor"], "Comércio")
        self.assertEqual(c["cnae_codigo"], "4781400")
        self.assertEqual(c["ano_abertura"], 2023)
        self.assertEqual(c["bairro"], "Centro")

        # ME não MEI, EPP, Demais e MEI inapta / baixada
        me = eco.classificar_estabelecimento(estabelecimento_bruto(opcao_pelo_mei=False, porte="MICRO EMPRESA"))
        self.assertEqual(me["tipo_empresa"], "Microempresa (não MEI)")

        epp = eco.classificar_estabelecimento(estabelecimento_bruto(opcao_pelo_mei=None, porte="EMPRESA DE PEQUENO PORTE"))
        self.assertEqual(epp["tipo_empresa"], "Pequeno Porte")

        inapta = eco.classificar_estabelecimento(estabelecimento_bruto(situacao_cadastral=4, bairro="SETOR DESCONHECIDO XYZ"))
        self.assertEqual(inapta["situacao"], "Inapta")
        self.assertEqual(inapta["bairro"], "Não padronizado / Outros")

        sem_cnae = eco.classificar_estabelecimento(estabelecimento_bruto(cnae_fiscal=None, cnae_fiscal_descricao=""))
        self.assertEqual(sem_cnae["grande_setor"], "Não identificado")
        self.assertEqual(sem_cnae["cnae_codigo"], "0000000")


class AgregacaoEConsistenciaCruzada(unittest.TestCase):
    def test_agrega_cnae_evolucao_bairros_e_conserva_totais(self):
        brutos = [
            estabelecimento_bruto(situacao_cadastral=2, opcao_pelo_mei=True, data_inicio_atividade="2023-05-10", bairro="CENTRO"),
            estabelecimento_bruto(situacao_cadastral=2, opcao_pelo_mei=False, porte="MICRO EMPRESA", data_inicio_atividade="2023-06-01", bairro="CIDADE NOVA"),
            estabelecimento_bruto(situacao_cadastral=2, opcao_pelo_mei=True, cnae_fiscal=5611201, cnae_fiscal_descricao="Restaurantes e similares", data_inicio_atividade="2024-02-15", bairro="BAIRRO ESTRANHO"),
            estabelecimento_bruto(situacao_cadastral=4, opcao_pelo_mei=True, data_inicio_atividade="2021-01-10", bairro="CENTRO"),
            estabelecimento_bruto(situacao_cadastral=8, opcao_pelo_mei=True, data_inicio_atividade="2020-03-10", bairro="CENTRO"),
        ]
        classificados = [eco.classificar_estabelecimento(r) for r in brutos]
        cnae, evolucao, bairros, resumo = eco.agregar_estabelecimentos(classificados, BAIRROS_GEO_TESTE, "2026-12")

        self.assertEqual(validar_empresas_cnae(cnae), [])
        self.assertEqual(validar_empresas_evolucao(evolucao, cnae), [])
        self.assertEqual(validar_empresas_bairros(bairros, cnae), [])

        self.assertEqual(resumo["ativas_total"], 3)
        self.assertEqual(resumo["mei_ativas"], 2)
        self.assertEqual(resumo["mei_inaptas_suspensas"], 1)
        self.assertEqual(resumo["mei_baixadas"], 1)

        # Rejeita soma inconsistente entre evoluçao e cnae
        evol_quebrada = [dict(r) for r in evolucao]
        evol_quebrada[0]["ativas_hoje_total"] = "999"
        self.assertTrue(validar_empresas_evolucao(evol_quebrada, cnae))


class InterpretacaoIBGESidra(unittest.TestCase):
    def test_interpreta_pib_5938_populacao_9514_e_pnad_goias(self):
        sidra_pib = [
            {"D2C": "Var", "D3C": "Ano", "V": "Valor"},
            {"D2C": "37", "D3C": "2023", "V": "497334"},
            {"D2C": "513", "D3C": "2023", "V": "40000"},
            {"D2C": "517", "D3C": "2023", "V": "80000"},
            {"D2C": "6575", "D3C": "2023", "V": "200000"},
            {"D2C": "525", "D3C": "2023", "V": "120000"},
            {"D2C": "543", "D3C": "2023", "V": "57334"},
        ]
        pib = eco.interpretar_pib_sidra(sidra_pib)
        self.assertEqual(validar_pib(pib), [])
        self.assertEqual(pib[0]["pib_mil_reais"], "497334")
        self.assertEqual(pib[0]["vab_servicos_privados_mil"], "200000")

        sidra_pop = [
            {"D5C": "Cod", "D5N": "Idade", "V": "Valor"},
            {"D5C": "100362", "D5N": "Total", "V": "19545"},
            {"D5C": "93086", "D5N": "15 a 19 anos", "V": "1500"},
            {"D5C": "93087", "D5N": "20 a 24 anos", "V": "1600"},
            {"D5C": "93088", "D5N": "25 a 29 anos", "V": "1500"},
            {"D5C": "93089", "D5N": "30 a 34 anos", "V": "1500"},
            {"D5C": "93090", "D5N": "35 a 39 anos", "V": "1400"},
            {"D5C": "93091", "D5N": "40 a 44 anos", "V": "1400"},
            {"D5C": "93092", "D5N": "45 a 49 anos", "V": "1300"},
            {"D5C": "93093", "D5N": "50 a 54 anos", "V": "1200"},
            {"D5C": "93094", "D5N": "55 a 59 anos", "V": "1100"},
            {"D5C": "93095", "D5N": "60 a 64 anos", "V": "900"},
        ]
        pop = eco.interpretar_populacao_censo(sidra_pop)
        self.assertEqual(pop["populacao_total"], 19545)
        self.assertEqual(pop["populacao_15_64"], 13400)

        sidra_taxa = [
            {"D3C": "Tri", "D3N": "Trimestre", "V": "Valor"},
            {"D3C": "202603", "D3N": "3º trimestre 2026", "V": "35.7"},
        ]
        sidra_pos = [
            {"D3C": "Tri", "D3N": "Trimestre", "D4C": "Pos", "D4N": "Nome", "V": "Valor"},
            {"D3C": "202603", "D3N": "3º trimestre 2026", "D4C": "96165", "D4N": "Total", "V": "3860"},
            {"D3C": "202603", "D3N": "3º trimestre 2026", "D4C": "96171", "D4N": "Conta própria", "V": "858"},
            {"D3C": "202603", "D3N": "3º trimestre 2026", "D4C": "31723", "D4N": "Sem carteira privado", "V": "585"},
            {"D3C": "202603", "D3N": "3º trimestre 2026", "D4C": "31726", "D4N": "Doméstico sem carteira", "V": "170"},
            {"D3C": "202603", "D3N": "3º trimestre 2026", "D4C": "31731", "D4N": "Familiar auxiliar", "V": "23"},
        ]
        pnad = eco.interpretar_pnad_goias(sidra_taxa, sidra_pos)
        self.assertEqual(pnad["ultimo_trimestre"], "3º trimestre 2026")
        self.assertEqual(pnad["taxa_informalidade_pct"], 35.7)
        self.assertEqual(pnad["conta_propria_mil"], 858)


class PainelEconomiaSegurancaEPublicado(unittest.TestCase):
    def test_texto_dos_dados_nao_fecha_o_script(self):
        html = painel_eco.gerar_html({"aviso": "</script><b>x</b>", "cnaes": []})
        self.assertNotIn("</script><b>x</b>", html)

    def test_arquivos_e_painel_publicados(self):
        pasta = RAIZ / "dados" / "profissao"
        arq_cnae = pasta / "empresas_cnae.csv"
        if not arq_cnae.exists():
            self.skipTest("carga econômica ainda não gerada")

        with arq_cnae.open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_EMPRESAS_CNAE)
            cnae = list(leitor)
        self.assertEqual(validar_empresas_cnae(cnae), [])

        with (pasta / "empresas_evolucao_anual.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_EMPRESAS_EVOLUCAO)
            evolucao = list(leitor)
        self.assertEqual(validar_empresas_evolucao(evolucao, cnae), [])

        with (pasta / "empresas_bairros.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_EMPRESAS_BAIRROS)
            bairros = list(leitor)
        self.assertEqual(validar_empresas_bairros(bairros, cnae), [])

        with (pasta / "pib_guapo.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_PIB)
            pib = list(leitor)
        self.assertEqual(validar_pib(pib), [])

        ctx = json.loads((pasta / "informalidade_contexto.json").read_text(encoding="utf-8"))
        self.assertEqual(validar_informalidade_contexto(ctx), [])
        self.assertEqual(ctx["codigo_ibge"], MUNICIPIO_IBGE)

        # Painel HTML publicado: sem recursos externos e sincronizado
        html_path = RAIZ / "painel" / "economia.html"
        html = html_path.read_text(encoding="utf-8")
        self.assertEqual(html, painel_eco.gerar_html(painel_eco.carregar()))
        self.assertIn("default-src 'none'", html)
        self.assertEqual(re.findall(r'src="(?!data:)[^"]*"', html), [])
        self.assertEqual(re.findall(r'<link[^>]+href="(?!data:)[^"]*"', html), [])
        self.assertEqual(re.findall(r"@import|url\((?!data:)|fetch\(", html), [])
        # Garantia LGPD: nenhum padrão de CNPJ formatado no HTML econômico agregado
        self.assertEqual(re.findall(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", html), [])


if __name__ == "__main__":
    unittest.main()
