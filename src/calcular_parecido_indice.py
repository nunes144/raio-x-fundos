"""Fase 4, parte 2: o teste do "Ibovespa disfarçado".

Alguns fundos de ações cobram taxa de gestão ativa, mas a carteira anda quase igual ao Ibovespa. Para quem investe,
é como pagar caro por algo que um fundo de índice entrega mais barato. Este script mede, para cada classe de ações
do site, o quanto ela andou junto com o Ibovespa nos últimos 12 e 36 meses, semana a semana:
- R² (parecença): quanto do sobe e desce do fundo acompanhou o do Ibovespa, de 0% a 100%;
- beta: quando o Ibovespa subiu 1%, quanto o fundo subiu em média (1,0 = igual ao índice);
- distância do índice (tracking error): desvio padrão da diferença semanal entre fundo e Ibovespa, ao ano
  (x raiz de 52). Perto de zero = cópia do índice; fundos ativos de verdade costumam ficar bem acima.

Por que semanal e não diária: muitos fundos de ações usam a cota de abertura ou têm ativos com preço defasado, e aí
o retorno de um dia do fundo não bate com o mesmo dia do índice. Semana a semana esse descompasso quase some.

"Parecido com o Ibovespa" (vira aviso na página), só na janela de 12 meses e só se tudo valer junto:
- pelo menos 40 semanas com retorno do fundo e do índice;
- R² de 92% ou mais e distância do índice de 4% ao ano ou menos;
- a classe não é um fundo de índice declarado (classificação ANBIMA "Indexado");
- a taxa de administração informada é de 1% ao ano ou mais (taxa de fundo ativo).
O aviso só mostra números; quem decide se vale a taxa é quem lê. Os limites ficam em LIMITES, logo abaixo, e o
resumo no fim mostra quantos fundos passariam com limites mais frouxos ou mais apertados, para calibrar.

Grava a tabela parecido_indice em data/fundos.duckdb. Usa no máximo 3 GB de memória.

Uso (de dentro da pasta raio-x-fundos, depois de calcular_metricas.py):
    python -u src/calcular_parecido_indice.py | Tee-Object saida_fase4b.txt
"""
import os
import time

import duckdb

from explorar_cadastro import mostrar

BANCO = "data/fundos.duckdb"
TEMPORARIOS = "data/tmp_duckdb"
JANELAS = [12, 36]
LIMITES = {"semanas_minimas": 40, "r2_minimo": 0.92, "distancia_maxima": 0.04, "taxa_minima": 1.0}
COMECO = time.time()


def etapa(texto):
    print(f"\n[{(time.time() - COMECO) / 60:.1f} min] {texto}...", flush=True)


