"""Fase 7: um parágrafo em português simples para cada fundo, escrito pela IA e conferido pelo código.

Regra do projeto: o código calcula, a IA explica, o código confere. Para cada fundo do site:
1. FICHA. O código monta uma ficha só com números já calculados (site/dados/fundos/<cnpj>.json), escritos como na
   página e do jeito que podem aparecer no texto ("+32,1%", "228% do CDI", "1,5% ao ano"), e com as posições no
   grupo já traduzidas em faixas ("entre os 10% que mais renderam"). A IA recebe só a ficha.
2. TEXTO. O Claude Haiku escreve um parágrafo seguindo regras fixas: só fatos da ficha, sem recomendar, sem prever,
   sem inventar números.
3. CONFERÊNCIA. Todo número do texto precisa estar na ficha; palavras de recomendação ou previsão ("recomendo",
   "vai subir", "garantido"...) reprovam o texto; tamanho e formato também são checados. Texto reprovado não vai
   para o site: a página fica sem ele, e o motivo aparece no resumo.
4. GUARDA. Os textos ficam em data/textos/textos.json com a "impressão digital" (hash) da ficha e a data. Um texto
   é refeito quando muda algo da estrutura da ficha (faixas no grupo, avisos, custos) ou quando os números mudaram e
   o texto tem 7 dias ou mais; nos outros casos ele é reaproveitado de graça, e a página mostra a data do texto
   (sempre conferido contra a ficha do dia em que foi escrito).

Os textos aprovados entram em site/dados/fundos/<cnpj>.json (campo "explicacao"); a página mostra o parágrafo com
o aviso de que foi escrito por IA e conferido. Os fundos são atendidos do maior para o menor patrimônio, até
LIMITE_TEXTOS textos novos por rodada (padrão 300; no GitHub, 1000), para o custo ficar previsível.

A chave da API vem da variável de ambiente ANTHROPIC_API_KEY (no GitHub, dos Secrets do repositório); ela nunca
fica no código. Sem a chave, o script só coloca nas páginas os textos já guardados e termina sem erro.

Uso (de dentro da pasta raio-x-fundos, depois de gerar_site.py):
    $env:ANTHROPIC_API_KEY = "..."        (no PowerShell; ou deixe a variável salva no Windows)
    $env:LIMITE_TEXTOS = "20"
    python -u src/gerar_textos.py | Tee-Object saida_fase7a.txt
"""
import concurrent.futures
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request

PAGINAS = "site/dados/fundos"
INDICE = "site/dados/indice.json"
GUARDA = "data/textos/textos.json"
MODELO = "claude-haiku-5-5"
DIAS_PARA_REFAZER = 7                            # números mudaram: o texto só é refeito depois desses dias
PRECO_ENTRADA, PRECO_SAIDA = 0.10, 0.50        # US$ por milhão de tokens (Haiku 5.5, prompts até 100 mil tokens)
LIMITE = int(os.environ.get("LIMITE_TEXTOS", "300"))
TRABALHADORES = 4
NOME_JANELA = {12: "12 meses", 36: "3 anos", 60: "5 anos"}
PROIBIDAS = [r"recomend", r"\bcompr[ae]", r"\bvend[ae]", r"\binvista\b", r"aconselh", r"\bsugir", r"\bsugest",
             r"vai (subir|cair|render|continuar)", r"\bgarant", r"promissor", r"oportunidade", r"tend[eê]ncia de",
             r"\bdeve(r[aá])? (render|subir|cair|continuar)", r"no futuro", r"melhor fundo", r"pior fundo",
             r"vale a pena", r"\bvoc[eê] deve", r"imperd[ií]vel"]
NUMEROS_LIVRES = {"12", "3", "5", "10"}           # janelas ("12 meses", "3 anos", "5 anos") e "R$ 10 milhões"
COMECO = time.time()

