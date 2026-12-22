"""Ingestão de movimentações de empregos formais (Novo CAGED e RAIS) de Guapó - GO.

Uso:
    python scripts/baixar_profissao.py                                    # carga padrão: CAGED 2024–2026 + RAIS 2024–2025
    python scripts/baixar_profissao.py --anos 2025 2026 --sem-rais --saida teste
    python scripts/baixar_profissao.py --anos-rais 2025 --sem-caged --saida teste

Fontes oficiais: FTP PDET do Ministério do Trabalho e Emprego (ftp.mtps.gov.br).
- Novo CAGED: Série com Ajustes (CAGEDMOV + CAGEDFOR - CAGEDEXC) por competênciamov.
- RAIS: Vínculos formais ativos em 31/12 (RAIS_VINC_PUB_CENTRO_OESTE.7z).

Usa apenas a biblioteca padrão do Python (e tar/7z do sistema para streaming de .7z).
"""

import argparse
import csv
import ftplib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
from xml.etree.ElementTree import iterparse

from baixar_pnds import gravar_csv
from schema_profissao import (
    COLUNAS_CAGED_DETALHE,
    COLUNAS_CAGED_MENSAL,
    COLUNAS_CBO,
    COLUNAS_RAIS_ESTOQUE,
    MUNICIPIO_IBGE,
    MUNICIPIO_MTE,
    SALARIO_MINIMO_ANUAL,
    classificar_faixa_etaria,
    classificar_faixa_salarial,
    classificar_grau_instrucao,
    cnae_divisao_para_grande_setor,
    salario_valido,
    secao_para_grande_setor,
    validar_caged_detalhamento,
    validar_caged_mensal,
    validar_rais_estoque,
)

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "dados" / "profissao"

FTP_HOST = "ftp.mtps.gov.br"
FTP_CAGED_BASE = "/pdet/microdados/NOVO CAGED"
FTP_CAGED_LAYOUT = f"{FTP_CAGED_BASE}/Layout Não-identificado Novo Caged Movimentação.xlsx"
FTP_RAIS_BASE = "/pdet/microdados/RAIS"

ANOS_CAGED_PADRAO = [2024, 2025, 2026]
ANOS_RAIS_PADRAO = [2024, 2025]
PARALELO = 3
TENTATIVAS = 4

_NS_XL = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _simplificar(texto):
    decomposto = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", sem_acento.lower())


def _normalizar_linha(linha):
    return {_simplificar(k): (v or "").strip() for k, v in linha.items() if k is not None}


def _ler_float_br(texto):
    bruto = (texto or "").strip()
    if not bruto or bruto in ("-1", "{ñ class}", "{ñclass}", "NA"):
        return None
    try:
        return float(bruto.replace(",", "."))
    except ValueError:
        return None


def _normalizar_cbo(bruto):
    digitos = "".join(c for c in (bruto or "") if c.isdigit())
    if not digitos or int(digitos) <= 0:
        return "999999"
    return digitos.zfill(6)[:6]


def interpretar_movimento_caged(linha, origem):
    """Interpreta uma linha do Novo CAGED (MOV/FOR/EXC); retorna None fora de Guapó."""
    norm = _normalizar_linha(linha)
    if norm.get("municipio") != MUNICIPIO_MTE:
        return None

    comp = norm.get("competenciamov", "")
    if not re.fullmatch(r"20\d\d(?:0[1-9]|1[0-2])", comp):
        return None
    ano, mes = int(comp[:4]), int(comp[4:6])

    try:
        saldo_bruto = int(norm.get("saldomovimentacao", "0"))
    except ValueError:
        return None
    if saldo_bruto not in (1, -1):
        return None

    sinal_ajuste = -1 if origem.upper() == "EXC" else 1
    sal_bruto = _ler_float_br(norm.get("salario", ""))
    sal_limpo = salario_valido(sal_bruto, ano)

    return {
        "ano": ano,
        "mes": mes,
        "competencia": f"{ano:04d}-{mes:02d}",
        "grande_setor": secao_para_grande_setor(norm.get("secao", "")),
        "eh_admissao": saldo_bruto == 1,
        "peso": sinal_ajuste,
        "cbo": _normalizar_cbo(norm.get("cbo2002ocupacao", "")),
        "grau_instrucao": classificar_grau_instrucao(norm.get("graudeinstrucao", "")),
        "faixa_etaria": classificar_faixa_etaria(norm.get("idade", "")),
        "faixa_salarial": classificar_faixa_salarial(sal_bruto, ano),
        "salario": sal_limpo,
    }