def main():
    os.makedirs(TEMPORARIOS, exist_ok=True)
    banco = duckdb.connect(BANCO)
    banco.execute(f"SET memory_limit = '3GB'; SET threads = 4; SET temp_directory = '{TEMPORARIOS}'")
    tabelas = {t for (t,) in banco.sql("SELECT table_name FROM information_schema.tables").fetchall()}
    if not {"classes", "cotas", "referencias", "metricas"} <= tabelas:
        raise SystemExit("Rode antes as Fases 1 a 3 (até calcular_metricas.py).")
    data_ref = banco.sql("SELECT max(fim) FROM metricas").fetchall()[0][0]
    print(f"Data de referência: {data_ref}. Limites: {LIMITES}")

    etapa("Montando os retornos semanais dos fundos de ações e do Ibovespa")
    banco.execute(f"""
        CREATE OR REPLACE TEMP TABLE semanas AS
        WITH fundos AS (
            SELECT c.cnpj, date_trunc('week', c.data) AS semana, arg_max(c.cota, c.data) AS cota
            FROM cotas AS c JOIN classes AS k ON k.cnpj_classe = c.cnpj
            WHERE k.no_site AND k.classificacao = 'Ações'
              AND c.data > DATE '{data_ref}' - INTERVAL {max(JANELAS)} MONTH - INTERVAL 14 DAY
              AND c.data <= DATE '{data_ref}'
            GROUP BY 1, 2),
             indice AS (
            SELECT date_trunc('week', data) AS semana, arg_max(ibovespa, data) AS ibov
            FROM referencias WHERE ibovespa IS NOT NULL
              AND data > DATE '{data_ref}' - INTERVAL {max(JANELAS)} MONTH - INTERVAL 14 DAY
              AND data <= DATE '{data_ref}'
            GROUP BY 1),
             juntos AS (
            SELECT f.cnpj, f.semana, f.cota, i.ibov,
                   lag(f.semana) OVER w AS semana_antes, lag(f.cota) OVER w AS cota_antes,
                   lag(i.ibov) OVER w AS ibov_antes
            FROM fundos AS f JOIN indice AS i USING (semana)
            WINDOW w AS (PARTITION BY f.cnpj ORDER BY f.semana))
        SELECT cnpj, semana, cota / cota_antes - 1 AS r_fundo, ibov / ibov_antes - 1 AS r_ibov
        FROM juntos
        WHERE semana_antes = semana - INTERVAL 7 DAY AND cota_antes > 0 AND ibov_antes > 0""")
    n, fundos = banco.sql("SELECT COUNT(*), COUNT(DISTINCT cnpj) FROM semanas").fetchall()[0]
    print(f"  {n:,} retornos semanais de {fundos:,} classes de ações.".replace(",", "."))

    etapa("Calculando R², beta e distância do índice em cada janela")
    partes = []
    for meses in JANELAS:
        partes.append(f"""
            SELECT cnpj, {meses} AS janela_meses, COUNT(*) AS semanas,
                   regr_r2(r_fundo, r_ibov) AS r2, regr_slope(r_fundo, r_ibov) AS beta,
                   corr(r_fundo, r_ibov) AS correlacao,
                   stddev_samp(r_fundo - r_ibov) * sqrt(52) AS distancia_indice
            FROM semanas WHERE semana > DATE '{data_ref}' - INTERVAL {meses} MONTH
            GROUP BY cnpj""")
    banco.execute(f"""
        CREATE OR REPLACE TABLE parecido_indice AS
        WITH m AS ({" UNION ALL ".join(partes)})
        SELECT m.*, k.nome_classe AS nome, k.anbima, k.taxa_adm,
               coalesce(k.anbima ILIKE '%indexad%', false) AS fundo_de_indice,
               (m.janela_meses = 12 AND m.semanas >= {LIMITES['semanas_minimas']}
                AND m.r2 >= {LIMITES['r2_minimo']} AND m.distancia_indice <= {LIMITES['distancia_maxima']}
                AND NOT coalesce(k.anbima ILIKE '%indexad%', false)
                AND NOT coalesce(k.taxa_adm_nao_separada, false)
                AND coalesce(k.taxa_adm, 0) >= {LIMITES['taxa_minima']}) AS parecido
        FROM m JOIN classes AS k ON k.cnpj_classe = m.cnpj""")

    etapa("Resumos")
    mostrar(banco, "1. Classes de ações por classificação ANBIMA (janela de 12 meses, com 40+ semanas)", f"""
        SELECT coalesce(anbima, '(sem ANBIMA)') AS anbima, COUNT(*) AS classes,
               round(100 * median(r2), 0) AS r2_mediano_pct, round(median(beta), 2) AS beta_mediano,
               round(100 * median(distancia_indice), 1) AS distancia_mediana_pct,
               round(median(taxa_adm), 2) AS taxa_adm_mediana
        FROM parecido_indice WHERE janela_meses = 12 AND semanas >= {LIMITES['semanas_minimas']}
        GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "2. Quantos fundos ativos (não indexados, taxa de 1% ou mais) passariam com cada limite", f"""
        WITH base AS (SELECT * FROM parecido_indice
                      WHERE janela_meses = 12 AND semanas >= {LIMITES['semanas_minimas']} AND NOT fundo_de_indice
                        AND coalesce(taxa_adm, 0) >= {LIMITES['taxa_minima']}),
             grade AS (SELECT * FROM (VALUES (0.85), (0.90), (0.92), (0.95)) AS a(r2)
                       CROSS JOIN (VALUES (0.03), (0.04), (0.05), (0.06)) AS b(dist))
        SELECT round(100 * g.r2) AS r2_min_pct, round(100 * g.dist) AS dist_max_pct,
               SUM((b.r2 >= g.r2 AND b.distancia_indice <= g.dist)::INT) AS fundos,
               (SELECT COUNT(*) FROM base) AS de_um_total_de
        FROM grade AS g CROSS JOIN base AS b GROUP BY 1, 2, 4 ORDER BY 1, 2""")
    mostrar(banco, "3. Fundos de índice (Indexados) no site, para comparar as taxas", f"""
        SELECT left(nome, 55) AS nome, round(100 * r2, 0) AS r2_pct, round(beta, 2) AS beta,
               round(100 * distancia_indice, 1) AS distancia_pct, taxa_adm
        FROM parecido_indice WHERE janela_meses = 12 AND fundo_de_indice ORDER BY distancia_indice LIMIT 15""")
    mostrar(banco, "4. Os 25 maiores marcados como parecidos com o Ibovespa", """
        SELECT left(p.nome, 50) AS nome, round(100 * p.r2, 0) AS r2_pct, round(p.beta, 2) AS beta,
               round(100 * p.distancia_indice, 1) AS distancia_pct, p.taxa_adm,
               round(k.patrimonio / 1e6, 0) AS pl_milhoes
        FROM parecido_indice AS p JOIN classes AS k ON k.cnpj_classe = p.cnpj
        WHERE p.parecido ORDER BY k.patrimonio DESC NULLS LAST LIMIT 25""")
    mostrar(banco, "5. Conferência: R² perto de 100% e distância perto de zero só deveriam aparecer em indexados", f"""
        SELECT fundo_de_indice, COUNT(*) AS classes,
               SUM((r2 >= 0.98 AND distancia_indice <= 0.02)::INT) AS quase_copia_do_indice
        FROM parecido_indice WHERE janela_meses = 12 AND semanas >= {LIMITES['semanas_minimas']} GROUP BY 1""")

    marcados = banco.sql("SELECT COUNT(*) FROM parecido_indice WHERE parecido").fetchall()[0][0]
    print(f"\nTabela parecido_indice salva em {BANCO}. Classes marcadas como parecidas com o Ibovespa: {marcados}. "
          f"Pronto em {(time.time() - COMECO) / 60:.1f} min.")
    banco.close()


if __name__ == "__main__":
    main()