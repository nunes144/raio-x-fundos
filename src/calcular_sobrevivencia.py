"""Fase 3, parte 3: o viés de sobrevivência em números, para o site avisar ao lado da comparação com o grupo.

O ranking compara cada fundo só com os que ainda existem. A investigação (src/investigar_sobreviventes.py) mostrou
que muitos fundos fecham ou são incorporados no caminho (em 5 anos, perto de 45% dos multimercados e 30% dos de
ações que tinham R$ 10 milhões ou mais) e que, antes de fechar, eles costumavam estar abaixo do meio do grupo
(percentil mediano entre 35 e 40). Então o grupo dos que sobraram é melhor do que o grupo completo era, e ficar no
meio dele vale mais do que parece. O site não muda o percentil (continua sendo entre os fundos que existem hoje);
ele mostra, por grupo e janela, quantos fecharam e como iam antes de fechar.

Passos (os mesmos da investigação, com a classificação corrigida):
1. Cota e patrimônio de fim de mês de cada CNPJ, a partir do informe diário (todos os fundos, inclusive fechados).
2. "Fechou" = não informa cota há mais de 2 meses.
3. Classificação pelo cadastro novo (classes, inclui encerradas) ou antigo (cad_fi_antigo). "Parecido com o site" =
   Renda Fixa, Multimercado, Ações ou Cambial; condomínio aberto; não exclusivo; público geral ou qualificado; sem
   cara de previdência. No cadastro novo, as classes de fora do site por outro motivo que não "encerrada" ficam fora.
4. Tabela sobrevivencia (grupo CVM x janela de 12, 36 e 60 meses): quantas classes parecidas com o site tinham
   R$ 10 milhões ou mais no começo da janela, quantas fecharam antes do fim, e o percentil mediano no grupo das que
   fecharam, no último mês com 12 meses de retorno (50 = no meio).

Usa no máximo 3 GB de memória.

Uso (de dentro da pasta raio-x-fundos, depois de calcular_metricas.py):
    python -u src/calcular_sobrevivencia.py | Tee-Object saida_fase3d.txt
"""
import os
import time

import duckdb

from explorar_cadastro import coluna, mostrar
from investigar_sobreviventes import grupo, opcional
from montar_cadastro import PREVIDENCIA_NOME

BANCO = "data/fundos.duckdb"
ARQUIVOS = "read_parquet('data/cvm/informe/inf_*.parquet', union_by_name=true)"
TEMPORARIOS = "data/tmp_duckdb"
PL_MINIMO = 10e6
JANELAS = [12, 36, 60]
COMECO = time.time()


def etapa(texto):
    print(f"\n[{(time.time() - COMECO) / 60:.1f} min] {texto}...", flush=True)


