"""Fase 3, parte 1: baixa as referências com que cada fundo é comparado: CDI, dólar (PTAX) e Ibovespa.

Fontes oficiais, nesta ordem:
- CDI: Banco Central (SGS), série 12, a taxa de cada dia útil em % ao dia. Nos meses em que a série 12 falhar, a
  série 4389 (o mesmo CDI, em % ao ano, base 252 dias úteis), convertida para % ao dia.
- Dólar: Banco Central (SGS), série 1, a PTAX de venda de cada dia útil, em reais.
- Ibovespa: Banco Central (SGS), série 7; se ela não vier, as estatísticas históricas do índice publicadas pela B3,
  ano a ano. Se nenhuma das duas vier, o script avisa e segue sem o Ibovespa.
O SGS só entrega até 10 anos de uma série diária por consulta; o script pede um ano por vez. A API do Banco Central
às vezes responde "304 Not Modified" sem motivo; o script pede de novo dizendo para não usar cópia guardada e, se o
ano continuar falhando, pede aquele ano mês a mês.

Monta a tabela referencias em data/fundos.duckdb, com uma linha por dia útil: a taxa do CDI do dia, o índice do CDI
acumulado (vale 1 no primeiro dia; o CDI rendido entre duas datas é a divisão dos dois índices), o dólar e o
Ibovespa. Convenção do índice: a taxa do dia d rende do dia d para o dia útil seguinte, então o índice do dia d
acumula as taxas dos dias ANTERIORES a d, do mesmo jeito que a cota de um fundo no dia d.

No fim, confere contra fatos conhecidos: o CDI de 12 meses tem que ficar perto do rendimento dos grandes fundos DI
da Fase 2 (14,1% a 14,3%), o CDI de cada ano tem que bater com o oficial, e em 26/10/2026 o Ibovespa caiu 13,88%.
(Nesse dia o dólar comercial subiu 8,21% no fechamento; a PTAX é a média de quatro consultas ao longo do dia e
comparada com a PTAX do dia útil anterior, então a variação dela pode ser diferente.)

Uso (de dentro da pasta raio-x-fundos, depois da Fase 2):
    python -u src/baixar_referencias.py | Tee-Object saida_fase3a.txt
"""
import base64
import datetime
import json
import os
import time
import urllib.error
import urllib.request

import duckdb
import pandas as pd

from explorar_cadastro import mostrar

BANCO = "data/fundos.duckdb"
PASTA = "data/referencias"
URL_SGS = ("https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados?formato=json"
           "&dataInicial={inicio}&dataFinal={fim}")
URL_B3 = "https://sistemaswebb3-listados.b3.com.br/indexStatisticsProxy/IndexCall/GetPortfolioDay/{parametros}"
PRIMEIRO_ANO = 2020
CABECALHOS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Cache-Control": "no-cache",
              "Pragma": "no-cache"}


def pedir(url):
    """A resposta em JSON, ou None se não houver dados. Tenta 4 vezes; na última, com um marcador no fim do endereço
    para nenhum intermediário devolver uma resposta guardada (o caso do "304 Not Modified")."""
    ultimo = None
    for tentativa in range(4):
        endereco = url if tentativa < 3 else f"{url}{'&' if '?' in url else '?'}_={int(time.time())}"
        try:
            with urllib.request.urlopen(urllib.request.Request(endereco, headers=CABECALHOS), timeout=120) as resposta:
                return json.loads(resposta.read().decode("utf-8"))
        except urllib.error.HTTPError as erro:
            if erro.code in (400, 404):
                return None
            ultimo = erro
        except Exception as erro:
            ultimo = erro
        time.sleep(3 * (tentativa + 1))
    raise RuntimeError(f"falhou 4 vezes ({ultimo})")


def numero(texto):
    """'113.749,42' ou '0.055131' -> float."""
    texto = str(texto).strip()
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    return float(texto)


def consultar(codigo, inicio, fim):
    """Lista de (data, valor) de uma série do SGS entre duas datas; RuntimeError se a API não responder."""
    url = URL_SGS.format(codigo=codigo, inicio=inicio.strftime("%d/%m/%Y"), fim=fim.strftime("%d/%m/%Y"))
    dados = pedir(url) or []
    return [(datetime.datetime.strptime(item["data"], "%d/%m/%Y").date().isoformat(), numero(item["valor"]))
            for item in (dados if isinstance(dados, list) else [])]


def meses_do_ano(ano, hoje):
    for mes in range(1, 13):
        inicio = datetime.date(ano, mes, 1)
        if inicio > hoje:
            break
        proximo = datetime.date(ano + (mes == 12), mes % 12 + 1, 1)
        yield inicio, min(proximo - datetime.timedelta(days=1), hoje)


