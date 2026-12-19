"""Testes do mapeamento georreferenciado das escolas de Guapó. Não acessam a rede."""

import csv
import json
import math
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import baixar_escolas as esc  # noqa: E402
from curadoria_escolas import CURADORIA_ESCOLAS, normalizar_bairro  # noqa: E402
from schema_escolas import (  # noqa: E402
    BBOX_GUAPO,
    CAMPOS_INFRA,
    COLUNAS_ESCOLAS,
    DEPENDENCIAS_PUBLICAS,
    ETAPAS_ACEITAS,
    MUNICIPIO,
    distancia_haversine_km,
    envoltoria_convexa,
    ponto_no_poligono,
    validar_consistencia_csv_geojson,
    validar_geojson_bairros,
    validar_geojson_escolas,
)

# Polígono retangular sintético representando Guapó para testes unitários offline
POLIGONO_GUAPO_TESTE = {
    "type": "Polygon",
    "coordinates": [[
        [-49.75, -16.98],
        [-49.45, -16.98],
        [-49.45, -16.78],
        [-49.75, -16.78],
        [-49.75, -16.98],
    ]],
}


def feature_escola(
    codigo="52038564",
    nome="ESCOLA MUNICIPAL PADRE CONRADO",
    lon=-49.531833,
    lat=-16.831777,
    dependencia="Municipal",
    localizacao="Urbana",
    tipo_unidade="Escola Municipal",
    bairro="Centro",
    nucleo="Sede de Guapó",
    etapas=None,
    infra=None,
    bairros_atendidos=None,
    cep="75350-000",
    endereco="AVENIDA ABEL DE OLIVEIRA, 416",
):
    etapas = ["Pré-escola", "Ensino Fundamental - Anos Iniciais"] if etapas is None else etapas
    infra_base = {
        "biblioteca": True,
        "sala_leitura": False,
        "biblioteca_ou_sala_leitura": True,
        "sala_informatica": False,
        "quadra_esportes": True,
        "quadra_esportes_coberta": True,
        "quadra_esportes_descoberta": False,
        "alimentacao_escolar": True,
        "internet": True,
        "internet_alunos": False,
        "refeitorio": True,
        "parque_infantil": False,
        "acessibilidade_pcd": True,
    }
    if infra:
        infra_base.update(infra)
    return {
        "type": "Feature",
        "id": codigo,
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {
            "codigo_escola": codigo,
            "codigo_ibge": MUNICIPIO,
            "escola": nome,
            "tipo_unidade": tipo_unidade,
            "dependencia": dependencia,
            "localizacao": localizacao,
            "situacao": "Em atividade",
            "endereco": endereco,
            "cep": cep,
            "bairro": bairro,
            "bairro_censo": bairro.upper(),
            "nucleo": nucleo,
            "latitude": lat,
            "longitude": lon,
            "origem_coordenada": "IBGE CNEFE 2022",
            "cod_unico_endereco_cnefe": "999999",
            "etapas_ensino": etapas,
            "oferece_creche": "Creche" in etapas,
            "infraestrutura": infra_base,
            "bairros_atendidos": [bairro] if bairros_atendidos is None else bairros_atendidos,
            "ano_censo": 2025,
            "fonte": "INEP, Censo Escolar 2025; IBGE, CNEFE 2022",
        },
    }


def colecao_escolas(features):
    return {
        "type": "FeatureCollection",
        "name": "escolas_publicas_guapo",
        "metadata": {
            "codigo_ibge": MUNICIPIO,
            "municipio": "Guapó",
            "uf": "GO",
            "ano_censo": 2025,
            "crs": "EPSG:4326",
            "data_geracao": "2026-12-19",
            "total_escolas": len(features),
        },
        "features": features,
    }