SISTEMA = """Você escreve, para um site público e gratuito sobre fundos de investimento brasileiros, um parágrafo
curto que explica um fundo em português simples, para quem não entende de finanças.

Regras (todas obrigatórias):
- Use só os fatos da FICHA. Não use conhecimento de fora, não fale da gestora nem de notícias.
- A ficha não diz em que o fundo investe nem qual é a estratégia: não descreva isso (nada de "investe em títulos
  públicos", "de curta duração", "busca retornos por meio de..."). Fale só do que os números e os avisos mostram.
- Comece com "Este fundo" e não repita o nome dele: o nome já aparece no topo da página.
- Todo número que você escrever tem de aparecer na ficha, escrito igual (com o mesmo sinal, vírgula e unidade).
  Não calcule nada, não arredonde de novo, não converta. Não escreva datas.
- Não recomende, não sugira e não desaconselhe: nada de "vale a pena", "compre", "venda", "invista", "evite".
- Não faça previsões: nada sobre o que o fundo "vai" ou "deve" fazer. Fale só do passado.
- Não escreva o aviso de que rentabilidade passada não garante a futura: o site já mostra esse aviso.
- Se a ficha tiver avisos, mencione o mais importante em palavras simples.
- De 3 a 5 frases, um parágrafo só, entre 350 e 800 caracteres. Sem títulos, listas, negrito ou emojis.
- Tom neutro e claro, como um amigo que entende do assunto explicando sem exagero. Escreva "o fundo", não "você".
- Responda só com o parágrafo."""


def numero(valor, casas=0):
    texto = f"{valor:.{casas}f}"
    return texto.replace(".", ",")


def porcento(valor, casas=None, sinal=True):
    """Igual à página: uma casa decimal ("+13,9%"), ou duas abaixo de 1% ("0,03%"), para os números baterem."""
    if casas is None:
        casas = 2 if abs(valor) < 0.01 else 1
    texto = numero(100 * valor, casas)
    if texto.lstrip("-").replace(",", "").strip("0") == "":
        texto, valor = texto.lstrip("-"), 0
    return ("+" if sinal and valor > 0 else "") + texto + "%"


def reais(valor):
    if valor >= 1e9:
        return f"R$ {numero(valor / 1e9, 1)} bilhões"
    if valor >= 1e6:
        return f"R$ {numero(valor / 1e6, 0)} milhões"
    return f"R$ {numero(valor, 0)}"


def faixa(percentil, melhor, pior):
    """Percentil (100 = melhor) em palavras; as faixas largas evitam refazer o texto por qualquer oscilação."""
    if percentil >= 90:
        return f"entre os 10% que {melhor}"
    if percentil >= 75:
        return f"entre os 25% que {melhor}"
    if percentil > 25:
        return "perto do meio do grupo"
    if percentil > 10:
        return f"entre os 25% que {pior}"
    return f"entre os 10% que {pior}"


def ficha(f):
    """Só fatos já calculados, arredondados e escritos como podem aparecer no texto."""
    janelas = {}
    for j in f["janelas"]:
        item = {"retorno": porcento(j["retorno"]), "cdi_no_periodo": porcento(j["cdi"])}
        if j["meses"] > 12:
            item["retorno_ao_ano"] = porcento(j["retorno_anual"])
        if j["retorno"] >= 0 and j["pct_cdi"] is not None:
            item["contra_o_cdi"] = f"{round(100 * j['pct_cdi'])}% do CDI"
        elif j["retorno"] < 0:
            item["contra_o_cdi"] = "abaixo do CDI (o fundo caiu)"
        if f["referencia"] != "CDI" and j["retorno_referencia"] is not None:
            item[f"{f['referencia']}_no_periodo"] = porcento(j["retorno_referencia"])
        item["oscilacao"] = porcento(j["volatilidade"], sinal=False) + " ao ano"
        item["pior_queda"] = porcento(j["pior_queda"])
        if j["percentil_retorno"] is not None:
            item["grupo"] = f"{j['grupo']} ({j['tamanho_grupo']} fundos)"
            item["retorno_no_grupo"] = faixa(j["percentil_retorno"], "mais renderam", "menos renderam")
            item["oscilacao_no_grupo"] = faixa(j["percentil_volatilidade"], "menos oscilaram", "mais oscilaram")
        janelas[NOME_JANELA[j["meses"]]] = item
    custos = {}
    if f["taxa_adm_nao_separada"]:
        custos["taxa_de_administracao"] = "não informada separadamente"
    elif f["taxa_adm"] is not None:
        custos["taxa_de_administracao"] = numero(f["taxa_adm"], 2).rstrip("0").rstrip(",") + "% ao ano"
    if f["tem_taxa_performance"] is not None:
        custos["cobra_taxa_de_performance"] = "sim" if f["tem_taxa_performance"] else "não"
    if f["dias_pagamento_resgate"] is not None and not f.get("principal"):
        custos["resgate"] = f"o dinheiro cai na conta {f['dias_pagamento_resgate']} dias depois do pedido"
    avisos = []
    if f.get("principal"):
        avisos.append("quase todo o dinheiro vem de outros fundos; quem investe entra por um deles, com outras taxas e "
                      "condições")
    if f.get("espelho_de"):
        avisos.append(f"é um fundo espelho: põe quase todo o dinheiro no fundo {f['espelho_de']['nome']}")
    if any(p["meses"] == 12 and p["parecido"] for p in f.get("parecenca_ibovespa") or []):
        avisos.append("nos últimos 12 meses andou muito parecido com o Ibovespa, embora cobre taxa de gestão ativa")
    if (f["patrimonio"] or 0) < 10e6:
        avisos.append("é um fundo pequeno, com menos de R$ 10 milhões")
    if not any(j["meses"] == 12 for j in f["janelas"]):
        avisos.append("tem menos de 12 meses de histórico")
    if f["informe_atrasado"]:
        avisos.append("os dados à CVM estão atrasados")
    if f["saltos_suspeitos"]:
        avisos.append("a cota teve um salto de mais de 30% num dia sem o mercado acompanhar")
    resultado = {"nome": f["nome"], "tipo": f["classificacao"], "categoria_anbima": f["anbima"],
                 "publico": f["publico"], "comparado_com": f["referencia"],
                 "patrimonio": reais(f["patrimonio"]) if f["patrimonio"] else None,
                 "janelas": janelas, "custos": custos, "avisos": avisos}
    if f["janelas_consistencia"]:
        resultado["consistencia"] = (f"ganhou do {f['referencia']} em {f['consistencia_pct']}% dos períodos de 12 "
                                     f"meses dos últimos anos")
    return {k: v for k, v in resultado.items() if v not in (None, {}, [])}


