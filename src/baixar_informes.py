"""Fase 2, parte 1: baixa o informe diário da CVM (cota, patrimônio, aplicações, resgates e cotistas de cada dia).

1. Baixa um arquivo por mês (inf_diario_fi_AAAAMM.zip), desde o mês inicial até hoje, e grava cada mês num arquivo
   Parquet em data/cvm/informe/, com colunas padronizadas. Parquet é um formato compacto e rápido de ler: um mês
   de informe tem cerca de 60 MB em CSV e poucos MB em Parquet.
2. Meses já baixados não são baixados de novo, menos os dois últimos (a CVM atualiza o mês corrente todo dia e
   ainda corrige o mês anterior) e os gravados por uma versão antiga deste script, sem a coluna tipo (TP_FUNDO_CLASSE),
   que separa a linha do fundo da linha da classe quando os dois têm o mesmo CNPJ.
3. Guarda TODOS os fundos, inclusive os que fecharam (sem viés de sobrevivência); o filtro do site vem depois.
4. Mostra os resumos que decidem a ligação do histórico: a série de cada classe começa antes da adaptação à RCVM 175
   (então o CNPJ continuou o mesmo e o histórico já está ligado) ou começa só na data da classe nova?

O formato mudou com a RCVM 175 (CNPJ_FUNDO virou CNPJ_FUNDO_CLASSE e apareceu ID_SUBCLASSE); o script aceita os dois.
Fonte: Portal de Dados Abertos da CVM (licença ODbL).

Uso (de dentro da pasta raio-x-fundos, depois da Fase 1):
    python -u src/baixar_informes.py            (desde janeiro de 2021)
    python -u src/baixar_informes.py 2019-01    (desde outro mês)
"""
import datetime
import io
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile

import duckdb

from explorar_cadastro import mostrar, salvar_utf8

BANCO = "data/fundos.duckdb"
PASTA = "data/cvm/informe"
URL_BASE = "https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_{mes}.zip"
INICIO_PADRAO = "2021-01"
COLUNAS = {  # nome padronizado: nomes possíveis no arquivo da CVM (o primeiro que existir)
    "tipo": ["TP_FUNDO_CLASSE", "TP_FUNDO"],
    "cnpj": ["CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO"],
    "id_subclasse": ["ID_SUBCLASSE"],
    "data": ["DT_COMPTC"],
    "cota": ["VL_QUOTA"],
    "patrimonio": ["VL_PATRIM_LIQ"],
    "valor_total": ["VL_TOTAL"],
    "captacao": ["CAPTC_DIA"],
    "resgate": ["RESG_DIA"],
    "cotistas": ["NR_COTST"],
}
SITUACAO = """CASE
        WHEN s.cnpj IS NULL THEN 'sem informe'
        WHEN s.primeira < c.data_inicio - 31 THEN 'série começa antes da classe nova: histórico já ligado pelo CNPJ'
        WHEN c.data_adaptacao IS NULL OR abs(c.data_adaptacao - c.data_inicio) <= 31
             THEN 'fundo novo: nasceu já nas regras da RCVM 175'
        ELSE 'adaptado, mas a série só começa na classe nova: histórico pode estar em outro CNPJ'
    END"""
ARQUIVOS = f"read_parquet('{PASTA}/inf_*.parquet', union_by_name=true)"


def meses(inicio):
    ano, mes = map(int, inicio.split("-"))
    hoje = datetime.date.today()
    while (ano, mes) <= (hoje.year, hoje.month):
        yield f"{ano}{mes:02d}"
        ano, mes = (ano + 1, 1) if mes == 12 else (ano, mes + 1)


def baixar(mes):
    """Os bytes do zip do mês, ou None se a CVM ainda não publicou o mês. Tenta 3 vezes se a rede falhar."""
    url = URL_BASE.format(mes=mes)
    for tentativa in range(3):
        try:
            pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(pedido, timeout=300) as resposta:
                return resposta.read()
        except urllib.error.HTTPError as erro:
            if erro.code == 404:
                return None
            ultimo = erro
        except Exception as erro:
            ultimo = erro
        time.sleep(5 * (tentativa + 1))
    raise SystemExit(f"Não consegui baixar {url} depois de 3 tentativas ({ultimo}). Rode de novo: os meses já "
                     "baixados ficam salvos.")