def linha_censo_2025(**mudancas):
    base = {
        "NU_ANO_CENSO": "2025",
        "CO_MUNICIPIO": MUNICIPIO,
        "CO_ENTIDADE": "52038564",
        "NO_ENTIDADE": "ESCOLA MUNICIPAL PADRE CONRADO",
        "TP_DEPENDENCIA": "3",
        "TP_LOCALIZACAO": "1",
        "TP_SITUACAO_FUNCIONAMENTO": "1",
        "IN_BIBLIOTECA": "1",
        "IN_SALA_LEITURA": "0",
        "IN_BIBLIOTECA_SALA_LEITURA": "1",
        "IN_LABORATORIO_INFORMATICA": "0",
        "IN_QUADRA_ESPORTES": "1",
        "IN_QUADRA_ESPORTES_COBERTA": "1",
        "IN_QUADRA_ESPORTES_DESCOBERTA": "0",
        "IN_ALIMENTACAO": "1",
        "IN_INTERNET": "1",
        "IN_INTERNET_ALUNOS": "0",
        "IN_REFEITORIO": "1",
        "IN_PARQUE_INFANTIL": "0",
        "IN_ACESSIBILIDADE_INEXISTENTE": "0",
        "IN_COMUM_CRECHE": "0",
        "IN_COMUM_PRE": "1",
        "IN_COMUM_FUND_AI": "1",
        "IN_COMUM_FUND_AF": "0",
        "IN_COMUM_MEDIO_MEDIO": "0",
        "IN_COMUM_MEDIO_INTEGRADO": "0",
        "IN_COMUM_MEDIO_NORMAL": "0",
        "IN_COMUM_MEDIO_FIC": "0",
        "IN_COMUM_EJA_FUND": "0",
        "IN_COMUM_EJA_MEDIO": "0",
        "IN_PROFISSIONALIZANTE": "0",
        "IN_COMUM_PROF": "0",
        "IN_ESPECIAL_EXCLUSIVA": "0",
        "IN_ESP_EXCLUSIVA_CRECHE": "0",
        "IN_ESP_EXCLUSIVA_PRE": "0",
        "IN_ESP_EXCLUSIVA_FUND_AI": "0",
        "IN_ESP_EXCLUSIVA_FUND_AF": "0",
        "TP_AEE": "0",
    }
    return base | mudancas


class GeometriaEGeolocalizacao(unittest.TestCase):
    def test_ponto_no_poligono_basico_borda_buraco_e_multipoligono(self):
        quadrado = {
            "type": "Polygon",
            "coordinates": [[
                [-50.0, -17.0], [-49.0, -17.0], [-49.0, -16.0], [-50.0, -16.0], [-50.0, -17.0],
            ]],
        }
        self.assertTrue(ponto_no_poligono(-49.5, -16.5, quadrado))
        self.assertTrue(ponto_no_poligono(-50.0, -16.5, quadrado))  # sobre a borda
        self.assertFalse(ponto_no_poligono(-48.5, -16.5, quadrado))
        self.assertFalse(ponto_no_poligono(-49.5, -17.5, quadrado))

        com_buraco = {
            "type": "Polygon",
            "coordinates": [
                quadrado["coordinates"][0],
                [[-49.6, -16.6], [-49.4, -16.6], [-49.4, -16.4], [-49.6, -16.4], [-49.6, -16.6]],
            ],
        }
        self.assertFalse(ponto_no_poligono(-49.5, -16.5, com_buraco))  # dentro do buraco
        self.assertTrue(ponto_no_poligono(-49.8, -16.8, com_buraco))  # no anel externo

        multipoligono = {
            "type": "MultiPolygon",
            "coordinates": [
                quadrado["coordinates"],
                [[[-48.0, -17.0], [-47.0, -17.0], [-47.0, -16.0], [-48.0, -16.0], [-48.0, -17.0]]],
            ],
        }
        self.assertTrue(ponto_no_poligono(-47.5, -16.5, multipoligono))
        self.assertFalse(ponto_no_poligono(-48.5, -16.5, multipoligono))

    def test_distancia_haversine_km(self):
        self.assertAlmostEqual(distancia_haversine_km(-16.83, -49.53, -16.83, -49.53), 0.0, places=6)
        # Sede de Guapó até Posselândia (~16-18 km)
        dist = distancia_haversine_km(-16.831777, -49.531833, -16.915214, -49.661143)
        self.assertGreater(dist, 15.0)
        self.assertLess(dist, 18.0)

    def test_envoltoria_convexa_fechada_e_anti_horaria(self):
        pontos = [
            (-49.54, -16.84), (-49.52, -16.84), (-49.52, -16.82),
            (-49.54, -16.82), (-49.53, -16.83),  # ponto interno
        ]
        anel = envoltoria_convexa(pontos)
        self.assertEqual(anel[0], anel[-1])  # anel fechado RFC 7946
        self.assertEqual(len(anel), 5)  # 4 vértices + fechamento
        # Área orientada (shoelace) positiva => sentido anti-horário (CCW)
        area2 = sum(
            anel[i][0] * anel[i + 1][1] - anel[i + 1][0] * anel[i][1]
            for i in range(len(anel) - 1)
        )
        self.assertGreater(area2, 0)

        # Casos degenerados (< 3 pontos ou colineares)
        self.assertEqual(envoltoria_convexa([(-49.53, -16.83)]), [])
        self.assertEqual(envoltoria_convexa([(-49.53, -16.83), (-49.52, -16.83)]), [])
        self.assertEqual(
            envoltoria_convexa([(-49.54, -16.83), (-49.53, -16.83), (-49.52, -16.83)]), []
        )