def _acumular_balde(baldes, chave, mov):
    b = baldes.setdefault(chave, [0, 0, 0.0, 0, 0.0, 0])  # adm, desl, sum_a, cnt_a, sum_d, cnt_d
    peso = mov["peso"]
    if mov["eh_admissao"]:
        b[0] += peso
        if mov["salario"] is not None:
            b[2] += mov["salario"] * peso
            b[3] += peso
    else:
        b[1] += peso
        if mov["salario"] is not None:
            b[4] += mov["salario"] * peso
            b[5] += peso


def _media_fmt(soma, cont):
    if cont <= 0 or soma <= 0:
        return ""
    return f"{soma / cont:.2f}"


def agregar_caged(movimentos, dicionario_cbo, anos_validos=None):
    """Agrega movimentos ajustados (MOV+FOR-EXC) em séries mensais e detalhamento anual."""
    mensal_baldes = {}
    det_baldes = {}

    for mov in movimentos:
        if anos_validos is not None and mov["ano"] not in anos_validos:
            continue
        _acumular_balde(mensal_baldes, (mov["competencia"], mov["ano"], mov["mes"], mov["grande_setor"]), mov)

        cbo_cod = mov["cbo"]
        cbo_nome = dicionario_cbo.get(cbo_cod, "Não identificado" if cbo_cod == "999999" else f"CBO {cbo_cod}")
        dimensoes = (
            ("cbo", cbo_cod, cbo_nome),
            ("faixa_salarial", *mov["faixa_salarial"]),
            ("grau_instrucao", *mov["grau_instrucao"]),
            ("faixa_etaria", *mov["faixa_etaria"]),
        )
        for dim, cod_cat, rot_cat in dimensoes:
            _acumular_balde(det_baldes, (mov["ano"], mov["grande_setor"], dim, cod_cat, rot_cat), mov)

    mensal = []
    for (comp, ano, mes, setor), (adm, desl, sa, ca, sd, cd) in sorted(mensal_baldes.items()):
        mensal.append({
            "codigo_ibge": MUNICIPIO_IBGE,
            "competencia": comp,
            "ano": str(ano),
            "mes": f"{mes:02d}",
            "grande_setor": setor,
            "admissoes": str(adm),
            "desligamentos": str(desl),
            "saldo": str(adm - desl),
            "salario_medio_admissao": _media_fmt(sa, ca),
            "salario_medio_desligamento": _media_fmt(sd, cd),
            "fonte": "MTE, Novo CAGED (Série com Ajustes)",
        })

    detalhe = []
    for (ano, setor, dim, cod_cat, rot_cat), (adm, desl, sa, ca, _, _) in sorted(det_baldes.items()):
        detalhe.append({
            "codigo_ibge": MUNICIPIO_IBGE,
            "ano": str(ano),
            "grande_setor": setor,
            "dimensao": dim,
            "codigo_categoria": cod_cat,
            "categoria": rot_cat,
            "admissoes": str(adm),
            "desligamentos": str(desl),
            "saldo": str(adm - desl),
            "salario_medio_admissao": _media_fmt(sa, ca),
            "fonte": "MTE, Novo CAGED (Série com Ajustes)",
        })

    return mensal, detalhe


def _pegar_primeiro(norm, candidatos):
    for c in candidatos:
        if c in norm:
            return norm[c]
    return ""


