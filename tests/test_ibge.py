"""Testes unitários e de integração (offline) do ingestor IBGE para Guapó - GO."""

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import baixar_ibge as ibge  # noqa: E402
from schema_ibge import (  # noqa: E402
    COLUNAS_PIRAMIDE,
    COLUNAS_RENDA_FAIXAS,
    COLUNAS_SANEAMENTO,
    FAIXAS_ESTRATEGICAS,
    MUNICIPIO_IBGE,
    validar_piramide,
    validar_renda_faixas,
    validar_resumo_demografico,
    validar_saneamento,
)

# --- Payloads sintéticos fieis às APIs oficiais do IBGE (Localidades + SIDRA) ---

MOCK_MUNICIPIO = {
    "id": 5209200,
    "nome": "Guapó",
    "microrregiao": {
        "id": 52010,
        "nome": "Goiânia",
        "mesorregiao": {
            "id": 5203,
            "nome": "Centro Goiano",
            "UF": {
                "id": 52,
                "sigla": "GO",
                "nome": "Goiás",
                "regiao": {"id": 5, "sigla": "CO", "nome": "Centro-Oeste"},
            },
        },
    },
    "regiao-imediata": {
        "id": 520001,
        "nome": "Goiânia",
        "regiao-intermediaria": {"id": 5201, "nome": "Goiânia"},
    },
}

MOCK_DISTRITOS = [{"id": 520920005, "nome": "Guapó"}]

MOCK_SIDRA_4714 = [
    {"D2C": "Var", "D2N": "Variável", "D3C": "Ano", "V": "Valor"},
    {"D2C": "93", "D2N": "População residente", "D3C": "2022", "V": "1000"},
    {"D2C": "6318", "D2N": "Área da unidade territorial", "D3C": "2022", "V": "500.000"},
    {"D2C": "614", "D2N": "Densidade demográfica", "D3C": "2022", "V": "2.00"},
]

MOCK_SIDRA_4709 = [
    {"D2C": "Var", "D2N": "Variável", "D3C": "Ano", "V": "Valor"},
    {"D2C": "93", "D2N": "População residente", "D3C": "2022", "V": "1000"},
    {"D2C": "5936", "D2N": "Variação absoluta", "D3C": "2022", "V": "200"},
    {"D2C": "10605", "D2N": "Taxa de crescimento geométrico", "D3C": "2022", "V": "2.50"},
]


def _montar_mock_9514():
    """Constrói resposta SIDRA 9514 com 21 faixas quinquenais (soma=1000) + ruído de idades simples."""
    faixas = [
        # 0-14 -> 240 (H=120, M=120)
        ("93070", "0 a 4 anos", 40, 40),
        ("93084", "5 a 9 anos", 40, 40),
        ("93085", "10 a 14 anos", 40, 40),
        # 15-29 -> 260 (H=130, M=130)
        ("93086", "15 a 19 anos", 45, 45),
        ("93087", "20 a 24 anos", 45, 45),
        ("93088", "25 a 29 anos", 40, 40),
        # 30-59 -> 360 (H=175, M=185)
        ("93089", "30 a 34 anos", 35, 35),
        ("93090", "35 a 39 anos", 35, 35),
        ("93091", "40 a 44 anos", 30, 35),
        ("93092", "45 a 49 anos", 30, 30),
        ("93093", "50 a 54 anos", 25, 25),
        ("93094", "55 a 59 anos", 20, 25),
        # 60+ -> 140 (H=65, M=75)
        ("93095", "60 a 64 anos", 20, 20),
        ("93096", "65 a 69 anos", 15, 18),
        ("93097", "70 a 74 anos", 12, 14),
        ("93098", "75 a 79 anos", 8, 10),
        ("49108", "80 a 84 anos", 5, 6),
        ("49109", "85 a 89 anos", 3, 4),
        ("60040", "90 a 94 anos", 1, 2),
        ("60041", "95 a 99 anos", 1, 1),
        ("6653", "100 anos ou mais", 0, 0),
    ]
    linhas = [{"D3C": "Ano", "D4C": "SexoC", "D4N": "Sexo", "D5C": "IdC", "D5N": "Idade", "V": "Valor"}]
    # Linha agregada Total + idades simples que devem ser ignoradas
    linhas.append({"D3C": "2022", "D4C": "6794", "D4N": "Total", "D5C": "100362", "D5N": "Total", "V": "1000"})
    linhas.append({"D3C": "2022", "D4C": "4", "D4N": "Homens", "D5C": "100362", "D5N": "Total", "V": "490"})
    linhas.append({"D3C": "2022", "D4C": "5", "D4N": "Mulheres", "D5C": "100362", "D5N": "Total", "V": "510"})
    linhas.append({"D3C": "2022", "D4C": "6794", "D4N": "Total", "D5C": "6558", "D5N": "1 ano", "V": "18"})
    for cod, nome, h, m in faixas:
        tot = h + m
        linhas.append({"D3C": "2022", "D4C": "6794", "D4N": "Total", "D5C": cod, "D5N": nome, "V": "-" if tot == 0 else str(tot)})
        linhas.append({"D3C": "2022", "D4C": "4", "D4N": "Homens", "D5C": cod, "D5N": nome, "V": "-" if h == 0 else str(h)})
        linhas.append({"D3C": "2022", "D4C": "5", "D4N": "Mulheres", "D5C": cod, "D5N": nome, "V": "-" if m == 0 else str(m)})
    return linhas


