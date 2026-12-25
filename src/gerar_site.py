"""Fase 5: gera os dados do site (arquivos JSON) a partir das tabelas do banco.

O site é estático: páginas HTML e JavaScript em site/, que leem arquivos JSON em site/dados/. Não tem servidor nem
banco de dados no ar; por isso pode ficar de graça no GitHub Pages. Este script escreve:
- site/dados/geral.json: data de referência, referências (CDI, Ibovespa, dólar) em cada janela, avisos e fonte;
- site/dados/indice.json: a lista de todas as classes do site, para a busca (nome, CNPJ, gestor, tipo, patrimônio
  e retorno em 12 meses);
- site/dados/fundos/<cnpj>.json: a página de cada classe: cadastro, custos, métricas nas três janelas, posição no
  grupo, consistência, avisos e a série semanal da cota, do CDI e da referência (base 100), para o gráfico.

Os avisos de cada classe saem dos dados, sem opinião: patrimônio abaixo de R$ 10 milhões, menos de 12 meses de
histórico, informe atrasado, salto de cota suspeito, taxa de administração não informada separadamente, e fundo
espelho (95% ou mais do patrimônio num único outro fundo, pela carteira da CVM; tabela espelhos). A página do fundo
principal lista os espelhos dele que estão no site. Fundo principal que recebe 90% ou mais do dinheiro de outros fundos
(tabela cda_cotas) ganha um aviso: quem investe de fato entra por um desses fundos, e a aplicação mínima, as taxas e
os prazos que valem são os do fundo por onde se entra. Fundo de ações marcado como parecido com o Ibovespa (tabela
parecido_indice, de calcular_parecido_indice.py) ganha um aviso só com números: o quanto andou junto com o índice, a
taxa que cobra e a taxa mediana dos fundos de índice do site. Cada página leva também, do seu grupo CVM, os números
do viés de sobrevivência (tabela sobrevivencia, de calcular_sobrevivencia.py): quantos fundos fecharam no caminho em
cada janela e como iam antes de fechar, para a página avisar ao lado da comparação com o grupo.

site/dados/ não vai para o GitHub (fica no .gitignore): ele é gerado de novo a cada atualização. Na Fase 6, o
GitHub Actions gera e publica tudo sozinho.

Uso (de dentro da pasta raio-x-fundos, depois de calcular_metricas.py):
    python -u src/gerar_site.py
    python -m http.server 8000 --directory site      (e abra http://localhost:8000 no navegador)
"""
import decimal
import json
import math
import os
import shutil
import time

import duckdb

BANCO = "data/fundos.duckdb"
DESTINO = "site/dados"
TEMPORARIOS = "data/tmp_duckdb"
PL_MINIMO = 10e6
FRACAO_PRINCIPAL = 0.9   # a partir de quanto do patrimônio vindo de outros fundos o fundo é tratado como principal
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro"]
COMECO = time.time()


def limpo(valor):
    """Valor pronto para JSON: NaN e vazios viram null, datas viram texto, números ficam com 6 casas."""
    if valor is None:
        return None
    if isinstance(valor, decimal.Decimal):
        valor = float(valor)
    if isinstance(valor, float):
        return None if math.isnan(valor) or math.isinf(valor) else round(valor, 6)
    if hasattr(valor, "isoformat"):
        return valor.isoformat()[:10]
    return valor


def linhas(banco, sql):
    resultado = banco.execute(sql)
    nomes = [c[0] for c in resultado.description]
    return [{n: limpo(v) for n, v in zip(nomes, linha)} for linha in resultado.fetchall()]


def escrever(caminho, dados):
    with open(caminho, "w", encoding="utf-8") as arquivo:
        json.dump(dados, arquivo, ensure_ascii=False, separators=(",", ":"))


def numero(valor, casas=1):
    """Número em português, sem zeros sobrando no fim: 2.0 -> "2", 1.75 -> "1,75", 3.14 -> "3,1" (casas=1)."""
    texto = f"{valor:.{casas}f}"
    return (texto.rstrip("0").rstrip(".") if "." in texto else texto).replace(".", ",")


