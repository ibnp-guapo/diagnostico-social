"""Testes do mapeamento de cultura, lazer e praças esportivas de Guapó. Não acessam a rede."""

import csv
import json
import math
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import baixar_cultura as cult  # noqa: E402
from curadoria_cultura import CURADORIA_EQUIPAMENTOS, PENDENCIAS_CAMPO  # noqa: E402
from schema_cultura import (  # noqa: E402
    CAMPOS_ENTORNO,
    CAMPOS_ESTRUTURA,
    CATEGORIAS,
    COLUNAS_EQUIPAMENTOS,
    validar_consistencia_csv_geojson_cultura,
    validar_cobertura_bairros,
    validar_geojson_equipamentos,
    validar_vistorias,
)
from schema_escolas import MUNICIPIO  # noqa: E402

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


def feature_equipamento(
    id_eq="ginasio-esportes-municipal",
    nome="Ginásio de Esportes Municipal",
    categoria="equipamento_esportivo",
    subtipo="Ginásio poliesportivo",
    gestao="Pública Municipal",
    lon=-49.538491,
    lat=-16.833451,
    bairro="Centro",
    nucleo="Sede de Guapó",
    setor="520920005000009",
    entorno=None,
    avaliacao=None,
    estrutura=None,
    bairros_atendidos=None,
):
    est_base = {
        "quadra_poliesportiva": True,
        "campo_futebol": False,
        "pista_caminhada": None,
        "pista_skate": None,
        "parquinho_infantil": None,
        "academia_ar_livre": None,
        "espaco_eventos": True,
        "biblioteca_acervo": False,
    }
    if estrutura:
        est_base.update(estrutura)
    ent_base = {
        "domicilios_setor": 200,
        "iluminacao_publica_pct": 98.5,
        "pavimentacao_pct": 99.0,
        "calcada_pct": 85.0,
        "arborizacao_pct": 90.0,
        "rampa_acessibilidade_pct": 10.0,
    }
    if entorno is not None:
        ent_base.update(entorno)
    aval_base = {
        "estado_conservacao": "nao_avaliado",
        "iluminacao_equipamento": "nao_avaliado",
        "seguranca_entorno": "nao_avaliado",
        "data_vistoria": "",
        "observacoes": "",
    }
    if avaliacao:
        aval_base.update(avaliacao)
    return {
        "type": "Feature",
        "id": id_eq,
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {
            "id_equipamento": id_eq,
            "codigo_ibge": MUNICIPIO,
            "nome": nome,
            "categoria": categoria,
            "subtipo": subtipo,
            "gestao": gestao,
            "acesso_publico": True,
            "endereco": "RUA MINEIROS, S/N",
            "cep": "75350-000",
            "bairro": bairro,
            "nucleo": nucleo,
            "codigo_setor": setor,
            "latitude": lat,
            "longitude": lon,
            "origem_coordenada": "IBGE CNEFE 2022",
            "cod_unico_endereco_cnefe": "80335457",
            "estrutura": est_base,
            "entorno_ibge_2022": ent_base,
            "avaliacao_campo": aval_base,
            "bairros_atendidos": [bairro] if bairros_atendidos is None else bairros_atendidos,
            "fonte": "IBGE, CNEFE 2022; IBGE, Censo Demográfico 2022 (Entorno)",
        },
    }


def colecao_equipamentos(features):
    return {
        "type": "FeatureCollection",
        "name": "equipamentos_cultura_lazer_guapo",
        "metadata": {
            "codigo_ibge": MUNICIPIO,
            "municipio": "Guapó",
            "uf": "GO",
            "crs": "EPSG:4326",
            "data_geracao": "2026-12-19",
            "total_equipamentos": len(features),
        },
        "features": features,
    }


class EntornoIBGE2022(unittest.TestCase):
    def test_calcula_percentuais_entorno_com_precisao(self):
        linha = {
            "CD_setor": "520920005000001",
            "V05000": "200",
            "V05006": "190", "V05007": "10",  # pavimentação: 95.0%
            "V05012": "196", "V05013": "4",   # iluminação: 98.0%
            "V05021": "150", "V05022": "50",  # calçada: 75.0%
            "V05027": "20",  "V05028": "180", # rampa: 10.0%
            "V05030": "40",  "V05031": "60", "V05032": "50", "V05033": "50",  # arborização: 80.0%
        }
        ent = cult.interpretar_entorno_setor(linha)
        self.assertEqual(ent["domicilios_setor"], 200)
        self.assertEqual(ent["pavimentacao_pct"], 95.0)
        self.assertEqual(ent["iluminacao_publica_pct"], 98.0)
        self.assertEqual(ent["calcada_pct"], 75.0)
        self.assertEqual(ent["rampa_acessibilidade_pct"], 10.0)
        self.assertEqual(ent["arborizacao_pct"], 80.0)

    def test_sigilo_e_ausencia_viram_none_nunca_zero(self):
        linha = {
            "CD_setor": "520920005000099",
            "V05000": "X",
            "V05006": "-", "V05007": "-",
            "V05012": "", "V05013": "",
            "V05021": "0", "V05022": "0",
            "V05027": "X", "V05028": "X",
            "V05030": "0", "V05031": "0", "V05032": "0", "V05033": "0",
        }
        ent = cult.interpretar_entorno_setor(linha)
        for campo in CAMPOS_ENTORNO:
            self.assertIsNone(ent[campo])

    def test_rejeita_simbolo_desconhecido_no_entorno(self):
        linha = {"CD_setor": "520920005000001", "V05000": "???"}
        with self.assertRaises(RuntimeError):
            cult.interpretar_entorno_setor(linha)


