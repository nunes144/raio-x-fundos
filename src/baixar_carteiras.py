"""Fase 4, parte 1: baixa a carteira dos fundos (CDA) e descobre os fundos espelho.

A CDA ("composição e diversificação das aplicações") é a lista, entregue todo mês à CVM, do que cada fundo tem
dentro. Ela vem em blocos; o bloco 2 é o de cotas de outros fundos: em quais fundos cada fundo investe e quanto.

Fundo espelho: um fundo de cotas com 95% ou mais do patrimônio num único outro fundo. Na prática, os dois são a
mesma estratégia (o espelho só cobra uma taxa a mais, ou é vendido por outro canal). No ranking, eles não devem
contar como dois concorrentes; isso é feito no passo seguinte, com a tabela espelhos que este script grava.

1. Acha o mês mais recente publicado (a CVM publica a carteira com atraso de algumas semanas) ou usa o mês pedido.
2. Carrega o bloco 2 (cotas de fundos) e o arquivo de patrimônio (PL) desse mês.
3. Para cada fundo, calcula quanto do patrimônio está em cada fundo investido; grava as tabelas cda_cotas
   (todas as posições em cotas de fundos) e espelhos (os pares com 95% ou mais).
4. Mostra os resumos: quantos fundos de cotas do site são espelhos, quantos "fundos principais" também estão no
   site e os maiores casos.

Fonte: Portal de Dados Abertos da CVM (licença ODbL). Só lê o cadastro; não muda as tabelas das outras fases.
Uso (de dentro da pasta raio-x-fundos):
    python -u src/baixar_carteiras.py            (o mês mais recente publicado)
    python -u src/baixar_carteiras.py 202610     (um mês específico)
"""
import datetime
import io
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile

import duckdb

from explorar_cadastro import carregar, coluna, mostrar, salvar_utf8

BANCO = "data/fundos.duckdb"
PASTA = "data/cvm/cda"
URL = "https://dados.cvm.gov.br/dados/FI/DOC/CDA/DADOS/cda_fi_{mes}.zip"
ESPELHO = 0.95
COMECO = time.time()