def converter(banco, conteudo, mes):
    """Zip da CVM -> Parquet com as colunas padronizadas. Devolve o número de linhas."""
    with zipfile.ZipFile(io.BytesIO(conteudo)) as pacote:
        nome = next(n for n in pacote.namelist() if n.lower().endswith(".csv"))
        bruto = pacote.read(nome)
    csv = os.path.join(PASTA, f"tmp_{mes}.csv")
    salvar_utf8(bruto, csv)
    banco.execute(f"""CREATE OR REPLACE TEMP TABLE bruto AS SELECT * FROM read_csv('{csv}', sep=';', header=true,
                      all_varchar=true, quote='"', escape='"', strict_mode=false, null_padding=true, parallel=false)""")
    existentes = {c.upper(): c for (c,) in banco.sql("SELECT column_name FROM (DESCRIBE bruto)").fetchall()}
    partes = []
    for padrao, nomes in COLUNAS.items():
        real = next((existentes[n] for n in nomes if n in existentes), None)
        if real is None and padrao in ("cnpj", "data", "cota"):
            raise SystemExit(f"O informe de {mes} não tem a coluna {nomes[0]}. Colunas: {list(existentes.values())}")
        valor = "NULL" if real is None else f'"{real}"'
        if padrao == "cnpj":
            partes.append(f"lpad(regexp_replace({valor}, '[^0-9]', '', 'g'), 14, '0') AS cnpj")
        elif padrao == "tipo":
            partes.append(f"trim({valor}) AS tipo")
        elif padrao == "id_subclasse":
            partes.append(f"coalesce(nullif(trim({valor}), ''), '') AS id_subclasse")
        elif padrao == "data":
            partes.append(f"try_cast({valor} AS DATE) AS data")
        elif padrao == "cotistas":
            partes.append(f"try_cast({valor} AS BIGINT) AS cotistas")
        else:
            partes.append(f"try_cast(replace({valor}, ',', '.') AS DOUBLE) AS {padrao}")
    destino = os.path.join(PASTA, f"inf_{mes}.parquet").replace("\\", "/")
    banco.execute(f"COPY (SELECT {', '.join(partes)} FROM bruto WHERE {valor_ok('cnpj', existentes)}) "
                  f"TO '{destino}' (FORMAT parquet)")
    os.remove(csv)
    return banco.sql(f"SELECT COUNT(*) FROM read_parquet('{destino}')").fetchall()[0][0]


def valor_ok(padrao, existentes):
    real = next(existentes[n] for n in COLUNAS[padrao] if n in existentes)
    return f'coalesce(trim("{real}"), \'\') <> \'\''


def atualizado(banco, arquivo):
    """O Parquet do mês existe e já tem todas as colunas desta versão do script?"""
    if not os.path.exists(arquivo):
        return False
    caminho = arquivo.replace("\\", "/")
    nomes = {n for (n,) in banco.sql(f"SELECT name FROM parquet_schema('{caminho}')").fetchall()}
    return set(COLUNAS) <= nomes


