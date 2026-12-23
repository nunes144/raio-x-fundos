"""Investigação da Fase 1: CNPJs de classe repetidos no cadastro e fundos de previdência que escaparam da regra.

1. Repetidos: uma mesma classe (mesmo CNPJ) aparece em mais de uma linha do cadastro novo. O script mostra quantas
   classes do site estão nessa situação e, para os 5 casos mais repetidos, as linhas lado a lado, com o fundo a que
   cada uma pertence, para descobrir o que muda entre elas (fundo diferente, data de registro, público...).
2. Previdência: a regra da Fase 1 olha a classificação ANBIMA e as subclasses. O script procura classes do site cujo
   nome, o nome do fundo ou o gestor sugerem previdência (PREV, seguradora, PGBL, VGBL, FIE), para reforçar a regra.

Só lê o banco; não muda nada. Uso (de dentro da pasta raio-x-fundos, depois da Fase 1):
    python src/investigar_repetidos.py
"""
import duckdb

from explorar_cadastro import mostrar

BANCO = "data/fundos.duckdb"
SUSPEITA_PREVIDENCIA = r"PREV|SEGURADORA|SEGUROS|PGBL|VGBL|\bFIE\b"


def main():
    banco = duckdb.connect(BANCO, read_only=True)
    mostrar(banco, "1. Classes do site com CNPJ repetido", """
        WITH r AS (SELECT cnpj_classe, COUNT(*) AS vezes FROM classes GROUP BY 1 HAVING COUNT(*) > 1)
        SELECT r.vezes, COUNT(DISTINCT c.cnpj_classe) AS cnpjs, COUNT(*) AS linhas_no_site
        FROM r JOIN classes AS c USING (cnpj_classe) WHERE c.no_site GROUP BY 1 ORDER BY 1""")
    mostrar(banco, "2. O que muda entre as linhas repetidas (contagem de valores distintos por CNPJ)", """
        WITH r AS (SELECT cnpj_classe FROM classes GROUP BY 1 HAVING COUNT(*) > 1)
        SELECT COUNT(*) AS cnpjs_repetidos,
               SUM((COUNT_DISTINCT_FUNDO > 1)::INT) AS com_fundos_diferentes,
               SUM((COUNT_DISTINCT_ID > 1)::INT) AS com_ids_de_classe_diferentes,
               SUM((COUNT_DISTINCT_NOME > 1)::INT) AS com_nomes_diferentes,
               SUM((COUNT_DISTINCT_PL > 1)::INT) AS com_patrimonios_diferentes
        FROM (SELECT cnpj_classe, COUNT(DISTINCT cnpj_fundo) AS COUNT_DISTINCT_FUNDO,
                     COUNT(DISTINCT id_classe) AS COUNT_DISTINCT_ID, COUNT(DISTINCT nome_classe) AS COUNT_DISTINCT_NOME,
                     COUNT(DISTINCT patrimonio) AS COUNT_DISTINCT_PL
              FROM classes WHERE cnpj_classe IN (SELECT cnpj_classe FROM r) GROUP BY 1)""")
    mostrar(banco, "3. Os 5 casos mais repetidos, linha a linha", """
        WITH r AS (SELECT cnpj_classe FROM classes GROUP BY 1 HAVING COUNT(*) > 1 ORDER BY COUNT(*) DESC LIMIT 5)
        SELECT cnpj_classe, id_classe, cnpj_fundo, left(nome_fundo, 45) AS fundo, left(nome_classe, 45) AS classe,
               situacao, data_inicio, data_adaptacao, publico_alvo, round(patrimonio / 1e6, 1) AS pl_milhoes, no_site
        FROM classes WHERE cnpj_classe IN (SELECT cnpj_classe FROM r) ORDER BY cnpj_classe, id_classe""")
    mostrar(banco, "4. Classes do site que parecem previdência (pelo nome, pelo fundo ou pelo gestor)", f"""
        SELECT left(nome_classe, 55) AS classe, left(gestor, 35) AS gestor, anbima,
               round(patrimonio / 1e9, 2) AS pl_bilhoes
        FROM classes
        WHERE no_site AND regexp_matches(upper(coalesce(nome_classe, '') || ' ' || coalesce(nome_fundo, '') || ' '
                                               || coalesce(gestor, '')), '{SUSPEITA_PREVIDENCIA}')
        ORDER BY patrimonio DESC NULLS LAST LIMIT 25""")
    n = banco.sql(f"""SELECT COUNT(*), round(sum(patrimonio) / 1e9, 1) FROM classes
        WHERE no_site AND regexp_matches(upper(coalesce(nome_classe, '') || ' ' || coalesce(nome_fundo, '') || ' '
                                               || coalesce(gestor, '')), '{SUSPEITA_PREVIDENCIA}')""").fetchall()[0]
    print(f"\nSuspeitas de previdência no site: {n[0]} classes, R$ {n[1]} bilhões.")
    banco.close()


if __name__ == "__main__":
    main()