def sgs(nome, codigo):
    """(pontos, períodos que falharam) de uma série do SGS. Pede um ano por vez; se um ano falhar, pede aquele ano
    mês a mês (endereços diferentes costumam escapar do "304 Not Modified")."""
    hoje = datetime.date.today()
    pontos, falhas, motivo = [], [], None
    for ano in range(PRIMEIRO_ANO, hoje.year + 1):
        try:
            pontos += consultar(codigo, datetime.date(ano, 1, 1), min(datetime.date(ano, 12, 31), hoje))
            continue
        except RuntimeError as erro:
            motivo = erro
        print(f"  {nome} (série {codigo}): o ano {ano} falhou ({motivo}); pedindo mês a mês", flush=True)
        for inicio, fim in meses_do_ano(ano, hoje):
            try:
                pontos += consultar(codigo, inicio, fim)
            except RuntimeError as erro:
                falhas.append((inicio, fim))
                motivo = erro
    if falhas:
        print(f"  {nome} (série {codigo}): ainda faltam {len(falhas)} meses ({motivo})")
    return sorted(set(pontos)), falhas


def ibovespa_b3():
    """Fechamento diário do Ibovespa nas estatísticas históricas da B3: uma consulta por ano, com uma linha por dia
    do mês e uma coluna por mês (rateValue1 a rateValue12)."""
    pontos = []
    for ano in range(PRIMEIRO_ANO, datetime.date.today().year + 1):
        parametros = base64.b64encode(json.dumps(
            {"index": "IBOV", "language": "pt-br", "year": str(ano)}).encode()).decode()
        try:
            dados = pedir(URL_B3.format(parametros=parametros)) or {}
        except RuntimeError as erro:
            print(f"  ibovespa (B3): {ano} falhou ({erro})")
            continue
        for linha in dados.get("results", []) if isinstance(dados, dict) else []:
            for mes in range(1, 13):
                valor = linha.get(f"rateValue{mes}")
                try:
                    data = datetime.date(ano, mes, int(linha["day"]))
                    pontos.append((data.isoformat(), numero(valor)))
                except (TypeError, ValueError, KeyError):
                    continue
    return sorted(pontos)


def guardar(nome, pontos, fonte):
    """Salva a série numa cópia local; se veio vazia, usa a cópia da última vez."""
    copia = os.path.join(PASTA, f"{nome}.json")
    if pontos:
        with open(copia, "w", encoding="utf-8") as arquivo:
            json.dump({"fonte": fonte, "pontos": pontos}, arquivo)
        print(f"  {nome}: {len(pontos)} dias, de {pontos[0][0]} a {pontos[-1][0]} (fonte: {fonte})")
        return pontos
    if os.path.exists(copia):
        with open(copia, encoding="utf-8") as arquivo:
            salvo = json.load(arquivo)
        if isinstance(salvo, list):  # cópia gravada pela primeira versão deste script
            salvo = {"fonte": "cópia antiga", "pontos": salvo}
        print(f"  {nome}: usando a cópia salva, {len(salvo['pontos'])} dias (fonte: {salvo['fonte']})")
        return [tuple(p) for p in salvo["pontos"]]
    print(f"  {nome}: SEM DADOS. O site segue sem essa referência até acharmos outra fonte.")
    return []


def baixar_todas():
    print("Baixando as referências:", flush=True)
    cdi, falhas = sgs("cdi", 12)
    fonte_cdi = "Banco Central, SGS 12"
    if falhas:
        print("  cdi: completando os meses que faltam com a série 4389 (o mesmo CDI ao ano, base 252)")
        reserva = []
        for inicio, fim in falhas:
            try:
                reserva += [(d, 100 * ((1 + v / 100) ** (1 / 252) - 1)) for d, v in consultar(4389, inicio, fim)]
            except RuntimeError as erro:
                print(f"  cdi (série 4389): {inicio:%m/%Y} também falhou ({erro})")
        if reserva:
            cdi = sorted(set(cdi) | set(reserva))
            fonte_cdi += f" (+ SGS 4389 em {len(reserva)} dias)"
    series = {"cdi": guardar("cdi", cdi, fonte_cdi),
              "dolar": guardar("dolar", sgs("dolar", 1)[0], "Banco Central, SGS 1 (PTAX venda)")}
    ibov, fonte_ibov = sgs("ibovespa", 7)[0], "Banco Central, SGS 7"
    if not ibov:
        print("  ibovespa: a série 7 do SGS não veio; tentando as estatísticas históricas da B3")
        ibov, fonte_ibov = ibovespa_b3(), "B3, estatísticas históricas do índice"
    series["ibovespa"] = guardar("ibovespa", ibov, fonte_ibov)
    return series