def interpretar_vinculo_rais(linha, ano):
    """Interpreta uma linha da RAIS Vínculos (layout clássico ';' ou novo '.COMT' ',')."""
    norm = _normalizar_linha(linha)
    municipio = _pegar_primeiro(norm, ("municipiocodigo", "municipio"))
    if municipio != MUNICIPIO_MTE:
        return None
    ativo = _pegar_primeiro(
        norm, ("indvinculoativo3112codigo", "vinculoativo3112", "indvinculoativo3112")
    )
    if ativo != "1":
        return None

    cnae = _pegar_primeiro(
        norm, ("cnae20classecodigo", "cnae20subclassecodigo", "cnae20classe", "cnae20subclasse", "cnaeclasse")
    )
    subsetor = _pegar_primeiro(norm, ("ibgesubsetorcodigo", "ibgesubsetor", "subsetoribge"))
    cbo_bruto = _pegar_primeiro(
        norm, ("cbo2002ocupacaocodigo", "cboocupacao2002", "cbo2002ocupacao")
    )
    esc_bruto = _pegar_primeiro(
        norm, ("escolaridadeapos2005codigo", "escolaridadeapos2005", "grauinstrucao20051985", "graudeinstrucao")
    )
    idade_bruta = _pegar_primeiro(norm, ("idade",))
    rem_nom_bruto = _ler_float_br(
        _pegar_primeiro(norm, ("vlremmedianom", "vlremunmedianom", "vlremunmedia"))
    )
    rem_sm_bruto = _ler_float_br(_pegar_primeiro(norm, ("vlremmediasm", "vlremunmediasm")))

    rem_nom = salario_valido(rem_nom_bruto, ano)
    rem_sm = rem_sm_bruto if (rem_sm_bruto is not None and 0 < rem_sm_bruto <= 150.0) else None

    return {
        "ano": int(ano),
        "grande_setor": cnae_divisao_para_grande_setor(cnae, subsetor),
        "cbo": _normalizar_cbo(cbo_bruto),
        "grau_instrucao": classificar_grau_instrucao(esc_bruto),
        "faixa_etaria": classificar_faixa_etaria(idade_bruta),
        "faixa_salarial": classificar_faixa_salarial(rem_nom, ano),
        "rem_nom": rem_nom,
        "rem_sm": rem_sm,
    }


def agregar_rais(vinculos, dicionario_cbo):
    """Agrega vínculos ativos em 31/12 da RAIS por ano, grande setor e dimensão."""
    baldes = {}

    def somar(chave, v):
        b = baldes.setdefault(chave, [0, 0.0, 0, 0.0, 0])  # vinc, sum_nom, cnt_nom, sum_sm, cnt_sm
        b[0] += 1
        if v["rem_nom"] is not None:
            b[1] += v["rem_nom"]
            b[2] += 1
        if v["rem_sm"] is not None:
            b[3] += v["rem_sm"]
            b[4] += 1

    for v in vinculos:
        cbo_cod = v["cbo"]
        cbo_nome = dicionario_cbo.get(cbo_cod, "Não identificado" if cbo_cod == "999999" else f"CBO {cbo_cod}")
        somar((v["ano"], v["grande_setor"], "total_setor", "total", "Total do setor"), v)
        somar((v["ano"], v["grande_setor"], "cbo", cbo_cod, cbo_nome), v)
        somar((v["ano"], v["grande_setor"], "faixa_salarial", *v["faixa_salarial"]), v)
        somar((v["ano"], v["grande_setor"], "grau_instrucao", *v["grau_instrucao"]), v)
        somar((v["ano"], v["grande_setor"], "faixa_etaria", *v["faixa_etaria"]), v)

    registros = []
    for (ano, setor, dim, cod_cat, rot_cat), (vinc, sn, cn, ssm, csm) in sorted(baldes.items()):
        registros.append({
            "codigo_ibge": MUNICIPIO_IBGE,
            "ano": str(ano),
            "grande_setor": setor,
            "dimensao": dim,
            "codigo_categoria": cod_cat,
            "categoria": rot_cat,
            "vinculos_ativos": str(vinc),
            "remuneracao_media_nominal": _media_fmt(sn, cn),
            "remuneracao_media_sm": _media_fmt(ssm, csm),
            "fonte": f"MTE, RAIS Vínculos {ano}",
        })
    return registros


def extrair_dicionario_cbo_xlsx(corpo_xlsx):
    """Lê a aba cbo2002ocupação do Layout .xlsx do Novo CAGED (stdlib apenas)."""
    with zipfile.ZipFile(io.BytesIO(corpo_xlsx)) as z:
        textos = []
        if "xl/sharedStrings.xml" in z.namelist():
            with z.open("xl/sharedStrings.xml") as f:
                for _, el in iterparse(f):
                    if el.tag == _NS_XL + "si":
                        textos.append("".join(t.text or "" for t in el.iter(_NS_XL + "t")))
                        el.clear()

        rels = {}
        with z.open("xl/_rels/workbook.xml.rels") as f:
            for _, el in iterparse(f):
                if el.tag.endswith("Relationship"):
                    rels[el.get("Id")] = el.get("Target")

        alvo_sheet = None
        with z.open("xl/workbook.xml") as f:
            for _, el in iterparse(f):
                if el.tag == _NS_XL + "sheet":
                    nome = _simplificar(el.get("name", ""))
                    if "cbo2002" in nome:
                        rid = el.get(_NS_REL + "id")
                        alvo = rels[rid].lstrip("/")
                        alvo_sheet = alvo if alvo.startswith("xl/") else f"xl/{alvo}"
                        break
        if not alvo_sheet:
            raise RuntimeError("aba cbo2002ocupação não encontrada no Layout .xlsx")

        dicionario = {}
        with z.open(alvo_sheet) as f:
            for _, el in iterparse(f):
                if el.tag != _NS_XL + "row":
                    continue
                vals = []
                for c in el.findall(_NS_XL + "c"):
                    if c.get("t") == "inlineStr":
                        vals.append("".join(t.text or "" for t in c.iter(_NS_XL + "t")).strip())
                    else:
                        v = c.find(_NS_XL + "v")
                        if v is not None and v.text is not None:
                            vals.append(
                                (textos[int(v.text)] if c.get("t") == "s" else v.text).strip()
                            )
                if len(vals) >= 2 and vals[0].isdigit():
                    dicionario[vals[0].zfill(6)] = " ".join(vals[1].split())
                el.clear()
    return dicionario


