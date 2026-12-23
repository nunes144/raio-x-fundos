"""Fase 2, parte 2: monta a série de cotas limpa de cada classe (uma linha por dia), a base das métricas da Fase 3.

As regras de limpeza saíram da investigação (src/investigar_informe.py):
1. Classes: as do site e as encerradas (estas ficam para as comparações não terem viés de sobrevivência).
2. Linhas repetidas: desde outubro de 2024, um fundo de classe única manda duas linhas com o mesmo CNPJ, uma "do
   fundo" (FI) e uma "da classe" (CLASSES - FIF). A da classe é a certa: a do fundo chega a ter cota e patrimônio
   absurdos. Fica a da classe; entre linhas do mesmo tipo, a de maior patrimônio.
3. Subclasses: se a classe informa a linha da classe inteira, é essa; se só informa por subclasse, fica a subclasse
   com mais patrimônio (anotada em cotas_resumo.subclasse_usada).
4. Cotas zeradas ou vazias saem (fundo sem dinheiro ainda, fechando, ou dia sem informação): viram um dia sem dado.
5. Erro de um dia só ("vai e volta"): a cota pula mais de 30% e no dia seguinte volta para menos de 5% de onde
   estava. Esse dia sai.
6. Os outros saltos de mais de 30% FICAM: podem ser reais. Em 26/10/2026, depois do segundo turno, o Ibovespa caiu
   13,9% e o índice de small caps 26,9% num dia só, e vários fundos de ações caíram mais de 30%. Um salto num dia em
   que pelo menos 10 classes saltaram junto é "de mercado"; os outros são marcados como salto_suspeito, para revisão,
   mas não são apagados nem corrigidos.

Grava em data/fundos.duckdb: a tabela cotas (cnpj, data, cota, patrimônio, captação, resgate, cotistas, retorno do
dia e a marca de salto suspeito) e a tabela cotas_resumo (uma linha por classe).
Usa no máximo 3 GB de memória (o resto vai para o disco), para não travar um computador de 8 GB.

Uso (de dentro da pasta raio-x-fundos, depois de baixar_informes.py):
    python -u src/montar_cotas.py | Tee-Object saida_fase2c.txt
"""
import os
import time

import duckdb

from explorar_cadastro import mostrar

BANCO = "data/fundos.duckdb"
ARQUIVOS = "read_parquet('data/cvm/informe/inf_*.parquet', union_by_name=true)"
TEMPORARIOS = "data/tmp_duckdb"
SALTO = 0.30            # variação de um dia que conta como salto
VOLTA = 0.05            # "voltou" se ficou a menos de 5% da cota de antes do salto
DIA_DE_MERCADO = 10     # pelo menos 10 classes saltando no mesmo dia: o salto é do mercado
COMECO = time.time()


def etapa(texto):
    print(f"\n[{(time.time() - COMECO) / 60:.1f} min] {texto}...", flush=True)


def milhar(numero):
    return f"{numero:,}".replace(",", ".")


def contar(banco, tabela):
    return banco.sql(f"SELECT COUNT(*) FROM {tabela}").fetchall()[0][0]