def main():
    os.makedirs(PASTA, exist_ok=True)
    linhas = [(nome, data, valor) for nome, pontos in baixar_todas().items() for data, valor in pontos]
    if not any(nome == "cdi" for nome, _, _ in linhas):
        raise SystemExit("Sem o CDI não dá para seguir. Rode de novo mais tarde.")
    bruto = pd.DataFrame(linhas, columns=["serie", "data", "valor"])
    bruto["data"] = pd.to_datetime(bruto["data"]).dt.date

    banco = duckdb.connect(BANCO)
    banco.register("bruto_df", bruto)
    banco.execute("CREATE OR REPLACE TEMP TABLE bruto AS SELECT * FROM bruto_df")
    banco.execute("""
        CREATE OR REPLACE TABLE referencias AS
        WITH dias AS (SELECT DISTINCT data FROM bruto),
             s AS (SELECT data, max(CASE WHEN serie = 'cdi' THEN valor END) / 100 AS cdi_dia,
                          max(CASE WHEN serie = 'dolar' THEN valor END) AS dolar,
                          max(CASE WHEN serie = 'ibovespa' THEN valor END) AS ibovespa
                   FROM bruto GROUP BY 1)
        SELECT d.data, s.cdi_dia,
               exp(coalesce(sum(ln(1 + s.cdi_dia)) OVER (ORDER BY d.data ROWS BETWEEN UNBOUNDED PRECEDING
                                                                         AND 1 PRECEDING), 0)) AS cdi_indice,
               s.dolar, s.ibovespa
        FROM dias AS d JOIN s USING (data) ORDER BY d.data""")

    mostrar(banco, "0. Meses de 2026 em diante sem nenhum dia de CDI (tem que dar nada)", """
        WITH m AS (SELECT DISTINCT date_trunc('month', data) AS mes FROM referencias WHERE data >= DATE '2026-01-01')
        SELECT strftime(m.mes, '%m/%Y') AS mes FROM m
        WHERE NOT EXISTS (SELECT 1 FROM referencias AS r WHERE date_trunc('month', r.data) = m.mes
                          AND r.cdi_dia IS NOT NULL)""")
    mostrar(banco, "1. As séries baixadas", """
        SELECT 'CDI' AS serie, COUNT(cdi_dia) AS dias, min(CASE WHEN cdi_dia IS NOT NULL THEN data END) AS primeiro,
               max(CASE WHEN cdi_dia IS NOT NULL THEN data END) AS ultimo FROM referencias
        UNION ALL SELECT 'Dólar (PTAX)', COUNT(dolar), min(CASE WHEN dolar IS NOT NULL THEN data END),
               max(CASE WHEN dolar IS NOT NULL THEN data END) FROM referencias
        UNION ALL SELECT 'Ibovespa', COUNT(ibovespa), min(CASE WHEN ibovespa IS NOT NULL THEN data END),
               max(CASE WHEN ibovespa IS NOT NULL THEN data END) FROM referencias""")
    mostrar(banco, "2. CDI acumulado em cada ano", """
        SELECT year(data) AS ano, COUNT(cdi_dia) AS dias_uteis,
               round(100 * (exp(sum(ln(1 + cdi_dia))) - 1), 2) AS cdi_no_ano_pct
        FROM referencias WHERE cdi_dia IS NOT NULL GROUP BY 1 ORDER BY 1""")
    mostrar(banco, "3. Conferência: CDI de 19/12/2025 a 21/12/2026 (os grandes fundos DI renderam de 14,1% a 14,3%)", """
        SELECT round(100 * (max(CASE WHEN data = DATE '2026-12-21' THEN cdi_indice END)
                            / max(CASE WHEN data = DATE '2025-12-19' THEN cdi_indice END) - 1), 2) AS cdi_pct
        FROM referencias""")
    mostrar(banco, "4. Conferência: 26/10/2026 (fato: Ibovespa -13,88%; o dólar comercial subiu 8,21%, a PTAX pode diferir)", """
        WITH v AS (SELECT data, ibovespa / lag(ibovespa) OVER (ORDER BY data) - 1 AS ibov,
                          dolar / lag(dolar) OVER (ORDER BY data) - 1 AS dol
                   FROM referencias WHERE ibovespa IS NOT NULL OR dolar IS NOT NULL)
        SELECT data, round(100 * ibov, 2) AS ibovespa_pct, round(100 * dol, 2) AS dolar_ptax_pct
        FROM v WHERE data = DATE '2026-10-26'""")
    tabelas = {t for (t,) in banco.sql("SELECT table_name FROM information_schema.tables").fetchall()}
    if "cotas" in tabelas:
        mostrar(banco, "5. Conferência: dias com cota de fundo mas sem CDI (devem ser poucos, de fora dos dias úteis)", """
            WITH d AS (SELECT data, COUNT(*) AS classes FROM cotas GROUP BY 1)
            SELECT COUNT(*) AS dias, sum(classes) AS linhas_de_cota, min(d.data) AS primeiro, max(d.data) AS ultimo
            FROM d LEFT JOIN referencias AS r USING (data)
            WHERE r.cdi_dia IS NULL AND d.data BETWEEN (SELECT min(data) FROM referencias WHERE cdi_dia IS NOT NULL)
                                                   AND (SELECT max(data) FROM referencias WHERE cdi_dia IS NOT NULL)""")
    print("\nTabela referencias salva em data/fundos.duckdb. Fontes: Banco Central do Brasil (SGS) e B3.")
    banco.close()


if __name__ == "__main__":
    main()