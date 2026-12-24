"""Fase 7, parte 2 (investigação): dá para ter os regulamentos dos fundos do site?

A busca nos regulamentos ("este fundo pode investir no exterior?", "pode alavancar?") precisa do texto de cada
regulamento. Os regulamentos não vêm em nenhum CSV, mas a CVM publica, nos dados abertos (licença ODbL), a lista dos
documentos eventuais de cada fundo, com o link para baixar cada arquivo: conjunto "Fundos de Investimento:
Documentos: Eventuais, DFs e Demonstrativos Trimestrais" (eventual_fi_AAAA.csv, colunas CNPJ_FUNDO_CLASSE, TP_DOC,
DT_COMPTC, DT_RECEB, ID_DOC, LINK_ARQ, NM_ARQ...). Este script responde, antes de qualquer código definitivo:

1. Quais tipos de documento existem e como o regulamento aparece em TP_DOC.
2. Quantas classes do site têm regulamento na lista, e de quando é o mais recente (cobertura).
3. Para onde apontam os links (domínio) e de que tipo são os arquivos (extensão de NM_ARQ).
4. Um teste pequeno e educado: baixa os regulamentos mais recentes de 5 fundos grandes (uma pausa de 2 segundos
   entre um e outro), e mede se o texto sai do PDF (páginas, caracteres por página; zero = PDF escaneado, que
   precisaria de OCR).

Só lê, mostra e guarda os 5 arquivos de teste em data/cvm/regulamentos/teste/. Não muda o banco nem o site.

Uso (de dentro da pasta raio-x-fundos; precisa da biblioteca pypdf: pip install pypdf):
    python -u src/investigar_regulamentos.py | Tee-Object saida_regulamentos.txt
"""
import datetime
import io
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

import duckdb

from explorar_cadastro import mostrar, salvar_utf8

BANCO = "data/fundos.duckdb"
PASTA = "data/cvm/eventual"
TESTE = "data/cvm/regulamentos/teste"
URL = "https://dados.cvm.gov.br/dados/FI/DOC/EVENTUAL/DADOS/eventual_fi_{ano}.csv"
ANOS = range(2021, datetime.date.today().year + 1)
CABECALHO = {"User-Agent": "raio-x-fundos (projeto de estudante, sem fins comerciais; github.com/nunes144)"}
COMECO = time.time()


def etapa(texto):
    print(f"\n[{(time.time() - COMECO) / 60:.1f} min] {texto}...", flush=True)


def baixar_csv(ano):
    """O CSV do ano, em UTF-8; refaz sempre o ano atual e o anterior (a CVM atualiza toda semana)."""
    destino = os.path.join(PASTA, f"eventual_fi_{ano}.csv")
    if os.path.exists(destino) and ano < datetime.date.today().year - 1:
        return destino
    try:
        with urllib.request.urlopen(urllib.request.Request(URL.format(ano=ano), headers=CABECALHO),
                                    timeout=300) as resposta:
            conteudo = resposta.read()
        salvar_utf8(conteudo, destino)
        print(f"  Baixado: eventual_fi_{ano}.csv ({len(conteudo) / 1e6:.1f} MB)", flush=True)
    except Exception as erro:
        if not os.path.exists(destino):
            print(f"  Não consegui baixar eventual_fi_{ano}.csv ({erro}); ano ignorado.")
            return None
        print(f"  Não consegui baixar eventual_fi_{ano}.csv ({erro}); usando a cópia salva.")
    return destino