def impressao(dados):
    return hashlib.sha256((MODELO + SISTEMA + json.dumps(dados, ensure_ascii=False, sort_keys=True))
                          .encode("utf-8")).hexdigest()[:16]


def estrutura(dados):
    """A ficha sem os números do dia: o que, se mudar, exige texto novo na hora."""
    janelas = {nome: {k: v for k, v in j.items() if k in ("retorno_no_grupo", "oscilacao_no_grupo")}
               | {"caiu": j["retorno"].startswith("-")} for nome, j in dados.get("janelas", {}).items()}
    return impressao({k: v for k, v in dados.items() if k not in ("janelas", "patrimonio", "consistencia")}
                     | {"janelas": janelas})


def precisa_refazer(guardado, dados, hoje, falso):
    if not guardado or guardado.get("estrutura") != estrutura(dados) or guardado.get("falso", False) != falso:
        return True
    if guardado.get("impressao") == impressao(dados):
        return False
    dias = (time.mktime(time.strptime(hoje, "%Y-%m-%d")) -
            time.mktime(time.strptime(guardado["gerado_em"], "%Y-%m-%d"))) / 86400
    return dias >= DIAS_PARA_REFAZER


def numeros_de(texto):
    """Todos os números escritos num texto, sem pontos de milhar ("1.234,5" -> "1234,5")."""
    return {n.replace(".", "") for n in re.findall(r"\d+(?:[.,]\d+)*", texto)}


def conferir(texto, dados):
    """Devolve o motivo da reprovação, ou None se o texto passou em tudo."""
    if texto.startswith("[resposta vazia"):
        return texto[1:-1]
    if not 250 <= len(texto) <= 900:
        return f"tamanho fora do esperado ({len(texto)} caracteres)"
    if "\n" in texto.strip() or re.search(r"[*#•]|^\s*-", texto):
        return "formato: mais de um parágrafo, lista ou marcação"
    # O nome do fundo pode ter palavras como "Oportunidades": ele sai do texto antes de procurar as proibidas. O aviso
    # padrão ("rentabilidade passada não garante...") também sai: ele é o contrário de uma promessa.
    sem_nomes = re.sub(r"não (é )?garant\w*", " ", texto, flags=re.IGNORECASE)
    for nome in [dados["nome"]] + re.findall(r"fundo (.+)$", " ".join(dados.get("avisos", []))):
        sem_nomes = re.sub(re.escape(nome), " ", sem_nomes, flags=re.IGNORECASE)
    for proibida in PROIBIDAS:
        achou = re.search(proibida, sem_nomes, re.IGNORECASE)
        if achou:
            return f"palavra proibida: '{achou.group(0)}'"
    permitidos = numeros_de(json.dumps(dados, ensure_ascii=False)) | NUMEROS_LIVRES
    sobrando = numeros_de(texto) - permitidos
    if sobrando:
        return f"número que não está na ficha: {', '.join(sorted(sobrando))}"
    return None


