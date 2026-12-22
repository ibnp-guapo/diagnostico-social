# Diagnóstico Social - IBNP Guapó

Plataforma de inteligência territorial e diagnóstico social do município de **Guapó - GO** (código IBGE: `5209200`), desenvolvida para orientar e embasar a tomada de decisão das ações comunitárias, ministérios e projetos sociais da **Igreja Batista Nacional da Paz de Guapó (IBNP)**.

---

## Desenvolvimento local

Requer Python 3.10+. Os scripts de dados usam só a biblioteca padrão. O linter e a cobertura são dependências de desenvolvimento:

```bash
python -m pip install -r requirements-dev.txt
python -m ruff check scripts tests
python -m coverage run -m unittest discover -s tests -v
python -m coverage report
```

O GitHub Actions, em `.github/workflows/testes.yml`, roda o linter e os testes com cobertura a cada push e pull request. A cobertura mínima exigida é 65%. A conferência mensal das OSCs fica em `.github/workflows/conferir-oscs.yml`.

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

## 🏠 Página inicial: vulnerabilidade por bairro

Reúne os três monitores em um índice por bairro, com indicadores da cidade, alertas e mapa:

```bash
python scripts/baixar_vulnerabilidade.py    # renda, alfabetização e esgoto por setor (Censo 2022, cerca de 240 MB)
python scripts/gerar_painel_inicio.py       # gera painel/index.html, sem rede
```

O cálculo grava `bairros.csv` e `fontes.json` em `dados/vulnerabilidade/`, só com totais por bairro, e para se não bater com os totais do município. **Gere a página de novo também quando mudarem** o IDEB, o CAGED ou `juventude_bairros.csv`: um teste avisa.

- **Índice (0 a 100):** média de três notas com o mesmo peso; quanto maior, mais vulnerável. **Educação:** pessoas de 15 anos ou mais que não sabem ler e escrever. **Cultura:** jovens a mais de 800 m de praça ou espaço esportivo. **Profissão:** renda mediana do responsável pela casa.
- **Níveis:** alta (50 ou mais), média (30 a 49) e baixa (menos de 30).
- **Atenção imediata:** nível alto com estimativa firme. **Confirmar em campo:** nível alto, mas com a maior parte dos setores dividida com bairros vizinhos.
- Bairros com menos de 100 moradores estimados ficam **sem nota**. O esgoto aparece ao lado, fora do índice.
- São **estimativas de 2022** que comparam os bairros de Guapó entre si. A ordem exata não é segura e o índice não descreve nenhuma família.

O painel de educação, que antes era a página inicial, agora fica em `painel/educacao.html`.

---

## 🛡️ Cache offline, snapshot local e resiliência de APIs

Camada de resiliência para garantir continuidade mesmo quando APIs governamentais (IBGE, Receita Federal, INEP, MTE) estiverem lentas ou fora do ar:

- **Cache HTTP/JSON com fallback *stale-while-error*** (`scripts/cache_offline.py`): retry com backoff exponencial em falhas transitórias (`timeout`, `URLError`, HTTP `429`/`5xx`), integridade SHA-256 e fallback automático para cópia local em `dados/cache/` (ex.: `python scripts/baixar_ibge.py --cache` ou `--offline`).
- **Snapshot offline consolidado e cadeia de fallback** (`scripts/snapshot_offline.py`): consolida datas de extração e métricas recentes em `dados/snapshot_offline.json` e oferece leitura resiliente `SQLite → CSV → JSON snapshot`.
- **Notificação na interface e painel de status** (`painel/status_dados.html`): todos os painéis exibem um banner de status no topo com a data de extração dos dados exibidos e link para `painel/status_dados.html`.

```bash
python scripts/snapshot_offline.py            # gera dados/snapshot_offline.json
python scripts/gerar_painel_status.py         # gera painel/status_dados.html, sem rede
python -m unittest tests/test_resiliencia.py -v
```

---

## 🗄️ Schema de métricas territoriais e banco de dados (SQLite / PostgreSQL)

Modelagem relacional padronizada (`banco/SCHEMA.md`) que unifica as quatro dimensões (**Demografia**, **Educação**, **Cultura** e **Profissão**) em uma tabela fato com chave única de série histórica (`codigo_ibge`, `bairro`, `ano`, `mes`, `dimensao`, `metrica`, `segmento`), integridade referencial (`territorios` e `fontes_dados`) e migrations versionadas para **SQLite** e **PostgreSQL** (`banco/migrations/{sqlite,postgres}/001_schema_inicial.sql`):