class ValidacaoGeoJSONEscolas(unittest.TestCase):
    def test_aceita_geojson_valido_urbano_e_rural(self):
        urbana = feature_escola(codigo="52038564", localizacao="Urbana")
        rural = feature_escola(
            codigo="52099999",
            nome="ESCOLA MUNICIPAL RURAL DO RIBEIRAO",
            lon=-49.65,
            lat=-16.90,
            localizacao="Rural",
            bairro="Zona Rural",
            nucleo="Zona Rural",
            etapas=["Creche", "Pré-escola"],
            tipo_unidade="Creche / CMEI",
        )
        fc = colecao_escolas([urbana, rural])
        self.assertEqual(validar_geojson_escolas(fc, POLIGONO_GUAPO_TESTE), [])

    def test_rejeita_coordenadas_invalidas_invertidas_ou_fora_de_guapo(self):
        # 1. Coordenadas invertidas [lat, lon]
        invertida = feature_escola()
        invertida["geometry"]["coordinates"] = [-16.831777, -49.531833]
        self.assertTrue(validar_geojson_escolas(colecao_escolas([invertida]), POLIGONO_GUAPO_TESTE))

        # 2. Fora da faixa WGS84
        fora_wgs = feature_escola(lon=-200.0, lat=-16.83)
        self.assertTrue(validar_geojson_escolas(colecao_escolas([fora_wgs]), POLIGONO_GUAPO_TESTE))

        # 3. Dentro do BBOX grosseiro, mas fora do polígono de Guapó
        # BBOX vai até -49.35; polígono de teste termina em -49.45
        fora_poligono = feature_escola(lon=-49.40, lat=-16.85)
        self.assertEqual(validar_geojson_escolas(colecao_escolas([fora_poligono])), [])
        self.assertTrue(
            validar_geojson_escolas(colecao_escolas([fora_poligono]), POLIGONO_GUAPO_TESTE)
        )

        # 4. NaN / Infinito
        com_nan = feature_escola(lon=math.nan, lat=-16.83)
        self.assertTrue(validar_geojson_escolas(colecao_escolas([com_nan]), POLIGONO_GUAPO_TESTE))

        # 5. Divergência entre geometry.coordinates e properties.latitude/longitude
        divergente = feature_escola()
        divergente["properties"]["latitude"] = -16.90
        self.assertTrue(validar_geojson_escolas(colecao_escolas([divergente]), POLIGONO_GUAPO_TESTE))

    def test_rejeita_coordenadas_duplicadas_e_codigo_duplicado(self):
        a = feature_escola(codigo="52038564", lon=-49.531833, lat=-16.831777)
        b = feature_escola(codigo="52038548", nome="OUTRA ESCOLA", lon=-49.531833, lat=-16.831777)
        self.assertTrue(validar_geojson_escolas(colecao_escolas([a, b]), POLIGONO_GUAPO_TESTE))

        c = feature_escola(codigo="52038564", lon=-49.535, lat=-16.835)
        self.assertTrue(validar_geojson_escolas(colecao_escolas([a, c]), POLIGONO_GUAPO_TESTE))

    def test_rejeita_violacoes_de_schema_e_invariantes_de_infraestrutura(self):
        casos = {
            "escola privada fora de escopo": feature_escola(dependencia="Privada"),
            "codigo de outro estado": feature_escola(codigo="11000001"),
            "etapa desconhecida": feature_escola(etapas=["Doutorado"]),
            "etapas vazias": feature_escola(etapas=[]),
            "biblioteca sem biblioteca_ou_sala_leitura": feature_escola(
                infra={"biblioteca": True, "biblioteca_ou_sala_leitura": False}
            ),
            "quadra coberta sem quadra_esportes": feature_escola(
                infra={"quadra_esportes": False, "quadra_esportes_coberta": True}
            ),
            "infraestrutura com string em vez de bool": feature_escola(
                infra={"alimentacao_escolar": "sim"}
            ),
            "cep malformado": feature_escola(cep="75350000"),
        }
        for nome, feat in casos.items():
            with self.subTest(nome):
                self.assertTrue(
                    validar_geojson_escolas(colecao_escolas([feat]), POLIGONO_GUAPO_TESTE)
                )

    def test_aceita_none_em_infraestrutura_sem_confundir_com_false(self):
        feat = feature_escola(infra={"internet_alunos": None, "refeitorio": None})
        self.assertEqual(validar_geojson_escolas(colecao_escolas([feat]), POLIGONO_GUAPO_TESTE), [])


