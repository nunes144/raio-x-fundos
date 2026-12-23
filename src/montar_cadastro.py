"""Fase 1: monta o cadastro definitivo das classes de fundos e investiga duas pendências da Fase 0.

1. Cadastro: uma linha por classe FIF, com o nome do fundo, o gestor e o administrador (do arquivo de fundos), as
   subclasses e a marca no_site, com o motivo de cada classe que fica fora (as regras estão em config/escopo.json).
   Previdência: classificação ANBIMA "Previdência..." ou subclasse previdenciária (fica fora nesta versão).
2. Ligação com o histórico antigo: o informe diário antes da adaptação à RCVM 175 usa o CNPJ do fundo antigo. O script
   mede quantas classes do site têm o CNPJ igual ao de um fundo do cadastro antigo (cad_fi), pelo CNPJ da classe ou
   pelo CNPJ do fundo, para a Fase 2 saber como juntar as cotas de antes e de depois.
3. Taxas: o cadastro novo não traz taxa de administração nem de performance. O script baixa as duas fontes candidatas
   (a lâmina de informações essenciais, mensal, e o extrato de informações, a versão mais recente de cada fundo),
   mostra as colunas de taxa que existem e quantas classes do site cada fonte cobre.

Grava as tabelas classes, lamina e extrato em data/fundos.duckdb.
Fonte: Portal de Dados Abertos da CVM (licença ODbL).

Uso (de dentro da pasta raio-x-fundos, depois da Fase 0):
    python src/montar_cadastro.py
"""
import io
import json
import os
import urllib.request
import zipfile
from datetime import date

import duckdb

from explorar_cadastro import carregar, coluna, mostrar, salvar_utf8

BANCO = "data/fundos.duckdb"
ESCOPO = "config/escopo.json"
PASTA = "data/cvm/doc"
URL_LAMINA = "https://dados.cvm.gov.br/dados/FI/DOC/LAMINA/DADOS/lamina_fi_{mes}.zip"
URL_EXTRATO = "https://dados.cvm.gov.br/dados/FI/DOC/EXTRATO/DADOS/extrato_fi.csv"
MESES_PARA_TRAS = 8


def baixar(url):
    """Bytes do arquivo (e uma cópia em data/cvm/doc), ou None se não existir; usa a cópia salva se a rede falhar."""
    copia = os.path.join(PASTA, os.path.basename(url))
    try:
        pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(pedido, timeout=300) as resposta:
            conteudo = resposta.read()
        with open(copia, "wb") as arquivo:
            arquivo.write(conteudo)
        return conteudo
    except Exception as erro:
        if "404" in str(erro):
            return None
        if os.path.exists(copia):
            print(f"  não consegui baixar {os.path.basename(url)} ({erro}); usando a cópia salva")
            with open(copia, "rb") as arquivo:
                return arquivo.read()
        print(f"  não consegui baixar {os.path.basename(url)} ({erro})")
        return None


def lamina_mais_recente(banco):
    """Procura a lâmina mensal mais recente publicada (do mês atual para trás) e carrega o arquivo principal."""
    hoje = date.today()
    for k in range(MESES_PARA_TRAS):
        ano, mes = divmod(hoje.year * 12 + hoje.month - 1 - k, 12)
        competencia = f"{ano}{mes + 1:02d}"
        conteudo = baixar(URL_LAMINA.format(mes=competencia))
        if conteudo is None:
            continue
        with zipfile.ZipFile(io.BytesIO(conteudo)) as pacote:
            print(f"  lâmina de {competencia}: arquivos {pacote.namelist()}")
            principal = f"lamina_fi_{competencia}.csv"
            nome = principal if principal in pacote.namelist() else sorted(pacote.namelist(), key=len)[0]
            destino = os.path.join(PASTA, nome)
            salvar_utf8(pacote.read(nome), destino)
        carregar(banco, "lamina", destino)
        return competencia
    raise SystemExit(f"Não achei lâmina publicada nos últimos {MESES_PARA_TRAS} meses.")


def so_digitos(expressao):
    return f"lpad(regexp_replace(coalesce({expressao}, ''), '[^0-9]', '', 'g'), 14, '0')"


def lista_sql(valores):
    return ", ".join("'" + v.replace("'", "''") + "'" for v in valores)


