"""Fase 3, parte 2: calcula as métricas de cada classe do site, a partir das tabelas cotas e referencias.

Para cada classe e para cada janela (12, 36 e 60 meses, terminando no último dia com dados):
- retorno no período e retorno ao ano;
- CDI no mesmo período e o retorno em % do CDI;
- a referência da classe (CDI para renda fixa e multimercado, Ibovespa para ações, dólar para cambial) e a
  diferença entre o retorno do fundo e o dela;
- volatilidade anualizada (o quanto a cota sobe e desce no dia a dia; desvio padrão dos retornos diários x raiz de 252);
- pior queda (a maior perda de um pico até o fundo do poço dentro da janela);
- posição no grupo de fundos parecidos (classificação ANBIMA; se o grupo tiver menos de 10 famílias, a
  classificação CVM), em percentil: 100 = melhor do grupo, 0 = pior; empates contam meio. Só entram no ranking as
  classes com a janela completa e pelo menos R$ 10 milhões, como manda config/escopo.json, e só em grupos que,
  mesmo assim, tenham pelo menos 10 famílias; as outras têm os números, mas não a posição.
  Família: um fundo principal e os seus espelhos (fundos de cotas com 95% ou mais nele, tabela espelhos, feita por
  baixar_carteiras.py). No ranking, cada família conta uma vez: cada classe é comparada com um representante de cada
  OUTRA família do grupo (o fundo principal, se estiver no ranking; senão, o maior da família), nunca com os
  próprios espelhos. Sem a tabela espelhos, cada classe é a sua própria família.
E, uma vez por classe:
- consistência: em quantas janelas de 12 meses (uma a cada fim de mês, nos últimos 5 anos) o fundo ganhou da sua
  referência;
- patrimônio, cotistas hoje e há 12 meses, e captação líquida em 12 meses (aplicações menos resgates).

Datas: o fim da janela é o último dia em que a classe informou cota (no máximo 7 dias antes do último dia geral); o
começo é o último dia com cota até a mesma data, N meses antes. O CDI e as outras referências são lidos nos mesmos
dois dias (no dia útil anterior, se a data for feriado). Nada de olhar o futuro: cada número usa só cotas até o fim.

Grava as tabelas metricas (uma linha por classe e janela) e metricas_classe (uma linha por classe) em
data/fundos.duckdb. Usa no máximo 3 GB de memória.

Uso (de dentro da pasta raio-x-fundos, depois de montar_cotas.py e baixar_referencias.py):
    python -u src/calcular_metricas.py | Tee-Object saida_fase3b.txt
"""
import json
import os
import time

import duckdb

from explorar_cadastro import mostrar

BANCO = "data/fundos.duckdb"
ESCOPO = "config/escopo.json"
TEMPORARIOS = "data/tmp_duckdb"
PL_MINIMO = 10e6
COMECO = time.time()


def etapa(texto):
    print(f"\n[{(time.time() - COMECO) / 60:.1f} min] {texto}...", flush=True)