class PipelineOffline(unittest.TestCase):
    def test_interpretar_escola_censo_2025_com_endereco_2024_e_fallback(self):
        cnefe = {
            "1001": {
                "COD_UNICO_ENDERECO": "1001",
                "LATITUDE": "-16.831777",
                "LONGITUDE": "-49.531833",
                "DSC_LOCALIDADE": "CENTRO",
            },
            "1002": {
                "COD_UNICO_ENDERECO": "1002",
                "LATITUDE": "-16.838157",
                "LONGITUDE": "-49.520609",
                "DSC_LOCALIDADE": "RESIDENCIAL BANDEIRAS",
            },
        }
        curadoria = {
            "52038564": {
                "cod_unico_endereco_cnefe": "1001",
                "bairro": "Centro",
                "nucleo": "Sede de Guapó",
            },
            "52109925": {
                "cod_unico_endereco_cnefe": "1002",
                "bairro": "Residencial Bandeiras",
                "nucleo": "Sede de Guapó",
                "endereco_fallback": "RUA 11 ESQ C/ RUA 06, QUADRA 08, S/N",
                "cep_fallback": "75354-000",
            },
        }
        linha_2024 = {
            "DS_ENDERECO": "AVENIDA ABEL DE OLIVEIRA",
            "NU_ENDERECO": "416",
            "DS_COMPLEMENTO": "",
            "NO_BAIRRO": "CENTRO",
            "CO_CEP": "75350000",
        }

        e1 = esc.interpretar_escola_censo(linha_censo_2025(), linha_2024, curadoria, cnefe)
        self.assertEqual(e1["endereco"], "AVENIDA ABEL DE OLIVEIRA, 416")
        self.assertEqual(e1["cep"], "75350-000")
        self.assertEqual(e1["bairro"], "Centro")
        self.assertTrue(e1["infraestrutura"]["biblioteca"])
        self.assertTrue(e1["infraestrutura"]["alimentacao_escolar"])
        self.assertFalse(e1["oferece_creche"])

        # Nova escola de 2025 ausente em 2024 -> usa fallback auditado da curadoria
        linha_nova = linha_censo_2025(
            CO_ENTIDADE="52109925",
            NO_ENTIDADE="ESCOLA MUNICIPAL VICENTINA FORTUNATA DE OLIVEIRA",
            IN_COMUM_CRECHE="1",
            IN_LABORATORIO_INFORMATICA="",
        )
        e2 = esc.interpretar_escola_censo(linha_nova, None, curadoria, cnefe)
        self.assertEqual(e2["endereco"], "RUA 11 ESQ C/ RUA 06, QUADRA 08, S/N")
        self.assertEqual(e2["cep"], "75354-000")
        self.assertEqual(e2["bairro"], "Residencial Bandeiras")
        self.assertTrue(e2["oferece_creche"])
        self.assertIn("Creche", e2["etapas_ensino"])
        self.assertIsNone(e2["infraestrutura"]["sala_informatica"])

    def test_interrompe_em_escola_sem_curadoria_ou_flag_desconhecida(self):
        with self.assertRaises(RuntimeError):
            esc.interpretar_escola_censo(
                linha_censo_2025(CO_ENTIDADE="52999999"), None, {}, {}
            )

        cnefe = {"1": {"COD_UNICO_ENDERECO": "1", "LATITUDE": "-16.83", "LONGITUDE": "-49.53"}}
        curadoria = {"52038564": {"cod_unico_endereco_cnefe": "1", "bairro": "Centro",
                                  "nucleo": "Sede de Guapó", "endereco_fallback": "RUA A"}}
        with self.assertRaises(RuntimeError):
            esc.interpretar_escola_censo(
                linha_censo_2025(IN_BIBLIOTECA="9"), None, curadoria, cnefe
            )

    def test_desambiguacao_centro_sede_vs_posselandia(self):
        self.assertEqual(normalizar_bairro("CENTRO", -16.835, -49.535), ("Centro", "Sede de Guapó"))
        self.assertEqual(
            normalizar_bairro("CENTRO", -16.915, -49.661), ("Posselândia", "Posselândia")
        )
        self.assertEqual(
            normalizar_bairro("BANDEIRA", -16.840, -49.520),
            ("Residencial Bandeiras", "Sede de Guapó"),
        )
        self.assertEqual(
            normalizar_bairro("JARDM DOS IPES", -16.916, -49.663),
            ("Jardim dos Ipês", "Posselândia"),
        )

    def test_construir_bairros_atendidos_e_mapa_html(self):
        e_centro = {
            "codigo_escola": "52038564",
            "codigo_ibge": MUNICIPIO,
            "escola": "ESCOLA MUNICIPAL PADRE CONRADO",
            "tipo_unidade": "Escola Municipal",
            "dependencia": "Municipal",
            "localizacao": "Urbana",
            "situacao": "Em atividade",
            "endereco": "AV ABEL DE OLIVEIRA, 416",
            "cep": "75350-000",
            "bairro": "Centro",
            "bairro_censo": "CENTRO",
            "nucleo": "Sede de Guapó",
            "latitude": -16.8318,
            "longitude": -49.5318,
            "origem_coordenada": "IBGE CNEFE 2022",
            "cod_unico_endereco_cnefe": "1",
            "etapas_ensino": ["Pré-escola", "Ensino Fundamental - Anos Iniciais"],
            "oferece_creche": False,
            "infraestrutura": feature_escola()["properties"]["infraestrutura"],
            "ano_censo": 2025,
            "fonte": "INEP, Censo Escolar 2025; IBGE, CNEFE 2022",
        }
        e_poss = e_centro | {
            "codigo_escola": "52038491",
            "escola": "ESCOLA MUNICIPAL MANOEL RIBEIRO ROSA",
            "bairro": "Posselândia",
            "nucleo": "Posselândia",
            "latitude": -16.9152,
            "longitude": -49.6611,
            "etapas_ensino": ["Creche", "Pré-escola", "Ensino Fundamental - Anos Iniciais"],
            "oferece_creche": True,
        }
        enderecos = [
            {"DSC_LOCALIDADE": "CENTRO", "LATITUDE": "-16.831", "LONGITUDE": "-49.531"},
            {"DSC_LOCALIDADE": "CENTRO", "LATITUDE": "-16.833", "LONGITUDE": "-49.531"},
            {"DSC_LOCALIDADE": "CENTRO", "LATITUDE": "-16.832", "LONGITUDE": "-49.534"},
            {"DSC_LOCALIDADE": "VITORIA", "LATITUDE": "-16.827", "LONGITUDE": "-49.530"},
            {"DSC_LOCALIDADE": "VITORIA", "LATITUDE": "-16.828", "LONGITUDE": "-49.531"},
            {"DSC_LOCALIDADE": "VITORIA", "LATITUDE": "-16.829", "LONGITUDE": "-49.529"},
            {"DSC_LOCALIDADE": "CENTRO", "LATITUDE": "-16.915", "LONGITUDE": "-49.661"},
            {"DSC_LOCALIDADE": "CENTRO", "LATITUDE": "-16.916", "LONGITUDE": "-49.662"},
            {"DSC_LOCALIDADE": "CENTRO", "LATITUDE": "-16.914", "LONGITUDE": "-49.660"},
        ]
        bairros_geo, atendidos = esc.construir_geojson_bairros(enderecos, [e_centro, e_poss])
        e_centro["bairros_atendidos"] = atendidos[e_centro["codigo_escola"]]
        e_poss["bairros_atendidos"] = atendidos[e_poss["codigo_escola"]]

        escolas_geo = esc.construir_geojson_escolas([e_centro, e_poss], 2025, "2026-12-19")
        self.assertEqual(validar_geojson_escolas(escolas_geo, POLIGONO_GUAPO_TESTE), [])
        self.assertEqual(validar_geojson_bairros(bairros_geo, escolas_geo), [])
        self.assertIn("Vitória", atendidos["52038564"])  # bairro sem escola atendido pela mais próxima
        self.assertIn("Posselândia", atendidos["52038491"])
        self.assertNotIn("Posselândia", atendidos["52038564"])

        html = esc.gerar_mapa_html(
            escolas_geo,
            bairros_geo,
            {"type": "FeatureCollection", "features": [{"type": "Feature",
             "geometry": POLIGONO_GUAPO_TESTE, "properties": {"codigo_ibge": MUNICIPIO}}]},
        )
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("ESCOLA MUNICIPAL PADRE CONRADO", html)
        self.assertIn("Posselândia", html)
        self.assertIn("biblioteca", html)