def main():
    os.makedirs(TEMPORARIOS, exist_ok=True)
    banco = duckdb.connect(BANCO)
    banco.execute(f"SET memory_limit = '3GB'; SET threads = 4; SET temp_directory = '{TEMPORARIOS}'; "
                  "SET preserve_insertion_order = false")
    tabelas = {t for (t,) in banco.sql("SELECT table_name FROM information_schema.tables").fetchall()}
    if not {"classes", "metricas"} <= tabelas:
        raise SystemExit("Rode antes as Fases 1 a 3 (até calcular_metricas.py).")

    etapa("Cota de fim de mês de cada CNPJ (todos os fundos do informe, inclusive os fechados)")
    chave = ("strftime(data, '%Y%m%d') || CASE WHEN tipo ILIKE 'CLASSE%' THEN '1' ELSE '0' END "
             "|| lpad(CAST(CAST(least(greatest(coalesce(patrimonio, 0), 0), 9e15) AS BIGINT) AS VARCHAR), 16, '0')")
    banco.execute(f"""
        CREATE TEMP TABLE mensal AS
        SELECT cnpj, date_trunc('month', data) AS mes,
               arg_max(cota, {chave}) AS cota, arg_max(patrimonio, {chave}) AS patrimonio
        FROM {ARQUIVOS}
        WHERE coalesce(id_subclasse, '') = '' AND cota > 0 AND cnpj IS NOT NULL
        GROUP BY 1, 2""")
    mes_ref = banco.sql("SELECT date_trunc('month', max(fim)) FROM metricas").fetchall()[0][0]

    etapa("Classificando pelo cadastro novo e pelo antigo")
    # Aberto e não exclusivo só quando o cadastro diz isso; o que vier diferente (ou com outro texto) fica fora.
    partes = [f"""
        SELECT cnpj_classe AS cnpj, 'cadastro novo' AS fonte, {grupo('classificacao')} AS grupo,
               (motivo_fora IS NULL OR motivo_fora = 'encerrada (só no histórico)')
               AND {opcional(banco, 'classes', 'condominio', "coalesce({} ILIKE 'Aberto%', true)", 'true')}
               AND {opcional(banco, 'classes', 'exclusivo', "coalesce({} ILIKE 'N%', true)", 'true')}
               AND coalesce(publico_alvo, 'Público Geral') IN ('Público Geral', 'Qualificado')
               AND NOT {opcional(banco, 'classes', 'previdencia', 'coalesce({}, false)', 'false')}
               AND NOT regexp_matches(upper(coalesce(nome_classe, '')), '{PREVIDENCIA_NOME}') AS regras_ok
        FROM classes"""]
    if "cad_fi_antigo" in tabelas:
        a = {n: coluna(banco, "cad_fi_antigo", n) for n in ["CNPJ_FUNDO", "DENOM_SOCIAL", "CLASSE"]}
        aberto = opcional(banco, "cad_fi_antigo", "CONDOM", "coalesce({} ILIKE 'Aberto%', true)", "true")
        nao_exclusivo = opcional(banco, "cad_fi_antigo", "FUNDO_EXCLUSIVO", "coalesce({} ILIKE 'N%', true)", "true")
        partes.append(f"""
            SELECT regexp_replace({a['CNPJ_FUNDO']}, '[^0-9]', '', 'g') AS cnpj, 'cadastro antigo' AS fonte,
                   {grupo(a['CLASSE'])} AS grupo,
                   {aberto} AND {nao_exclusivo}
                   AND NOT regexp_matches(upper(coalesce({a['DENOM_SOCIAL']}, '')), '{PREVIDENCIA_NOME}') AS regras_ok
            FROM cad_fi_antigo""")
    else:
        print("  Aviso: sem a tabela cad_fi_antigo; os fundos que fecharam antes da RCVM 175 ficam sem classificação.")
    banco.execute(f"""
        CREATE TEMP TABLE vida AS
        WITH c AS (SELECT * FROM ({" UNION ALL ".join(partes)})
                   QUALIFY row_number() OVER (PARTITION BY cnpj ORDER BY (fonte = 'cadastro novo') DESC) = 1),
             v AS (SELECT cnpj, max(mes) AS ultimo_mes FROM mensal GROUP BY 1)
        SELECT v.cnpj, v.ultimo_mes, v.ultimo_mes < DATE '{mes_ref}' - INTERVAL 2 MONTH AS fechou, c.grupo
        FROM v JOIN c USING (cnpj) WHERE c.grupo IS NOT NULL AND c.regras_ok""")

    etapa("Percentil no grupo de cada mês (retorno de 12 meses) e tabela sobrevivencia")
    banco.execute(f"""
        CREATE TEMP TABLE posicao AS
        WITH r AS (
            SELECT m.cnpj, m.mes, v.grupo, m.cota / a.cota - 1 AS retorno_12m
            FROM mensal AS m JOIN mensal AS a ON a.cnpj = m.cnpj AND a.mes = m.mes - INTERVAL 12 MONTH
            JOIN vida AS v ON v.cnpj = m.cnpj
            WHERE m.patrimonio >= {PL_MINIMO} AND a.cota > 0)
        SELECT cnpj, mes, 100 * percent_rank() OVER (PARTITION BY grupo, mes ORDER BY retorno_12m) AS percentil FROM r""")
    banco.execute("""
        CREATE TEMP TABLE antes_de_fechar AS
        SELECT p.cnpj, p.percentil FROM posicao AS p JOIN vida AS v USING (cnpj)
        WHERE v.fechou QUALIFY row_number() OVER (PARTITION BY p.cnpj ORDER BY p.mes DESC) = 1""")
    partes = []
    for meses in JANELAS:
        partes.append(f"""
            SELECT {meses} AS janela_meses, v.grupo, COUNT(*) AS existiam_no_comeco,
                   SUM(v.fechou::INT) AS fecharam,
                   median(f.percentil) AS percentil_mediano_fechadas,
                   avg((f.percentil < 50)::INT) AS fracao_fechadas_abaixo_do_meio
            FROM mensal AS m JOIN vida AS v USING (cnpj) LEFT JOIN antes_de_fechar AS f USING (cnpj)
            WHERE m.mes = DATE '{mes_ref}' - INTERVAL {meses} MONTH AND m.patrimonio >= {PL_MINIMO}
            GROUP BY 1, 2""")
    banco.execute(f"""
        CREATE OR REPLACE TABLE sobrevivencia AS
        SELECT *, fecharam / existiam_no_comeco AS fracao_fecharam FROM ({" UNION ALL ".join(partes)})""")

    mostrar(banco, "Viés de sobrevivência por grupo e janela (classes parecidas com o site, R$ 10 milhões ou mais)", """
        SELECT janela_meses, grupo, existiam_no_comeco, fecharam, round(100 * fracao_fecharam, 1) AS pct_fecharam,
               round(percentil_mediano_fechadas, 0) AS percentil_mediano_fechadas,
               round(100 * fracao_fechadas_abaixo_do_meio, 0) AS pct_fechadas_abaixo_do_meio
        FROM sobrevivencia ORDER BY 1, 2""")
    print(f"\nTabela sobrevivencia salva em {BANCO}. Pronto em {(time.time() - COMECO) / 60:.1f} min.")
    banco.close()


if __name__ == "__main__":
    main()