def montar_classes(banco, escopo):
    """A tabela classes: uma linha por classe FIF, com os dados do fundo e o motivo de ficar fora do site."""
    u = escopo["universo"]
    c = {nome: coluna(banco, "cad_classe", nome) for nome in
         ["ID_Registro_Classe", "ID_Registro_Fundo", "CNPJ_Classe", "Denominacao_Social", "Tipo_Classe", "Situacao",
          "Data_Inicio", "Classificacao", "Classificacao_Anbima", "Classe_Cotas", "Forma_Condominio", "Exclusivo",
          "Publico_Alvo", "Patrimonio_Liquido", "Data_Patrimonio_Liquido"]}
    f = {nome: coluna(banco, "cad_fundo", nome) for nome in
         ["ID_Registro_Fundo", "CNPJ_Fundo", "Denominacao_Social", "Data_Adaptacao_RCVM175", "Gestor", "Administrador"]}
    s = {nome: coluna(banco, "cad_subclasse", nome) for nome in
         ["ID_Registro_Classe", "Previdenciario", "Exclusivo_Previdencia_Complementar"]}
    banco.execute(f"""
        CREATE OR REPLACE TABLE classes AS
        WITH sub AS (
            SELECT {s['ID_Registro_Classe']} AS id_classe, COUNT(*) AS subclasses,
                   bool_or(coalesce({s['Previdenciario']} ILIKE 'S%', false)
                           OR coalesce({s['Exclusivo_Previdencia_Complementar']} ILIKE 'S%', false)) AS sub_previdencia
            FROM cad_subclasse GROUP BY 1),
        base AS (
            SELECT k.{c['ID_Registro_Classe']} AS id_classe, {so_digitos('k.' + c['CNPJ_Classe'])} AS cnpj_classe,
                   k.{c['Denominacao_Social']} AS nome_classe, {so_digitos('f.' + f['CNPJ_Fundo'])} AS cnpj_fundo,
                   f.{f['Denominacao_Social']} AS nome_fundo, k.{c['Tipo_Classe']} AS tipo, k.{c['Situacao']} AS situacao,
                   try_cast(k.{c['Data_Inicio']} AS DATE) AS data_inicio,
                   try_cast(f.{f['Data_Adaptacao_RCVM175']} AS DATE) AS data_adaptacao,
                   k.{c['Classificacao']} AS classificacao, k.{c['Classificacao_Anbima']} AS anbima,
                   coalesce(k.{c['Classe_Cotas']} ILIKE 'S%', false) AS fundo_de_cotas,
                   k.{c['Forma_Condominio']} AS condominio, k.{c['Exclusivo']} AS exclusivo,
                   k.{c['Publico_Alvo']} AS publico_alvo,
                   try_cast(replace(k.{c['Patrimonio_Liquido']}, ',', '.') AS DOUBLE) AS patrimonio,
                   try_cast(k.{c['Data_Patrimonio_Liquido']} AS DATE) AS data_patrimonio,
                   f.{f['Gestor']} AS gestor, f.{f['Administrador']} AS administrador,
                   coalesce(sub.subclasses, 0) AS subclasses,
                   coalesce(k.{c['Classificacao_Anbima']} ILIKE 'Previd%', false)
                       OR coalesce(sub.sub_previdencia, false) AS previdencia
            FROM cad_classe AS k
            LEFT JOIN cad_fundo AS f ON f.{f['ID_Registro_Fundo']} = k.{c['ID_Registro_Fundo']}
            LEFT JOIN sub ON sub.id_classe = k.{c['ID_Registro_Classe']}
            WHERE k.{c['Tipo_Classe']} IN ({lista_sql(u['tipo_classe'])}))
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
        FROM base""")
    banco.execute("ALTER TABLE classes ADD COLUMN no_site BOOLEAN")
    banco.execute("UPDATE classes SET no_site = motivo_fora IS NULL")


