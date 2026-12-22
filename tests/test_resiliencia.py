"""Testes unitários e de integração (offline) da camada de cache, fallback e resiliência."""

import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import baixar_ibge as ibge  # noqa: E402
import cache_offline as cache  # noqa: E402
import consolidar_metricas as cm  # noqa: E402
import gerar_painel_status as painel_status  # noqa: E402
import snapshot_offline as snap  # noqa: E402


def _http_error(url, code, corpo="erro"):
    return urllib.error.HTTPError(url, code, corpo, hdrs={}, fp=io.BytesIO(corpo.encode("utf-8")))


class TestesCacheOfflineEResilienciaHTTP(unittest.TestCase):
    def test_cache_fresco_evita_rede_e_expirado_atualiza_da_rede(self):
        url = "https://apisidra.ibge.gov.br/values/t/4714/n6/5209200"
        t0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        chamadas = []

        def leitor_ok(u, espera):
            chamadas.append(u)
            return json.dumps({"valor": len(chamadas)}).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp) / "cache"
            # 1ª chamada: busca na rede e grava cache
            r1 = cache.buscar_json_resiliente(
                url, pasta_cache=pasta, ttl_horas=24, leitor_http=leitor_ok, dormir=lambda _: None, relogio=lambda: t0
            )
            self.assertEqual(r1.origem, "rede")
            self.assertEqual(r1.dados, {"valor": 1})
            self.assertFalse(r1.defasado)

            # 2ª chamada (2h depois): dentro do TTL -> lê cache fresco sem tocar na rede
            r2 = cache.buscar_json_resiliente(
                url,
                pasta_cache=pasta,
                ttl_horas=24,
                leitor_http=leitor_ok,
                dormir=lambda _: None,
                relogio=lambda: t0 + timedelta(hours=2),
            )
            self.assertEqual(r2.origem, "cache_fresco")
            self.assertEqual(r2.dados, {"valor": 1})
            self.assertEqual(len(chamadas), 1)

            # 3ª chamada (48h depois): TTL expirado -> rebusca na rede e atualiza cache
            r3 = cache.buscar_json_resiliente(
                url,
                pasta_cache=pasta,
                ttl_horas=24,
                leitor_http=leitor_ok,
                dormir=lambda _: None,
                relogio=lambda: t0 + timedelta(hours=48),
            )
            self.assertEqual(r3.origem, "rede")
            self.assertEqual(r3.dados, {"valor": 2})
            self.assertEqual(len(chamadas), 2)

    def test_timeout_e_erro_rede_fazem_retry_e_fallback_stale_while_error(self):
        url = "https://minhareceita.org/?municipio=5209200"
        t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        pausas = []

        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp) / "cache"
            cache.gravar_cache(pasta, url, {"total": 2118}, agora=t0)

            # Simula TimeoutError em todas as tentativas -> deve fazer backoff e cair para cache_fallback
            def leitor_timeout(u, espera):
                raise TimeoutError("timed out")

            resp = cache.buscar_json_resiliente(
                url,
                pasta_cache=pasta,
                ttl_horas=24,
                tentativas=3,
                pausa_base=2.0,
                leitor_http=leitor_timeout,
                dormir=pausas.append,
                relogio=lambda: t0 + timedelta(days=10),
            )
            self.assertEqual(resp.origem, "cache_fallback")
            self.assertTrue(resp.defasado)
            self.assertEqual(resp.dados, {"total": 2118})
            self.assertEqual(pausas, [2.0, 4.0])
            self.assertIn("timed out", resp.erro_rede)

            # Simula URLError (sem internet) sem cache -> levanta ErroIndisponibilidadeAPI
            def leitor_offline(u, espera):
                raise urllib.error.URLError("Name or service not known")

            with self.assertRaises(cache.ErroIndisponibilidadeAPI):
                cache.buscar_json_resiliente(
                    "https://apisidra.ibge.gov.br/sem-cache",
                    pasta_cache=pasta,
                    tentativas=2,
                    leitor_http=leitor_offline,
                    dormir=lambda _: None,
                )

    def test_http_503_e_429_recuperam_em_retry_e_404_nao_repete(self):
        url = "https://apisidra.ibge.gov.br/values/t/5938"
        tentativas_visto = {"n": 0}

        def leitor_flaky(u, espera):
            tentativas_visto["n"] += 1
            if tentativas_visto["n"] == 1:
                raise _http_error(u, 503, "Service Unavailable")
            if tentativas_visto["n"] == 2:
                raise _http_error(u, 429, "Too Many Requests")
            return b'{"ok": true}'

        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp) / "cache"
            resp = cache.buscar_json_resiliente(
                url, pasta_cache=pasta, tentativas=4, leitor_http=leitor_flaky, dormir=lambda _: None
            )
            self.assertEqual(resp.origem, "rede")
            self.assertEqual(resp.dados, {"ok": True})
            self.assertEqual(tentativas_visto["n"], 3)

            # HTTP 404 não deve repetir tentativas
            cont_404 = {"n": 0}

            def leitor_404(u, espera):
                cont_404["n"] += 1
                raise _http_error(u, 404, "Not Found")

            with self.assertRaises(cache.ErroIndisponibilidadeAPI):
                cache.buscar_json_resiliente(
                    "https://apisidra.ibge.gov.br/nao-existe",
                    pasta_cache=pasta,
                    tentativas=4,
                    leitor_http=leitor_404,
                    dormir=lambda _: None,
                )
            self.assertEqual(cont_404["n"], 1)

    def test_cache_corrompido_ou_adulterado_e_ignorado(self):
        url = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios/5209200"
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp) / "cache"
            cache.gravar_cache(pasta, url, {"id": 5209200})
            arq = pasta / f"{cache.chave_cache(url)}.json"

            # Adultera payload sem atualizar sha256_conteudo
            envelope = json.loads(arq.read_text(encoding="utf-8"))
            envelope["dados"]["id"] = 9999999
            arq.write_text(json.dumps(envelope), encoding="utf-8")
            self.assertIsNone(cache.ler_cache(pasta, url))

            # Arquivo truncado (JSON inválido)
            arq.write_text("{corrompido", encoding="utf-8")
            self.assertIsNone(cache.ler_cache(pasta, url))

            # Sem cache íntegro e com rede fora -> erro explícito
            with self.assertRaises(cache.ErroIndisponibilidadeAPI):
                cache.buscar_json_resiliente(
                    url,
                    pasta_cache=pasta,
                    tentativas=1,
                    leitor_http=lambda u, e: (_ for _ in ()).throw(TimeoutError("timeout")),
                    dormir=lambda _: None,
                )

    def test_modo_somente_cache_funciona_offline_e_falha_se_vazio(self):
        url = "https://apisidra.ibge.gov.br/values/t/9514"
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp) / "cache"
            with self.assertRaises(cache.ErroIndisponibilidadeAPI):
                cache.buscar_json_resiliente(url, pasta_cache=pasta, somente_cache=True)

            cache.gravar_cache(pasta, url, [{"V": "19545"}])
            # leitor_http nunca deve ser chamado em modo somente_cache
            resp = cache.buscar_json_resiliente(
                url,
                pasta_cache=pasta,
                somente_cache=True,
                leitor_http=lambda u, e: (_ for _ in ()).throw(AssertionError("não deveria chamar rede")),
            )
            self.assertEqual(resp.origem, "somente_cache")
            self.assertEqual(resp.dados, [{"V": "19545"}])

    def test_integracao_buscador_resiliente_com_baixar_ibge_em_fallback(self):
        from test_ibge import _criar_buscador_simulado

        mock_ok, _ = _criar_buscador_simulado()
        with tempfile.TemporaryDirectory() as tmp:
            pasta_cache = Path(tmp) / "cache"
            pasta_saida = Path(tmp) / "ibge"
            # Preaquece cache local com respostas válidas do IBGE
            for url in ibge.urls_ibge().values():
                cache.gravar_cache(
                    pasta_cache, url, mock_ok(url), agora=datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
                )

            # Simula API IBGE 100% fora do ar (timeout): buscador resiliente deve usar cache_fallback
            registro = []
            buscador = cache.criar_buscador_resiliente(
                pasta_cache=pasta_cache,
                ttl_horas=1,
                tentativas=1,
                registro=registro,
                leitor_http=lambda u, e: (_ for _ in ()).throw(TimeoutError("IBGE fora do ar")),
                dormir=lambda _: None,
            )
            resumo = ibge.executar_ingestao(pasta_saida, buscador=buscador)
            self.assertEqual(resumo["demografia"]["populacao_total"], 1000)
            self.assertEqual(len(registro), 10)
            self.assertTrue(all(r.origem == "cache_fallback" and r.defasado for r in registro))