class ValidacaoEquipamentosEVistorias(unittest.TestCase):
    def test_aceita_equipamento_urbano_e_rural_sem_entorno(self):
        urbano = feature_equipamento()
        rural = feature_equipamento(
            id_eq="museu-artes-corrego-cortado",
            nome="Museu de Artes (Córrego Cortado)",
            categoria="cultura_biblioteca",
            subtipo="Museu / espaço cultural",
            lon=-49.475692,
            lat=-16.811314,
            bairro="Zona Rural",
            nucleo="Zona Rural",
            setor="520920005000015",
            entorno={k: None for k in CAMPOS_ENTORNO},
        )
        self.assertEqual(
            validar_geojson_equipamentos(colecao_equipamentos([urbano, rural]), POLIGONO_GUAPO_TESTE),
            [],
        )

    def test_rejeita_coordenadas_invalidas_duplicadas_e_fora_do_poligono(self):
        invertida = feature_equipamento()
        invertida["geometry"]["coordinates"] = [-16.833451, -49.538491]
        self.assertTrue(
            validar_geojson_equipamentos(colecao_equipamentos([invertida]), POLIGONO_GUAPO_TESTE)
        )

        fora = feature_equipamento(lon=-49.40, lat=-16.85)
        self.assertTrue(
            validar_geojson_equipamentos(colecao_equipamentos([fora]), POLIGONO_GUAPO_TESTE)
        )

        com_nan = feature_equipamento(lon=math.nan)
        self.assertTrue(
            validar_geojson_equipamentos(colecao_equipamentos([com_nan]), POLIGONO_GUAPO_TESTE)
        )

        a = feature_equipamento(id_eq="eq-a", lon=-49.535, lat=-16.835)
        b = feature_equipamento(id_eq="eq-b", nome="Outro", lon=-49.535, lat=-16.835)
        self.assertTrue(
            validar_geojson_equipamentos(colecao_equipamentos([a, b]), POLIGONO_GUAPO_TESTE)
        )

    def test_rejeita_schema_invalido_categoria_entorno_e_avaliacao(self):
        casos = {
            "id fora do padrao slug": feature_equipamento(id_eq="Ginásio 1"),
            "categoria invalida": feature_equipamento(categoria="shopping"),
            "setor de outro municipio": feature_equipamento(setor="520870705000001"),
            "iluminacao acima de 100": feature_equipamento(entorno={"iluminacao_publica_pct": 105.0}),
            "iluminacao negativa": feature_equipamento(entorno={"iluminacao_publica_pct": -1.0}),
            "conservacao invalida": feature_equipamento(avaliacao={"estado_conservacao": "otimo"}),
            "avaliado sem data_vistoria": feature_equipamento(
                avaliacao={"estado_conservacao": "regular", "data_vistoria": ""}
            ),
            "data_vistoria malformada": feature_equipamento(
                avaliacao={"estado_conservacao": "bom", "data_vistoria": "19/12/2026"}
            ),
        }
        for nome, feat in casos.items():
            with self.subTest(nome):
                self.assertTrue(
                    validar_geojson_equipamentos(colecao_equipamentos([feat]), POLIGONO_GUAPO_TESTE)
                )

    def test_validar_vistorias_aceita_validas_e_rejeita_erros(self):
        doc_valido = {
            "versao_schema": 1,
            "codigo_ibge": MUNICIPIO,
            "vistorias": {
                "ginasio-esportes-municipal": {
                    "estado_conservacao": "regular",
                    "iluminacao_equipamento": "parcial",
                    "seguranca_entorno": "atencao",
                    "data_vistoria": "2026-12-19",
                    "observacoes": "Refletores laterais queimados.",
                },
                "praca-sao-sebastiao": {
                    "estado_conservacao": "nao_avaliado",
                    "iluminacao_equipamento": "nao_avaliado",
                    "seguranca_entorno": "nao_avaliado",
                    "data_vistoria": "",
                    "observacoes": "",
                },
            },
        }
        ids = {"ginasio-esportes-municipal", "praca-sao-sebastiao"}
        self.assertEqual(validar_vistorias(doc_valido, ids), [])

        # ID desconhecido
        doc_id_errado = json.loads(json.dumps(doc_valido))
        doc_id_errado["vistorias"]["equipamento-fantasma"] = doc_valido["vistorias"]["praca-sao-sebastiao"]
        self.assertTrue(validar_vistorias(doc_id_errado, ids))

        # Avaliado sem data
        doc_sem_data = json.loads(json.dumps(doc_valido))
        doc_sem_data["vistorias"]["ginasio-esportes-municipal"]["data_vistoria"] = ""
        self.assertTrue(validar_vistorias(doc_sem_data, ids))


