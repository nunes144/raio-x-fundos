"""Investigação do viés de sobrevivência: quantos fundos fecharam no caminho, e como iam antes de fechar.

O ranking do site compara cada fundo só com os que ainda existem. Se os fundos que iam mal fecharam (ou foram
incorporados por outro), o grupo dos que sobraram parece melhor do que foi de verdade, e ficar "acima da mediana"
fica mais difícil do que parece. Antes de mudar qualquer coisa no site, este script mede o tamanho do efeito:

1. A partir do informe diário (data/cvm/informe, que guarda TODOS os fundos, inclusive os que fecharam), monta a
   cota e o patrimônio do último dia de cada mês, de cada CNPJ. Linha da classe antes da do fundo; sem subclasses.
2. "Fechou" = não informa cota há mais de 2 meses (o último mês com cota é anterior ao penúltimo mês com dados).
3. Classifica cada CNPJ pelo cadastro novo (tabela classes, que inclui as classes encerradas) ou, se não estiver
   lá, pelo cadastro antigo (cad_fi_antigo, dos fundos que fecharam antes de se adaptar à RCVM 175). "Parecido com
   o site" = Renda Fixa, Multimercado, Ações ou Cambial, aberto, não exclusivo e sem cara de previdência.
4. Resumos: de onde vem a classificação dos que fecharam; quantos fecharam por ano; das classes parecidas com o
   site e com pelo menos R$ 10 milhões no começo de cada janela (12, 36 e 60 meses), quantas fecharam antes do fim;
   e, nos 12 meses antes de fechar, em que percentil do grupo elas estavam (50 = no meio; abaixo de 50 = pior que a
   maioria). Se os que fecham costumam estar abaixo de 50, o viés existe e tem direção conhecida.

Só lê e mostra; não grava tabelas. Usa no máximo 3 GB de memória.

Uso (de dentro da pasta raio-x-fundos, depois de calcular_metricas.py):
    python -u src/investigar_sobreviventes.py | Tee-Object saida_sobreviventes.txt
"""
import os
import time

import duckdb

from explorar_cadastro import coluna, mostrar
from montar_cadastro import PREVIDENCIA_NOME

BANCO = "data/fundos.duckdb"
ARQUIVOS = "read_parquet('data/cvm/informe/inf_*.parquet', union_by_name=true)"
TEMPORARIOS = "data/tmp_duckdb"
PL_MINIMO = 10e6
JANELAS = [12, 36, 60]
COMECO = time.time()


def etapa(texto):
    print(f"\n[{(time.time() - COMECO) / 60:.1f} min] {texto}...", flush=True)


def grupo(texto):
    """Classificação CVM em um dos quatro grupos do site (ou NULL), a partir do texto do cadastro novo ou antigo."""
    return f"""CASE WHEN {texto} ILIKE '%renda fixa%' THEN 'Renda Fixa'
                    WHEN {texto} ILIKE '%multimercado%' THEN 'Multimercado'
                    WHEN {texto} ILIKE '%cambial%' THEN 'Cambial'
                    WHEN ({texto} ILIKE '%ações%' OR {texto} ILIKE '%acoes%') AND {texto} NOT ILIKE '%FMP%'
                         THEN 'Ações' END"""


def opcional(banco, tabela, nome, expressao, senao):
    """Usa a coluna se ela existir na tabela; senão, um valor padrão (o cadastro mudou de formato com o tempo)."""
    colunas = {c.lower() for (c,) in banco.sql(f"SELECT column_name FROM (DESCRIBE {tabela})").fetchall()}
    return expressao.format(f'"{nome}"') if nome.lower() in colunas else senao