class TestesSnapshotEFallbackLocal(unittest.TestCase):
    def test_classificar_frescor_e_gerar_snapshot_validado(self):
        self.assertEqual(snap.classificar_frescor(10, 30), "atualizado")
        self.assertEqual(snap.classificar_frescor(40, 30), "atencao")
        self.assertEqual(snap.classificar_frescor(60, 30), "defasado")

        with tempfile.TemporaryDirectory() as tmp:
            arq_snap = Path(tmp) / "snapshot_offline.json"
            doc = snap.gerar_snapshot_offline(RAIZ, saida=arq_snap, hoje=date(2026, 12, 22))
            self.assertEqual(snap.validar_snapshot(doc), [])
            self.assertTrue(arq_snap.exists())
            self.assertGreaterEqual(len(doc["fontes"]), 9)
            self.assertTrue(all(f["disponivel_offline"] for f in doc["fontes"]))

    def test_cadeia_fallback_sqlite_csv_json_e_sqlite_corrompido(self):
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            arq_db = pasta / "banco.sqlite"
            arq_csv = pasta / "metricas.csv"
            arq_snap = pasta / "snapshot.json"

            cm.consolidar(RAIZ, saida_csv=arq_csv, saida_sqlite=arq_db)
            snap.gerar_snapshot_offline(RAIZ, saida=arq_snap, hoje=date(2026, 12, 22))

            # 1. SQLite íntegro -> origem == 'sqlite'
            res_db = snap.carregar_metricas_com_fallback(
                RAIZ, banco_sqlite=arq_db, csv_metricas=arq_csv, snapshot_json=arq_snap
            )
            self.assertEqual(res_db["origem"], "sqlite")
            self.assertGreater(len(res_db["metricas"]), 500)

            # 2. SQLite corrompido -> cai automaticamente para 'csv_fallback'
            arq_db.write_bytes(b"arquivo corrompido nao e sqlite")
            res_csv = snap.carregar_metricas_com_fallback(
                RAIZ, banco_sqlite=arq_db, csv_metricas=arq_csv, snapshot_json=arq_snap
            )
            self.assertEqual(res_csv["origem"], "csv_fallback")
            self.assertTrue(res_csv["avisos"])
            self.assertGreater(len(res_csv["metricas"]), 500)

            # 3. Sem SQLite nem CSV -> cai para 'json_snapshot_fallback'
            arq_db.unlink()
            arq_csv.unlink()
            res_json = snap.carregar_metricas_com_fallback(
                RAIZ, banco_sqlite=arq_db, csv_metricas=arq_csv, snapshot_json=arq_snap
            )
            self.assertEqual(res_json["origem"], "json_snapshot_fallback")
            self.assertGreater(len(res_json["metricas"]), 50)


