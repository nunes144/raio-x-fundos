"""Fase 0: explora o cadastro de fundos da CVM para decidir o escopo do projeto.

Baixa os dois cadastros oficiais (dados abertos da CVM, atualizados todo dia):
  - registro_fundo_classe.zip: o formato novo (Resolução CVM 175), com três arquivos:
      registro_fundo.csv (os fundos), registro_classe.csv (as classes de cotas) e registro_subclasse.csv;
  - cad_fi.csv: o formato antigo, dos fundos ainda não adaptados à RCVM 175.
Na RCVM 175, um "fundo" pode ter várias CLASSES de cotas, e cada classe funciona quase como um fundo separado
(carteira, cota e regras próprias). Por isso, a unidade do projeto será a classe.

Mostra quantas classes existem de cada tipo, quantas estão em funcionamento, para quem são vendidas (público em
geral, qualificado ou profissional), se aceitam qualquer investidor (abertas e não exclusivas) e quanto dinheiro
cada grupo tem. Com isso, a Fase 0 decide quais fundos entram no site.

Os arquivos da CVM vêm em Windows-1252 e às vezes com quebras de linha estranhas: o script converte para UTF-8 antes
de ler. Guarda as tabelas cad_fundo, cad_classe, cad_subclasse e cad_fi_antigo em data/fundos.duckdb.
Fonte: Portal de Dados Abertos da CVM (licença ODbL).

Uso (de dentro da pasta raio-x-fundos):
    python src/explorar_cadastro.py
"""
import io
import os
import urllib.request
import zipfile

import duckdb

BANCO = "data/fundos.duckdb"
PASTA = "data/cvm/cad"
URL_NOVO = "https://dados.cvm.gov.br/dados/FI/CAD/DADOS/registro_fundo_classe.zip"
URL_ANTIGO = "https://dados.cvm.gov.br/dados/FI/CAD/DADOS/cad_fi.csv"
TABELAS_NOVO = {"registro_fundo.csv": "cad_fundo", "registro_classe.csv": "cad_classe",
                "registro_subclasse.csv": "cad_subclasse"}


def baixar(url):
    """Bytes do arquivo da CVM; se o download falhar, usa a cópia salva da última vez."""
    copia = os.path.join(PASTA, os.path.basename(url))
    try:
        pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(pedido, timeout=300) as resposta:
            conteudo = resposta.read()
        with open(copia, "wb") as arquivo:
            arquivo.write(conteudo)
        print(f"Baixado: {os.path.basename(url)} ({len(conteudo) / 1e6:.1f} MB)")
    except Exception as erro:
        if not os.path.exists(copia):
            raise SystemExit(f"Não consegui baixar {url} ({erro}) e não há cópia salva.")
        print(f"Não consegui baixar {os.path.basename(url)} ({erro}); usando a cópia salva.")
        with open(copia, "rb") as arquivo:
            conteudo = arquivo.read()
    return conteudo


def salvar_utf8(conteudo, destino):
    """Grava o CSV em UTF-8, com quebras de linha normais (a CVM às vezes usa Windows-1252 e '\\r\\r\\n')."""
    try:
        texto = conteudo.decode("utf-8")
    except UnicodeDecodeError:
        texto = conteudo.decode("cp1252", errors="replace")
    texto = texto.lstrip("\ufeff").replace("\r\r\n", "\n").replace("\r\n", "\n")
    with open(destino, "w", encoding="utf-8", newline="") as arquivo:
        arquivo.write(texto)


def carregar(banco, tabela, caminho):
    banco.execute(f"""CREATE OR REPLACE TABLE {tabela} AS SELECT * FROM read_csv('{caminho}', sep=';', header=true,
                      all_varchar=true, quote='"', escape='"', strict_mode=false, null_padding=true, parallel=false)""")
    n = banco.sql(f"SELECT COUNT(*) FROM {tabela}").fetchall()[0][0]
    colunas = [c for (c,) in banco.sql(f"SELECT column_name FROM (DESCRIBE {tabela})").fetchall()]
    print(f"  {tabela}: {n} linhas; colunas: {', '.join(colunas)}")