def main():
    os.makedirs(PASTA, exist_ok=True)
    with open(ESCOPO, encoding="utf-8") as arquivo:
        escopo = json.load(arquivo)
    banco = duckdb.connect(BANCO)
    tabelas = {t for (t,) in banco.sql("SELECT table_name FROM information_schema.tables").fetchall()}
    if not {"cad_classe", "cad_fundo", "cad_subclasse", "cad_fi_antigo"} <= tabelas:
        raise SystemExit("Rode antes: python src/explorar_cadastro.py")
    montar_classes(banco, escopo)
    bilhoes = "round(sum(patrimonio) / 1e9, 1) AS pl_bilhoes"

    mostrar(banco, "1. Classes FIF: quem entra no site e por que as outras ficam fora", f"""
        SELECT coalesce(motivo_fora, 'NO SITE') AS situacao_no_projeto, COUNT(*) AS classes, {bilhoes}
        FROM classes GROUP BY 1 ORDER BY (situacao_no_projeto = 'NO SITE') DESC, 2 DESC""")
    mostrar(banco, "2. Classes do site por público e classificação", f"""
        SELECT publico_alvo, classificacao, COUNT(*) AS classes, {bilhoes},
               round(100 * avg(fundo_de_cotas::INT), 0) AS pct_fundo_de_cotas
        FROM classes WHERE no_site GROUP BY 1, 2 ORDER BY 1, 3 DESC""")
    mostrar(banco, "3. CNPJ de classe repetido (deveria ser zero)", """
        SELECT cnpj_classe, COUNT(*) AS vezes, string_agg(DISTINCT situacao, ' | ') AS situacoes
        FROM classes GROUP BY 1 HAVING COUNT(*) > 1 ORDER BY 2 DESC LIMIT 10""")
    mostrar(banco, "4. Subclasses nas classes do site", """
        SELECT CASE WHEN subclasses = 0 THEN '0 (classe sem subclasse)' WHEN subclasses = 1 THEN '1'
                    WHEN subclasses <= 3 THEN '2 a 3' ELSE '4 ou mais' END AS subclasses,
               COUNT(*) AS classes FROM classes WHERE no_site GROUP BY 1 ORDER BY 1""")
    mostrar(banco, "5. Os 15 gestores com mais patrimônio nas classes do site (sem contar fundos de cotas)", f"""
        SELECT gestor, COUNT(*) AS classes, {bilhoes} FROM classes WHERE no_site AND NOT fundo_de_cotas
        GROUP BY 1 ORDER BY sum(patrimonio) DESC NULLS LAST LIMIT 15""")

    antigo = so_digitos(coluna(banco, "cad_fi_antigo", "CNPJ_FUNDO"))
    mostrar(banco, "6. Ligação com o cadastro antigo (para juntar as cotas de antes e de depois da RCVM 175)", f"""
        WITH velhos AS (SELECT DISTINCT {antigo} AS cnpj FROM cad_fi_antigo)
        SELECT CASE WHEN cnpj_classe IN (SELECT cnpj FROM velhos) THEN 'CNPJ da classe = CNPJ de um fundo antigo'
                    WHEN cnpj_fundo IN (SELECT cnpj FROM velhos) THEN 'só o CNPJ do fundo = CNPJ de um fundo antigo'
                    WHEN data_inicio >= DATE '2024-01-01' THEN 'sem ligação, classe criada em 2024 ou depois'
                    ELSE 'sem ligação, classe criada antes de 2024' END AS ligacao,
               COUNT(*) AS classes, {bilhoes}
        FROM classes WHERE no_site GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "7. Ano de adaptação à RCVM 175 (classes do site)", """
        SELECT coalesce(year(data_adaptacao)::VARCHAR, 'não informado') AS ano, COUNT(*) AS classes
        FROM classes WHERE no_site GROUP BY 1 ORDER BY 1""")

    print("\nTaxas: baixando as fontes candidatas")
    competencia = lamina_mais_recente(banco)
    conteudo = baixar(URL_EXTRATO)
    if conteudo is None:
        raise SystemExit("Não consegui baixar o extrato de informações.")
    destino = os.path.join(PASTA, "extrato_fi_utf8.csv")
    salvar_utf8(conteudo, destino)
    carregar(banco, "extrato", destino)
    for tabela, rotulo in [("lamina", f"lâmina de {competencia}"), ("extrato", "extrato de informações")]:
        colunas = [x for (x,) in banco.sql(f"SELECT column_name FROM (DESCRIBE {tabela})").fetchall()]
        chaves = [x for x in colunas if "cnpj" in x.lower()]
        taxas = [x for x in colunas if "taxa" in x.lower() or x.lower().startswith("tx_")]
        print(f"\n=== 8. {rotulo}: colunas de CNPJ {chaves}; colunas de taxa {taxas} ===")
        if not chaves:
            continue
        codigos = " UNION ".join(f"SELECT DISTINCT {so_digitos(chr(34) + x + chr(34))} AS cnpj FROM {tabela}"
                                 for x in chaves)
        mostrar(banco, f"9. Cobertura ({rotulo}) nas classes do site, pelo CNPJ da classe ou do fundo", f"""
            WITH doc AS ({codigos})
            SELECT publico_alvo, COUNT(*) AS classes,
                   round(100 * avg((cnpj_classe IN (SELECT cnpj FROM doc))::INT), 1) AS pct_pelo_cnpj_da_classe,
                   round(100 * avg((cnpj_fundo IN (SELECT cnpj FROM doc))::INT), 1) AS pct_pelo_cnpj_do_fundo
            FROM classes WHERE no_site GROUP BY 1 ORDER BY 1""")
        for taxa in taxas[:6]:
            mostrar(banco, f"10. {rotulo}, coluna {taxa}: valores mais comuns", f"""
                SELECT "{taxa}" AS valor, COUNT(*) AS linhas FROM {tabela} GROUP BY 1 ORDER BY 2 DESC LIMIT 8""")
    n = banco.sql("SELECT COUNT(*) FROM classes WHERE no_site").fetchall()[0][0]
    print(f"\n{n} classes no site. Tabelas classes, lamina e extrato salvas em {BANCO}.")
    banco.close()


if __name__ == "__main__":
    main()