def main():
    with open(ESCOPO, encoding="utf-8") as arquivo:
        escopo = json.load(arquivo)
    janelas = escopo["metricas"]["janelas_meses"]
    minimo_grupo = escopo["pares"]["minimo_de_classes_no_grupo"]
    os.makedirs(TEMPORARIOS, exist_ok=True)
    banco = duckdb.connect(BANCO)
    banco.execute(f"SET memory_limit = '3GB'; SET threads = 4; SET temp_directory = '{TEMPORARIOS}'; "
                  "SET preserve_insertion_order = false")
    tabelas = {t for (t,) in banco.sql("SELECT table_name FROM information_schema.tables").fetchall()}
    if not {"classes", "cotas", "referencias"} <= tabelas:
        raise SystemExit("Rode antes: montar_cotas.py e baixar_referencias.py")
    if "espelhos" not in tabelas:
        print("  Aviso: sem a tabela espelhos (rode baixar_carteiras.py); cada classe conta como a sua própria família.")
        banco.execute("CREATE TEMP TABLE espelhos (cnpj VARCHAR, cnpj_investido VARCHAR)")

    etapa("Escolhendo a data de referência e o fim de cada classe")
    data_ref = banco.sql("""
        WITH d AS (SELECT data, COUNT(*) AS n FROM cotas
                   WHERE data >= (SELECT max(data) FROM cotas) - 15 GROUP BY 1)
        SELECT max(data) FROM d WHERE n >= 0.8 * (SELECT max(n) FROM d)""").fetchall()[0][0]
    print(f"  Data de referência: {data_ref} (último dia em que pelo menos 80% das classes informaram cota)")
    banco.execute(f"""
        CREATE OR REPLACE TEMP TABLE alvo AS
        SELECT k.cnpj_classe AS cnpj, k.classificacao, k.anbima, k.fundo_de_cotas,
               CASE k.classificacao WHEN 'Ações' THEN 'Ibovespa' WHEN 'Cambial' THEN 'Dólar (PTAX)'
                    ELSE 'CDI' END AS referencia
        FROM classes AS k WHERE k.no_site""")
    banco.execute(f"""
        CREATE OR REPLACE TEMP TABLE fim AS
        SELECT c.cnpj, c.data AS fim, c.cota AS cota_fim, c.patrimonio, c.cotistas
        FROM cotas AS c JOIN alvo USING (cnpj)
        WHERE c.data <= DATE '{data_ref}' AND c.data >= DATE '{data_ref}' - 7
        QUALIFY row_number() OVER (PARTITION BY c.cnpj ORDER BY c.data DESC) = 1""")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE ref AS
        SELECT data, cdi_indice,
               last_value(ibovespa IGNORE NULLS) OVER (ORDER BY data) AS ibovespa,
               last_value(dolar IGNORE NULLS) OVER (ORDER BY data) AS dolar
        FROM referencias""")

    etapa("Começo de cada janela, retorno, CDI e referência")
    banco.execute(f"""
        CREATE OR REPLACE TEMP TABLE pedidos AS
        SELECT f.*, a.classificacao, a.anbima, a.referencia, j.n AS janela_meses,
               CAST(f.fim - to_months(j.n) AS DATE) AS alvo
        FROM fim AS f JOIN alvo AS a USING (cnpj)
        CROSS JOIN (SELECT unnest({janelas}) AS n) AS j""")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE janela AS
        SELECT p.cnpj, p.janela_meses, p.classificacao, p.anbima, p.referencia, i.data AS inicio, p.fim,
               p.cota_fim / i.cota - 1 AS retorno, p.patrimonio
        FROM pedidos AS p ASOF JOIN cotas AS i ON i.cnpj = p.cnpj AND i.data <= p.alvo
        WHERE i.data >= p.alvo - 10""")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE com_referencia AS
        WITH r AS (
            SELECT j.cnpj, j.janela_meses, rf.cdi_indice AS cdi_fim, rf.ibovespa AS ibov_fim, rf.dolar AS dolar_fim
            FROM janela AS j ASOF JOIN ref AS rf ON rf.data <= j.fim),
             q AS (
            SELECT j.cnpj, j.janela_meses, rq.cdi_indice AS cdi_ini, rq.ibovespa AS ibov_ini, rq.dolar AS dolar_ini
            FROM janela AS j ASOF JOIN ref AS rq ON rq.data <= j.inicio)
        SELECT j.*, r.cdi_fim / q.cdi_ini - 1 AS cdi,
               CASE j.referencia WHEN 'Ibovespa' THEN r.ibov_fim / q.ibov_ini - 1
                                 WHEN 'Dólar (PTAX)' THEN r.dolar_fim / q.dolar_ini - 1
                                 ELSE r.cdi_fim / q.cdi_ini - 1 END AS retorno_referencia
        FROM janela AS j JOIN r USING (cnpj, janela_meses) JOIN q USING (cnpj, janela_meses)""")

    etapa("Volatilidade e pior queda de cada janela")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE risco AS
        SELECT cnpj, janela_meses, stddev_samp(retorno_dia) FILTER (WHERE data > inicio) * sqrt(252) AS volatilidade,
               min(cota / pico - 1) AS pior_queda
        FROM (SELECT j.cnpj, j.janela_meses, j.inicio, c.data, c.cota, c.retorno_dia,
                     max(c.cota) OVER (PARTITION BY j.cnpj, j.janela_meses ORDER BY c.data
                                       ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS pico
              FROM janela AS j JOIN cotas AS c ON c.cnpj = j.cnpj AND c.data BETWEEN j.inicio AND j.fim)
        GROUP BY 1, 2""")

    etapa("Posição de cada classe no grupo de fundos parecidos")
    banco.execute(f"""
        CREATE OR REPLACE TABLE metricas AS
        WITH base AS (
            SELECT c.*, r.volatilidade, r.pior_queda,
                   pow(1 + c.retorno, 12.0 / c.janela_meses) - 1 AS retorno_anual,
                   CASE WHEN c.cdi > 0 THEN c.retorno / c.cdi END AS pct_cdi,
                   c.retorno - c.retorno_referencia AS diferenca_referencia,
                   coalesce(c.patrimonio >= {PL_MINIMO}, false) AS elegivel_ranking
            FROM com_referencia AS c JOIN risco AS r USING (cnpj, janela_meses)),
             familia AS (
            -- a raiz da família: sobe até 3 níveis de espelho (espelho de espelho de um fundo principal)
            SELECT k.cnpj, coalesce(e3.cnpj_investido, e2.cnpj_investido, e1.cnpj_investido, k.cnpj) AS familia
            FROM (SELECT DISTINCT cnpj FROM base) AS k
            LEFT JOIN espelhos AS e1 ON e1.cnpj = k.cnpj
            LEFT JOIN espelhos AS e2 ON e2.cnpj = e1.cnpj_investido
            LEFT JOIN espelhos AS e3 ON e3.cnpj = e2.cnpj_investido),
             com_familia AS (
            SELECT b.*, f.familia, round(b.retorno, 6) AS r_ret, round(b.volatilidade, 5) AS r_vol,
                   round(b.pior_queda, 5) AS r_queda
            FROM base AS b JOIN familia AS f USING (cnpj)),
             tamanho AS (
            SELECT janela_meses, anbima, COUNT(DISTINCT familia) AS n FROM com_familia WHERE elegivel_ranking
            GROUP BY 1, 2),
             agrupada AS (
            SELECT b.*, CASE WHEN coalesce(t.n, 0) >= {minimo_grupo} THEN b.anbima ELSE b.classificacao END AS grupo
            FROM com_familia AS b LEFT JOIN tamanho AS t USING (janela_meses, anbima)),
             grupo_ok AS (
            SELECT janela_meses, grupo FROM agrupada WHERE elegivel_ranking GROUP BY 1, 2
            HAVING COUNT(DISTINCT familia) >= {minimo_grupo}),
             no_ranking AS (
            SELECT a.* FROM agrupada AS a JOIN grupo_ok USING (janela_meses, grupo) WHERE a.elegivel_ranking),
             representantes AS (
            SELECT * FROM no_ranking
            QUALIFY row_number() OVER (PARTITION BY janela_meses, grupo, familia
                                       ORDER BY (cnpj = familia) DESC, patrimonio DESC NULLS LAST, cnpj) = 1),
             ranking AS (
            -- percentil = (representantes de outras famílias que ficaram atrás + metade dos empatados) / total deles
            SELECT a.cnpj, a.janela_meses, COUNT(*) + 1 AS tamanho_grupo,
                   round(100 * (SUM((r.r_ret < a.r_ret)::INT) + 0.5 * SUM((r.r_ret = a.r_ret)::INT)) / COUNT(*), 0)
                       AS percentil_retorno,
                   round(100 * (SUM((r.r_vol > a.r_vol)::INT) + 0.5 * SUM((r.r_vol = a.r_vol)::INT)) / COUNT(*), 0)
                       AS percentil_volatilidade,
                   round(100 * (SUM((r.r_queda < a.r_queda)::INT) + 0.5 * SUM((r.r_queda = a.r_queda)::INT))
                         / COUNT(*), 0) AS percentil_pior_queda
            FROM no_ranking AS a JOIN representantes AS r
                 ON r.janela_meses = a.janela_meses AND r.grupo = a.grupo AND r.familia <> a.familia
            GROUP BY a.cnpj, a.janela_meses)
        SELECT a.cnpj, a.janela_meses, a.inicio, a.fim, a.classificacao, a.grupo, a.referencia,
               a.retorno, a.retorno_anual, a.cdi, a.pct_cdi, a.retorno_referencia, a.diferenca_referencia,
               a.volatilidade, a.pior_queda, a.elegivel_ranking, a.familia, r.tamanho_grupo,
               r.percentil_retorno, r.percentil_volatilidade, r.percentil_pior_queda
        FROM agrupada AS a LEFT JOIN ranking AS r USING (cnpj, janela_meses)
        ORDER BY a.cnpj, a.janela_meses""")

    etapa("Consistência, captação e cotistas")
    banco.execute(f"""
        CREATE OR REPLACE TABLE metricas_classe AS
        WITH mes_fundo AS (
            SELECT c.cnpj, date_trunc('month', c.data) AS mes, arg_max(c.cota, c.data) AS cota
            FROM cotas AS c JOIN fim AS f USING (cnpj)
            WHERE c.data <= f.fim AND c.data > f.fim - INTERVAL 72 MONTH GROUP BY 1, 2),
             mes_ref AS (
            SELECT date_trunc('month', data) AS mes, arg_max(cdi_indice, data) AS cdi,
                   arg_max(ibovespa, data) AS ibovespa, arg_max(dolar, data) AS dolar
            FROM ref WHERE data <= DATE '{data_ref}' GROUP BY 1),
             doze AS (
            SELECT a.cnpj, a.mes, a.cota / b.cota - 1 AS fundo,
                   CASE al.referencia WHEN 'Ibovespa' THEN ra.ibovespa / rb.ibovespa
                                      WHEN 'Dólar (PTAX)' THEN ra.dolar / rb.dolar
                                      ELSE ra.cdi / rb.cdi END - 1 AS referencia
            FROM mes_fundo AS a
            JOIN mes_fundo AS b ON b.cnpj = a.cnpj AND b.mes = a.mes - INTERVAL 12 MONTH
            JOIN mes_ref AS ra ON ra.mes = a.mes JOIN mes_ref AS rb ON rb.mes = b.mes
            JOIN alvo AS al ON al.cnpj = a.cnpj),
             consistencia AS (
            SELECT cnpj, COUNT(*) AS janelas_consistencia, round(100 * avg((fundo > referencia)::INT), 0)
                       AS consistencia_pct
            FROM doze GROUP BY 1),
             fluxo AS (
            SELECT c.cnpj, sum(coalesce(c.captacao, 0) - coalesce(c.resgate, 0)) AS captacao_liquida_12m
            FROM cotas AS c JOIN fim AS f USING (cnpj)
            WHERE c.data > f.fim - INTERVAL 12 MONTH AND c.data <= f.fim GROUP BY 1),
             antes AS (
            SELECT f.cnpj, c.cotistas AS cotistas_12m_atras
            FROM (SELECT cnpj, CAST(fim - INTERVAL 12 MONTH AS DATE) AS alvo FROM fim) AS f
            ASOF JOIN cotas AS c ON c.cnpj = f.cnpj AND c.data <= f.alvo)
        SELECT f.cnpj, f.fim AS data_fim, al.referencia, f.patrimonio, f.cotistas, a.cotistas_12m_atras,
               fl.captacao_liquida_12m, co.consistencia_pct, co.janelas_consistencia
        FROM fim AS f JOIN alvo AS al USING (cnpj) LEFT JOIN antes AS a USING (cnpj)
        LEFT JOIN fluxo AS fl USING (cnpj) LEFT JOIN consistencia AS co USING (cnpj)""")

    etapa("Resumos")
    mostrar(banco, "1. Classes do site com métricas, por janela", """
        SELECT a.classificacao, COUNT(DISTINCT a.cnpj) AS classes_no_site,
               COUNT(DISTINCT CASE WHEN m.janela_meses = 12 THEN m.cnpj END) AS com_12m,
               COUNT(DISTINCT CASE WHEN m.janela_meses = 36 THEN m.cnpj END) AS com_36m,
               COUNT(DISTINCT CASE WHEN m.janela_meses = 60 THEN m.cnpj END) AS com_60m,
               COUNT(DISTINCT CASE WHEN m.janela_meses = 12 AND m.percentil_retorno IS NOT NULL THEN m.cnpj END)
                   AS no_ranking_12m
        FROM alvo AS a LEFT JOIN metricas AS m USING (cnpj) GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "2. Referências em cada janela (o mesmo para todas as classes)", """
        SELECT janela_meses, min(inicio) AS inicio, max(fim) AS fim,
               round(100 * median(cdi), 2) AS cdi_pct,
               round(100 * median(CASE WHEN referencia = 'Ibovespa' THEN retorno_referencia END), 2) AS ibovespa_pct,
               round(100 * median(CASE WHEN referencia = 'Dólar (PTAX)' THEN retorno_referencia END), 2) AS dolar_pct
        FROM metricas GROUP BY 1 ORDER BY 1""")
    mostrar(banco, "3. Conferência: renda fixa em 12 meses, em % do CDI, nos maiores grupos ANBIMA", """
        SELECT grupo, COUNT(*) AS classes, round(100 * quantile_cont(pct_cdi, 0.25), 0) AS quartil_baixo,
               round(100 * median(pct_cdi), 0) AS mediana, round(100 * quantile_cont(pct_cdi, 0.75), 0) AS quartil_alto,
               round(100 * median(volatilidade), 2) AS vol_mediana_pct
        FROM metricas WHERE janela_meses = 12 AND classificacao = 'Renda Fixa' AND elegivel_ranking
        GROUP BY 1 ORDER BY 2 DESC LIMIT 8""")
    mostrar(banco, "4. Ações em 12 meses: quanto ganharam do Ibovespa, e a pior queda", """
        SELECT COUNT(*) AS classes, round(100 * median(retorno), 1) AS retorno_mediano_pct,
               round(100 * median(retorno_referencia), 1) AS ibovespa_pct,
               round(100 * avg((diferenca_referencia > 0)::INT), 0) AS pct_que_ganhou_do_ibovespa,
               round(100 * median(volatilidade), 1) AS vol_mediana_pct,
               round(100 * median(pior_queda), 1) AS pior_queda_mediana_pct
        FROM metricas WHERE janela_meses = 12 AND classificacao = 'Ações' AND elegivel_ranking""")
    mostrar(banco, "5. Consistência: em quantas janelas de 12 meses o fundo ganhou da referência (classes com 5 anos)", """
        SELECT al.classificacao, al.referencia, COUNT(*) AS classes,
               round(median(m.consistencia_pct), 0) AS consistencia_mediana_pct,
               round(100 * avg((m.consistencia_pct >= 75)::INT), 0) AS pct_que_ganhou_em_75pct_das_janelas
        FROM metricas_classe AS m JOIN alvo AS al USING (cnpj)
        WHERE m.janelas_consistencia >= 48 GROUP BY 1, 2 ORDER BY 3 DESC""")
    mostrar(banco, "6. As 5 maiores classes do site: o cartão de 12 meses", """
        SELECT left(k.nome_classe, 38) AS classe, round(100 * m.retorno, 2) AS ret_pct,
               round(100 * m.pct_cdi, 0) AS pct_cdi, round(100 * m.volatilidade, 2) AS vol_pct,
               round(100 * m.pior_queda, 2) AS queda_pct, m.percentil_retorno AS percentil,
               m.tamanho_grupo AS grupo_n, mc.consistencia_pct AS consist_pct,
               round(mc.captacao_liquida_12m / 1e9, 1) AS captacao_bi
        FROM metricas AS m JOIN classes AS k ON k.cnpj_classe = m.cnpj JOIN metricas_classe AS mc USING (cnpj)
        WHERE m.janela_meses = 12 AND NOT k.fundo_de_cotas ORDER BY k.patrimonio DESC NULLS LAST LIMIT 5""")
    mostrar(banco, "7. Conferência: os fundos de small caps de 26/10/2026 têm a queda daquele dia na pior queda", """
        SELECT left(k.nome_classe, 42) AS classe, round(100 * m.retorno, 1) AS ret_12m_pct,
               round(100 * m.pior_queda, 1) AS pior_queda_12m_pct, round(100 * m.volatilidade, 1) AS vol_pct
        FROM metricas AS m JOIN classes AS k ON k.cnpj_classe = m.cnpj
        WHERE m.janela_meses = 12 AND m.cnpj IN ('11403884000141', '12055107000116', '15154220000147')""")
    mostrar(banco, "8. Conferência: percentis entre 0 e 100, e cada grupo com pelo menos 10 famílias", """
        SELECT janela_meses, min(percentil_retorno) AS menor, max(percentil_retorno) AS maior,
               min(tamanho_grupo) AS menor_grupo, COUNT(DISTINCT grupo) AS grupos
        FROM metricas WHERE percentil_retorno IS NOT NULL GROUP BY 1 ORDER BY 1""")
    mostrar(banco, "9. Famílias no ranking de 12 meses: classes, famílias e as maiores famílias", """
        SELECT COUNT(*) AS classes_no_ranking, COUNT(DISTINCT familia) AS familias,
               (SELECT max(n) FROM (SELECT COUNT(*) AS n FROM metricas WHERE janela_meses = 12
                                    AND percentil_retorno IS NOT NULL GROUP BY familia)) AS maior_familia
        FROM metricas WHERE janela_meses = 12 AND percentil_retorno IS NOT NULL""")
    mostrar(banco, "10. Conferência: o FIC do BB Automático e o fundo principal agora contam como uma família", """
        SELECT left(k.nome_classe, 45) AS classe, m.familia, m.tamanho_grupo, m.percentil_retorno
        FROM metricas AS m JOIN classes AS k ON k.cnpj_classe = m.cnpj
        WHERE m.janela_meses = 12 AND k.nome_classe ILIKE '%CURTO PRAZO AUTOM%' ORDER BY k.patrimonio DESC LIMIT 4""")
    n = banco.sql("SELECT COUNT(*), COUNT(DISTINCT cnpj) FROM metricas").fetchall()[0]
    print(f"\nTabelas metricas ({n[0]} linhas, {n[1]} classes) e metricas_classe salvas em {BANCO}.")
    print(f"Pronto em {(time.time() - COMECO) / 60:.1f} min.")
    banco.close()


if __name__ == "__main__":
    main()