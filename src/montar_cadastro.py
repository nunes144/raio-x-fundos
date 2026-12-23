"""Fase 1: monta o cadastro definitivo das classes de fundos (uma linha por classe), com as taxas e as condições.

1. Cadastro: uma linha por classe FIF, com o nome do fundo, o gestor e o administrador (do arquivo de fundos), as
   subclasses e a marca no_site, com o motivo de cada classe que fica fora (as regras estão em config/escopo.json).
   O arquivo de fundos da CVM tem uma linha por gestor (um fundo com 3 gestores aparece 3 vezes): o script junta os
   gestores numa linha só ("A / B") antes de juntar com as classes e, no fim, garante uma linha por CNPJ de classe.
2. Previdência (fora nesta versão): classificação ANBIMA "Previdência...", subclasse previdenciária, ou nome da
   classe ou do fundo com PREV (palavra inteira), PREVID, FIE, FIFE, PGBL ou VGBL, ou gestor com SEGURADORA, SEGUROS
   ou PREVID no nome. "PREV" só como palavra inteira, para não pegar fundos como o da Odontoprev; e "Porto Seguro
   Investimentos" não conta como seguradora, porque essa gestora também tem fundos comuns.
3. Taxas e condições: vêm do extrato de informações da CVM (a versão mais recente de cada classe), que cobre cerca
   de 90% das classes do site: taxa de administração, taxa de performance e o índice contra o qual ela é cobrada,
   aplicação mínima e prazos de resgate. Taxa de administração zero vira "não informada separadamente": desde a
   RCVM 175, a cobrança pode estar dividida entre administração, gestão e distribuição, e o zero engana. O retorno
   mostrado no site não depende disso, porque a cota divulgada já é líquida de todas as taxas.

Grava as tabelas classes e extrato em data/fundos.duckdb.
Fonte: Portal de Dados Abertos da CVM (licença ODbL).

Uso (de dentro da pasta raio-x-fundos, depois da Fase 0):
    python src/montar_cadastro.py
"""
import json
import os
import urllib.request

import duckdb

from explorar_cadastro import carregar, coluna, mostrar, salvar_utf8

BANCO = "data/fundos.duckdb"
ESCOPO = "config/escopo.json"
PASTA = "data/cvm/doc"
URL_EXTRATO = "https://dados.cvm.gov.br/dados/FI/DOC/EXTRATO/DADOS/extrato_fi.csv"
PREVIDENCIA_NOME = r"\bPREV\b|PREVID|\bFIE\b|\bFIFE\b|\bPGBL\b|\bVGBL\b"
PREVIDENCIA_GESTOR = r"SEGURADORA|SEGUROS|PREVID"