def baixar(mes):
    """Bytes do zip do mês, ou None se não existir. Usa a cópia salva se já tiver baixado esse mês."""
    copia = os.path.join(PASTA, f"cda_fi_{mes}.zip")
    if os.path.exists(copia):
        with open(copia, "rb") as arquivo:
            return arquivo.read()
    pedido = urllib.request.Request(URL.format(mes=mes), headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(pedido, timeout=600) as resposta:
            conteudo = resposta.read()
    except urllib.error.HTTPError as erro:
        if erro.code == 404:
            return None
        raise
    with open(copia, "wb") as arquivo:
        arquivo.write(conteudo)
    return conteudo


def mes_mais_recente():
    hoje = datetime.date.today()
    ano, mes = hoje.year, hoje.month
    for _ in range(8):
        texto = f"{ano}{mes:02d}"
        print(f"  Procurando a carteira de {texto}...", flush=True)
        conteudo = baixar(texto)
        if conteudo:
            return texto, conteudo
        ano, mes = (ano - 1, 12) if mes == 1 else (ano, mes - 1)
    raise SystemExit("Não achei nenhuma carteira publicada nos últimos 8 meses.")


def extrair(conteudo, pedaco, destino):
    """Grava em UTF-8 o arquivo do zip cujo nome contém o pedaço (ex.: 'BLC_2', '_PL_')."""
    with zipfile.ZipFile(io.BytesIO(conteudo)) as pacote:
        nomes = [n for n in pacote.namelist() if pedaco in n.upper() and n.lower().endswith(".csv")]
        if not nomes:
            raise SystemExit(f"O zip não tem um arquivo com '{pedaco}'. Arquivos: {pacote.namelist()}")
        salvar_utf8(pacote.read(nomes[0]), destino)
        return nomes[0]


def main():
    os.makedirs(PASTA, exist_ok=True)
    print("Baixando a carteira dos fundos (CDA):", flush=True)
    if len(sys.argv) > 1:
        mes, conteudo = sys.argv[1], baixar(sys.argv[1])
        if not conteudo:
            raise SystemExit(f"A carteira de {sys.argv[1]} não está publicada.")
    else:
        mes, conteudo = mes_mais_recente()
    print(f"  Carteira de {mes}: {len(conteudo) / 1e6:.0f} MB ({(time.time() - COMECO) / 60:.1f} min)")

    banco = duckdb.connect(BANCO)
    banco.execute("SET memory_limit = '3GB'; SET threads = 4")
    for pedaco, tabela in (("BLC_2", "cda_bloco2"), ("_PL_", "cda_pl")):
        destino = os.path.join(PASTA, f"{tabela}_utf8.csv")
        print(f"  {extrair(conteudo, pedaco, destino)}:")
        carregar(banco, tabela, destino)

    b = {nome: coluna(banco, "cda_bloco2", *nomes) for nome, nomes in {
        "fundo": ("CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO"), "data": ("DT_COMPTC",),
        "investido": ("CNPJ_FUNDO_CLASSE_COTA", "CNPJ_FUNDO_COTA"),
        "nome_investido": ("NM_FUNDO_CLASSE_SUBCLASSE_COTA", "NM_FUNDO_CLASSE_COTA", "NM_FUNDO_COTA"),
        "valor": ("VL_MERC_POS_FINAL",)}.items()}
    p = {nome: coluna(banco, "cda_pl", *nomes) for nome, nomes in {
        "fundo": ("CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO"), "pl": ("VL_PATRIM_LIQ",)}.items()}
    digitos = "lpad(regexp_replace(coalesce({}, ''), '[^0-9]', '', 'g'), 14, '0')"
    numero = "try_cast(replace({}, ',', '.') AS DOUBLE)"
    banco.execute(f"""
        CREATE OR REPLACE TABLE cda_cotas AS
        WITH pos AS (
            SELECT {digitos.format(b['fundo'])} AS cnpj, {digitos.format(b['investido'])} AS cnpj_investido,
                   any_value({b['nome_investido']}) AS nome_investido, max(try_cast({b['data']} AS DATE)) AS data,
                   sum({numero.format(b['valor'])}) AS valor
            FROM cda_bloco2 GROUP BY 1, 2),
             pl AS (
            SELECT {digitos.format(p['fundo'])} AS cnpj, max({numero.format(p['pl'])}) AS pl FROM cda_pl GROUP BY 1)
        SELECT pos.*, pl.pl, pos.valor / nullif(pl.pl, 0) AS fracao_do_pl
        FROM pos LEFT JOIN pl USING (cnpj) WHERE pos.cnpj_investido <> '00000000000000'""")
    banco.execute(f"""
        CREATE OR REPLACE TABLE espelhos AS
        SELECT cnpj, cnpj_investido, nome_investido, fracao_do_pl, data FROM cda_cotas
        WHERE fracao_do_pl >= {ESPELHO}
        QUALIFY row_number() OVER (PARTITION BY cnpj ORDER BY fracao_do_pl DESC) = 1""")

    mostrar(banco, "1. Posições em cotas de fundos na carteira", """
        SELECT min(data) AS data, COUNT(*) AS posicoes, COUNT(DISTINCT cnpj) AS fundos_que_investem,
               COUNT(DISTINCT cnpj_investido) AS fundos_investidos,
               round(100 * avg((pl IS NOT NULL)::INT), 1) AS pct_com_patrimonio
        FROM cda_cotas""")
    mostrar(banco, "2. Fundos de cotas do site: quanto do patrimônio está no maior fundo investido", f"""
        WITH maior AS (SELECT cnpj, max(fracao_do_pl) AS maior FROM cda_cotas GROUP BY 1)
        SELECT CASE WHEN m.cnpj IS NULL THEN 'sem carteira neste mês'
                    WHEN m.maior >= {ESPELHO} THEN '95% ou mais: espelho'
                    WHEN m.maior >= 0.8 THEN '80% a 95%'
                    WHEN m.maior >= 0.5 THEN '50% a 80%'
                    ELSE 'menos de 50%: carteira de vários fundos' END AS maior_posicao,
               COUNT(*) AS classes, round(sum(k.patrimonio) / 1e9, 1) AS pl_bilhoes
        FROM classes AS k LEFT JOIN maior AS m ON m.cnpj = k.cnpj_classe
        WHERE k.no_site AND k.fundo_de_cotas GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "3. Espelhos do site: o fundo principal também está no site?", """
        SELECT k.classificacao, COUNT(*) AS espelhos_no_site,
               SUM(coalesce(pr.no_site, false)::INT) AS principal_tambem_no_site,
               SUM((pr.cnpj_classe IS NULL)::INT) AS principal_fora_do_cadastro,
               SUM((pr.cnpj_classe IS NOT NULL AND NOT pr.no_site)::INT) AS principal_fora_do_site
        FROM espelhos AS e JOIN classes AS k ON k.cnpj_classe = e.cnpj
        LEFT JOIN classes AS pr ON pr.cnpj_classe = e.cnpj_investido
        WHERE k.no_site GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "4. Por que o principal fica fora do site (quando fica)", """
        SELECT pr.motivo_fora, COUNT(*) AS espelhos
        FROM espelhos AS e JOIN classes AS k ON k.cnpj_classe = e.cnpj JOIN classes AS pr ON pr.cnpj_classe = e.cnpj_investido
        WHERE k.no_site AND NOT pr.no_site GROUP BY 1 ORDER BY 2 DESC LIMIT 8""")
    mostrar(banco, "5. Os 10 maiores espelhos cujo fundo principal também está no site", """
        SELECT left(k.nome_classe, 40) AS espelho, left(pr.nome_classe, 40) AS principal,
               round(100 * e.fracao_do_pl, 1) AS pct_no_principal, round(k.patrimonio / 1e9, 1) AS pl_espelho_bi,
               round(pr.patrimonio / 1e9, 1) AS pl_principal_bi
        FROM espelhos AS e JOIN classes AS k ON k.cnpj_classe = e.cnpj JOIN classes AS pr ON pr.cnpj_classe = e.cnpj_investido
        WHERE k.no_site AND pr.no_site ORDER BY k.patrimonio DESC NULLS LAST LIMIT 10""")
    mostrar(banco, "6. Os fundos principais com mais espelhos no site", """
        SELECT left(coalesce(pr.nome_classe, any_value(e.nome_investido)), 50) AS principal,
               coalesce(pr.no_site, false) AS no_site, COUNT(*) AS espelhos
        FROM espelhos AS e JOIN classes AS k ON k.cnpj_classe = e.cnpj
        LEFT JOIN classes AS pr ON pr.cnpj_classe = e.cnpj_investido
        WHERE k.no_site GROUP BY e.cnpj_investido, pr.nome_classe, pr.no_site ORDER BY 3 DESC LIMIT 10""")
    n = banco.sql("SELECT COUNT(*) FROM espelhos").fetchall()[0][0]
    print(f"\nTabelas cda_cotas e espelhos ({n} pares) salvas em {BANCO}. "
          f"Pronto em {(time.time() - COMECO) / 60:.1f} min.")
    banco.close()


if __name__ == "__main__":
    main()