def escrever(dados, chave):
    """O parágrafo de um fundo. Devolve (texto, tokens de entrada, tokens de saída)."""
    if os.environ.get("RAIOX_TEXTO_FALSO"):        # só para testar o fluxo sem gastar (não vai para o site real)
        j = next(iter(dados["janelas"].values()), {})
        return (f"O fundo {dados['nome']} é um fundo de {dados['tipo']} comparado com o {dados['comparado_com']}. "
                f"Em {next(iter(dados['janelas']), '12 meses')}, rendeu {j.get('retorno', '')}, e a oscilação foi de "
                f"{j.get('oscilacao', '')}. A taxa de administração é de "
                f"{dados.get('custos', {}).get('taxa_de_administracao', 'não informada')}. Esses números mostram o "
                f"que aconteceu no passado, e não o que vai acontecer.", 0, 0)
    return escrever_api(SISTEMA, "FICHA:\n" + json.dumps(dados, ensure_ascii=False, indent=1), chave)


def escrever_api(sistema, mensagem, chave, max_tokens=1500):
    """Um pedido à API da Anthropic (sem biblioteca extra). Devolve (texto, tokens de entrada, tokens de saída).
    Também usado por ler_regulamentos.py."""
    # O Haiku 5.5 "pensa" antes de responder por padrão, e esse pensamento gasta o max_tokens (na primeira rodada,
    # os 600 tokens foram todos para o pensamento e o texto veio vazio). Para estas tarefas, pensar não é preciso:
    # thinking desligado e esforço baixo, com folga de tokens.
    corpo = json.dumps({"model": MODELO, "max_tokens": max_tokens, "system": sistema,
                        "thinking": {"type": "disabled"}, "output_config": {"effort": "low"},
                        "messages": [{"role": "user", "content": mensagem}]}).encode("utf-8")
    for tentativa in range(5):
        pedido = urllib.request.Request("https://api.anthropic.com/v1/messages", data=corpo, method="POST", headers={
            "x-api-key": chave, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(pedido, timeout=120) as resposta:
                r = json.loads(resposta.read().decode("utf-8"))
            texto = "".join(b.get("text", "") for b in r["content"] if b.get("type") == "text").strip()
            if not texto:
                texto = f"[resposta vazia: stop_reason = {r.get('stop_reason')}]"
            return texto, r["usage"]["input_tokens"], r["usage"]["output_tokens"]
        except urllib.error.HTTPError as erro:
            if erro.code in (429, 500, 502, 503, 529) and tentativa < 4:
                time.sleep(float(erro.headers.get("retry-after") or 2 ** (tentativa + 1)))
                continue
            detalhe = erro.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"API respondeu {erro.code}: {detalhe}") from None
        except (urllib.error.URLError, TimeoutError) as erro:
            if tentativa < 4:
                time.sleep(2 ** (tentativa + 1))
                continue
            raise RuntimeError(f"sem conexão com a API: {erro}") from None
    raise RuntimeError("API não respondeu depois de 5 tentativas")


def main():
    if not os.path.exists(INDICE):
        raise SystemExit("Rode antes: python -u src/gerar_site.py")
    os.makedirs(os.path.dirname(GUARDA), exist_ok=True)
    guarda = {}
    if os.path.exists(GUARDA):
        with open(GUARDA, encoding="utf-8") as arquivo:
            guarda = json.load(arquivo)
    chave = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    falso = bool(os.environ.get("RAIOX_TEXTO_FALSO"))
    if not chave and not falso:
        print("Sem ANTHROPIC_API_KEY: só os textos já guardados vão para as páginas.")
    with open(INDICE, encoding="utf-8") as arquivo:
        ordem = [f["c"] for f in json.load(arquivo)]          # já vem do maior para o menor patrimônio

    print(f"Montando as fichas de {len(ordem)} fundos...", flush=True)
    hoje = time.strftime("%Y-%m-%d")
    paginas, fichas, pendentes = {}, {}, []
    for cnpj in ordem:
        caminho = os.path.join(PAGINAS, f"{cnpj}.json")
        with open(caminho, encoding="utf-8") as arquivo:
            paginas[cnpj] = json.load(arquivo)
        fichas[cnpj] = ficha(paginas[cnpj])
        if precisa_refazer(guarda.get(cnpj), fichas[cnpj], hoje, falso):
            pendentes.append(cnpj)
    novos = pendentes[:LIMITE] if (chave or falso) else []
    print(f"  {len(ordem) - len(pendentes)} textos reaproveitados; {len(pendentes)} fundos sem texto ou com texto a "
          f"refazer; nesta rodada: {len(novos)} (LIMITE_TEXTOS = {LIMITE}).", flush=True)

    aprovados, reprovados, entrada, saida, parar = 0, [], 0, 0, False

    def tarefa(cnpj):
        """Até 2 tentativas por fundo: se o primeiro texto for reprovado, pede outro (custa uma fração de centavo)."""
        t_in = t_out = 0
        for _ in range(2):
            texto, a, b = escrever(fichas[cnpj], chave)
            t_in, t_out = t_in + a, t_out + b
            if conferir(texto, fichas[cnpj]) is None:
                break
        return cnpj, texto, t_in, t_out

    with concurrent.futures.ThreadPoolExecutor(TRABALHADORES) as executor:
        futuros = [executor.submit(tarefa, c) for c in novos]
        for n, futuro in enumerate(concurrent.futures.as_completed(futuros), 1):
            try:
                cnpj, texto, t_in, t_out = futuro.result()
            except concurrent.futures.CancelledError:   # pedido cancelado depois de um erro da API: só pula
                continue
            except RuntimeError as erro:
                if not parar:
                    print(f"  Erro na API, parando os pedidos novos: {erro}", flush=True)
                parar = True
                for outro in futuros:
                    outro.cancel()
                continue
            entrada, saida = entrada + t_in, saida + t_out
            motivo = conferir(texto, fichas[cnpj])
            if motivo:
                reprovados.append((cnpj, motivo, texto))
                guarda.pop(cnpj, None)                 # número mudou e o texto novo não passou: sai o antigo também
            else:
                aprovados += 1
                guarda[cnpj] = {"impressao": impressao(fichas[cnpj]), "estrutura": estrutura(fichas[cnpj]),
                                "texto": texto, "modelo": MODELO, "gerado_em": hoje, "falso": falso}
            if n % 25 == 0:
                print(f"  {n}/{len(novos)} textos ({aprovados} aprovados, {len(reprovados)} reprovados)", flush=True)

    with open(GUARDA, "w", encoding="utf-8") as arquivo:
        json.dump(guarda, arquivo, ensure_ascii=False, indent=1)

    no_site = 0
    for cnpj, pagina in paginas.items():
        guardado = guarda.get(cnpj)
        valido = (bool(guardado) and guardado.get("estrutura") == estrutura(fichas[cnpj])
                  and guardado.get("falso", False) == falso)    # texto de teste nunca vai para o site de verdade
        pagina["explicacao"] = guardado["texto"] if valido else None
        pagina["explicacao_data"] = guardado["gerado_em"] if valido else None
        no_site += bool(valido)
        with open(os.path.join(PAGINAS, f"{cnpj}.json"), "w", encoding="utf-8") as arquivo:
            json.dump(pagina, arquivo, ensure_ascii=False, separators=(",", ":"))

    custo = entrada / 1e6 * PRECO_ENTRADA + saida / 1e6 * PRECO_SAIDA
    milhar = lambda n: f"{n:,}".replace(",", ".")
    print(f"\nNesta rodada: {aprovados} aprovados, {len(reprovados)} reprovados; {milhar(entrada)} tokens de entrada "
          f"e {milhar(saida)} de saída (cerca de US$ {custo:.3f}).".replace("US$ 0.", "US$ 0,"))
    for cnpj, motivo, texto in reprovados[:15]:
        print(f"  Reprovado {cnpj}: {motivo}\n    {texto[:300]}")
    exemplos = [c for c in novos if c in guarda][:3]
    for cnpj in exemplos:
        print(f"\nExemplo aprovado ({paginas[cnpj]['nome'][:60]}):\n  {guarda[cnpj]['texto']}")
    print(f"\nPáginas com texto: {no_site} de {len(paginas)}. Guardados em {GUARDA}. "
          f"Pronto em {(time.time() - COMECO) / 60:.1f} min.")


if __name__ == "__main__":
    main()