class PipelineCulturaOffline(unittest.TestCase):
    def test_montar_equipamento_cobertura_bairros_e_mapa(self):
        cnefe = {
            "80335457": {
                "COD_UNICO_ENDERECO": "80335457",
                "COD_SETOR": "520920005000009P",
                "NOM_TIPO_SEGLOGR": "RUA",
                "NOM_TITULO_SEGLOGR": "",
                "NOM_SEGLOGR": "MINEIROS",
                "NUM_ENDERECO": "0",
                "CEP": "75350000",
                "DSC_LOCALIDADE": "CENTRO",
                "LATITUDE": "-16.833451",
                "LONGITUDE": "-49.538491",
            },
            "226171167": {
                "COD_UNICO_ENDERECO": "226171167",
                "COD_SETOR": "520920005000019P",
                "NOM_TIPO_SEGLOGR": "RUA",
                "NOM_TITULO_SEGLOGR": "SAO",
                "NOM_SEGLOGR": "JOAQUIM",
                "NUM_ENDERECO": "0",
                "CEP": "75350000",
                "DSC_LOCALIDADE": "CENTRO",
                "LATITUDE": "-16.911747",
                "LONGITUDE": "-49.664263",
            },
        }
        entorno = {
            "520920005000009": {
                "domicilios_setor": 200,
                "iluminacao_publica_pct": 98.0,
                "pavimentacao_pct": 99.0,
                "calcada_pct": 88.0,
                "arborizacao_pct": 92.0,
                "rampa_acessibilidade_pct": 14.0,
            },
            "520920005000019": {
                "domicilios_setor": 150,
                "iluminacao_publica_pct": 86.0,
                "pavimentacao_pct": 80.0,
                "calcada_pct": 60.0,
                "arborizacao_pct": 70.0,
                "rampa_acessibilidade_pct": 5.0,
            },
        }
        item_sede = {
            "id_equipamento": "ginasio-esportes-municipal",
            "nome": "Ginásio de Esportes Municipal",
            "categoria": "equipamento_esportivo",
            "subtipo": "Ginásio poliesportivo",
            "gestao": "Pública Municipal",
            "acesso_publico": True,
            "cod_unico_endereco_cnefe": "80335457",
            "bairro": "Centro",
            "nucleo": "Sede de Guapó",
            "estrutura": {k: (True if k == "quadra_poliesportiva" else None) for k in CAMPOS_ESTRUTURA},
        }
        item_poss = {
            "id_equipamento": "quadra-coberta-posselandia",
            "nome": "Quadra Coberta de Posselândia",
            "categoria": "equipamento_esportivo",
            "subtipo": "Quadra poliesportiva coberta",
            "gestao": "Pública Municipal",
            "acesso_publico": True,
            "cod_unico_endereco_cnefe": "226171167",
            "bairro": "Posselândia",
            "nucleo": "Posselândia",
            "estrutura": {k: (True if k == "quadra_poliesportiva" else None) for k in CAMPOS_ESTRUTURA},
        }

        vistoria = {
            "estado_conservacao": "regular",
            "iluminacao_equipamento": "adequada",
            "seguranca_entorno": "adequada",
            "data_vistoria": "2026-12-19",
            "observacoes": "Vistoria inicial",
        }
        eq1 = cult.montar_equipamento(item_sede, cnefe, entorno, vistoria=vistoria)
        eq2 = cult.montar_equipamento(item_poss, cnefe, entorno)
        self.assertEqual(eq1["codigo_setor"], "520920005000009")
        self.assertEqual(eq1["entorno_ibge_2022"]["iluminacao_publica_pct"], 98.0)
        self.assertEqual(eq1["avaliacao_campo"]["estado_conservacao"], "regular")
        self.assertEqual(eq2["avaliacao_campo"]["estado_conservacao"], "nao_avaliado")

        enderecos = [
            {"DSC_LOCALIDADE": "CENTRO", "COD_SETOR": "520920005000009P", "LATITUDE": "-16.833", "LONGITUDE": "-49.538"},
            {"DSC_LOCALIDADE": "CENTRO", "COD_SETOR": "520920005000009P", "LATITUDE": "-16.834", "LONGITUDE": "-49.537"},
            {"DSC_LOCALIDADE": "CENTRO", "COD_SETOR": "520920005000009P", "LATITUDE": "-16.832", "LONGITUDE": "-49.539"},
            {"DSC_LOCALIDADE": "VITORIA", "COD_SETOR": "520920005000009P", "LATITUDE": "-16.827", "LONGITUDE": "-49.530"},
            {"DSC_LOCALIDADE": "VITORIA", "COD_SETOR": "520920005000009P", "LATITUDE": "-16.828", "LONGITUDE": "-49.531"},
            {"DSC_LOCALIDADE": "VITORIA", "COD_SETOR": "520920005000009P", "LATITUDE": "-16.829", "LONGITUDE": "-49.529"},
            {"DSC_LOCALIDADE": "CENTRO", "COD_SETOR": "520920005000019P", "LATITUDE": "-16.912", "LONGITUDE": "-49.664"},
            {"DSC_LOCALIDADE": "CENTRO", "COD_SETOR": "520920005000019P", "LATITUDE": "-16.913", "LONGITUDE": "-49.665"},
            {"DSC_LOCALIDADE": "CENTRO", "COD_SETOR": "520920005000019P", "LATITUDE": "-16.911", "LONGITUDE": "-49.663"},
        ]
        cobertura_geo, atendidos = cult.construir_cobertura_bairros(enderecos, [eq1, eq2], entorno)
        eq1["bairros_atendidos"] = atendidos[eq1["id_equipamento"]]
        eq2["bairros_atendidos"] = atendidos[eq2["id_equipamento"]]

        eq_geo = cult.construir_geojson_equipamentos([eq1, eq2], "2026-12-19")
        self.assertEqual(validar_geojson_equipamentos(eq_geo, POLIGONO_GUAPO_TESTE), [])
        self.assertEqual(validar_cobertura_bairros(cobertura_geo, eq_geo), [])
        self.assertIn("Vitória", atendidos["ginasio-esportes-municipal"])
        self.assertNotIn("Posselândia", atendidos["ginasio-esportes-municipal"])

        html = cult.gerar_mapa_cultura_html(
            eq_geo,
            cobertura_geo,
            {"type": "FeatureCollection", "features": [{"type": "Feature",
             "geometry": POLIGONO_GUAPO_TESTE, "properties": {"codigo_ibge": MUNICIPIO}}]},
            escolas_geo=None,
        )
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("Ginásio de Esportes Municipal", html)
        self.assertIn("Quadra Coberta de Posselândia", html)
        self.assertIn("iluminacao_publica_pct", html)

    def test_curadoria_tem_ids_unicos_e_pendencias_documentadas(self):
        ids = [c["id_equipamento"] for c in CURADORIA_EQUIPAMENTOS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 15)
        self.assertTrue(all(c["categoria"] in CATEGORIAS for c in CURADORIA_EQUIPAMENTOS))
        self.assertGreaterEqual(len(PENDENCIAS_CAMPO), 1)


