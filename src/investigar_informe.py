"""Fase 2, investigação: o que são as linhas repetidas, as cotas zeradas e os saltos de cota do informe diário.

Antes de limpar a série de cotas, o script mostra cada problema por dentro, para a regra de limpeza ser escolhida
olhando os dados, e não no chute:
1. Linhas repetidas (mesmo CNPJ, subclasse e dia): os tipos de linha envolvidos (fundo, classe...) e se os valores
   são iguais ou diferentes.
2. Exemplos de repetidas com cotas diferentes.
3. Cotas zeradas: quantas estão no começo da série (fundo ainda sem dinheiro), no fim (fundo fechando) ou no meio.
4. Saltos de cota maiores que 30% num dia, separados por tipo: "vai e volta" (erro de um dia só), depois de um
   intervalo sem informe, ou os outros (desdobramento ou grupamento de cotas, ou erro que ficou). A volta de um
   "vai e volta" não é contada como um segundo salto.
5. Os 10 maiores fundos do site com saltos do terceiro tipo, para olhar um por um.
6. Subclasses: classes do site que só informam por subclasse, sem uma linha da classe inteira.

Só lê os dados; não muda nada. Uso (de dentro da pasta raio-x-fundos, depois de baixar_informes.py):
    python src/investigar_informe.py
"""
import duckdb

from explorar_cadastro import mostrar

BANCO = "data/fundos.duckdb"
ARQUIVOS = "read_parquet('data/cvm/informe/inf_*.parquet', union_by_name=true)"