class ArquivosPublicados(unittest.TestCase):
    def test_integridade_geoespacial_e_consistencia_dos_arquivos(self):
        pasta = RAIZ / "dados" / "educacao"
        arq_escolas = pasta / "escolas.geojson"
        if not arq_escolas.exists():
            self.skipTest("mapeamento de escolas ainda não gerado")

        escolas_geo = json.loads(arq_escolas.read_text(encoding="utf-8"))
        bairros_geo = json.loads((pasta / "bairros.geojson").read_text(encoding="utf-8"))
        municipio_geo = json.loads((pasta / "municipio_guapo.geojson").read_text(encoding="utf-8"))

        self.assertEqual(validar_geojson_escolas(escolas_geo, municipio_geo), [])
        self.assertEqual(validar_geojson_bairros(bairros_geo, escolas_geo), [])

        with (pasta / "escolas.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_ESCOLAS)
            linhas_csv = list(leitor)
        self.assertEqual(validar_consistencia_csv_geojson(linhas_csv, escolas_geo), [])

        # Todas as escolas públicas de 2025 em indicadores.csv devem estar mapeadas
        arq_ind = pasta / "indicadores.csv"
        if arq_ind.exists():
            with arq_ind.open(encoding="utf-8-sig", newline="") as f:
                codigos_ind_2025 = {
                    r["codigo_escola"]
                    for r in csv.DictReader(f)
                    if r["nivel"] == "escola"
                    and r["ano"] == "2025"
                    and r["rede"] in DEPENDENCIAS_PUBLICAS
                }
            codigos_mapeados = {f["properties"]["codigo_escola"] for f in escolas_geo["features"]}
            self.assertTrue(
                codigos_ind_2025.issubset(codigos_mapeados),
                f"escolas de 2025 ausentes no mapeamento: {codigos_ind_2025 - codigos_mapeados}",
            )

        # Mapa HTML publicado contém os dados esperados
        mapa_html = (pasta / "mapa_escolas.html").read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", mapa_html)
        self.assertGreater(len(escolas_geo["features"]), 0)
        for feat in escolas_geo["features"]:
            self.assertIn(feat["properties"]["codigo_escola"], mapa_html)


if __name__ == "__main__":
    unittest.main()