class ArquivosCulturaPublicados(unittest.TestCase):
    def test_integridade_geoespacial_e_consistencia_dos_arquivos(self):
        pasta = RAIZ / "dados" / "cultura"
        arq_eq = pasta / "equipamentos.geojson"
        if not arq_eq.exists():
            self.skipTest("mapeamento de cultura ainda não gerado")

        eq_geo = json.loads(arq_eq.read_text(encoding="utf-8"))
        cob_geo = json.loads((pasta / "cobertura_bairros.geojson").read_text(encoding="utf-8"))
        vistorias_doc = json.loads((pasta / "vistorias.json").read_text(encoding="utf-8"))
        mun_geo = json.loads(
            (RAIZ / "dados" / "educacao" / "municipio_guapo.geojson").read_text(encoding="utf-8")
        )

        self.assertEqual(validar_geojson_equipamentos(eq_geo, mun_geo), [])
        self.assertEqual(validar_cobertura_bairros(cob_geo, eq_geo), [])

        ids = {f["properties"]["id_equipamento"] for f in eq_geo["features"]}
        self.assertEqual(validar_vistorias(vistorias_doc, ids), [])
        self.assertEqual(set(vistorias_doc["vistorias"]), ids)

        with (pasta / "equipamentos.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_EQUIPAMENTOS)
            linhas_csv = list(leitor)
        self.assertEqual(validar_consistencia_csv_geojson_cultura(linhas_csv, eq_geo), [])

        mapa_html = (pasta / "mapa_cultura.html").read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", mapa_html)
        for feat in eq_geo["features"]:
            self.assertIn(feat["properties"]["id_equipamento"], mapa_html)


if __name__ == "__main__":
    unittest.main()