def main():
    banco = duckdb.connect(BANCO, read_only=True)
    banco.execute(f"CREATE TEMP VIEW informe AS SELECT * FROM {ARQUIVOS}")
    banco.execute("""
        CREATE TEMP TABLE site AS SELECT cnpj_classe AS cnpj, nome_classe, patrimonio FROM classes WHERE no_site""")

    mostrar(banco, "1. Linhas repetidas (mesmo CNPJ, subclasse e dia): tipos de linha e valores", """
        WITH g AS (
            SELECT cnpj, id_subclasse, data, COUNT(*) AS linhas,
                   string_agg(DISTINCT coalesce(tipo, '?'), ' + ' ORDER BY coalesce(tipo, '?')) AS tipos,
                   COUNT(DISTINCT cota) AS cotas, COUNT(DISTINCT patrimonio) AS patrimonios
            FROM informe GROUP BY ALL HAVING COUNT(*) > 1)
        SELECT tipos, COUNT(*) AS casos, COUNT(DISTINCT cnpj) AS cnpjs,
               SUM((cotas = 1 AND patrimonios = 1)::INT) AS valores_iguais,
               SUM((cotas > 1)::INT) AS cotas_diferentes,
               SUM((cnpj IN (SELECT cnpj FROM site))::INT) AS casos_em_classes_do_site,
               min(data) AS primeiro_dia, max(data) AS ultimo_dia
        FROM g GROUP BY 1 ORDER BY 2 DESC LIMIT 10""")
    mostrar(banco, "2. Exemplos de repetidas com cotas diferentes (as de maior patrimônio)", """
        WITH g AS (SELECT cnpj, id_subclasse, data FROM informe GROUP BY ALL HAVING COUNT(DISTINCT cota) > 1),
             top AS (SELECT DISTINCT ON (g.cnpj) g.cnpj, g.id_subclasse, g.data, i.patrimonio
                     FROM g JOIN informe AS i USING (cnpj, id_subclasse, data)
                     ORDER BY g.cnpj, i.patrimonio DESC NULLS LAST)
        SELECT i.cnpj, i.id_subclasse, i.data, i.tipo, i.cota, round(i.patrimonio / 1e6, 1) AS pl_milhoes,
               i.cotistas
        FROM informe AS i JOIN (SELECT * FROM top ORDER BY patrimonio DESC NULLS LAST LIMIT 4) AS t
             USING (cnpj, id_subclasse, data)
        ORDER BY i.cnpj, i.tipo""")
    mostrar(banco, "3. Cotas zeradas ou vazias: onde ficam na série", """
        WITH lim AS (SELECT cnpj, id_subclasse, min(data) AS primeira_boa, max(data) AS ultima_boa
                     FROM informe WHERE cota > 0 GROUP BY ALL)
        SELECT CASE WHEN l.cnpj IS NULL THEN 'fundo que nunca teve cota'
                    WHEN i.data < l.primeira_boa THEN 'no começo (fundo ainda sem dinheiro)'
                    WHEN i.data > l.ultima_boa THEN 'no fim (fundo fechando)'
                    ELSE 'no meio da série' END AS onde,
               COUNT(*) AS linhas, COUNT(DISTINCT i.cnpj) AS cnpjs,
               SUM((i.cnpj IN (SELECT cnpj FROM site))::INT) AS linhas_em_classes_do_site
        FROM informe AS i LEFT JOIN lim AS l USING (cnpj, id_subclasse)
        WHERE coalesce(i.cota, 0) <= 0 GROUP BY 1 ORDER BY 2 DESC""")
    banco.execute("""
        CREATE TEMP TABLE saltos AS
        WITH d AS (
            SELECT cnpj, id_subclasse, tipo, data, cota,
                   lag(cota) OVER w AS cota_antes, lead(cota) OVER w AS cota_depois, lag(data) OVER w AS dia_antes,
                   lag(cota, 2) OVER w AS cota_dois_dias_antes
            FROM (SELECT DISTINCT cnpj, id_subclasse, tipo, data, cota FROM informe WHERE cota > 0)
            WINDOW w AS (PARTITION BY cnpj, id_subclasse, tipo ORDER BY data))
        SELECT *, cota / cota_antes - 1 AS variacao,
               CASE WHEN cota_depois IS NOT NULL AND abs(cota_depois / cota_antes - 1) < 0.05
                         THEN 'vai e volta (erro de um dia só)'
                    WHEN data - dia_antes > 10 THEN 'depois de mais de 10 dias sem informe'
                    ELSE 'outros (desdobramento, grupamento ou erro que ficou)' END AS motivo
        FROM d WHERE cota_antes > 0 AND abs(cota / cota_antes - 1) > 0.3
          -- a volta de um "vai e volta" não conta como outro salto
          AND NOT coalesce(abs(cota / cota_dois_dias_antes - 1) < 0.05, false)""")
    mostrar(banco, "4. Saltos de cota maiores que 30% num dia, por tipo", """
        SELECT motivo, COUNT(*) AS saltos, COUNT(DISTINCT cnpj) AS cnpjs,
               COUNT(DISTINCT CASE WHEN cnpj IN (SELECT cnpj FROM site) THEN cnpj END) AS classes_do_site,
               round(median(abs(variacao)) * 100, 0) AS salto_mediano_pct
        FROM saltos GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "5. Os 10 maiores fundos do site com saltos do tipo 'outros', para olhar um por um", """
        SELECT s.cnpj, left(t.nome_classe, 42) AS classe, s.data, s.cota_antes, s.cota, s.cota_depois,
               round(100 * s.variacao, 0) AS salto_pct, round(t.patrimonio / 1e9, 2) AS pl_bilhoes
        FROM saltos AS s JOIN site AS t USING (cnpj)
        WHERE s.motivo LIKE 'outros%' ORDER BY t.patrimonio DESC NULLS LAST, s.data LIMIT 10""")
    mostrar(banco, "6. Subclasses: classes do site que informam só por subclasse, sem a linha da classe inteira", """
        WITH p AS (SELECT cnpj, bool_or(id_subclasse = '') AS tem_classe, bool_or(id_subclasse <> '') AS tem_sub,
                          COUNT(DISTINCT nullif(id_subclasse, '')) AS subclasses
                   FROM informe WHERE data >= (SELECT max(data) FROM informe) - 31 GROUP BY 1)
        SELECT CASE WHEN tem_classe AND tem_sub THEN 'classe inteira e subclasses'
                    WHEN tem_sub THEN 'só subclasses'
                    ELSE 'só a classe inteira' END AS como_informa,
               COUNT(*) AS classes_do_site, round(avg(subclasses), 1) AS subclasses_em_media
        FROM p WHERE cnpj IN (SELECT cnpj FROM site) GROUP BY 1 ORDER BY 2 DESC""")
    banco.close()


if __name__ == "__main__":
    main()