```bash
python scripts/consolidar_metricas.py                                        # gera dados/metricas_territoriais.csv + dados/diagnostico_social.sqlite
python scripts/consolidar_metricas.py --sem-sqlite                           # gera apenas o CSV consolidado
python -m unittest tests/test_metricas_territoriais.py -v                    # valida schema, migrations, UNIQUE/FK/CHECK e consolidação
```

O arquivo textual consolidado fica versionado em `dados/metricas_territoriais.csv`; o banco binário `dados/diagnostico_social.sqlite` é ignorado no git e recriado de forma determinística e idempotente em menos de 1 segundo com as views analíticas `vw_metricas_bairro_recente` e `vw_series_municipais`.

---

## 🏘️ Dados demográficos e socioeconômicos (APIs do IBGE)

Conector de ingestão oficial das APIs do IBGE (Localidades + SIDRA Censo Demográfico 2022) para Guapó - GO (`5209200`), consolidando população, densidade demográfica, pirâmide etária (`0-14`, `15-29`, `30-59`, `60+` e 21 faixas quinquenais por sexo), renda domiciliar per capita média/mediana e indicadores de vulnerabilidade de renda e saneamento domiciliar:

```bash
python scripts/baixar_ibge.py                  # baixa APIs oficiais do IBGE e grava em dados/ibge/
python scripts/baixar_ibge.py --saida teste    # grava em pasta alternativa
python -m unittest tests/test_ibge.py -v       # testes unitários e de integração simulando a API do IBGE
```

Saídas validadas em `dados/ibge/`:

- `demografia_resumo.json` — hierarquia territorial (Localidades), população (`19.545`), densidade (`38,01 hab/km²`), crescimento 2010–2022 (`+2,83% a.a.`), renda domiciliar per capita média (`R$ 1.227,07`) e mediana (`R$ 937,25`), e percentuais de vulnerabilidade.
- `piramide_etaria.csv` — distribuição por sexo nas 4 faixas estratégicas (`0-14`, `15-29`, `30-59`, `60+`) e 21 faixas quinquenais (SIDRA `9514`).
- `renda_faixas.csv` — moradores por classes de rendimento domiciliar per capita (SIDRA `10296`), com marcação de baixa renda (≤ 1/2 SM ou sem rendimento) e extrema vulnerabilidade (≤ 1/4 SM ou sem rendimento).
- `domicilios_saneamento.csv` — domicílios particulares permanentes ocupados (`7.170`) por abastecimento de água (`6803`), esgotamento sanitário (`6805`) e destino do lixo (`6892`).
- `fontes_ibge.json` — URLs oficiais consultadas e data da consulta.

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

## 🎓 Indicadores educacionais (INEP)

IDEB e Saeb (2005 a 2025) e, de 2012 a 2025, aprovação, reprovação, abandono e distorção idade-série de Guapó, por município e por escola. A evasão (2007 a 2021) sai só por município:

```bash
python scripts/baixar_educacao.py                                # carga completa (cerca de 2 GB de download)
python scripts/baixar_educacao.py --indicador transicao          # atualiza só um indicador e mantém os demais
python scripts/baixar_educacao.py --anos 2025 --saida teste      # só um ano, em outra pasta
python -m unittest discover -s tests                             # testes, sem acessar a rede
```

O resultado vai para `dados/educacao/indicadores.csv`, uma linha por valor, no formato definido em `scripts/schema_indicadores.py`. Os links e a data da consulta ficam em `fontes.json`. O arquivo só é substituído se todas as fontes forem lidas e validadas.

Cuidados ao usar os números:

- **Valor vazio não é zero**: a coluna `simbolo` traz a marca original do INEP (`--`, `-`, `ND`, `***`).
- **Não compare escolas por um único ano**: em turmas pequenas, um só aluno muda muito a taxa.
- **2020 e 2021** refletem a pandemia, e muitas redes adotaram aprovação automática.
- **Abandono não é evasão**: abandono é deixar a escola durante o ano; evasão é não se matricular no ano seguinte. Na evasão, `ano` é o de partida: 2021 é a passagem de 2021 para 2022.
- As **metas do IDEB** vão só até 2021.

---

## 📊 Painel de evasão e defasagem escolar

Página única com evasão por ano escolar, IDEB e metas, comparação entre escolas municipais e estaduais e áreas de atenção, com filtros de etapa, rede e ano:

```bash
python scripts/gerar_painel.py      # lê dados/educacao/ e grava painel/
```

Abra `painel/educacao.html` no navegador. A página funciona sem internet e não usa rastreadores; só o mapa completo (`painel/mapa.html`) carrega imagens e código de fora. Para publicar, basta servir a pasta `painel/`. **Gere o painel de novo sempre que os dados mudarem**: um teste avisa quando ele fica desatualizado.

Uma escola entra em **atenção** quando sua distorção idade-série supera a da rede pública de Guapó na mesma etapa, no ano escolhido e em pelo menos 2 dos últimos 3. Com menos de 3 anos de dados, ela aparece como **observar**.

---

## 🗺️ Mapeamento georreferenciado das escolas públicas

Catálogo georreferenciado das escolas públicas (municipais e estaduais) e creches/CMEIs em atividade em Guapó, com etapas de ensino, infraestrutura básica e relação com os bairros atendidos (INEP Censo Escolar 2025/2024 + IBGE CNEFE 2022 e malha municipal):

```bash
python scripts/baixar_escolas.py                  # baixa fontes oficiais, valida e grava em dados/educacao/
python scripts/baixar_escolas.py --apenas-mapa    # regenera o mapa HTML a partir dos GeoJSONs locais
python -m unittest discover -s tests -v           # valida schema, geolocalização e formato GeoJSON sem rede
```

Saídas em `dados/educacao/`:

- `escolas.geojson` e `escolas.csv` — unidades públicas ativas com endereço, bairro territorial normalizado, coordenadas WGS84 (`NV_GEO_COORD = 1`), etapas e infraestrutura (biblioteca, sala de leitura, sala de informática, quadra de esportes, alimentação escolar e campos complementares).
- `bairros.geojson` e `municipio_guapo.geojson` — bairros/localidades normalizados a partir do CNEFE 2022 (com escola mais próxima por etapa) e limite oficial de Guapó.
- `mapa_escolas.html` — mapa territorial interativo autocontido (pode ser aberto diretamente no navegador) com filtros por rede, núcleo, etapa e infraestrutura, além do destaque de bairros sem escola própria.
- `fontes_escolas.json` — links oficiais e data da consulta.

---

## 🎭 Equipamentos de cultura, lazer e esporte

Catálogo georreferenciado de praças públicas, ginásios, estádios, quadras e campos comunitários, centros de convivência/CRAS, feiras e espaços culturais/eventos de Guapó, cruzado com os dados oficiais de entorno urbano (iluminação pública, pavimentação, calçada e arborização por setor censitário — IBGE Censo 2022) e um protocolo editável de vistorias de campo da IBNP:

```bash
python scripts/baixar_cultura.py                     # baixa CNEFE + IBGE Entorno 2022, valida e grava em dados/cultura/
python scripts/baixar_cultura.py --aplicar-vistorias # aplica vistorias.json editado localmente e atualiza CSV/GeoJSON/mapa (sem rede)
python scripts/baixar_cultura.py --apenas-mapa       # regenera mapa_cultura.html a partir dos GeoJSONs locais
```

Saídas em `dados/cultura/`:

- `equipamentos.geojson` e `equipamentos.csv` — 17 equipamentos georreferenciados (`NV_GEO_COORD = 1`), com atributos de estrutura, percentuais oficiais do entorno IBGE 2022 e status da vistoria de campo (`nao_avaliado` até inspeção presencial).
- `cobertura_bairros.geojson` — bairros de Guapó com quantidade de equipamentos, iluminação pública média do entorno e equipamento mais próximo por categoria.
- `vistorias.json` — registro estruturado e validado para inspeções presenciais (estado de conservação, iluminação local e segurança do entorno).
- `mapa_cultura.html` — mapa territorial interativo autocontido com filtros por categoria, núcleo, iluminação do entorno e conservação, além de camada opcional de referência das quadras/bibliotecas escolares.
- `fontes_cultura.json` — fontes oficiais, data da consulta e pendências documentadas para coleta de GPS em campo (como Biblioteca Pública Municipal, Centro de Eventos Lázaro Rosa, CECO e pistas de skate/caminhada).

---

## 🧭 Painel da juventude e dos desertos culturais

Cruza onde moram os jovens de 12 a 24 anos com as praças e os espaços esportivos, por bairro:

```bash
python scripts/baixar_juventude.py          # calcula jovens e distâncias (Censo 2022 e CNEFE, IBGE)
python scripts/gerar_painel_juventude.py    # gera painel/juventude.html, sem rede
```

O cálculo grava `juventude_bairros.csv`, `juventude_malha.json` (quadrados de 150 m, sem endereços) e `fontes_juventude.json` em `dados/cultura/`. **Rode os dois comandos se `equipamentos.geojson` mudar**: o gerador para e avisa quando o cálculo está desatualizado.

- **Índice de acesso (0 a 100):** parcela dos jovens que mora a até 800 m, em linha reta, de uma praça ou espaço esportivo. A página também mostra 500 m e 1 km.
- **Deserto cultural:** bairro urbano com índice abaixo de 50 e pelo menos 30 jovens. Com menos jovens, aparece como **observar**.
- **Não contam** feiras, parque agropecuário e áreas de evento, porque não funcionam todo dia.
- Os números por bairro são **estimativas**: o Censo publica as idades por setor, e elas são divididas por igual entre as casas.
- O painel mede acesso a lazer, não pobreza nem violência. Os espaços ainda não foram vistoriados.

---

## 🤝 OSCs ativas de Guapó

Lista de associações, organizações religiosas e fundações com CNPJ ativo em Guapó, pela API [Minha Receita](https://minhareceita.org) (dados públicos da Receita Federal):

```bash
python scripts/atualizar_oscs.py              # grava a lista para revisão
python scripts/atualizar_oscs.py --conferir   # só compara, sem gravar
```

A lista vai para `dados/oscs_guapo/oscs-ativas.csv`, e a data da consulta para `fonte.json`. Telefones, e-mails, endereços e dirigentes ficam de fora por causa da LGPD. **Revise os nomes antes de publicar**: a razão social pode conter o nome de uma pessoa.

Todo dia 20, o GitHub Actions compara a lista com a Receita e, se algo mudou, abre uma issue só com as quantidades. Ele não altera a lista.

### Painel do terceiro setor e cadastro de iniciativas culturais

Gera o painel estático autocontido (sem recursos externos, mesma identidade visual de `painel/educacao.html`) com os bairros das OSCs padronizados com `dados/educacao/bairros.geojson`, mapa coroplético por bairro, análise de sinergias/lacunas e formulário de cadastro de iniciativas comunitárias (esporte, cultura, música, artesanato e projetos sociais):

```bash
python scripts/gerar_painel_terceiro_setor.py   # gera painel/terceiro_setor.html, oscs-padronizadas.csv e iniciativas.csv
```

Abra `painel/terceiro_setor.html` no navegador. Qualquer novo CNPJ vindo da Receita precisa ser revisado para LGPD em `scripts/curadoria_terceiro_setor.py` antes de gerar o painel. Novas iniciativas podem ser registradas no formulário da página e exportadas em JSON para `dados/cultura/iniciativas.json`.

---

## 💼 Empregos formais (Novo CAGED e RAIS)

Séries mensais de admissões, desligamentos e saldo formal do **Novo CAGED** (Série com Ajustes `MOV + FOR - EXC`, de 2024-01 a 2026-10) e estoque anual de vínculos ativos em 31/12 da **RAIS Vínculos** (2024 e 2025) para Guapó - GO (`5209200` / código MTE `520920`), extraídos diretamente do FTP oficial do MTE (`ftp.mtps.gov.br`):

```bash
python scripts/baixar_profissao.py                                    # carga padrão: Novo CAGED 2024–2026 + RAIS 2024–2025
python scripts/baixar_profissao.py --anos 2025 2026 --sem-rais --saida teste
python -m unittest discover -s tests -v                               # validação de schema e consistência temporal sem rede
```

Saídas agregadas em `dados/profissao/` (sem registros individuais de trabalhadores):

- `caged_mensal_setor.csv` — admissões, desligamentos, saldo e salários médios por mês e grande setor (Agropecuária, Indústria, Construção, Comércio e Serviços).
- `caged_detalhamento.csv` — detalhamento anual por grande setor nas dimensões `cbo`, `faixa_salarial` (em salários mínimos do ano), `grau_instrucao` e `faixa_etaria`.
- `rais_estoque.csv` — estoque de vínculos ativos em 31/12 e remuneração média nominal/em salários mínimos por grande setor e pelas mesmas quatro dimensões.
- `dicionario_cbo.csv` e `fontes_profissao.json` — títulos oficiais da CBO 2002 que ocorrem em Guapó e metadados da consulta.

---

## 🏪 Setores econômicos, densidade de MEIs e informalidade

Mapeamento agregado das empresas ativas e microempreendedores individuais (MEIs) de Guapó (`5209200`) por atividade econômica (CNAE), evolução anual das aberturas, distribuição territorial por bairro, composição do PIB/VAB setorial (IBGE SIDRA `5938`) e indicadores secundários de informalidade e vulnerabilidade cadastral (Censo 2022 `9514` × RAIS × MEIs inaptos/baixados + referência estadual PNAD Contínua Goiás `8529` e `4097`):

```bash
python scripts/baixar_economia.py           # baixa Minha Receita + IBGE SIDRA e grava tabelas agregadas em dados/profissao/
python scripts/gerar_painel_economia.py     # gera painel/economia.html, sem rede
python -m unittest discover -s tests -v     # valida schema, conservação de totais, LGPD e painel sem rede
```

Saídas agregadas em `dados/profissao/` e `painel/` (**LGPD:** nenhum CNPJ, nome civil, CPF, telefone, e-mail ou endereço individual é armazenado):

- `empresas_cnae.csv` — empresas ativas, MEIs ativos, ME/EPP/Demais e MEIs inaptos/suspensos ou baixados por grande setor e CNAE.
- `empresas_evolucao_anual.csv` — série histórica anual de aberturas (total vs. MEI) e sobrevivência cadastral por grande setor.
- `empresas_bairros.csv` — distribuição territorial agregada por bairro padronizado de `dados/educacao/bairros.geojson`, com densidade de MEIs por 100 endereços CNEFE.
- `pib_guapo.csv`, `informalidade_contexto.json` e `fontes_economia.json` — PIB e VAB setorial oficial do IBGE, indicadores de formalização/vulnerabilidade e metadados das fontes.
- `painel/economia.html` — painel estático autocontido (zero recursos externos, `default-src 'none'`) com filtros por segmento econômico, porte/MEI e busca por CNAE, mapa coroplético por bairro e exportação CSV.

---

## 🧰 Painel do trabalho e da qualificação

Saldo de empregos com carteira, salário de entrada, escolaridade, desemprego e profissões com sinais de falta de gente:

```bash
python scripts/baixar_profissao.py        # atualiza antes o CAGED de Guapó
python scripts/baixar_trabalho.py         # lê 24 meses do CAGED da região (cerca de 1,2 GB) e o Censo 2022
python scripts/gerar_painel_trabalho.py   # gera painel/trabalho.html, sem rede
```

O cálculo grava `regiao_ocupacoes.csv`, `guapo_escolaridade.csv`, `forca_trabalho.json` e `fontes_trabalho.json` em `dados/profissao/`, só com totais. Ele para sem gravar se Guapó não bater com `caged_mensal_setor.csv`.

- **Sinais de falta**, para profissões com pelo menos 500 contratações em 12 meses nos 21 municípios da Região Metropolitana de Goiânia: pedidos de demissão acima da média, salário de entrada subindo mais que a média e mais contratações do que desligamentos. Três sinais: **procura forte**. Dois: **observar**.
- São **sinais, não um déficit medido**: não existe dado público de vagas abertas. Pedidos de demissão também podem indicar trabalho ruim.
- A **formação** de cada profissão, em `scripts/curadoria_trabalho.py`, é uma leitura da IBNP. O gerador para quando aparece uma profissão sem classificação.
- A escolaridade é a de **quem foi contratado**, comparada à dos moradores de 18 a 64 anos, porque a exigida pelas vagas não é publicada. O desemprego é do Censo 2022.

---

## 📌 Épicos no GitHub

- [#1 - [Epic] Monitor de Educação & Infância](https://github.com/ibnp-guapo/diagnostico-social/issues/1)
- [#2 - [Epic] Monitor de Cultura, Lazer & Juventude](https://github.com/ibnp-guapo/diagnostico-social/issues/2)
- [#3 - [Epic] Monitor de Profissão, Empregabilidade & Renda](https://github.com/ibnp-guapo/diagnostico-social/issues/3)
- [#4 - [Epic] Fundação de Dados e Pipeline Territorial (Guapó - GO)](https://github.com/ibnp-guapo/diagnostico-social/issues/4)
- [#5 - [Epic] Painel Executivo & Tomada de Decisão Social da IBNP](https://github.com/ibnp-guapo/diagnostico-social/issues/5)

