# Diagnóstico Social - IBNP Guapó

Plataforma de inteligência territorial e diagnóstico social do município de **Guapó - GO** (código IBGE: `5209200`), desenvolvida para orientar e embasar a tomada de decisão das ações comunitárias, ministérios e projetos sociais da **Igreja Batista Nacional da Paz de Guapó (IBNP)**.

---

## 🎯 Monitores do Projeto

1. **Monitor de Educação & Infância**
   - Acompanhamento do IDEB, taxas de aprovação/reprovação e distorção idade-série.
   - Mapeamento das escolas municipais e estaduais no território.
   - Priorização de projetos de reforço escolar e contraturno infantil.

2. **Monitor de Cultura, Lazer & Juventude**
   - Mapeamento de praças esportivas, centros comunitários e equipamentos públicos.
   - Identificação de "desertos culturais" e vulnerabilidade juvenil.
   - Planejamento de oficinas de música, artes, esportes e acolhimento comunitário.

3. **Monitor de Profissão, Empregabilidade & Renda**
   - Séries temporais de admissões/demissões do Novo CAGED e dados da RAIS.
   - Perfil econômico dos setores predominantes e densidade de microempreendedores (MEI).
   - Direcionamento de cursos profissionalizantes e balcão de oportunidades.

4. **Painel Executivo & Tomada de Decisão Social da IBNP**
   - Índice composto de vulnerabilidade social por bairro.
   - Matriz de priorização de ações sociais (Urgência Territorial × Capacidade Operacional).
   - Registro de acolhimentos comunitários em conformidade com a LGPD.

---

## 📥 Dados da PNDS 2023 (IBGE)

Baixa as tabelas da Pesquisa Nacional de Demografia e Saúde pela API do SIDRA (requer só Python 3.10+):

```bash
python scripts/baixar_pnds.py               # todas as tabelas
python scripts/baixar_pnds.py 10871         # só as tabelas informadas
python scripts/baixar_pnds.py --todas-ufs   # todas as regiões, UFs e capitais
python scripts/baixar_pnds.py --listar      # catálogo de tabelas
```

Os CSVs vão para `dados/pnds_2023/`. O recorte padrão é Brasil, Centro-Oeste, Goiás e Goiânia, conforme o que cada tabela publica. **A PNDS não publica dados de Guapó**: use os números como referência regional, não como retrato do município. Quando não há número, a coluna `Símbolo` traz a convenção do IBGE (`-`, `..`, `...`).

---

## 🤝 OSCs ativas de Guapó

Lista de associações, organizações religiosas e fundações com CNPJ ativo em Guapó, pela API [Minha Receita](https://minhareceita.org) (dados públicos da Receita Federal):

```bash
python scripts/atualizar_oscs.py              # grava a lista para revisão
python scripts/atualizar_oscs.py --conferir   # só compara, sem gravar
```

A lista vai para `dados/oscs_guapo/oscs-ativas.csv`, e a data da consulta para `fonte.json`. Telefones, e-mails, endereços e dirigentes ficam de fora por causa da LGPD. **Revise os nomes antes de publicar**: a razão social pode conter o nome de uma pessoa.

Todo dia 20, o GitHub Actions compara a lista com a Receita e, se algo mudou, abre uma issue só com as quantidades. Ele não altera a lista.

---

## 📌 Épicos no GitHub

- [#1 - [Epic] Monitor de Educação & Infância](https://github.com/ibnp-guapo/diagnostico-social/issues/1)
- [#2 - [Epic] Monitor de Cultura, Lazer & Juventude](https://github.com/ibnp-guapo/diagnostico-social/issues/2)
- [#3 - [Epic] Monitor de Profissão, Empregabilidade & Renda](https://github.com/ibnp-guapo/diagnostico-social/issues/3)
- [#4 - [Epic] Fundação de Dados e Pipeline Territorial (Guapó - GO)](https://github.com/ibnp-guapo/diagnostico-social/issues/4)
- [#5 - [Epic] Painel Executivo & Tomada de Decisão Social da IBNP](https://github.com/ibnp-guapo/diagnostico-social/issues/5)