def main():
    os.makedirs(TEMPORARIOS, exist_ok=True)
    banco = duckdb.connect(BANCO)
    banco.execute(f"SET memory_limit = '3GB'; SET threads = 4; SET temp_directory = '{TEMPORARIOS}'; "
                  "SET preserve_insertion_order = false")
    funil = []

    etapa("Separando as linhas das classes do site e das encerradas")
    banco.execute("""CREATE OR REPLACE TEMP TABLE alvo AS SELECT cnpj_classe AS cnpj, no_site FROM classes
                     WHERE no_site OR motivo_fora LIKE 'encerrada%'""")
    banco.execute(f"CREATE OR REPLACE TEMP TABLE bruto AS SELECT * FROM {ARQUIVOS} "
                  "WHERE cnpj IN (SELECT cnpj FROM alvo)")
    funil.append(("linhas do informe dessas classes", contar(banco, "bruto")))

    etapa("Tirando as linhas repetidas (fica a linha da classe)")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE sem_repetidas AS SELECT * FROM bruto
        QUALIFY row_number() OVER (PARTITION BY cnpj, id_subclasse, data
                                   ORDER BY (coalesce(tipo, '') ILIKE 'CLASSE%') DESC, patrimonio DESC NULLS LAST) = 1""")
    banco.execute("DROP TABLE bruto")
    funil.append(("sem as repetidas", contar(banco, "sem_repetidas")))

    etapa("Escolhendo a série de cada classe (classe inteira ou a maior subclasse)")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE nivel AS
        SELECT cnpj, id_subclasse FROM (
            SELECT cnpj, id_subclasse, max(data) AS ultima, sum(patrimonio) AS pl FROM sem_repetidas
            WHERE cota > 0 GROUP BY ALL)
        QUALIFY row_number() OVER (PARTITION BY cnpj
                                   ORDER BY ultima DESC, (id_subclasse = '') DESC, pl DESC NULLS LAST) = 1""")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE positivas AS
        SELECT s.* FROM sem_repetidas AS s JOIN nivel USING (cnpj, id_subclasse) WHERE s.cota > 0""")
    funil.append(("uma série por classe, sem cota zerada", contar(banco, "positivas")))
    banco.execute("DROP TABLE sem_repetidas")

    etapa("Tirando os erros de um dia só (vai e volta)")
    banco.execute(f"""
        CREATE OR REPLACE TEMP TABLE marcada AS
        SELECT *, coalesce(cota_antes > 0 AND abs(cota / cota_antes - 1) > {SALTO} AND cota_depois IS NOT NULL
                           AND abs(cota_depois / cota_antes - 1) < {VOLTA}, false) AS erro_um_dia
        FROM (SELECT *, lag(cota) OVER w AS cota_antes, lead(cota) OVER w AS cota_depois FROM positivas
              WINDOW w AS (PARTITION BY cnpj ORDER BY data))""")
    banco.execute("DROP TABLE positivas")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE com_retorno AS
        SELECT cnpj, id_subclasse, data, cota, patrimonio, captacao, resgate, cotistas,
               cota / lag(cota) OVER (PARTITION BY cnpj ORDER BY data) - 1 AS retorno_dia
        FROM marcada WHERE NOT erro_um_dia""")
    funil.append(("sem os erros de um dia (série final)", contar(banco, "com_retorno")))

    etapa("Separando saltos de mercado de saltos suspeitos e gravando")
    banco.execute(f"""
        CREATE OR REPLACE TEMP TABLE dias_de_mercado AS
        SELECT data, COUNT(*) AS classes_com_salto, round(100 * median(retorno_dia), 1) AS salto_mediano_pct
        FROM com_retorno WHERE abs(retorno_dia) > {SALTO} GROUP BY 1 HAVING COUNT(*) >= {DIA_DE_MERCADO}""")
    banco.execute(f"""
        CREATE OR REPLACE TABLE cotas AS
        SELECT cnpj, data, cota, patrimonio, captacao, resgate, cotistas, retorno_dia,
               coalesce(abs(retorno_dia) > {SALTO} AND data NOT IN (SELECT data FROM dias_de_mercado), false)
                   AS salto_suspeito
        FROM com_retorno ORDER BY cnpj, data""")
    banco.execute(f"""
        CREATE OR REPLACE TABLE cotas_resumo AS
        WITH erros AS (SELECT cnpj, SUM(erro_um_dia::INT) AS dias_com_erro_removidos FROM marcada GROUP BY 1)
        SELECT c.cnpj, n.id_subclasse AS subclasse_usada, min(c.data) AS primeira, max(c.data) AS ultima,
               COUNT(*) AS dias, COUNT(DISTINCT strftime(c.data, '%Y-%m')) AS meses,
               coalesce(any_value(e.dias_com_erro_removidos), 0) AS dias_com_erro_removidos,
               SUM(c.salto_suspeito::INT) AS saltos_suspeitos,
               SUM((abs(c.retorno_dia) > {SALTO} AND NOT c.salto_suspeito)::INT) AS saltos_de_mercado
        FROM cotas AS c JOIN nivel AS n USING (cnpj) LEFT JOIN erros AS e USING (cnpj) GROUP BY c.cnpj, n.id_subclasse""")
    banco.execute("DROP TABLE marcada")
    banco.execute("DROP TABLE com_retorno")

    etapa("Resumos")
    print("\n=== 1. Funil da limpeza ===")
    for texto, n in funil:
        print(f"  {texto:<45} {milhar(n):>12}")
    mostrar(banco, "2. Dias de mercado (pelo menos 10 classes com salto de mais de 30% no mesmo dia)", """
        SELECT * FROM dias_de_mercado ORDER BY data""")
    mostrar(banco, "3. Classes do site: histórico, erros removidos e saltos", """
        SELECT k.classificacao, COUNT(*) AS classes, COUNT(r.cnpj) AS com_serie,
               round(median(r.meses), 0) AS meses_medianos,
               SUM((r.dias_com_erro_removidos > 0)::INT) AS com_erro_removido,
               SUM((r.saltos_suspeitos > 0)::INT) AS com_salto_suspeito,
               SUM((r.saltos_de_mercado > 0)::INT) AS com_salto_de_mercado,
               SUM((r.subclasse_usada <> '')::INT) AS usando_subclasse
        FROM classes AS k LEFT JOIN cotas_resumo AS r ON r.cnpj = k.cnpj_classe
        WHERE k.no_site GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "4. Os 10 maiores saltos suspeitos em classes do site (ficam marcados, para revisão)", """
        SELECT c.cnpj, left(k.nome_classe, 42) AS classe, c.data, round(100 * c.retorno_dia, 0) AS salto_pct,
               round(k.patrimonio / 1e9, 2) AS pl_bilhoes
        FROM cotas AS c JOIN classes AS k ON k.cnpj_classe = c.cnpj
        WHERE c.salto_suspeito AND k.no_site ORDER BY k.patrimonio DESC NULLS LAST, c.data LIMIT 10""")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE doze_meses AS
        WITH fim AS (SELECT cnpj, data, cota, data - 365 AS alvo FROM cotas
                     QUALIFY row_number() OVER (PARTITION BY cnpj ORDER BY data DESC) = 1)
        SELECT f.cnpj, f.data AS fim, i.data AS inicio, f.cota / i.cota - 1 AS retorno_12m
        FROM fim AS f ASOF JOIN cotas AS i ON i.cnpj = f.cnpj AND i.data <= f.alvo
        WHERE i.data >= f.alvo - 10""")
    mostrar(banco, "5. Conferência de sanidade: retorno em 12 meses das classes do site (mediana por classificação)", """
        SELECT k.classificacao, COUNT(*) AS classes_com_12_meses,
               round(100 * quantile_cont(d.retorno_12m, 0.25), 1) AS quartil_baixo_pct,
               round(100 * median(d.retorno_12m), 1) AS mediana_pct,
               round(100 * quantile_cont(d.retorno_12m, 0.75), 1) AS quartil_alto_pct
        FROM doze_meses AS d JOIN classes AS k ON k.cnpj_classe = d.cnpj
        WHERE k.no_site GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "6. As 5 maiores classes de renda fixa do site: retorno em 12 meses (deve ficar perto do CDI)", """
        SELECT left(k.nome_classe, 50) AS classe, d.inicio, d.fim, round(100 * d.retorno_12m, 2) AS retorno_12m_pct,
               round(k.patrimonio / 1e9, 1) AS pl_bilhoes
        FROM doze_meses AS d JOIN classes AS k ON k.cnpj_classe = d.cnpj
        WHERE k.no_site AND k.classificacao = 'Renda Fixa' AND NOT k.fundo_de_cotas
        ORDER BY k.patrimonio DESC NULLS LAST LIMIT 5""")
    mostrar(banco, "7. Conferência: dias repetidos e cotas zeradas na tabela final (tudo tem que ser zero)", """
        SELECT (SELECT COUNT(*) FROM (SELECT cnpj, data FROM cotas GROUP BY ALL HAVING COUNT(*) > 1)) AS dias_repetidos,
               (SELECT COUNT(*) FROM cotas WHERE cota <= 0 OR cota IS NULL) AS cotas_zeradas""")
    n = banco.sql("SELECT COUNT(*), COUNT(DISTINCT cnpj), min(data), max(data) FROM cotas").fetchall()[0]
    print(f"\nTabela cotas: {milhar(n[0])} linhas, {milhar(n[1])} classes, de {n[2]} a {n[3]}.")
    print(f"Pronto em {(time.time() - COMECO) / 60:.1f} min.")
    banco.close()


if __name__ == "__main__":
    main()