def main():
    inicio = sys.argv[1] if len(sys.argv) > 1 else INICIO_PADRAO
    os.makedirs(PASTA, exist_ok=True)
    lista = list(meses(inicio))
    recentes = set(lista[-2:])
    trabalho = duckdb.connect()
    comeco = time.time()
    for i, mes in enumerate(lista, 1):
        arquivo = os.path.join(PASTA, f"inf_{mes}.parquet")
        if mes not in recentes and atualizado(trabalho, arquivo):
            continue
        conteudo = baixar(mes)
        if conteudo is None:
            print(f"[{i}/{len(lista)}] {mes}: a CVM ainda não publicou este mês.")
            continue
        linhas = converter(trabalho, conteudo, mes)
        print(f"[{i}/{len(lista)}] {mes}: {len(conteudo) / 1e6:.1f} MB baixados, {linhas} linhas "
              f"({(time.time() - comeco) / 60:.1f} min)")
    trabalho.close()

    banco = duckdb.connect(BANCO)
    if "classes" not in {t for (t,) in banco.sql("SELECT table_name FROM information_schema.tables").fetchall()}:
        raise SystemExit("Rode antes: python src/montar_cadastro.py")
    banco.execute(f"""CREATE OR REPLACE TEMP VIEW informe AS SELECT * FROM {ARQUIVOS}""")
    banco.execute("""
        CREATE OR REPLACE TEMP TABLE serie AS
        SELECT cnpj, min(data) AS primeira, max(data) AS ultima, COUNT(DISTINCT data) AS dias,
               COUNT(DISTINCT strftime(data, '%Y-%m')) AS meses, bool_or(id_subclasse <> '') AS tem_subclasse
        FROM informe GROUP BY 1""")

    mostrar(banco, "1. Informe diário por ano", """
        SELECT year(data) AS ano, COUNT(*) AS linhas, COUNT(DISTINCT cnpj) AS cnpjs, COUNT(DISTINCT data) AS dias,
               round(100 * avg((id_subclasse <> '')::INT), 1) AS pct_linhas_de_subclasse
        FROM informe GROUP BY 1 ORDER BY 1""")
    mostrar(banco, "2. Classes do site com informe, e quanto histórico elas têm", """
        SELECT c.publico_alvo, COUNT(*) AS classes,
               round(100 * avg((s.cnpj IS NOT NULL)::INT), 1) AS pct_com_informe,
               round(100 * avg((s.ultima >= (SELECT max(data) FROM informe) - 7)::INT), 1) AS pct_em_dia,
               round(100 * avg((s.meses >= 12)::INT), 1) AS pct_12_meses,
               round(100 * avg((s.meses >= 36)::INT), 1) AS pct_36_meses,
               round(100 * avg((s.meses >= 60)::INT), 1) AS pct_60_meses,
               round(100 * avg(coalesce(s.tem_subclasse, false)::INT), 1) AS pct_com_subclasse_no_informe
        FROM classes AS c LEFT JOIN serie AS s ON s.cnpj = c.cnpj_classe WHERE c.no_site GROUP BY 1 ORDER BY 1""")
    mostrar(banco, "3. A ligação do histórico: a série começa antes da classe nova? (classes do site)", f"""
        SELECT {SITUACAO} AS situacao, COUNT(*) AS classes, round(sum(c.patrimonio) / 1e9, 1) AS pl_bilhoes
        FROM classes AS c LEFT JOIN serie AS s ON s.cnpj = c.cnpj_classe WHERE c.no_site GROUP BY 1 ORDER BY 2 DESC""")
    mostrar(banco, "4. As 10 maiores classes adaptadas cuja série só começa na classe nova (candidatas à ligação)", f"""
        SELECT c.cnpj_classe, left(c.nome_classe, 50) AS classe, c.data_inicio, c.data_adaptacao, s.primeira,
               s.meses, round(c.patrimonio / 1e9, 2) AS pl_bilhoes
        FROM classes AS c JOIN serie AS s ON s.cnpj = c.cnpj_classe
        WHERE c.no_site AND {SITUACAO} LIKE 'adaptado%'
        ORDER BY c.patrimonio DESC NULLS LAST LIMIT 10""")
    mostrar(banco, "5. Qualidade: linhas repetidas, cota zerada e saltos de cota maiores que 30% num dia", """
        WITH d AS (SELECT cnpj, id_subclasse, data, cota,
                          cota / lag(cota) OVER (PARTITION BY cnpj, id_subclasse, tipo ORDER BY data) - 1 AS variacao
                   FROM informe WHERE cota > 0)
        SELECT (SELECT COUNT(*) FROM (SELECT cnpj, id_subclasse, data FROM informe GROUP BY ALL HAVING COUNT(*) > 1))
                   AS linhas_repetidas,
               (SELECT COUNT(*) FROM (SELECT cnpj, id_subclasse, tipo, data FROM informe GROUP BY ALL
                                      HAVING COUNT(*) > 1)) AS repetidas_mesmo_tipo,
               (SELECT COUNT(*) FROM informe WHERE coalesce(cota, 0) <= 0) AS cotas_zeradas_ou_vazias,
               (SELECT COUNT(*) FROM d WHERE abs(variacao) > 0.3) AS saltos_maiores_que_30pct,
               (SELECT COUNT(DISTINCT cnpj) FROM d WHERE abs(variacao) > 0.3) AS cnpjs_com_salto""")
    mostrar(banco, "6. As 5 maiores classes do site: o histórico de cada uma", """
        SELECT left(c.nome_classe, 50) AS classe, s.primeira, s.ultima, s.meses, s.dias,
               round(c.patrimonio / 1e9, 1) AS pl_bilhoes
        FROM classes AS c LEFT JOIN serie AS s ON s.cnpj = c.cnpj_classe
        WHERE c.no_site AND NOT c.fundo_de_cotas ORDER BY c.patrimonio DESC NULLS LAST LIMIT 5""")
    n = banco.sql(f"SELECT COUNT(*), COUNT(DISTINCT cnpj), min(data), max(data) FROM informe").fetchall()[0]
    print(f"\nInforme diário: {n[0]} linhas, {n[1]} CNPJs, de {n[2]} a {n[3]}. Arquivos em {PASTA}.")
    banco.close()


if __name__ == "__main__":
    main()