"""Testes unitários e de integração (SQLite + DDL PostgreSQL) do schema de métricas territoriais."""

import csv
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import consolidar_metricas as cm  # noqa: E402
from schema_metricas import (  # noqa: E402
    COLUNAS_METRICAS,
    DIMENSOES_VALIDAS,
    MUNICIPIO_IBGE,
    aplicar_migracoes,
    carregar_no_sqlite,
    conectar_sqlite,
    validar_metricas,
)


def _metrica(**mudancas):
    base = {
        "codigo_ibge": MUNICIPIO_IBGE,
        "bairro": "Município",
        "ano": "2022",
        "mes": "0",
        "dimensao": "Demografia",
        "metrica": "populacao_total",
        "segmento": "",
        "valor": "19545",
        "simbolo": "",
        "unidade": "pessoas",
        "fonte": "IBGE, Censo Demográfico 2022 (SIDRA 4714)",
    }
    return base | mudancas


class TestesValidadorMetricas(unittest.TestCase):
    def test_aceita_anual_mensal_zero_e_ausente_com_simbolo(self):
        registros = [
            _metrica(),
            _metrica(
                ano="2025",
                mes="10",
                dimensao="Profissão",
                metrica="caged_saldo",
                segmento="Serviços",
                valor="-3",
                unidade="vinculos",
                fonte="MTE, Novo CAGED",
            ),
            _metrica(metrica="domicilios_lixo_terreno", valor="0", simbolo="-", unidade="domicilios"),
            _metrica(metrica="ideb", dimensao="Educação", valor="", simbolo="ND", unidade="índice de 0 a 10"),
        ]
        self.assertEqual(validar_metricas(registros, territorios_validos={"Município"}), [])

    def test_rejeita_duplicidade_dominios_invalidos_e_zero_falso(self):
        # Duplicidade exata na chave natural
        dup = [_metrica(), _metrica(valor="20000")]
        self.assertTrue(validar_metricas(dup))

        # Casos inválidos individuais
        casos = [
            _metrica(dimensao="Saúde"),
            _metrica(mes="13"),
            _metrica(ano="1960"),
            _metrica(valor="", simbolo=""),
            _metrica(valor="0", simbolo="..."),
            _metrica(codigo_ibge="5209201"),
            _metrica(unidade=""),
        ]
        for caso in casos:
            self.assertTrue(validar_metricas([caso]), f"deveria rejeitar: {caso}")

        self.assertTrue(validar_metricas([_metrica(bairro="Bairro Fantasma")], territorios_validos={"Município"}))