def testar_pdf(conteudo):
    """Páginas e caracteres de texto por página (0 = provavelmente escaneado)."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return "pypdf não instalado (pip install pypdf)"
    try:
        leitor = PdfReader(io.BytesIO(conteudo))
        paginas = len(leitor.pages)
        amostra = [leitor.pages[i].extract_text() or "" for i in range(min(paginas, 5))]
        media = sum(len(t) for t in amostra) / max(len(amostra), 1)
        inicio = " ".join(amostra[0].split())[:160] if amostra else ""
        return f"{paginas} páginas; {media:.0f} caracteres por página nas 5 primeiras; começo: \"{inicio}\""
    except Exception as erro:
        return f"não consegui ler como PDF ({erro.__class__.__name__}: {erro})"


def main():
    os.makedirs(PASTA, exist_ok=True)
    os.makedirs(TESTE, exist_ok=True)
    banco = duckdb.connect(BANCO, read_only=True)

    etapa("Baixando a lista de documentos eventuais da CVM (um CSV por ano)")
    arquivos = [c.replace("\\", "/") for c in (baixar_csv(a) for a in ANOS) if c]
    if not arquivos:
        raise SystemExit("Nenhum CSV de documentos eventuais disponível.")
    lista = ", ".join(f"'{c}'" for c in arquivos)
    banco.execute(f"""
        CREATE TEMP TABLE eventual AS
        SELECT regexp_replace(CNPJ_FUNDO_CLASSE, '[^0-9]', '', 'g') AS cnpj, TP_DOC AS tipo,
               try_cast(DT_COMPTC AS DATE) AS data_ref, try_cast(DT_RECEB AS DATE) AS recebido,
               ID_DOC AS id_doc, LINK_ARQ AS link, NM_ARQ AS arquivo, DENOM_SOCIAL AS nome,
               TP_FUNDO_CLASSE AS tipo_fundo
        FROM read_csv([{lista}], sep=';', header=true, all_varchar=true, quote='"', escape='"', strict_mode=false,
                      null_padding=true, parallel=false, union_by_name=true)""")
    total = banco.sql("SELECT COUNT(*) FROM eventual").fetchall()[0][0]
    print(f"  {total:,} documentos na lista.".replace(",", "."))

    etapa("Resumos")
    mostrar(banco, "1. Tipos de documento (TP_DOC)", """
        SELECT tipo, COUNT(*) AS documentos, COUNT(DISTINCT cnpj) AS cnpjs, max(recebido) AS ultimo_recebido
        FROM eventual GROUP BY 1 ORDER BY 2 DESC""")
    banco.execute("""
        CREATE TEMP TABLE regulamentos AS
        SELECT * FROM eventual WHERE tipo ILIKE '%regul%'
        QUALIFY row_number() OVER (PARTITION BY cnpj ORDER BY recebido DESC NULLS LAST, data_ref DESC NULLS LAST,
                                                         id_doc DESC) = 1""")
    mostrar(banco, "2. Classes do site com regulamento na lista (o mais recente de cada uma)", """
        SELECT COUNT(*) AS classes_no_site, COUNT(r.cnpj) AS com_regulamento,
               round(100 * COUNT(r.cnpj) / COUNT(*), 1) AS pct_com_regulamento,
               round(100 * sum(CASE WHEN r.cnpj IS NOT NULL THEN k.patrimonio END) / sum(k.patrimonio), 1)
                   AS pct_do_patrimonio,
               COUNT(*) FILTER (r.recebido >= DATE '2025-01-01') AS regulamento_de_2025_para_ca
        FROM classes AS k LEFT JOIN regulamentos AS r ON r.cnpj = k.cnpj_classe WHERE k.no_site""")
    mostrar(banco, "3. Ano do regulamento mais recente das classes do site", """
        SELECT year(r.recebido) AS ano, COUNT(*) AS classes
        FROM classes AS k JOIN regulamentos AS r ON r.cnpj = k.cnpj_classe WHERE k.no_site GROUP BY 1 ORDER BY 1""")
    mostrar(banco, "4. Para onde apontam os links e de que tipo são os arquivos", """
        SELECT regexp_extract(link, 'https?://([^/]+)', 1) AS dominio,
               lower(regexp_extract(arquivo, '\\.([A-Za-z0-9]+)$', 1)) AS extensao, COUNT(*) AS regulamentos
        FROM regulamentos GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10""")
    mostrar(banco, "5. Maiores classes do site SEM regulamento na lista", """
        SELECT left(k.nome_classe, 60) AS nome, k.cnpj_classe, round(k.patrimonio / 1e9, 1) AS pl_bilhoes
        FROM classes AS k LEFT JOIN regulamentos AS r ON r.cnpj = k.cnpj_classe
        WHERE k.no_site AND r.cnpj IS NULL ORDER BY k.patrimonio DESC NULLS LAST LIMIT 10""")

    etapa("Teste: baixando o regulamento mais recente de 5 fundos grandes (2 segundos entre um e outro)")
    amostra = banco.sql("""
        SELECT r.cnpj, left(k.nome_classe, 55) AS nome, r.link, r.arquivo, r.recebido
        FROM classes AS k JOIN regulamentos AS r ON r.cnpj = k.cnpj_classe
        WHERE k.no_site AND r.link IS NOT NULL ORDER BY k.patrimonio DESC NULLS LAST LIMIT 5""").fetchall()
    for cnpj, nome, link, arquivo, recebido in amostra:
        print(f"\n  {nome} ({cnpj}), regulamento recebido em {recebido}")
        print(f"    link: {link}")
        try:
            with urllib.request.urlopen(urllib.request.Request(link, headers=CABECALHO), timeout=120) as resposta:
                conteudo = resposta.read()
                tipo = resposta.headers.get("Content-Type", "?")
            extensao = os.path.splitext(arquivo or "")[1] or ".bin"
            with open(os.path.join(TESTE, f"{cnpj}{extensao}"), "wb") as saida:
                saida.write(conteudo)
            print(f"    baixado: {len(conteudo) / 1e3:.0f} KB, Content-Type {tipo}, começa com {conteudo[:8]!r}")
            if conteudo[:4] == b"%PDF":
                print(f"    {testar_pdf(conteudo)}")
            else:
                print("    não é PDF: precisa ver o formato (pode ser ZIP, HTML ou página de login)")
        except (urllib.error.URLError, TimeoutError, OSError) as erro:
            print(f"    não consegui baixar: {erro}")
        time.sleep(2)

    print(f"\nPronto em {(time.time() - COMECO) / 60:.1f} min. Arquivos de teste em {TESTE}.")
    banco.close()


if __name__ == "__main__":
    main()