def main():
    os.makedirs(TEMPORARIOS, exist_ok=True)
    banco = duckdb.connect(BANCO, read_only=True)
    banco.execute(f"SET memory_limit = '3GB'; SET threads = 4; SET temp_directory = '{TEMPORARIOS}'; "
                  "SET preserve_insertion_order = false")
    tabelas = {t for (t,) in banco.sql("SELECT table_name FROM information_schema.tables").fetchall()}
    if not {"classes", "metricas"} <= tabelas:
        raise SystemExit("Rode antes as Fases 1 a 3 (até calcular_metricas.py).")

    etapa("Montando a cota de fim de mês de cada CNPJ a partir do informe (todos os fundos, inclusive os fechados)")
    # A chave de ordenação junta data, preferência pela linha da classe e patrimônio, para um arg_max só.
    chave = ("strftime(data, '%Y%m%d') || CASE WHEN tipo ILIKE 'CLASSE%' THEN '1' ELSE '0' END "
             "|| lpad(CAST(CAST(least(greatest(coalesce(patrimonio, 0), 0), 9e15) AS BIGINT) AS VARCHAR), 16, '0')")
    banco.execute(f"""
        CREATE TEMP TABLE mensal AS
        SELECT cnpj, date_trunc('month', data) AS mes, max(data) AS data,
               arg_max(cota, {chave}) AS cota, arg_max(patrimonio, {chave}) AS patrimonio
        FROM {ARQUIVOS}
        WHERE coalesce(id_subclasse, '') = '' AND cota > 0 AND cnpj IS NOT NULL
        GROUP BY 1, 2""")
    mes_ref = banco.sql("SELECT date_trunc('month', max(fim)) FROM metricas").fetchall()[0][0]
    linhas, cnpjs = banco.sql("SELECT COUNT(*), COUNT(DISTINCT cnpj) FROM mensal").fetchall()[0]
    print(f"  {linhas:,} meses de {cnpjs:,} CNPJs. Mês de referência: {str(mes_ref)[:7]}.".replace(",", "."))

    etapa("Classificando cada CNPJ pelo cadastro novo (classes) ou antigo (cad_fi_antigo)")
    novo = f"""
        SELECT cnpj_classe AS cnpj, 'cadastro novo' AS fonte, {grupo('classificacao')} AS grupo, nome_classe AS nome,
               coalesce(motivo_fora, 'no site') AS situacao,
               {opcional(banco, 'classes', 'exclusivo', "coalesce({} ILIKE 'S%', false)", 'false')} AS exclusivo,
               {opcional(banco, 'classes', 'condominio', "coalesce({} ILIKE 'Fech%', false)", 'false')} AS fechado,
               {opcional(banco, 'classes', 'previdencia', 'coalesce({}, false)', 'false')}
                 OR regexp_matches(upper(coalesce(nome_classe, '')), '{PREVIDENCIA_NOME}') AS previdencia
        FROM classes"""
    partes = [novo]
    if "cad_fi_antigo" in tabelas:
        a = {n: coluna(banco, "cad_fi_antigo", n) for n in ["CNPJ_FUNDO", "DENOM_SOCIAL", "SIT", "CLASSE"]}
        exclusivo = opcional(banco, "cad_fi_antigo", "FUNDO_EXCLUSIVO", "coalesce({} ILIKE 'S%', false)", "false")
        fechado = opcional(banco, "cad_fi_antigo", "CONDOM", "coalesce({} ILIKE 'Fech%', false)", "false")
        partes.append(f"""
            SELECT regexp_replace({a['CNPJ_FUNDO']}, '[^0-9]', '', 'g') AS cnpj, 'cadastro antigo' AS fonte,
                   {grupo(a['CLASSE'])} AS grupo, {a['DENOM_SOCIAL']} AS nome,
                   'antigo: ' || coalesce({a['SIT']}, '?') AS situacao, {exclusivo} AS exclusivo, {fechado} AS fechado,
                   regexp_matches(upper(coalesce({a['DENOM_SOCIAL']}, '')), '{PREVIDENCIA_NOME}') AS previdencia
            FROM cad_fi_antigo""")
    else:
        print("  Aviso: sem a tabela cad_fi_antigo (rode explorar_cadastro.py); só o cadastro novo será usado.")
    banco.execute(f"""
        CREATE TEMP TABLE cadastro AS
        SELECT * FROM ({" UNION ALL ".join(partes)})
        QUALIFY row_number() OVER (PARTITION BY cnpj ORDER BY (fonte = 'cadastro novo') DESC) = 1""")

    banco.execute(f"""
        CREATE TEMP TABLE vida AS
        WITH v AS (SELECT cnpj, min(mes) AS primeiro_mes, max(mes) AS ultimo_mes, arg_max(patrimonio, mes) AS ultimo_pl,
                          max(patrimonio) AS maior_pl
                   FROM mensal GROUP BY 1)
        SELECT v.*, v.ultimo_mes < DATE '{mes_ref}' - INTERVAL 2 MONTH AS fechou,
               coalesce(c.fonte, 'sem cadastro') AS fonte, c.grupo, c.nome, c.situacao,
               (c.grupo IS NOT NULL AND NOT c.exclusivo AND NOT c.fechado AND NOT c.previdencia) AS parecido_site
        FROM v LEFT JOIN cadastro AS c USING (cnpj)""")

    etapa("Resumos")
    mostrar(banco, "1. CNPJs do informe: quantos fecharam e de onde vem a classificação", """
        SELECT fechou, fonte, COUNT(*) AS cnpjs, SUM(parecido_site::INT) AS parecidos_com_o_site,
               round(median(maior_pl) / 1e6, 1) AS maior_pl_mediano_milhoes
        FROM vida GROUP BY 1, 2 ORDER BY 1, 3 DESC""")
    mostrar(banco, "2. Situação no cadastro dos que fecharam (parecidos com o site)", """
        SELECT situacao, COUNT(*) AS cnpjs FROM vida WHERE fechou AND parecido_site
        GROUP BY 1 ORDER BY 2 DESC LIMIT 12""")
    mostrar(banco, "3. Fechamentos por ano e grupo (parecidos com o site, que chegaram a ter R$ 10 milhões)", f"""
        SELECT year(ultimo_mes) AS ano, COUNT(*) AS total,
               COUNT(*) FILTER (grupo = 'Renda Fixa') AS renda_fixa, COUNT(*) FILTER (grupo = 'Multimercado') AS multi,
               COUNT(*) FILTER (grupo = 'Ações') AS acoes, COUNT(*) FILTER (grupo = 'Cambial') AS cambial
        FROM vida WHERE fechou AND parecido_site AND maior_pl >= {PL_MINIMO} GROUP BY 1 ORDER BY 1""")

    partes = []
    for meses in JANELAS:
        partes.append(f"""
            SELECT {meses} AS janela_meses, v.grupo, COUNT(*) AS existiam_no_comeco,
                   SUM((v.ultimo_mes < DATE '{mes_ref}' - INTERVAL 2 MONTH)::INT) AS fecharam_no_caminho
            FROM mensal AS m JOIN vida AS v USING (cnpj)
            WHERE m.mes = DATE '{mes_ref}' - INTERVAL {meses} MONTH AND m.patrimonio >= {PL_MINIMO} AND v.parecido_site
            GROUP BY 1, 2""")
    mostrar(banco, "4. Das classes parecidas com o site e com R$ 10 milhões ou mais no começo da janela, quantas fecharam",
            f"""SELECT *, round(100 * fecharam_no_caminho / existiam_no_comeco, 1) AS pct_fecharam
                FROM ({" UNION ALL ".join(partes)}) ORDER BY 1, 2""")

    etapa("Percentil no grupo nos 12 meses antes de fechar")
    banco.execute(f"""
        CREATE TEMP TABLE ret12 AS
        SELECT m.cnpj, m.mes, v.grupo, m.cota / a.cota - 1 AS retorno_12m, v.fechou, v.ultimo_mes
        FROM mensal AS m JOIN mensal AS a ON a.cnpj = m.cnpj AND a.mes = m.mes - INTERVAL 12 MONTH
        JOIN vida AS v ON v.cnpj = m.cnpj
        WHERE v.parecido_site AND m.patrimonio >= {PL_MINIMO} AND a.cota > 0""")
    banco.execute("""
        CREATE TEMP TABLE posicao AS
        SELECT *, round(100 * percent_rank() OVER (PARTITION BY grupo, mes ORDER BY retorno_12m), 0) AS percentil
        FROM ret12""")
    mostrar(banco, "5. Em que percentil do grupo estavam no último mês com 12 meses de retorno (50 = no meio)", """
        WITH ultimo AS (SELECT * FROM posicao WHERE fechou QUALIFY row_number() OVER (PARTITION BY cnpj ORDER BY mes DESC) = 1)
        SELECT grupo, COUNT(*) AS fechadas, median(percentil) AS percentil_mediano,
               round(100 * avg((percentil < 50)::INT), 0) AS pct_abaixo_do_meio,
               round(100 * avg((percentil < 25)::INT), 0) AS pct_no_quarto_de_baixo
        FROM ultimo GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "6. Para comparar: o mesmo número das classes que continuam abertas, no mesmo mês de referência", f"""
        SELECT grupo, COUNT(*) AS abertas, median(percentil) AS percentil_mediano
        FROM posicao WHERE NOT fechou AND mes = DATE '{mes_ref}' - INTERVAL 1 MONTH GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "7. Exemplos: as 15 maiores que fecharam (parecidas com o site), pelo maior patrimônio que tiveram", """
        SELECT left(nome, 50) AS nome, grupo, ultimo_mes, round(maior_pl / 1e6, 0) AS maior_pl_milhoes,
               round(ultimo_pl / 1e6, 1) AS ultimo_pl_milhoes, situacao
        FROM vida WHERE fechou AND parecido_site ORDER BY maior_pl DESC NULLS LAST LIMIT 15""")

    print(f"\nPronto em {(time.time() - COMECO) / 60:.1f} min. Nada foi gravado no banco.")
    banco.close()


if __name__ == "__main__":
    main()