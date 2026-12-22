"""Camada de cache offline em disco e resiliência HTTP para APIs públicas.

Oferece retry com backoff exponencial para falhas transitórias (timeout, URLError,
HTTP 429/5xx, JSON truncado), validação de integridade SHA-256 e fallback automático
stale-while-error para cópia local em cache quando o serviço externo está fora do ar.

Usa apenas a biblioteca padrão do Python.
"""

import gzip
import hashlib
import http.client
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from baixar_pnds import CABECALHOS

RAIZ = Path(__file__).resolve().parent.parent
PASTA_CACHE = RAIZ / "dados" / "cache"


class ErroIndisponibilidadeAPI(RuntimeError):
    """Levantada quando a API falha e não há cache local íntegro para fallback."""


@dataclass(frozen=True)
class RespostaCache:
    dados: object
    origem: str  # "rede" | "cache_fresco" | "somente_cache" | "cache_fallback"
    data_extracao: str
    defasado: bool
    erro_rede: str | None = None


def chave_cache(url):
    """Calcula chave determinística SHA-256 para uma URL."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _hash_dados(dados):
    canonico = json.dumps(dados, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def _agora_utc():
    return datetime.now(timezone.utc)


def _ler_http_padrao(url, espera):
    pedido = urllib.request.Request(url, headers=CABECALHOS)
    with urllib.request.urlopen(pedido, timeout=espera) as resposta:
        corpo = resposta.read()
        if resposta.headers.get("Content-Encoding") == "gzip":
            corpo = gzip.decompress(corpo)
    return corpo


def ler_cache(pasta_cache, url):
    """Lê envelope do cache local validando integridade SHA-256; devolve None se inválido."""
    caminho = Path(pasta_cache) / f"{chave_cache(url)}.json"
    if not caminho.exists():
        return None
    try:
        envelope = json.loads(caminho.read_text(encoding="utf-8"))
        if not isinstance(envelope, dict):
            return None
        if envelope.get("url") != url or "dados" not in envelope or not envelope.get("extraido_em"):
            return None
        if envelope.get("sha256_conteudo") != _hash_dados(envelope["dados"]):
            return None
        datetime.fromisoformat(envelope["extraido_em"])
        return envelope
    except (OSError, ValueError, TypeError):
        return None


def gravar_cache(pasta_cache, url, dados, agora=None):
    """Grava envelope de cache atomicamente (.tmp -> .replace()) com hash SHA-256."""
    pasta = Path(pasta_cache)
    pasta.mkdir(parents=True, exist_ok=True)
    instante = agora or _agora_utc()
    envelope = {
        "url": url,
        "extraido_em": instante.isoformat(),
        "sha256_conteudo": _hash_dados(dados),
        "dados": dados,
    }
    destino = pasta / f"{chave_cache(url)}.json"
    temporario = destino.with_suffix(".json.tmp")
    temporario.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
    temporario.replace(destino)
    return envelope


def _idade_horas(extraido_em_iso, agora):
    dt = datetime.fromisoformat(extraido_em_iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0.0, (agora - dt).total_seconds() / 3600.0)


def buscar_json_resiliente(
    url,
    *,
    pasta_cache=PASTA_CACHE,
    ttl_horas=168.0,
    somente_cache=False,
    fallback_em_erro=True,
    tentativas=4,
    espera=30.0,
    pausa_base=2.0,
    leitor_http=None,
    dormir=time.sleep,
    relogio=None,
):
    """Consulta JSON com cache em disco, retry exponencial e fallback stale-while-error."""
    agora = (relogio or _agora_utc)()
    em_cache = ler_cache(pasta_cache, url)

    if somente_cache:
        if em_cache is None:
            raise ErroIndisponibilidadeAPI(f"modo offline ativo sem cache local válido para {url}")
        idade = _idade_horas(em_cache["extraido_em"], agora)
        return RespostaCache(
            dados=em_cache["dados"],
            origem="somente_cache",
            data_extracao=em_cache["extraido_em"],
            defasado=idade > ttl_horas,
        )

    if em_cache is not None and _idade_horas(em_cache["extraido_em"], agora) <= ttl_horas:
        return RespostaCache(
            dados=em_cache["dados"],
            origem="cache_fresco",
            data_extracao=em_cache["extraido_em"],
            defasado=False,
        )

    leitor = leitor_http or _ler_http_padrao
    ultimo_erro = None
    for tentativa in range(1, max(1, tentativas) + 1):
        try:
            corpo = leitor(url, espera)
            dados = json.loads(corpo.decode("utf-8") if isinstance(corpo, (bytes, bytearray)) else corpo)
            env = gravar_cache(pasta_cache, url, dados, agora=agora)
            return RespostaCache(
                dados=dados,
                origem="rede",
                data_extracao=env["extraido_em"],
                defasado=False,
            )
        except urllib.error.HTTPError as erro:
            ultimo_erro = erro
            if erro.code < 500 and erro.code != 429:
                break
        except (TimeoutError, OSError, EOFError, ValueError, http.client.HTTPException) as erro:
            ultimo_erro = erro
        if tentativa < tentativas:
            dormir(pausa_base * (2 ** (tentativa - 1)))

    if fallback_em_erro and em_cache is not None:
        return RespostaCache(
            dados=em_cache["dados"],
            origem="cache_fallback",
            data_extracao=em_cache["extraido_em"],
            defasado=True,
            erro_rede=str(ultimo_erro),
        )

    raise ErroIndisponibilidadeAPI(
        f"API indisponível em {url} após {tentativas} tentativa(s) e sem cache local íntegro: {ultimo_erro}"
    ) from ultimo_erro


def criar_buscador_resiliente(
    *,
    pasta_cache=PASTA_CACHE,
    ttl_horas=168.0,
    somente_cache=False,
    fallback_em_erro=True,
    registro=None,
    **kwargs,
):
    """Cria função buscador(url) -> dados compatível com os coletores do repositório."""

    def buscador(url):
        resp = buscar_json_resiliente(
            url,
            pasta_cache=pasta_cache,
            ttl_horas=ttl_horas,
            somente_cache=somente_cache,
            fallback_em_erro=fallback_em_erro,
            **kwargs,
        )
        if registro is not None:
            registro.append(resp)
        return resp.dados

    return buscador