class TestesMigrationsEIntegridadeSQL(unittest.TestCase):
    def test_migrations_sqlite_idempotentes_e_detectam_adulteracao(self):
        with tempfile.TemporaryDirectory() as tmp:
            banco = Path(tmp) / "teste.sqlite"
            pasta_mig = Path(tmp) / "migrations"
            shutil.copytree(RAIZ / "banco" / "migrations" / "sqlite", pasta_mig)

            conn = conectar_sqlite(banco)
            try:
                aplicadas_1 = aplicar_migracoes(conn, pasta_mig)
                self.assertEqual(aplicadas_1, ["001"])
                aplicadas_2 = aplicar_migracoes(conn, pasta_mig)
                self.assertEqual(aplicadas_2, [])

                objetos = {
                    (r[0], r[1])
                    for r in conn.execute("SELECT type, name FROM sqlite_master WHERE type IN ('table', 'view')")
                }
                for tabela in ("schema_migrations", "territorios", "fontes_dados", "metricas_territoriais"):
                    self.assertIn(("table", tabela), objetos)
                for view in ("vw_metricas_bairro_recente", "vw_series_municipais"):
                    self.assertIn(("view", view), objetos)

                # Adulterar migration já aplicada deve disparar RuntimeError
                arq = pasta_mig / "001_schema_inicial.sql"
                arq.write_text(arq.read_text(encoding="utf-8") + "\n-- alterado\n", encoding="utf-8")
                with self.assertRaises(RuntimeError):
                    aplicar_migracoes(conn, pasta_mig)
            finally:
                conn.close()

    def test_paridade_estrutural_migrations_sqlite_e_postgres(self):
        sql_sqlite = (RAIZ / "banco" / "migrations" / "sqlite" / "001_schema_inicial.sql").read_text(encoding="utf-8")
        sql_pg = (RAIZ / "banco" / "migrations" / "postgres" / "001_schema_inicial.sql").read_text(encoding="utf-8")
        obrigatorios = (
            "schema_migrations",
            "territorios",
            "fontes_dados",
            "metricas_territoriais",
            "UNIQUE (codigo_ibge, bairro, ano, mes, dimensao, metrica, segmento)",
            "FOREIGN KEY (codigo_ibge, bairro) REFERENCES territorios (codigo_ibge, bairro)",
            "FOREIGN KEY (fonte) REFERENCES fontes_dados (nome)",
            "vw_metricas_bairro_recente",
            "vw_series_municipais",
        )
        for trecho in obrigatorios:
            self.assertIn(trecho, sql_sqlite, f"ausente no SQLite: {trecho}")
            self.assertIn(trecho, sql_pg, f"ausente no PostgreSQL: {trecho}")

    def test_constraints_reais_sqlite_unicidade_fk_e_check(self):
        territorios = [
            {"codigo_ibge": MUNICIPIO_IBGE, "bairro": "Município", "nucleo": "Município", "enderecos_cnefe": 0, "eh_municipio_total": 1},
            {"codigo_ibge": MUNICIPIO_IBGE, "bairro": "Centro", "nucleo": "Sede de Guapó", "enderecos_cnefe": 2108, "eh_municipio_total": 0},
        ]
        fontes = [
            {"nome": "IBGE, Censo Demográfico 2022 (SIDRA 4714)", "orgao": "IBGE", "dimensao_principal": "Demografia", "url": "https://apisidra.ibge.gov.br"}
        ]
        conn = conectar_sqlite(":memory:")
        try:
            aplicar_migracoes(conn)
            inseridas = carregar_no_sqlite(conn, territorios, fontes, [_metrica()], modo="estrito")
            self.assertEqual(inseridas, 1)

            # Modo estrito bloqueia série histórica duplicada via UNIQUE
            with self.assertRaises(sqlite3.IntegrityError):
                carregar_no_sqlite(conn, territorios, fontes, [_metrica(valor="20000")], modo="estrito")

            # Modo upsert atualiza mantendo 1 linha sem duplicação
            carregar_no_sqlite(conn, territorios, fontes, [_metrica(valor="19546")], modo="upsert")
            total, val = conn.execute("SELECT COUNT(*), MAX(valor) FROM metricas_territoriais").fetchone()
            self.assertEqual(total, 1)
            self.assertAlmostEqual(val, 19546.0)

            # FK bloqueia bairro inexistente
            with self.assertRaises(sqlite3.IntegrityError):
                carregar_no_sqlite(conn, territorios, fontes, [_metrica(bairro="Inexistente")], modo="estrito")

            # CHECK bloqueia valor NULL sem símbolo
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO metricas_territoriais
                        (codigo_ibge, bairro, ano, mes, dimensao, metrica, segmento, valor, simbolo, unidade, fonte, criado_em)
                    VALUES (?, ?, ?, ?, ?, ?, ?, NULL, '', ?, ?, '2026-12-22')
                    """,
                    (MUNICIPIO_IBGE, "Município", 2023, 0, "Demografia", "teste", "", "pessoas", fontes[0]["nome"]),
                )
        finally:
            conn.close()


class TestesConsolidacaoDasQuatroDimensoes(unittest.TestCase):
    def test_consolidar_offline_gera_csv_e_sqlite_com_todas_dimensoes(self):
        with tempfile.TemporaryDirectory() as tmp:
            arq_csv = Path(tmp) / "metricas_territoriais.csv"
            arq_db = Path(tmp) / "diagnostico_social.sqlite"

            resumo = cm.consolidar(RAIZ, saida_csv=arq_csv, saida_sqlite=arq_db)
            self.assertEqual(set(resumo["por_dimensao"].keys()), set(DIMENSOES_VALIDAS))
            self.assertGreater(resumo["total_metricas"], 500)
            self.assertTrue(arq_csv.exists())
            self.assertTrue(arq_db.exists())

            # Reexecução no mesmo banco deve ser idempotente (sem duplicar linhas)
            resumo_2 = cm.consolidar(RAIZ, saida_csv=arq_csv, saida_sqlite=arq_db)
            self.assertEqual(resumo_2["total_metricas"], resumo["total_metricas"])

            conn = conectar_sqlite(arq_db)
            try:
                qtd_banco = conn.execute("SELECT COUNT(*) FROM metricas_territoriais").fetchone()[0]
                self.assertEqual(qtd_banco, resumo["total_metricas"])

                qtd_bairros_view = conn.execute("SELECT COUNT(*) FROM vw_metricas_bairro_recente").fetchone()[0]
                qtd_series_view = conn.execute("SELECT COUNT(*) FROM vw_series_municipais").fetchone()[0]
                self.assertGreater(qtd_bairros_view, 50)
                self.assertGreater(qtd_series_view, 100)
            finally:
                conn.close()

    def test_arquivo_publicado_sincronizado_e_documentado(self):
        arq_csv = RAIZ / "dados" / "metricas_territoriais.csv"
        if not arq_csv.exists():
            self.skipTest("métricas territoriais consolidadas ainda não geradas")

        with arq_csv.open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            self.assertEqual(leitor.fieldnames, COLUNAS_METRICAS)
            linhas = list(leitor)

        self.assertEqual(validar_metricas(linhas), [])
        self.assertEqual({r["dimensao"] for r in linhas}, set(DIMENSOES_VALIDAS))

        schema_doc = (RAIZ / "banco" / "SCHEMA.md").read_text(encoding="utf-8")
        for campo in ("codigo_ibge", "bairro", "ano", "dimensao", "metrica", "valor", "unidade", "fonte"):
            self.assertIn(campo, schema_doc)


if __name__ == "__main__":
    unittest.main()