def coluna(banco, tabela, *nomes):
    """O nome real da coluna: primeiro procura um dos nomes exatos, depois um nome que contenha o primeiro
    (sem pegar colunas de data). Para com uma mensagem clara se não achar."""
    colunas = [c for (c,) in banco.sql(f"SELECT column_name FROM (DESCRIBE {tabela})").fetchall()]
    for nome in nomes:
        for c in colunas:
            if c.lower() == nome.lower():
                return f'"{c}"'
    for c in colunas:
        if nomes[0].lower() in c.lower() and not c.lower().startswith(("data", "dt_")):
            return f'"{c}"'
    raise SystemExit(f"Não achei em {tabela} a coluna {nomes}. Colunas: {colunas}")


def mostrar(banco, titulo, sql):
    print(f"\n=== {titulo} ===")
    tabela = banco.sql(sql).df()
    print(tabela.to_string(index=False) if not tabela.empty else "  (nada)")


def main():
    os.makedirs(PASTA, exist_ok=True)
    banco = duckdb.connect(BANCO)
    print("Carregando os cadastros da CVM:")
    with zipfile.ZipFile(io.BytesIO(baixar(URL_NOVO))) as pacote:
        for arquivo, tabela in TABELAS_NOVO.items():
            destino = os.path.join(PASTA, arquivo)
            salvar_utf8(pacote.read(arquivo), destino)
            carregar(banco, tabela, destino)
    destino = os.path.join(PASTA, "cad_fi_utf8.csv")
    salvar_utf8(baixar(URL_ANTIGO), destino)
    carregar(banco, "cad_fi_antigo", destino)

    tipo = coluna(banco, "cad_classe", "Tipo_Classe")
    situacao = coluna(banco, "cad_classe", "Situacao")
    classificacao = coluna(banco, "cad_classe", "Classificacao")
    anbima = coluna(banco, "cad_classe", "Classificacao_Anbima", "Classificacao_ANBIMA")
    publico = coluna(banco, "cad_classe", "Publico_Alvo")
    condominio = coluna(banco, "cad_classe", "Forma_Condominio", "Condominio")
    exclusivo = coluna(banco, "cad_classe", "Exclusivo")
    pl = coluna(banco, "cad_classe", "Patrimonio_Liquido")
    valor_pl = f"try_cast(replace({pl}, ',', '.') AS DOUBLE)"
    ativa = f"{situacao} ILIKE '%funcionamento%'"
    fif = f"{tipo} ILIKE '%fif%'"
    banco.execute(f"""CREATE OR REPLACE TEMP VIEW classes AS
        SELECT *, {valor_pl} AS pl_reais, coalesce({ativa}, false) AS ativa, coalesce({fif}, false) AS fif,
               coalesce({condominio} ILIKE 'aberto%', false) AS aberta,
               coalesce({exclusivo} ILIKE 'S%', false) AS exclusiva FROM cad_classe""")
    bilhoes = "round(sum(pl_reais) / 1e9, 1) AS pl_bilhoes"

    mostrar(banco, "1. Classes de cotas por situação", f"""
        SELECT {situacao} AS situacao, COUNT(*) AS classes FROM classes GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "2. Classes em funcionamento por tipo (FIF são os fundos 'comuns'; FII, FIDC, FIP etc. ficam fora)",
            f"""SELECT {tipo} AS tipo, COUNT(*) AS classes, {bilhoes} FROM classes WHERE ativa
                GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "3. FIF em funcionamento por classificação CVM (renda fixa, ações, multimercado, cambial)", f"""
        SELECT {classificacao} AS classificacao, COUNT(*) AS classes, {bilhoes} FROM classes WHERE ativa AND fif
        GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "4. FIF em funcionamento: para quem é vendido e se aceita qualquer investidor", f"""
        SELECT {publico} AS publico_alvo, {condominio} AS condominio, {exclusivo} AS exclusivo,
               COUNT(*) AS classes, {bilhoes}
        FROM classes WHERE ativa AND fif GROUP BY 1, 2, 3 ORDER BY 4 DESC""")
    universo = "ativa AND fif AND aberta AND NOT exclusiva"
    mostrar(banco, "5. Candidatos ao site (FIF em funcionamento, abertos e não exclusivos), por público e classificação",
            f"""SELECT {publico} AS publico_alvo, {classificacao} AS classificacao, COUNT(*) AS classes, {bilhoes}
                FROM classes WHERE {universo} GROUP BY 1, 2 ORDER BY 1, 3 DESC""")
    mostrar(banco, "6. Candidatos ao site por classificação ANBIMA (as 25 mais comuns)", f"""
        SELECT {anbima} AS classificacao_anbima, COUNT(*) AS classes, {bilhoes} FROM classes WHERE {universo}
        GROUP BY 1 ORDER BY 2 DESC LIMIT 25""")
    mostrar(banco, "7. Concentração do dinheiro entre os candidatos (quantas classes somam cada fatia do patrimônio)", f"""
        WITH ordem AS (
            SELECT pl_reais, sum(pl_reais) OVER (ORDER BY pl_reais DESC ROWS UNBOUNDED PRECEDING)
                   / sum(pl_reais) OVER () AS acumulado
            FROM classes WHERE {universo} AND pl_reais > 0)
        SELECT fatia, COUNT(*) FILTER (WHERE acumulado <= fatia) + 1 AS classes_necessarias
        FROM ordem, (VALUES (0.5), (0.8), (0.9), (0.99)) AS f(fatia) GROUP BY fatia ORDER BY fatia""")
    mostrar(banco, "8. Tamanho dos candidatos (patrimônio de cada classe)", f"""
        SELECT CASE WHEN pl_reais IS NULL OR pl_reais <= 0 THEN '0. sem patrimônio informado'
                    WHEN pl_reais < 1e7 THEN '1. até R$ 10 milhões'
                    WHEN pl_reais < 1e8 THEN '2. R$ 10 a 100 milhões'
                    WHEN pl_reais < 1e9 THEN '3. R$ 100 milhões a 1 bilhão'
                    ELSE '4. acima de R$ 1 bilhão' END AS tamanho,
               COUNT(*) AS classes, {bilhoes}
        FROM classes WHERE {universo} GROUP BY 1 ORDER BY 1""")

    sit_antigo = coluna(banco, "cad_fi_antigo", "SIT")
    tipo_antigo = coluna(banco, "cad_fi_antigo", "TP_FUNDO")
    classe_antigo = coluna(banco, "cad_fi_antigo", "CLASSE")
    mostrar(banco, "9. Cadastro antigo (ainda não adaptados à RCVM 175): situação", f"""
        SELECT {sit_antigo} AS situacao, COUNT(*) AS fundos FROM cad_fi_antigo GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "10. Cadastro antigo em funcionamento, por tipo e classe", f"""
        SELECT {tipo_antigo} AS tipo, {classe_antigo} AS classe, COUNT(*) AS fundos FROM cad_fi_antigo
        WHERE {sit_antigo} ILIKE '%funcionamento%' GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20""")
    n_sub = banco.sql("SELECT COUNT(*) FROM cad_subclasse").fetchall()[0][0]
    n_fundos = banco.sql("SELECT COUNT(*) FROM cad_fundo").fetchall()[0][0]
    print(f"\nTotal: {n_fundos} fundos, {banco.sql('SELECT COUNT(*) FROM cad_classe').fetchall()[0][0]} classes "
          f"e {n_sub} subclasses no formato novo. Tabelas salvas em {BANCO}.")
    banco.close()


if __name__ == "__main__":
    main()