def avisos_da_classe(c, tem_12m, espelho_de, de_fundos, parecido, taxa_indexados):
    avisos = []
    if parecido:
        texto = (f"Nos últimos 12 meses, semana a semana, este fundo andou muito parecido com o Ibovespa: "
                 f"{round(100 * parecido['r2'])}% do sobe e desce dele acompanhou o índice, e a distância para o "
                 f"índice foi de {numero(100 * parecido['distancia_indice'])}% ao ano. A taxa de administração é de "
                 f"{numero(c['taxa_adm'], 2)}% ao ano")
        if taxa_indexados is not None:
            texto += f"; os fundos de índice do Ibovespa no site cobram, na mediana, {numero(taxa_indexados, 2)}%"
        avisos.append(texto + ".")
    if de_fundos:
        mes = MESES[int(de_fundos["data"][5:7]) - 1] + " de " + de_fundos["data"][:4]
        quanto = ("Praticamente todo o dinheiro" if de_fundos["fracao"] >= 0.98
                  else f"Cerca de {round(100 * de_fundos['fracao'])}% do dinheiro")
        cotistas = "1 fundo é cotista" if de_fundos["fundos"] == 1 else f"{de_fundos['fundos']} fundos são cotistas"
        avisos.append(f"{quanto} deste fundo vem de outros fundos "
                      f"({cotistas} dele, pela carteira de {mes} na CVM). Na prática, "
                      "quem investe entra por um desses fundos: a aplicação mínima, as taxas e os prazos que valem "
                      "são os do fundo por onde se entra, e não os desta página.")
    if c["patrimonio"] is not None and c["patrimonio"] < PL_MINIMO:
        avisos.append("Patrimônio abaixo de R$ 10 milhões: números de fundos pequenos mudam muito com poucas "
                      "aplicações e resgates, e por isso ele não entra nas comparações com o grupo.")
    if not tem_12m:
        avisos.append("Menos de 12 meses de histórico: ainda não há números suficientes para comparar.")
    if c["informe_atrasado"]:
        avisos.append(f"O último informe à CVM é de {c['ultima_cota']}: os números podem estar desatualizados.")
    if c["saltos_suspeitos"]:
        avisos.append("A cota teve variação de mais de 30% em um dia sem que o mercado tenha se movido junto. "
                      "Pode ser um evento real do fundo ou um erro de informação; confira com o administrador.")
    if c["taxa_adm_nao_separada"]:
        avisos.append("A taxa de administração não foi informada separadamente: desde a Resolução CVM 175 ela pode "
                      "estar dividida entre administração, gestão e distribuição. O retorno mostrado já desconta "
                      "todas as taxas.")
    if not espelho_de and c["fundo_de_cotas"]:  # o espelho já tem um quadro próprio na página, com o link
        avisos.append("É um fundo de cotas: investe em outros fundos, e o retorno inclui as taxas de todos eles.")
    return avisos


