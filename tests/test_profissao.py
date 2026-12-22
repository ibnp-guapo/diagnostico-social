"""Testes da ingestão de empregos formais (Novo CAGED e RAIS) de Guapó. Sem rede."""

import csv
import io
import json
import sys
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import baixar_profissao as prof  # noqa: E402
from schema_profissao import (  # noqa: E402
    COLUNAS_CAGED_DETALHE,
    COLUNAS_CAGED_MENSAL,
    COLUNAS_CBO,
    COLUNAS_RAIS_ESTOQUE,
    MUNICIPIO_IBGE,
    MUNICIPIO_MTE,
    cnae_divisao_para_grande_setor,
    classificar_faixa_etaria,
    classificar_faixa_salarial,
    classificar_grau_instrucao,
    secao_para_grande_setor,
    validar_caged_detalhamento,
    validar_caged_mensal,
    validar_rais_estoque,
)


def linha_caged(**mudancas):
    base = {
        "competênciamov": "202610",
        "município": MUNICIPIO_MTE,
        "seção": "G",
        "saldomovimentação": "1",
        "cbo2002ocupação": "783225",
        "graudeinstrução": "7",
        "idade": "24",
        "salário": "2300,00",
        "competênciadec": "202610",
    }
    return base | mudancas


def linha_rais(**mudancas):
    base = {
        "Município": MUNICIPIO_MTE,
        "Vínculo Ativo 31/12": "1",
        "CNAE 2.0 Classe": "47113",
        "IBGE Subsetor": "16",
        "CBO Ocupação 2002": "521110",
        "Escolaridade após 2005": "7",
        "Idade": "28",
        "Vl Remun Média Nom": "2100,50",
        "Vl Remun Média (SM)": "1,38",
    }
    return base | mudancas


def criar_layout_cbo_xlsx(pares):
    """Gera um .xlsx sintético no formato do Layout Novo CAGED com aba cbo2002ocupação."""
    textos = ["Código", "Descrição"]
    linhas_xml = [
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
    ]
    for idx, (cod, desc) in enumerate(pares, 2):
        textos.append(desc)
        linhas_xml.append(
            f'<row r="{idx}"><c r="A{idx}"><v>{cod}</v></c>'
            f'<c r="B{idx}" t="s"><v>{len(textos) - 1}</v></c></row>'
        )
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    r_ns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "xl/workbook.xml",
            f'<workbook {ns} {r_ns}><sheets>'
            f'<sheet name="Layout" sheetId="1" r:id="rId1"/>'
            f'<sheet name="cbo2002ocupação" sheetId="2" r:id="rId2"/>'
            f"</sheets></workbook>",
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/>'
            "</Relationships>",
        )
        itens = "".join(f"<si><t>{escape(t)}</t></si>" for t in textos)
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>{itens}</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData/></worksheet>")
        z.writestr(
            "xl/worksheets/sheet2.xml",
            f"<worksheet {ns}><sheetData>{''.join(linhas_xml)}</sheetData></worksheet>",
        )
    return buf.getvalue()


class ClassificacoesOficiais(unittest.TestCase):
    def test_mapeamento_cinco_grandes_setores(self):
        self.assertEqual(secao_para_grande_setor("A"), "Agropecuária")
        for s in ("B", "C", "D", "E"):
            self.assertEqual(secao_para_grande_setor(s), "Indústria")
        self.assertEqual(secao_para_grande_setor("F"), "Construção")
        self.assertEqual(secao_para_grande_setor("G"), "Comércio")
        for s in ("H", "I", "N", "O", "P", "Q", "S", "U"):
            self.assertEqual(secao_para_grande_setor(s), "Serviços")
        self.assertEqual(secao_para_grande_setor("99"), "Não identificado")

        # RAIS via CNAE Classe e fallback Subsetor IBGE
        self.assertEqual(cnae_divisao_para_grande_setor("01512"), "Agropecuária")
        self.assertEqual(cnae_divisao_para_grande_setor("10112"), "Indústria")
        self.assertEqual(cnae_divisao_para_grande_setor("41204"), "Construção")
        self.assertEqual(cnae_divisao_para_grande_setor("47113"), "Comércio")
        self.assertEqual(cnae_divisao_para_grande_setor("85139"), "Serviços")
        self.assertEqual(cnae_divisao_para_grande_setor("{ñ class}", "25"), "Agropecuária")
        self.assertEqual(cnae_divisao_para_grande_setor("", "15"), "Construção")
        self.assertEqual(cnae_divisao_para_grande_setor("", "{ñ class}"), "Não identificado")

    def test_classificacao_idade_instrucao_e_faixa_salarial(self):
        self.assertEqual(classificar_faixa_etaria("16")[1], "Até 17 anos")
        self.assertEqual(classificar_faixa_etaria("24")[1], "18 a 24 anos")
        self.assertEqual(classificar_faixa_etaria("35")[1], "30 a 39 anos")
        self.assertEqual(classificar_faixa_etaria("67")[1], "65 anos ou mais")
        self.assertEqual(classificar_faixa_etaria("")[1], "Não identificado")
        self.assertEqual(classificar_faixa_etaria("-1")[1], "Não identificado")

        self.assertEqual(classificar_grau_instrucao("7")[1], "Médio completo")
        self.assertEqual(classificar_grau_instrucao("9")[1], "Superior completo")
        self.assertEqual(classificar_grau_instrucao("80")[1], "Pós-graduação completa")
        self.assertEqual(classificar_grau_instrucao("99")[1], "Não identificado")
        self.assertEqual(classificar_grau_instrucao("-1")[1], "Não identificado")

        # Em 2026 SM = 1621.00
        self.assertEqual(classificar_faixa_salarial(1621.0, 2026)[1], "Até 1 SM")
        self.assertEqual(classificar_faixa_salarial(2300.0, 2026)[1], "De 1 a 1,5 SM")
        self.assertEqual(classificar_faixa_salarial(3242.0, 2026)[1], "De 1,5 a 2 SM")
        self.assertEqual(classificar_faixa_salarial(4500.0, 2026)[1], "De 2 a 3 SM")
        self.assertEqual(classificar_faixa_salarial(7000.0, 2026)[1], "De 3 a 5 SM")
        self.assertEqual(classificar_faixa_salarial(9500.0, 2026)[1], "Acima de 5 SM")
        # Ausente, zero ou outlier extremo (> 150 SM)
        self.assertEqual(classificar_faixa_salarial(None, 2026)[1], "Não informado")
        self.assertEqual(classificar_faixa_salarial(0.0, 2026)[1], "Não informado")
        self.assertEqual(classificar_faixa_salarial(500000.0, 2026)[1], "Não informado")