MOCK_SIDRA_10295 = [
    {"D2C": "Var", "D3C": "Ano", "D4C": "SexoC", "D4N": "Sexo", "V": "Valor"},
    {"D2C": "13604", "D3C": "2022", "D4C": "6794", "D4N": "Total", "V": "990"},
    {"D2C": "13604", "D3C": "2022", "D4C": "4", "D4N": "Homens", "V": "485"},
    {"D2C": "13604", "D3C": "2022", "D4C": "5", "D4N": "Mulheres", "V": "505"},
    {"D2C": "13431", "D3C": "2022", "D4C": "6794", "D4N": "Total", "V": "1250.50"},
    {"D2C": "13431", "D3C": "2022", "D4C": "4", "D4N": "Homens", "V": "1270.00"},
    {"D2C": "13431", "D3C": "2022", "D4C": "5", "D4N": "Mulheres", "V": "1231.00"},
    {"D2C": "13534", "D3C": "2022", "D4C": "6794", "D4N": "Total", "V": "950.00"},
    {"D2C": "13534", "D3C": "2022", "D4C": "4", "D4N": "Homens", "V": "960.00"},
    {"D2C": "13534", "D3C": "2022", "D4C": "5", "D4N": "Mulheres", "V": "940.00"},
]

MOCK_SIDRA_10296 = [
    {"D2C": "Var", "D3C": "Ano", "D6C": "ClsC", "D6N": "Classe", "V": "Valor"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9680", "D6N": "Total", "V": "990"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9692", "D6N": "Sem rendimento", "V": "20"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9681", "D6N": "Até 1/4 de salário mínimo", "V": "80"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9682", "D6N": "Mais de 1/4 a 1/2 salário mínimo", "V": "200"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9683", "D6N": "Mais de 1/2 a 1 salário mínimo", "V": "350"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9684", "D6N": "Mais de 1 a 2 salários mínimos", "V": "240"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9685", "D6N": "Mais de 2 a 3 salários mínimos", "V": "60"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9686", "D6N": "Mais de 3 a 5 salários mínimos", "V": "30"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9687", "D6N": "Mais de 5 a 10 salários mínimos", "V": "10"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9688", "D6N": "Mais de 10 a 15 salários mínimos", "V": "-"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9689", "D6N": "Mais de 15 a 20 salários mínimos", "V": "-"},
    {"D2C": "13604", "D3C": "2022", "D6C": "9690", "D6N": "Mais de 20 salários mínimos", "V": "-"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9680", "D6N": "Total", "V": "100.00"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9692", "D6N": "Sem rendimento", "V": "2.02"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9681", "D6N": "Até 1/4 de salário mínimo", "V": "8.08"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9682", "D6N": "Mais de 1/4 a 1/2 salário mínimo", "V": "20.20"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9683", "D6N": "Mais de 1/2 a 1 salário mínimo", "V": "35.35"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9684", "D6N": "Mais de 1 a 2 salários mínimos", "V": "24.24"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9685", "D6N": "Mais de 2 a 3 salários mínimos", "V": "6.06"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9686", "D6N": "Mais de 3 a 5 salários mínimos", "V": "3.03"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9687", "D6N": "Mais de 5 a 10 salários mínimos", "V": "1.01"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9688", "D6N": "Mais de 10 a 15 salários mínimos", "V": "-"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9689", "D6N": "Mais de 15 a 20 salários mínimos", "V": "-"},
    {"D2C": "1013604", "D3C": "2022", "D6C": "9690", "D6N": "Mais de 20 salários mínimos", "V": "-"},
]

MOCK_SIDRA_6803 = [
    {"D2C": "Var", "D3C": "Ano", "D4C": "CatC", "D4N": "Categoria", "V": "Valor"},
    {"D2C": "381", "D3C": "2022", "D4C": "72129", "D4N": "Total", "V": "400"},
    {"D2C": "381", "D3C": "2022", "D4C": "72144", "D4N": "Possui ligação à rede geral e a utiliza como forma principal", "V": "330"},
    {"D2C": "381", "D3C": "2022", "D4C": "72145", "D4N": "Possui ligação à rede geral, mas utiliza principalmente outra forma", "V": "20"},
    {"D2C": "381", "D3C": "2022", "D4C": "72146", "D4N": "Subcategoria poço artesiano (deve ser ignorada)", "V": "20"},
    {"D2C": "381", "D3C": "2022", "D4C": "72153", "D4N": "Não possui ligação com a rede geral", "V": "50"},
    {"D2C": "381", "D3C": "2022", "D4C": "72154", "D4N": "Subcategoria sem rede (deve ser ignorada)", "V": "50"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72129", "D4N": "Total", "V": "100.00"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72144", "D4N": "Possui ligação à rede geral e a utiliza como forma principal", "V": "82.50"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72145", "D4N": "Possui ligação à rede geral, mas utiliza principalmente outra forma", "V": "5.00"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72153", "D4N": "Não possui ligação com a rede geral", "V": "12.50"},
]

MOCK_SIDRA_6805 = [
    {"D2C": "Var", "D3C": "Ano", "D4C": "CatC", "D4N": "Categoria", "V": "Valor"},
    {"D2C": "381", "D3C": "2022", "D4C": "46292", "D4N": "Total", "V": "400"},
    {"D2C": "381", "D3C": "2022", "D4C": "46290", "D4N": "Subtotal rede + fossa ligada (deve ser ignorado)", "V": "200"},
    {"D2C": "381", "D3C": "2022", "D4C": "72110", "D4N": "Rede geral ou pluvial", "V": "180"},
    {"D2C": "381", "D3C": "2022", "D4C": "72111", "D4N": "Fossa séptica ou fossa filtro ligada à rede", "V": "20"},
    {"D2C": "381", "D3C": "2022", "D4C": "72112", "D4N": "Fossa séptica ou fossa filtro não ligada à rede", "V": "100"},
    {"D2C": "381", "D3C": "2022", "D4C": "72113", "D4N": "Fossa rudimentar ou buraco", "V": "90"},
    {"D2C": "381", "D3C": "2022", "D4C": "92858", "D4N": "Vala", "V": "4"},
    {"D2C": "381", "D3C": "2022", "D4C": "72114", "D4N": "Rio, lago, córrego ou mar", "V": "1"},
    {"D2C": "381", "D3C": "2022", "D4C": "72115", "D4N": "Outra forma", "V": "3"},
    {"D2C": "381", "D3C": "2022", "D4C": "92861", "D4N": "Não tinham banheiro nem sanitário", "V": "2"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72110", "D4N": "Rede geral ou pluvial", "V": "45.00"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72111", "D4N": "Fossa séptica ou fossa filtro ligada à rede", "V": "5.00"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72112", "D4N": "Fossa séptica ou fossa filtro não ligada à rede", "V": "25.00"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72113", "D4N": "Fossa rudimentar ou buraco", "V": "22.50"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "92858", "D4N": "Vala", "V": "1.00"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72114", "D4N": "Rio, lago, córrego ou mar", "V": "0.25"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72115", "D4N": "Outra forma", "V": "0.75"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "92861", "D4N": "Não tinham banheiro nem sanitário", "V": "0.50"},
]

MOCK_SIDRA_6892 = [
    {"D2C": "Var", "D3C": "Ano", "D4C": "CatC", "D4N": "Categoria", "V": "Valor"},
    {"D2C": "381", "D3C": "2022", "D4C": "10972", "D4N": "Total", "V": "400"},
    {"D2C": "381", "D3C": "2022", "D4C": "2520", "D4N": "Coletado (subtotal ignorado)", "V": "380"},
    {"D2C": "381", "D3C": "2022", "D4C": "72120", "D4N": "Coletado no domicílio por serviço de limpeza", "V": "350"},
    {"D2C": "381", "D3C": "2022", "D4C": "72121", "D4N": "Depositado em caçamba de serviço de limpeza", "V": "30"},
    {"D2C": "381", "D3C": "2022", "D4C": "72122", "D4N": "Queimado na propriedade", "V": "16"},
    {"D2C": "381", "D3C": "2022", "D4C": "72123", "D4N": "Enterrado na propriedade", "V": "3"},
    {"D2C": "381", "D3C": "2022", "D4C": "72124", "D4N": "Jogado em terreno baldio, encosta ou área pública", "V": "-"},
    {"D2C": "381", "D3C": "2022", "D4C": "1091", "D4N": "Outro destino", "V": "1"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72120", "D4N": "Coletado no domicílio por serviço de limpeza", "V": "87.50"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72121", "D4N": "Depositado em caçamba de serviço de limpeza", "V": "7.50"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72122", "D4N": "Queimado na propriedade", "V": "4.00"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72123", "D4N": "Enterrado na propriedade", "V": "0.75"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "72124", "D4N": "Jogado em terreno baldio, encosta ou área pública", "V": "-"},
    {"D2C": "1000381", "D3C": "2022", "D4C": "1091", "D4N": "Outro destino", "V": "0.25"},
]


def _criar_buscador_simulado(overrides=None):
    """Cria buscador HTTP determinístico simulando todos os endpoints IBGE."""
    rotas = {
        "/distritos": MOCK_DISTRITOS,
        "/localidades/municipios/": MOCK_MUNICIPIO,
        "/t/4714/": MOCK_SIDRA_4714,
        "/t/4709/": MOCK_SIDRA_4709,
        "/t/9514/": _montar_mock_9514(),
        "/t/10295/": MOCK_SIDRA_10295,
        "/t/10296/": MOCK_SIDRA_10296,
        "/t/6803/": MOCK_SIDRA_6803,
        "/t/6805/": MOCK_SIDRA_6805,
        "/t/6892/": MOCK_SIDRA_6892,
    }
    if overrides:
        rotas.update(overrides)

    chamadas = []

    def buscador(url):
        chamadas.append(url)
        for padrao, resposta in rotas.items():
            if padrao in url:
                if isinstance(resposta, Exception):
                    raise resposta
                return resposta
        raise AssertionError(f"URL inesperada no teste de integração: {url}")

    return buscador, chamadas


class TestesLocalidadeEDemografia(unittest.TestCase):
    def test_localidade_valida_e_rejeita_codigo_invalido(self):
        loc = ibge.interpretar_localidade(MOCK_MUNICIPIO, MOCK_DISTRITOS)
        self.assertEqual(loc["municipio"], "Guapó")
        self.assertEqual(loc["uf_sigla"], "GO")
        self.assertEqual(loc["regiao"], "Centro-Oeste")
        self.assertEqual(loc["distritos"], ["Guapó"])

        # Código 5209201 devolve lista vazia na API de Localidades do IBGE
        with self.assertRaises(RuntimeError):
            ibge.interpretar_localidade([], [])
        with self.assertRaises(RuntimeError):
            ibge.interpretar_localidade({"id": 5209201, "nome": "Outro"}, [])

    def test_demografia_basica_4714_e_4709(self):
        dem = ibge.interpretar_demografia_basica(MOCK_SIDRA_4714, MOCK_SIDRA_4709)
        self.assertEqual(dem["populacao_total"], 1000)
        self.assertAlmostEqual(dem["area_km2"], 500.0)
        self.assertAlmostEqual(dem["densidade_demografica"], 2.0)
        self.assertEqual(dem["variacao_populacao_2010_2022"], 200)
        self.assertAlmostEqual(dem["taxa_crescimento_geometrico_pct"], 2.5)


class TestesPiramideEtaria(unittest.TestCase):
    def test_agrega_21_faixas_quinquenais_nas_4_faixas_estrategicas_por_sexo(self):
        linhas, faixas_resumo = ibge.interpretar_piramide_etaria(_montar_mock_9514())
        self.assertEqual(validar_piramide(linhas, populacao_esperada=1000), [])
        self.assertEqual(tuple(faixas_resumo.keys()), FAIXAS_ESTRATEGICAS)
        self.assertEqual(faixas_resumo["0-14"]["populacao"], 240)
        self.assertEqual(faixas_resumo["15-29"]["populacao"], 260)
        self.assertEqual(faixas_resumo["30-59"]["populacao"], 360)
        self.assertEqual(faixas_resumo["60+"]["populacao"], 140)
        self.assertAlmostEqual(faixas_resumo["0-14"]["percentual"], 24.0)

        # 4 faixas estratégicas × 3 sexos + 21 quinquenais × 3 sexos = 75 linhas
        self.assertEqual(len(linhas), 75)

    def test_validar_piramide_rejeita_soma_inconsistente_e_sexo_desbalanceado(self):
        linhas, _ = ibge.interpretar_piramide_etaria(_montar_mock_9514())
        self.assertTrue(validar_piramide(linhas, populacao_esperada=999))

        quebrada = [dict(r) for r in linhas]
        for r in quebrada:
            if r["granulacao"] == "faixa_estrategica" and r["faixa_etaria"] == "0-14" and r["sexo"] == "Homens":
                r["populacao"] = "999"
        self.assertTrue(validar_piramide(quebrada, populacao_esperada=1000))


class TestesRendaESaneamento(unittest.TestCase):
    def test_renda_per_capita_10295_total_e_por_sexo(self):
        renda = ibge.interpretar_renda_per_capita(MOCK_SIDRA_10295)
        self.assertEqual(renda["universo_moradores"], 990)
        self.assertAlmostEqual(renda["renda_domiciliar_per_capita_media"], 1250.50)
        self.assertAlmostEqual(renda["renda_domiciliar_per_capita_mediana"], 950.00)
        self.assertAlmostEqual(renda["por_sexo"]["Homens"]["media"], 1270.00)
        self.assertAlmostEqual(renda["por_sexo"]["Mulheres"]["mediana"], 940.00)

    def test_renda_faixas_10296_simbolos_ibge_e_limiares_vulnerabilidade(self):
        linhas, vuln = ibge.interpretar_renda_faixas(MOCK_SIDRA_10296)
        self.assertEqual(validar_renda_faixas(linhas, moradores_esperados=990), [])
        self.assertEqual(len(linhas), 11)
        # Sem rendimento (20) + Até 1/4 SM (80) = 100; + 1/4 a 1/2 SM (200) = 300
        self.assertEqual(vuln["moradores_ate_quarto_sm_ou_sem_renda"], 100)
        self.assertEqual(vuln["moradores_ate_meio_sm_ou_sem_renda"], 300)
        self.assertAlmostEqual(vuln["pct_moradores_ate_meio_sm_ou_sem_renda"], 30.30)

        # Símbolo "-" vira 0 preservando simbolo="-"
        cls_20 = [r for r in linhas if r["codigo_classe"] == "9690"][0]
        self.assertEqual(cls_20["moradores"], "0")
        self.assertEqual(cls_20["simbolo"], "-")

        # Símbolo "..." (indisponível) nunca vira zero
        sidra_indisp = [dict(r) for r in MOCK_SIDRA_10296]
        for r in sidra_indisp:
            if r.get("D6C") == "9690":
                r["V"] = "..."
        linhas_indisp, _ = ibge.interpretar_renda_faixas(sidra_indisp)
        cls_indisp = [r for r in linhas_indisp if r["codigo_classe"] == "9690"][0]
        self.assertEqual(cls_indisp["moradores"], "")
        self.assertEqual(cls_indisp["simbolo"], "...")

    def test_saneamento_6803_6805_6892_ignora_subtotais_e_marca_vulnerabilidade(self):
        linhas, resumo = ibge.interpretar_saneamento(MOCK_SIDRA_6803, MOCK_SIDRA_6805, MOCK_SIDRA_6892)
        self.assertEqual(validar_saneamento(linhas, domicilios_esperados=400), [])
        self.assertEqual(resumo["domicilios_particulares_permanentes_ocupados"], 400)
        self.assertEqual(resumo["domicilios_sem_rede_agua"], 50)
        self.assertAlmostEqual(resumo["pct_domicilios_sem_rede_agua"], 12.50)
        self.assertEqual(resumo["domicilios_esgotamento_inadequado"], 100)
        self.assertAlmostEqual(resumo["pct_domicilios_esgotamento_inadequado"], 25.00)
        self.assertEqual(resumo["domicilios_sem_coleta_lixo"], 20)
        self.assertAlmostEqual(resumo["pct_domicilios_sem_coleta_lixo"], 5.00)


class TestesIntegracaoApiIBGE(unittest.TestCase):
    def test_executar_ingestao_ponta_a_ponta_com_api_simulada(self):
        buscador, chamadas = _criar_buscador_simulado()
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "ibge"
            resumo = ibge.executar_ingestao(destino, buscador=buscador)

            self.assertEqual(len(chamadas), 10)
            self.assertEqual(validar_resumo_demografico(resumo), [])

            for nome in (
                "demografia_resumo.json",
                "piramide_etaria.csv",
                "renda_faixas.csv",
                "domicilios_saneamento.csv",
                "fontes_ibge.json",
            ):
                self.assertTrue((destino / nome).exists(), f"arquivo ausente: {nome}")

            with (destino / "piramide_etaria.csv").open(encoding="utf-8-sig", newline="") as f:
                leitor = csv.DictReader(f)
                self.assertEqual(leitor.fieldnames, COLUNAS_PIRAMIDE)
                self.assertEqual(validar_piramide(list(leitor), populacao_esperada=1000), [])

            with (destino / "renda_faixas.csv").open(encoding="utf-8-sig", newline="") as f:
                leitor = csv.DictReader(f)
                self.assertEqual(leitor.fieldnames, COLUNAS_RENDA_FAIXAS)
                self.assertEqual(validar_renda_faixas(list(leitor), moradores_esperados=990), [])

            with (destino / "domicilios_saneamento.csv").open(encoding="utf-8-sig", newline="") as f:
                leitor = csv.DictReader(f)
                self.assertEqual(leitor.fieldnames, COLUNAS_SANEAMENTO)
                self.assertEqual(validar_saneamento(list(leitor), domicilios_esperados=400), [])

            fontes = json.loads((destino / "fontes_ibge.json").read_text(encoding="utf-8"))
            self.assertEqual(fontes["codigo_ibge"], MUNICIPIO_IBGE)
            self.assertEqual(len(fontes["fontes"]), 10)

    def test_executar_ingestao_aborta_sem_gravar_em_erro_http_ou_inconsistencia(self):
        # 1. Falha HTTP numa tabela SIDRA -> nada pode ser gravado
        buscador_erro, _ = _criar_buscador_simulado({"/t/10296/": RuntimeError("HTTP 503")})
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "ibge"
            with self.assertRaises(RuntimeError):
                ibge.executar_ingestao(destino, buscador=buscador_erro)
            self.assertFalse(destino.exists())

        # 2. População divergente entre 4714 (1000) e 9514 (alterada) -> aborta sem gravar
        mock_9514_errado = _montar_mock_9514()
        for r in mock_9514_errado:
            if r.get("D5C") == "93070" and r.get("D4C") == "6794":
                r["V"] = "999"
        buscador_div, _ = _criar_buscador_simulado({"/t/9514/": mock_9514_errado})
        with tempfile.TemporaryDirectory() as tmp:
            destino = Path(tmp) / "ibge"
            with self.assertRaises(ValueError):
                ibge.executar_ingestao(destino, buscador=buscador_div)
            self.assertFalse(destino.exists())


class TestesArquivosIBGEPublicados(unittest.TestCase):
    def test_arquivos_publicados_validos_e_consistentes(self):
        pasta = RAIZ / "dados" / "ibge"
        arq_resumo = pasta / "demografia_resumo.json"
        if not arq_resumo.exists():
            self.skipTest("carga demográfica IBGE ainda não gerada")

        resumo = json.loads(arq_resumo.read_text(encoding="utf-8"))
        self.assertEqual(validar_resumo_demografico(resumo), [])
        self.assertEqual(resumo["codigo_ibge"], MUNICIPIO_IBGE)

        pop = resumo["demografia"]["populacao_total"]
        moradores = resumo["renda"]["universo_moradores"]
        domicilios = resumo["vulnerabilidade"]["domicilios_particulares_permanentes_ocupados"]

        with (pasta / "piramide_etaria.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_PIRAMIDE)
            self.assertEqual(validar_piramide(list(leitor), populacao_esperada=pop), [])

        with (pasta / "renda_faixas.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_RENDA_FAIXAS)
            self.assertEqual(validar_renda_faixas(list(leitor), moradores_esperados=moradores), [])

        with (pasta / "domicilios_saneamento.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_SANEAMENTO)
            self.assertEqual(validar_saneamento(list(leitor), domicilios_esperados=domicilios), [])

        fontes = json.loads((pasta / "fontes_ibge.json").read_text(encoding="utf-8"))
        self.assertEqual(fontes["codigo_ibge"], MUNICIPIO_IBGE)
        self.assertGreaterEqual(len(fontes["fontes"]), 10)


if __name__ == "__main__":
    unittest.main()