def main():
    os.makedirs(TEMPORARIOS, exist_ok=True)
    banco = duckdb.connect(BANCO, read_only=True)
    banco.execute(f"SET memory_limit = '3GB'; SET threads = 4; SET temp_directory = '{TEMPORARIOS}'")
    tabelas = {t for (t,) in banco.sql("SELECT table_name FROM information_schema.tables").fetchall()}
    if not {"classes", "cotas", "referencias", "metricas", "metricas_classe", "cotas_resumo"} <= tabelas:
        raise SystemExit("Rode antes as Fases 1 a 3 (até calcular_metricas.py).")
    if os.path.exists(DESTINO):
        shutil.rmtree(DESTINO)
    os.makedirs(os.path.join(DESTINO, "fundos"))

    print("Lendo classes, métricas e séries...", flush=True)
    data_ref = banco.sql("SELECT max(fim) FROM metricas").fetchall()[0][0]
    classes = linhas(banco, f"""
        SELECT k.cnpj_classe AS cnpj, k.nome_classe AS nome, k.nome_fundo, k.gestor, k.administrador,
               k.classificacao, k.anbima, k.publico_alvo AS publico, k.fundo_de_cotas, k.data_inicio,
               k.taxa_adm, coalesce(k.taxa_adm_nao_separada, false) AS taxa_adm_nao_separada,
               k.tem_taxa_performance, k.taxa_performance, k.indice_performance, k.aplicacao_minima,
               k.dias_cotizacao_resgate, k.dias_pagamento_resgate, k.tem_taxa_saida,
               coalesce(mc.patrimonio, k.patrimonio) AS patrimonio, mc.cotistas, mc.cotistas_12m_atras,
               mc.captacao_liquida_12m, mc.consistencia_pct, mc.janelas_consistencia,
               coalesce(mc.referencia, CASE k.classificacao WHEN 'Ações' THEN 'Ibovespa'
                        WHEN 'Cambial' THEN 'Dólar (PTAX)' ELSE 'CDI' END) AS referencia,
               r.primeira AS primeira_cota, r.ultima AS ultima_cota, coalesce(r.saltos_suspeitos, 0) AS saltos_suspeitos,
               coalesce(r.ultima < DATE '{data_ref}' - 7, true) AS informe_atrasado
        FROM classes AS k LEFT JOIN metricas_classe AS mc ON mc.cnpj = k.cnpj_classe
        LEFT JOIN cotas_resumo AS r ON r.cnpj = k.cnpj_classe
        WHERE k.no_site ORDER BY coalesce(mc.patrimonio, k.patrimonio) DESC NULLS LAST""")
    metricas = {}
    for m in linhas(banco, """
            SELECT cnpj, janela_meses AS meses, inicio, fim, retorno, retorno_anual, cdi, pct_cdi,
                   retorno_referencia, diferenca_referencia, volatilidade, pior_queda, grupo, tamanho_grupo,
                   percentil_retorno, percentil_volatilidade, percentil_pior_queda
            FROM metricas ORDER BY cnpj, janela_meses"""):
        metricas.setdefault(m.pop("cnpj"), []).append(m)

    espelho_de, espelhos_deste = {}, {}
    if "espelhos" in tabelas:
        for e in linhas(banco, """
                SELECT e.cnpj, e.cnpj_investido AS principal, e.fracao_do_pl AS fracao,
                       coalesce(p.nome_classe, e.nome_investido, 'outro fundo') AS nome,
                       coalesce(p.no_site, false) AS principal_no_site, k.nome_classe AS nome_espelho, k.patrimonio
                FROM espelhos AS e JOIN classes AS k ON k.cnpj_classe = e.cnpj AND k.no_site
                LEFT JOIN classes AS p ON p.cnpj_classe = e.cnpj_investido
                ORDER BY k.patrimonio DESC NULLS LAST"""):
            espelho_de[e["cnpj"]] = {"cnpj": e["principal"], "nome": e["nome"], "fracao": e["fracao"],
                                     "no_site": e["principal_no_site"]}
            espelhos_deste.setdefault(e["principal"], []).append({"cnpj": e["cnpj"], "nome": e["nome_espelho"]})
    else:
        print("  Aviso: sem a tabela espelhos (rode baixar_carteiras.py); as páginas saem sem os fundos ligados.")

    # Quanto do patrimônio de cada fundo vem de outros fundos (pela carteira mais recente da CVM)
    vindo_de_fundos = {}
    if "cda_cotas" in tabelas:
        for v in linhas(banco, """
                SELECT cnpj_investido AS cnpj, COUNT(DISTINCT cnpj) AS fundos, sum(valor) AS valor, max(data) AS data
                FROM cda_cotas WHERE valor > 0 GROUP BY 1"""):
            vindo_de_fundos[v["cnpj"]] = v
    principais = 0

    # Parecença com o Ibovespa (fundos de ações), de calcular_parecido_indice.py
    parecenca, taxa_indexados = {}, None
    if "parecido_indice" in tabelas:
        for p in linhas(banco, """
                SELECT cnpj, janela_meses AS meses, semanas, r2, beta, distancia_indice, parecido
                FROM parecido_indice WHERE semanas >= 40 ORDER BY cnpj, janela_meses"""):
            parecenca.setdefault(p.pop("cnpj"), []).append(p)
        taxa_indexados, quantos = banco.sql("""
            SELECT median(p.taxa_adm), COUNT(*) FROM parecido_indice AS p JOIN classes AS k ON k.cnpj_classe = p.cnpj
            WHERE p.janela_meses = 12 AND p.fundo_de_indice AND p.taxa_adm > 0 AND k.no_site
              AND p.distancia_indice <= 0.02""").fetchall()[0]   # só os que copiam o Ibovespa (não outro índice)
        taxa_indexados = float(taxa_indexados) if quantos >= 3 else None
    else:
        print("  Aviso: sem a tabela parecido_indice (rode calcular_parecido_indice.py); as páginas saem sem ela.")

    # Viés de sobrevivência por grupo CVM e janela, de calcular_sobrevivencia.py
    sobrevivencia = {}
    if "sobrevivencia" in tabelas:
        for linha in linhas(banco, """
                SELECT grupo, janela_meses AS meses, existiam_no_comeco AS existiam, fecharam, fracao_fecharam,
                       percentil_mediano_fechadas, fracao_fechadas_abaixo_do_meio
                FROM sobrevivencia ORDER BY grupo, janela_meses"""):
            sobrevivencia.setdefault(linha.pop("grupo"), []).append(linha)
    else:
        print("  Aviso: sem a tabela sobrevivencia (rode calcular_sobrevivencia.py); as páginas saem sem ela.")

    print("Montando as séries semanais (base 100)...", flush=True)
    banco.execute(f"""
        CREATE TEMP TABLE semanal AS
        WITH s AS (
            SELECT c.cnpj, max(c.data) AS data, arg_max(c.cota, c.data) AS cota
            FROM cotas AS c JOIN classes AS k ON k.cnpj_classe = c.cnpj
            WHERE k.no_site AND c.data > DATE '{data_ref}' - INTERVAL 60 MONTH AND c.data <= DATE '{data_ref}'
            GROUP BY c.cnpj, date_trunc('week', c.data)),
             r AS (SELECT data, cdi_indice, last_value(ibovespa IGNORE NULLS) OVER (ORDER BY data) AS ibovespa,
                          last_value(dolar IGNORE NULLS) OVER (ORDER BY data) AS dolar FROM referencias)
        SELECT s.cnpj, s.data, s.cota, r.cdi_indice, r.ibovespa, r.dolar
        FROM s ASOF JOIN r ON r.data <= s.data""")
    series = {}
    for cnpj, data, cota, cdi, ibov, dolar in banco.sql(
            "SELECT * FROM semanal ORDER BY cnpj, data").fetchall():
        series.setdefault(cnpj, []).append((data.isoformat(), cota, cdi, ibov, dolar))

    geral = {
        "data_referencia": limpo(data_ref),
        "gerado_em": time.strftime("%Y-%m-%d %H:%M"),
        "referencias": linhas(banco, """
            SELECT janela_meses AS meses, median(cdi) AS cdi,
                   median(CASE WHEN referencia = 'Ibovespa' THEN retorno_referencia END) AS ibovespa,
                   median(CASE WHEN referencia = 'Dólar (PTAX)' THEN retorno_referencia END) AS dolar
            FROM metricas GROUP BY 1 ORDER BY 1"""),
        "avisos": ["Rentabilidade passada não é garantia de rentabilidade futura.",
                   "Análise informativa, não recomendação de investimento."],
        "fonte": "Dados: Portal de Dados Abertos da CVM (licença ODbL), Banco Central do Brasil (CDI e dólar PTAX) "
                 "e B3 (Ibovespa). Cálculos do projeto Raio-X dos Fundos.",
        "classes": len(classes),
    }
    escrever(os.path.join(DESTINO, "geral.json"), geral)

    print(f"Escrevendo {len(classes)} páginas de fundos...", flush=True)
    indice = []
    for c in classes:
        janelas = metricas.get(c["cnpj"], [])
        doze = next((j for j in janelas if j["meses"] == 12), None)
        chave_ref = {"Ibovespa": 3, "Dólar (PTAX)": 4}.get(c["referencia"])
        pontos = series.get(c["cnpj"], [])
        grafico = None
        if len(pontos) >= 4:
            base = pontos[0]
            grafico = {"datas": [p[0] for p in pontos],
                       "fundo": [round(100 * p[1] / base[1], 3) for p in pontos],
                       "cdi": [round(100 * p[2] / base[2], 3) for p in pontos],
                       "referencia": ([round(100 * p[chave_ref] / base[chave_ref], 3) if p[chave_ref] else None
                                       for p in pontos] if chave_ref and base[chave_ref] else None)}
        ligado = espelho_de.get(c["cnpj"])
        de_fundos = None
        v = vindo_de_fundos.get(c["cnpj"])
        if v and v["valor"] and c["patrimonio"] and v["data"]:
            fracao = min(v["valor"] / c["patrimonio"], 1.0)
            # muitos cotistas a mais que os fundos indicam que tem gente investindo direto: não é só principal
            muita_gente = c["cotistas"] is not None and c["cotistas"] > 3 * v["fundos"] + 20
            if fracao >= FRACAO_PRINCIPAL and not muita_gente:
                de_fundos = {"fracao": fracao, "fundos": v["fundos"], "data": v["data"]}
                principais += 1
        parece = parecenca.get(c["cnpj"], [])
        parecido = next((p for p in parece if p["meses"] == 12 and p["parecido"]), None)
        pagina = {**c, "janelas": janelas, "grafico": grafico, "espelho_de": ligado,
                  "espelhos": espelhos_deste.get(c["cnpj"], []), "principal": de_fundos is not None,
                  "parecenca_ibovespa": parece, "sobrevivencia": sobrevivencia.get(c["classificacao"], []),
                  "avisos": avisos_da_classe(c, doze is not None, ligado, de_fundos, parecido, taxa_indexados)}
        escrever(os.path.join(DESTINO, "fundos", f"{c['cnpj']}.json"), pagina)
        indice.append({"c": c["cnpj"], "n": c["nome"], "g": c["gestor"], "t": c["classificacao"],
                       "a": c["anbima"], "q": c["publico"], "p": c["patrimonio"],
                       "r": doze["retorno"] if doze else None, "e": 1 if ligado else 0,
                       "m": 1 if de_fundos else 0})
    escrever(os.path.join(DESTINO, "indice.json"), indice)

    tamanho = sum(os.path.getsize(os.path.join(raiz, f)) for raiz, _, fs in os.walk(DESTINO) for f in fs)
    com_grafico = sum(1 for c in classes if len(series.get(c["cnpj"], [])) >= 4)
    print(f"\nEspelhos no site: {len(espelho_de)}; fundos principais com espelhos: {len(espelhos_deste)}.")
    marcados = sum(1 for lista in parecenca.values() for p in lista if p["meses"] == 12 and p["parecido"])
    print(f"Fundos de ações com aviso de parecido com o Ibovespa: {marcados}; taxa mediana dos fundos de índice: "
          f"{taxa_indexados if taxa_indexados is not None else 'menos de 3 fundos de índice, não mostrada'}.")
    print(f"Fundos que recebem {round(100 * FRACAO_PRINCIPAL)}% ou mais do dinheiro de outros fundos (com aviso): "
          f"{principais}.")
    print(f"Pronto em {(time.time() - COMECO) / 60:.1f} min: {len(classes)} fundos ({com_grafico} com gráfico), "
          f"{tamanho / 1e6:.1f} MB em {DESTINO}. Data de referência: {data_ref}.")
    print("Para ver: python -m http.server 8000 --directory site   e abra http://localhost:8000")
    banco.close()


if __name__ == "__main__":
    main()