class TransformacaoCagedERais(unittest.TestCase):
    def test_ajustes_mov_for_exc_e_conservacao_de_totais(self):
        cbo = {"783225": "Ajudante de carga e descarga", "622010": "Jardineiro"}
        brutos = [
            # Outro município -> deve ser ignorado
            (linha_caged(município="520870"), "MOV"),
            # 2026-09: 2 admissões no prazo + 1 fora do prazo (declarada em 202610) - 1 exclusão
            (linha_caged(competênciamov="202609", seção="G", saldomovimentação="1", salário="2000,00"), "MOV"),
            (linha_caged(competênciamov="202609", seção="G", saldomovimentação="1", salário="2400,00"), "MOV"),
            (linha_caged(competênciamov="202609", competênciadec="202610", seção="G", saldomovimentação="1", salário="2200,00"), "FOR"),
            (linha_caged(competênciamov="202609", competênciadec="202610", seção="G", saldomovimentação="1", salário="2000,00"), "EXC"),
            # 2026-10: 1 admissão com outlier salarial + 1 desligamento
            (linha_caged(competênciamov="202610", seção="N", cbo2002ocupação="622010", saldomovimentação="1", salário="999999,00"), "MOV"),
            (linha_caged(competênciamov="202610", seção="N", cbo2002ocupação="622010", saldomovimentação="-1", salário="1621,00"), "MOV"),
            # Fora da janela (2023) -> ignorado quando anos_validos={2026}
            (linha_caged(competênciamov="202312", competênciadec="202610", seção="G", saldomovimentação="1"), "FOR"),
        ]
        movs = [m for linha, orig in brutos if (m := prof.interpretar_movimento_caged(linha, orig))]
        mensal, detalhe = prof.agregar_caged(movs, cbo, anos_validos={2026})

        self.assertEqual(validar_caged_mensal(mensal), [])
        self.assertEqual(validar_caged_detalhamento(detalhe, mensal), [])

        # Em 2026-09 Comércio: 2 + 1 - 1 = 2 admissões, 0 desligamentos, saldo = 2
        m_set = next(r for r in mensal if r["competencia"] == "2026-09" and r["grande_setor"] == "Comércio")
        self.assertEqual((m_set["admissoes"], m_set["desligamentos"], m_set["saldo"]), ("2", "0", "2"))

        # Em 2026-10 Serviços: admissão teve outlier -> salario_medio_admissao vazio (não zero!)
        m_out = next(r for r in mensal if r["competencia"] == "2026-10" and r["grande_setor"] == "Serviços")
        self.assertEqual((m_out["admissoes"], m_out["desligamentos"], m_out["saldo"]), ("1", "1", "0"))
        self.assertEqual(m_out["salario_medio_admissao"], "")
        self.assertEqual(m_out["salario_medio_desligamento"], "1621.00")

    def test_rais_filtra_ativos_e_conserva_totais_por_dimensao(self):
        cbo = {"521110": "Vendedor de comércio varejista"}
        linhas = [
            linha_rais(Município="520870"),  # outro município
            {"Município": MUNICIPIO_MTE, "Vínculo Ativo 31/12": "0", "CNAE 2.0 Classe": "47113",
             "IBGE Subsetor": "16", "CBO Ocupação 2002": "521110", "Escolaridade após 2005": "7",
             "Idade": "30", "Vl Remun Média Nom": "2000,00", "Vl Remun Média (SM)": "1,32"},  # desligado
            linha_rais(),
            linha_rais(Idade="{ñ class}", **{"Escolaridade após 2005": "-1", "Vl Remun Média Nom": "0,00", "Vl Remun Média (SM)": "0,00"}),
        ]
        vinculos = [v for linha in linhas if (v := prof.interpretar_vinculo_rais(linha, 2025))]
        self.assertEqual(len(vinculos), 2)

        estoque = prof.agregar_rais(vinculos, cbo)
        self.assertEqual(validar_rais_estoque(estoque), [])
        tot = next(r for r in estoque if r["dimensao"] == "total_setor" and r["grande_setor"] == "Comércio")
        self.assertEqual(tot["vinculos_ativos"], "2")
        # O vínculo com remuneração 0,00 não pode puxar a média para baixo (deve ser 2100.50)
        self.assertEqual(tot["remuneracao_media_nominal"], "2100.50")

    def test_extrair_dicionario_cbo_xlsx(self):
        xlsx = criar_layout_cbo_xlsx([(783225, "Ajudante de carga e descarga"), (622010, "Jardineiro")])
        dic = prof.extrair_dicionario_cbo_xlsx(xlsx)
        self.assertEqual(dic["783225"], "Ajudante de carga e descarga")
        self.assertEqual(dic["622010"], "Jardineiro")