class TestesPainelStatusENotificacaoExtracao(unittest.TestCase):
    def test_texto_dos_dados_nao_fecha_script(self):
        html = painel_status.gerar_html({"aviso": "</script><b>x</b>", "fontes": []})
        self.assertNotIn("</script><b>x</b>", html)

    def test_snapshot_e_painel_status_publicados_e_notificacao_nos_paineis(self):
        arq_snap = RAIZ / "dados" / "snapshot_offline.json"
        if not arq_snap.exists():
            self.skipTest("snapshot offline ainda não gerado")

        doc = json.loads(arq_snap.read_text(encoding="utf-8"))
        self.assertEqual(snap.validar_snapshot(doc), [])

        html_status = (RAIZ / "painel" / "status_dados.html").read_text(encoding="utf-8")
        self.assertEqual(html_status, painel_status.gerar_html(painel_status.carregar()))
        self.assertIn("default-src 'none'", html_status)
        self.assertEqual(re.findall(r'src="(?!data:)[^"]*"', html_status), [])
        self.assertEqual(re.findall(r'<link[^>]+href="(?!data:)[^"]*"', html_status), [])
        self.assertEqual(re.findall(r"@import|url\((?!data:)|fetch\(", html_status), [])
        self.assertIn('role="status"', html_status)

        # A página inicial e os 5 painéis principais exibem a notificação visível da data de extração
        for nome in ("index.html", "educacao.html", "juventude.html", "terceiro_setor.html", "economia.html", "trabalho.html"):
            html = (RAIZ / "painel" / nome).read_text(encoding="utf-8")
            self.assertIn('class="aviso-extracao"', html, f"{nome} sem aviso-extracao")
            self.assertIn("status_dados.html", html, f"{nome} sem link para status_dados.html")


if __name__ == "__main__":
    unittest.main()