def _comando_extrator_7z():
    for cmd in ("7z", "7za"):
        caminho = shutil.which(cmd)
        if caminho:
            return lambda arq: [caminho, "x", "-so", arq]
    # no Git Bash, o tar do PATH é o GNU, que não abre .7z; o do Windows abre
    tar_do_windows = Path(os.environ.get("SystemRoot", "")) / "System32" / "tar.exe"
    tar = str(tar_do_windows) if tar_do_windows.is_file() else shutil.which("tar")
    if tar:
        return lambda arq: [tar, "-xOf", arq]
    raise RuntimeError(
        "nenhum extrator .7z encontrado no PATH (instale 7z/p7zip ou use tar/bsdtar com libarchive)"
    )


def _abrir_ftp():
    ftp = ftplib.FTP(FTP_HOST, timeout=60)
    ftp.encoding = "latin-1"
    ftp.login()
    return ftp


def _baixar_ftp_arquivo(caminho_remoto, destino_local):
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            ftp = _abrir_ftp()
            try:
                with open(destino_local, "wb") as f:
                    ftp.retrbinary(f"RETR {caminho_remoto}", f.write)
            finally:
                try:
                    ftp.quit()
                except Exception:
                    pass
            return
        except Exception as erro:
            falha = erro
            if tentativa < TENTATIVAS:
                time.sleep(2**tentativa)
    raise RuntimeError(f"falhou ao baixar {caminho_remoto}: {falha}")


def _baixar_ftp_bytes(caminho_remoto):
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            ftp = _abrir_ftp()
            buf = io.BytesIO()
            try:
                ftp.retrbinary(f"RETR {caminho_remoto}", buf.write)
            finally:
                try:
                    ftp.quit()
                except Exception:
                    pass
            return buf.getvalue()
        except Exception as erro:
            falha = erro
            if tentativa < TENTATIVAS:
                time.sleep(2**tentativa)
    raise RuntimeError(f"falhou ao baixar {caminho_remoto}: {falha}")


def _listar_arquivos_caged(anos):
    ftp = _abrir_ftp()
    arquivos = []
    try:
        for ano in sorted(anos):
            meses = sorted(ftp.nlst(f"{FTP_CAGED_BASE}/{ano}"))
            for pasta_mes in meses:
                if not re.search(r"/20\d\d(?:0[1-9]|1[0-2])$", pasta_mes):
                    continue
                for arq in sorted(ftp.nlst(pasta_mes)):
                    nome = arq.rsplit("/", 1)[-1].upper()
                    if nome.endswith(".7Z") and nome.startswith(("CAGEDMOV", "CAGEDFOR", "CAGEDEXC")):
                        origem = nome[5:8]
                        arquivos.append((arq, origem))
    finally:
        ftp.quit()
    return arquivos


def _obter_arquivo_ftp(caminho_remoto, nome_cache, cache_dir):
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        destino = cache_dir / nome_cache
        if not destino.exists():
            tmp = destino.with_suffix(destino.suffix + ".tmp")
            _baixar_ftp_arquivo(caminho_remoto, str(tmp))
            tmp.replace(destino)
        return str(destino), None
    td = tempfile.TemporaryDirectory()
    local = os.path.join(td.name, nome_cache)
    _baixar_ftp_arquivo(caminho_remoto, local)
    return local, td