class ConsistenciaTemporalEMatematica(unittest.TestCase):
    def _reg_mensal(self, comp, setor="Comércio", adm="10", desl="6", saldo="4"):
        ano, mes = comp.split("-")
        return {
            "codigo_ibge": MUNICIPIO_IBGE,
            "competencia": comp,
            "ano": ano,
            "mes": mes,
            "grande_setor": setor,
            "admissoes": adm,
            "desligamentos": desl,
            "saldo": saldo,
            "salario_medio_admissao": "2000.00",
            "salario_medio_desligamento": "1900.00",
            "fonte": "MTE, Novo CAGED",
        }

    def test_aceita_virada_de_ano_e_rejeita_buraco_temporal_ou_saldo_inconsistente(self):
        continuo = [self._reg_mensal("2024-12"), self._reg_mensal("2025-01"), self._reg_mensal("2025-02")]
        self.assertEqual(validar_caged_mensal(continuo), [])

        com_buraco = [self._reg_mensal("2025-01"), self._reg_mensal("2025-03")]
        self.assertTrue(validar_caged_mensal(com_buraco))

        saldo_errado = [self._reg_mensal("2025-01", adm="10", desl="6", saldo="5")]
        self.assertTrue(validar_caged_mensal(saldo_errado))

    def test_rejeita_divergencia_entre_mensal_e_detalhamento(self):
        mensal = [self._reg_mensal("2025-01", adm="10", desl="6", saldo="4")]
        det_errado = [{
            "codigo_ibge": MUNICIPIO_IBGE,
            "ano": "2025",
            "grande_setor": "Comércio",
            "dimensao": "faixa_etaria",
            "codigo_categoria": "2",
            "categoria": "18 a 24 anos",
            "admissoes": "9",  # deveria somar 10
            "desligamentos": "6",
            "saldo": "3",
            "salario_medio_admissao": "2000.00",
            "fonte": "MTE, Novo CAGED",
        }]
        self.assertTrue(validar_caged_detalhamento(det_errado, mensal))


class ArquivosProfissaoPublicados(unittest.TestCase):
    def test_integridade_e_consistencia_dos_csvs_publicados(self):
        pasta = RAIZ / "dados" / "profissao"
        arq_mensal = pasta / "caged_mensal_setor.csv"
        if not arq_mensal.exists():
            self.skipTest("carga de profissão ainda não gerada")

        with arq_mensal.open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_CAGED_MENSAL)
            mensal = list(leitor)
        self.assertEqual(validar_caged_mensal(mensal), [])

        with (pasta / "caged_detalhamento.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_CAGED_DETALHE)
            detalhe = list(leitor)
        self.assertEqual(validar_caged_detalhamento(detalhe, mensal), [])

        with (pasta / "rais_estoque.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_RAIS_ESTOQUE)
            estoque = list(leitor)
        self.assertEqual(validar_rais_estoque(estoque), [])

        with (pasta / "dicionario_cbo.csv").open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_CBO)
            cbos = list(leitor)
        self.assertGreater(len(cbos), 10)

        fontes = json.loads((pasta / "fontes_profissao.json").read_text(encoding="utf-8"))
        self.assertEqual(fontes["codigo_ibge"], MUNICIPIO_IBGE)
        self.assertGreaterEqual(len(fontes["caged_competencias"]), 12)
        self.assertGreaterEqual(len(fontes["rais_anos"]), 1)


if __name__ == "__main__":
    unittest.main()