def baixar_extrato():
    """O extrato de informações (cerca de 30 MB); usa a cópia salva se a rede falhar."""
    copia = os.path.join(PASTA, "extrato_fi.csv")
    try:
        pedido = urllib.request.Request(URL_EXTRATO, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(pedido, timeout=300) as resposta:
            conteudo = resposta.read()
        with open(copia, "wb") as arquivo:
            arquivo.write(conteudo)
        print(f"Baixado: extrato_fi.csv ({len(conteudo) / 1e6:.1f} MB)")
    except Exception as erro:
        if not os.path.exists(copia):
            raise SystemExit(f"Não consegui baixar o extrato ({erro}) e não há cópia salva.")
        print(f"Não consegui baixar o extrato ({erro}); usando a cópia salva.")
        with open(copia, "rb") as arquivo:
            conteudo = arquivo.read()
    return conteudo


def so_digitos(expressao):
    return f"lpad(regexp_replace(coalesce({expressao}, ''), '[^0-9]', '', 'g'), 14, '0')"


def numero(expressao):
    return f"try_cast(replace({expressao}, ',', '.') AS DOUBLE)"


def lista_sql(valores):
    return ", ".join("'" + v.replace("'", "''") + "'" for v in valores)


def opcional(banco, tabela, *nomes):
    """Como coluna(), mas devolve NULL em vez de parar quando a coluna não existe (campos secundários)."""
    try:
        return coluna(banco, tabela, *nomes)
    except SystemExit:
        print(f"  Aviso: {tabela} não tem a coluna {nomes[0]}; ela fica vazia.")
        return "NULL"


def montar_classes(banco, escopo):
    """A tabela classes: uma linha por classe FIF, com o fundo, as condições do extrato e o motivo de ficar fora."""
    u = escopo["universo"]
    c = {nome: coluna(banco, "cad_classe", nome) for nome in
         ["ID_Registro_Classe", "ID_Registro_Fundo", "CNPJ_Classe", "Denominacao_Social", "Tipo_Classe", "Situacao",
          "Data_Inicio", "Classificacao", "Classificacao_Anbima", "Classe_Cotas", "Forma_Condominio", "Exclusivo",
          "Publico_Alvo", "Patrimonio_Liquido", "Data_Patrimonio_Liquido"]}
    f = {nome: coluna(banco, "cad_fundo", nome) for nome in
         ["ID_Registro_Fundo", "CNPJ_Fundo", "Denominacao_Social", "Gestor", "Administrador"]}
    f["Data_Adaptacao_RCVM175"] = opcional(banco, "cad_fundo", "Data_Adaptacao_RCVM175")
    s = {nome: opcional(banco, "cad_subclasse", nome) for nome in
         ["Previdenciario", "Exclusivo_Previdencia_Complementar"]}
    s["ID_Registro_Classe"] = coluna(banco, "cad_subclasse", "ID_Registro_Classe")
    e = {nome: coluna(banco, "extrato", nome) for nome in ["CNPJ_FUNDO_CLASSE", "DT_COMPTC", "TAXA_ADM"]}
    e.update({nome: opcional(banco, "extrato", nome) for nome in
              ["EXISTE_TAXA_PERFM", "TAXA_PERFM", "PARAM_TAXA_PERFM", "APLIC_MIN", "QT_DIA_RESGATE_COTAS",
               "QT_DIA_PAGTO_RESGATE", "TAXA_SAIDA_PAGTO_RESGATE"]})
    texto = f"upper(coalesce(k.{c['Denominacao_Social']}, '') || ' ' || coalesce(f.nome_fundo, ''))"
    banco.execute(f"""
        CREATE OR REPLACE TABLE classes AS
        WITH fundo AS (
            -- O arquivo de fundos tem uma linha por gestor: um fundo com 3 gestores aparece 3 vezes.
            SELECT {f['ID_Registro_Fundo']} AS id_fundo, first({so_digitos(f['CNPJ_Fundo'])}) AS cnpj_fundo,
                   first({f['Denominacao_Social']}) AS nome_fundo,
                   first(try_cast({f['Data_Adaptacao_RCVM175']} AS DATE)) AS data_adaptacao,
                   string_agg(DISTINCT {f['Gestor']}, ' / ' ORDER BY {f['Gestor']}) AS gestor,
                   string_agg(DISTINCT {f['Administrador']}, ' / ' ORDER BY {f['Administrador']}) AS administrador
            FROM cad_fundo GROUP BY 1),
        sub AS (
            SELECT {s['ID_Registro_Classe']} AS id_classe, COUNT(*) AS subclasses,
                   bool_or(coalesce({s['Previdenciario']} ILIKE 'S%', false)
                           OR coalesce({s['Exclusivo_Previdencia_Complementar']} ILIKE 'S%', false)) AS sub_previdencia
            FROM cad_subclasse GROUP BY 1),
        ext AS (
            SELECT {so_digitos(e['CNPJ_FUNDO_CLASSE'])} AS cnpj, try_cast({e['DT_COMPTC']} AS DATE) AS data_extrato,
                   {numero(e['TAXA_ADM'])} AS taxa_adm_bruta,
                   coalesce({e['EXISTE_TAXA_PERFM']} ILIKE 'S%', false) AS tem_taxa_performance,
                   {numero(e['TAXA_PERFM'])} AS taxa_performance, {e['PARAM_TAXA_PERFM']} AS indice_performance,
                   {numero(e['APLIC_MIN'])} AS aplicacao_minima,
                   try_cast({e['QT_DIA_RESGATE_COTAS']} AS INT) AS dias_cotizacao_resgate,
                   try_cast({e['QT_DIA_PAGTO_RESGATE']} AS INT) AS dias_pagamento_resgate,
                   coalesce({e['TAXA_SAIDA_PAGTO_RESGATE']} ILIKE 'S%', false) AS tem_taxa_saida
            FROM extrato
            QUALIFY row_number() OVER (PARTITION BY cnpj ORDER BY data_extrato DESC NULLS LAST) = 1),
        base AS (
            SELECT try_cast(k.{c['ID_Registro_Classe']} AS BIGINT) AS id_classe,
                   {so_digitos('k.' + c['CNPJ_Classe'])} AS cnpj_classe, k.{c['Denominacao_Social']} AS nome_classe,
                   f.cnpj_fundo, f.nome_fundo, k.{c['Tipo_Classe']} AS tipo, k.{c['Situacao']} AS situacao,
                   try_cast(k.{c['Data_Inicio']} AS DATE) AS data_inicio, f.data_adaptacao,
                   k.{c['Classificacao']} AS classificacao, k.{c['Classificacao_Anbima']} AS anbima,
                   coalesce(k.{c['Classe_Cotas']} ILIKE 'S%', false) AS fundo_de_cotas,
                   k.{c['Forma_Condominio']} AS condominio, k.{c['Exclusivo']} AS exclusivo,
                   k.{c['Publico_Alvo']} AS publico_alvo, {numero('k.' + c['Patrimonio_Liquido'])} AS patrimonio,
                   try_cast(k.{c['Data_Patrimonio_Liquido']} AS DATE) AS data_patrimonio,
                   f.gestor, f.administrador, coalesce(sub.subclasses, 0) AS subclasses,
                   coalesce(k.{c['Classificacao_Anbima']} ILIKE 'Previd%', false)
                       OR coalesce(sub.sub_previdencia, false)
                       OR regexp_matches({texto}, '{PREVIDENCIA_NOME}')
                       OR regexp_matches(upper(coalesce(f.gestor, '')), '{PREVIDENCIA_GESTOR}') AS previdencia,
                   ext.data_extrato, CASE WHEN ext.taxa_adm_bruta > 0 THEN ext.taxa_adm_bruta END AS taxa_adm,
                   ext.taxa_adm_bruta = 0 AS taxa_adm_nao_separada, ext.tem_taxa_performance,
                   CASE WHEN ext.tem_taxa_performance THEN ext.taxa_performance END AS taxa_performance,
                   CASE WHEN ext.tem_taxa_performance THEN ext.indice_performance END AS indice_performance,
                   ext.aplicacao_minima, ext.dias_cotizacao_resgate, ext.dias_pagamento_resgate, ext.tem_taxa_saida
            FROM cad_classe AS k
            LEFT JOIN fundo AS f ON f.id_fundo = k.{c['ID_Registro_Fundo']}
            LEFT JOIN sub ON sub.id_classe = k.{c['ID_Registro_Classe']}
            LEFT JOIN ext ON ext.cnpj = {so_digitos('k.' + c['CNPJ_Classe'])}
            WHERE k.{c['Tipo_Classe']} IN ({lista_sql(u['tipo_classe'])})),
        motivo AS (
            SELECT *, CASE
                    WHEN situacao IN ({lista_sql(u['situacao']['no_historico'])}) THEN 'encerrada (só no histórico)'
                    WHEN situacao NOT IN ({lista_sql(u['situacao']['no_site'])}) THEN 'situação: ' || coalesce(situacao, '?')
                    WHEN coalesce(condominio, '') NOT IN ({lista_sql(u['forma_condominio'])}) THEN 'condomínio fechado'
                    WHEN coalesce(exclusivo, '') NOT IN ({lista_sql(u['exclusivo'])}) THEN 'exclusiva'
                    WHEN coalesce(publico_alvo, '') NOT IN ({lista_sql(u['publico_alvo']['incluir'])})
                         THEN 'público: ' || coalesce(publico_alvo, 'não informado')
                    WHEN coalesce(classificacao, '') NOT IN ({lista_sql(u['classificacao']['incluir'])})
                         THEN 'classificação: ' || coalesce(classificacao, 'não informada')
                    WHEN previdencia THEN 'previdência (versão posterior)'
                END AS motivo_fora
            FROM base)
        SELECT *, motivo_fora IS NULL AS no_site FROM motivo
        -- Garantia final: uma linha por CNPJ de classe (a do site, em funcionamento e de registro mais recente).
        QUALIFY row_number() OVER (PARTITION BY cnpj_classe
                                   ORDER BY (motivo_fora IS NULL) DESC, (situacao ILIKE '%funcionamento%') DESC,
                                            id_classe DESC NULLS LAST) = 1""")


def main():
    os.makedirs(PASTA, exist_ok=True)
    with open(ESCOPO, encoding="utf-8") as arquivo:
        escopo = json.load(arquivo)
    banco = duckdb.connect(BANCO)
    tabelas = {t for (t,) in banco.sql("SELECT table_name FROM information_schema.tables").fetchall()}
    if not {"cad_classe", "cad_fundo", "cad_subclasse"} <= tabelas:
        raise SystemExit("Rode antes: python src/explorar_cadastro.py")
    destino = os.path.join(PASTA, "extrato_fi_utf8.csv")
    salvar_utf8(baixar_extrato(), destino)
    carregar(banco, "extrato", destino)
    montar_classes(banco, escopo)
    bilhoes = "round(sum(patrimonio) / 1e9, 1) AS pl_bilhoes"

    mostrar(banco, "1. Classes FIF: quem entra no site e por que as outras ficam fora", f"""
        SELECT coalesce(motivo_fora, 'NO SITE') AS situacao_no_projeto, COUNT(*) AS classes, {bilhoes}
        FROM classes GROUP BY 1 ORDER BY (situacao_no_projeto = 'NO SITE') DESC, 2 DESC""")
    mostrar(banco, "2. Classes do site por público e classificação", f"""
        SELECT publico_alvo, classificacao, COUNT(*) AS classes, {bilhoes},
               round(100 * avg(fundo_de_cotas::INT), 0) AS pct_fundo_de_cotas
        FROM classes WHERE no_site GROUP BY 1, 2 ORDER BY 1, 3 DESC""")
    mostrar(banco, "3. Conferência: CNPJ de classe repetido (tem que ser zero) e fundos com mais de um gestor", """
        SELECT (SELECT COUNT(*) FROM (SELECT cnpj_classe FROM classes GROUP BY 1 HAVING COUNT(*) > 1)) AS cnpjs_repetidos,
               (SELECT COUNT(*) FROM classes WHERE no_site AND gestor LIKE '% / %') AS classes_do_site_com_cogestao""")
    mostrar(banco, "4. Previdência que agora fica fora (as 10 maiores)", """
        SELECT left(nome_classe, 60) AS classe, left(gestor, 30) AS gestor, round(patrimonio / 1e9, 2) AS pl_bilhoes
        FROM classes WHERE motivo_fora = 'previdência (versão posterior)'
        ORDER BY patrimonio DESC NULLS LAST LIMIT 10""")
    mostrar(banco, "5. Cobertura do extrato nas classes do site", """
        SELECT publico_alvo, COUNT(*) AS classes,
               round(100 * avg((data_extrato IS NOT NULL)::INT), 1) AS pct_com_extrato,
               round(100 * avg((taxa_adm IS NOT NULL)::INT), 1) AS pct_taxa_adm_informada,
               round(100 * avg(coalesce(taxa_adm_nao_separada, false)::INT), 1) AS pct_taxa_adm_zero,
               round(100 * avg((aplicacao_minima IS NOT NULL)::INT), 1) AS pct_aplicacao_minima,
               round(100 * avg((dias_pagamento_resgate IS NOT NULL)::INT), 1) AS pct_prazo_resgate
        FROM classes WHERE no_site GROUP BY 1 ORDER BY 1""")
    mostrar(banco, "6. Condições típicas das classes do site, por classificação (medianas)", """
        SELECT classificacao, COUNT(*) AS classes,
               round(median(taxa_adm), 2) AS taxa_adm_mediana_pct,
               round(100 * avg(coalesce(tem_taxa_performance, false)::INT), 0) AS pct_com_performance,
               round(median(aplicacao_minima), 0) AS aplicacao_minima_mediana,
               median(dias_cotizacao_resgate + dias_pagamento_resgate) AS dias_ate_o_dinheiro_mediana
        FROM classes WHERE no_site GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "7. Contra o que a taxa de performance é cobrada (classes do site)", """
        SELECT coalesce(indice_performance, '?') AS indice, COUNT(*) AS classes FROM classes
        WHERE no_site AND tem_taxa_performance GROUP BY 1 ORDER BY 2 DESC LIMIT 10""")
    mostrar(banco, "8. Os 15 gestores com mais patrimônio nas classes do site (sem contar fundos de cotas)", f"""
        SELECT gestor, COUNT(*) AS classes, {bilhoes} FROM classes WHERE no_site AND NOT fundo_de_cotas
        GROUP BY 1 ORDER BY sum(patrimonio) DESC NULLS LAST LIMIT 15""")
    n = banco.sql(f"SELECT COUNT(*), {bilhoes} FROM classes WHERE no_site").fetchall()[0]
    print(f"\n{n[0]} classes no site (R$ {n[1]} bilhões). Tabelas classes e extrato salvas em {BANCO}.")
    banco.close()


if __name__ == "__main__":
    main()