def _processar_7z_caged(caminho_remoto, origem, extrator, cache_dir=None):
    nome = caminho_remoto.rsplit("/", 1)[-1]
    local, td = _obter_arquivo_ftp(caminho_remoto, nome, cache_dir)
    try:
        proc = subprocess.Popen(
            extrator(local), stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        primeira = proc.stdout.readline()
        if not primeira:
            _, err = proc.communicate()
            raise RuntimeError(f"falha ao extrair {caminho_remoto}: {err.decode('utf-8', 'replace')}")
        colunas = primeira.decode("utf-8-sig", "replace").strip().split(";")
        marcador = f";{MUNICIPIO_MTE};".encode("ascii")
        movs = []
        for raw in proc.stdout:
            if marcador in raw:
                valores = raw.decode("utf-8", "replace").strip().split(";")
                if len(valores) == len(colunas):
                    m = interpretar_movimento_caged(dict(zip(colunas, valores)), origem)
                    if m is not None:
                        movs.append(m)
        _, err = proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"extrator falhou em {caminho_remoto}: {err.decode('utf-8', 'replace')}")
        return movs
    finally:
        if td is not None:
            td.cleanup()


def _processar_7z_rais(ano, extrator, cache_dir=None):
    caminho_remoto = f"{FTP_RAIS_BASE}/{ano}/RAIS_VINC_PUB_CENTRO_OESTE.7z"
    local, td = _obter_arquivo_ftp(caminho_remoto, f"rais_{ano}_co.7z", cache_dir)
    try:
        proc = subprocess.Popen(
            extrator(local), stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        primeira = proc.stdout.readline()
        if not primeira:
            _, err = proc.communicate()
            raise RuntimeError(f"falha ao extrair {caminho_remoto}: {err.decode('utf-8', 'replace')}")
        cab_txt = primeira.decode("latin-1", "replace").strip()
        delim = "," if cab_txt.count(",") > cab_txt.count(";") else ";"
        colunas = next(csv.reader([cab_txt], delimiter=delim))
        marcador = MUNICIPIO_MTE.encode("ascii")
        vinculos = []
        for raw in proc.stdout:
            if marcador in raw:
                texto = raw.decode("latin-1", "replace").strip()
                valores = next(csv.reader([texto], delimiter=delim))
                if len(valores) >= len(colunas):
                    v = interpretar_vinculo_rais(dict(zip(colunas, valores)), ano)
                    if v is not None:
                        vinculos.append(v)
        _, err = proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"extrator falhou em {caminho_remoto}: {err.decode('utf-8', 'replace')}")
        return vinculos
    finally:
        if td is not None:
            td.cleanup()


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Ingere movimentações do Novo CAGED e estoque anual da RAIS para Guapó - GO."
    )
    parser.add_argument(
        "--anos",
        nargs="+",
        type=int,
        default=ANOS_CAGED_PADRAO,
        help="anos do Novo CAGED (padrão: 2024 2025 2026)",
    )
    parser.add_argument(
        "--anos-rais",
        nargs="+",
        type=int,
        default=ANOS_RAIS_PADRAO,
        help="anos-base da RAIS Vínculos (padrão: 2024 2025)",
    )
    parser.add_argument("--sem-caged", action="store_true", help="pula download do Novo CAGED")
    parser.add_argument("--sem-rais", action="store_true", help="pula download da RAIS")
    parser.add_argument("--cache-dir", type=Path, default=None, help="pasta opcional para cache dos .7z")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta de saída")
    args = parser.parse_args()

    extrator = _comando_extrator_7z()
    print("Baixando dicionário oficial de CBO 2002 (Layout Novo CAGED)...", flush=True)
    dicionario_cbo = extrair_dicionario_cbo_xlsx(_baixar_ftp_bytes(FTP_CAGED_LAYOUT))
    print(f"  {len(dicionario_cbo)} ocupações CBO 2002 carregadas", flush=True)

    mensal, detalhe, rais_estoque = [], [], []
    arquivos_caged_lidos = []
    anos_rais_lidos = []
    cbos_usados = set()

    if not args.sem_caged:
        arquivos = _listar_arquivos_caged(args.anos)
        print(f"Processando {len(arquivos)} arquivos do Novo CAGED ({args.anos})...", flush=True)
        todos_movs = []
        falhas = 0
        with ThreadPoolExecutor(PARALELO) as executor:
            tarefas = {
                executor.submit(_processar_7z_caged, arq, orig, extrator, args.cache_dir): (arq, orig)
                for arq, orig in arquivos
            }
            for tarefa in as_completed(tarefas):
                arq, orig = tarefas[tarefa]
                nome = arq.rsplit("/", 1)[-1]
                try:
                    movs = tarefa.result()
                    todos_movs.extend(movs)
                    arquivos_caged_lidos.append(arq)
                    print(f"  {nome}: {len(movs)} movimentos em Guapó", flush=True)
                except Exception as erro:
                    falhas += 1
                    print(f"  {nome}: ERRO: {erro}", file=sys.stderr, flush=True)
        if falhas:
            print(f"{falhas} arquivos do CAGED falharam; nada foi gravado.", file=sys.stderr)
            return 1

        mensal, detalhe = agregar_caged(todos_movs, dicionario_cbo, anos_validos=set(args.anos))
        problemas = validar_caged_mensal(mensal) + validar_caged_detalhamento(detalhe, mensal)
        if problemas:
            print("\n".join(problemas[:30]), file=sys.stderr)
            print(f"{len(problemas)} problemas de validação no CAGED; nada foi gravado.", file=sys.stderr)
            return 1
        cbos_usados.update(r["codigo_categoria"] for r in detalhe if r["dimensao"] == "cbo")

    if not args.sem_rais:
        print(f"Processando RAIS Vínculos Centro-Oeste ({args.anos_rais})...", flush=True)
        todos_vinculos = []
        for ano in sorted(args.anos_rais):
            vincs = _processar_7z_rais(ano, extrator, args.cache_dir)
            print(f"  RAIS {ano}: {len(vincs)} vínculos ativos em 31/12 em Guapó", flush=True)
            todos_vinculos.extend(vincs)
            anos_rais_lidos.append(ano)
        rais_estoque = agregar_rais(todos_vinculos, dicionario_cbo)
        problemas = validar_rais_estoque(rais_estoque)
        if problemas:
            print("\n".join(problemas[:30]), file=sys.stderr)
            print(f"{len(problemas)} problemas de validação na RAIS; nada foi gravado.", file=sys.stderr)
            return 1
        cbos_usados.update(r["codigo_categoria"] for r in rais_estoque if r["dimensao"] == "cbo")

    args.saida.mkdir(parents=True, exist_ok=True)
    if mensal:
        gravar_csv(
            args.saida / "caged_mensal_setor.csv",
            COLUNAS_CAGED_MENSAL,
            [[r[c] for c in COLUNAS_CAGED_MENSAL] for r in mensal],
        )
        gravar_csv(
            args.saida / "caged_detalhamento.csv",
            COLUNAS_CAGED_DETALHE,
            [[r[c] for c in COLUNAS_CAGED_DETALHE] for r in detalhe],
        )
    if rais_estoque:
        gravar_csv(
            args.saida / "rais_estoque.csv",
            COLUNAS_RAIS_ESTOQUE,
            [[r[c] for c in COLUNAS_RAIS_ESTOQUE] for r in rais_estoque],
        )

    linhas_cbo = [
        [cod, dicionario_cbo.get(cod, "Não identificado" if cod == "999999" else f"CBO {cod}")]
        for cod in sorted(cbos_usados)
    ]
    if linhas_cbo:
        gravar_csv(args.saida / "dicionario_cbo.csv", COLUNAS_CBO, linhas_cbo)

    competencias = sorted({r["competencia"] for r in mensal})
    fontes = {
        "municipio": "Guapó - GO",
        "codigo_ibge": MUNICIPIO_IBGE,
        "codigo_mte": MUNICIPIO_MTE,
        "data_da_consulta": date.today().isoformat(),
        "servidor_ftp": FTP_HOST,
        "caged_anos": sorted(args.anos) if not args.sem_caged else [],
        "caged_competencias": competencias,
        "caged_arquivos_lidos": len(arquivos_caged_lidos),
        "rais_anos": anos_rais_lidos,
        "salario_minimo_referencia": {str(k): v for k, v in SALARIO_MINIMO_ANUAL.items()},
        "cbo_ocupacoes_guapo": len(linhas_cbo),
    }
    tmp_json = (args.saida / "fontes_profissao.json").with_suffix(".json.tmp")
    tmp_json.write_text(json.dumps(fontes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_json.replace(args.saida / "fontes_profissao.json")

    print(
        f"Concluído em {args.saida}: {len(mensal)} linhas mensais CAGED, "
        f"{len(detalhe)} detalhamentos CAGED, {len(rais_estoque)} linhas RAIS."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
