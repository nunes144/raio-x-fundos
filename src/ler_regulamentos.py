"""Fase 7, parte 2: o que diz o regulamento de cada fundo, em quatro perguntas, sempre com o trecho original.

A investigação (src/investigar_regulamentos.py) mostrou que 99,9% das classes do site têm regulamento na lista de
documentos eventuais da CVM (dados abertos, licença ODbL), com link para o arquivo, e que o texto sai dos PDFs sem
precisar de OCR. Este script, que roda depois de gerar_site.py e gerar_textos.py, faz três coisas:

1. LISTA. Baixa eventual_fi_AAAA.csv (o ano atual e o anterior em toda rodada; os mais antigos uma vez só), guarda
   só as linhas de regulamento (TP_DOC "REGUL FDO") e escolhe o regulamento mais recente de cada classe do site.
2. TEXTO. Baixa os regulamentos novos ou que mudaram, com uma pausa entre um e outro (até LIMITE_DOWNLOADS por
   rodada, dos maiores fundos para os menores), e guarda só o texto, comprimido, com a marca de cada página. Lê PDF
   (pypdf), DOCX e o formato do Fundos.NET (PDF em base64); o .doc antigo do Word fica de fora.
3. PERGUNTAS. O Claude Haiku lê o texto e responde quatro perguntas fixas (PERGUNTAS, abaixo), cada uma com uma
   resposta curta, uma explicação simples e até 5 TRECHOS copiados do regulamento. O código confere cada resposta:
   cada trecho precisa existir no texto letra por letra (sem contar espaços, pontuação e maiúsculas, que a leitura
   do PDF bagunça; numa tabela, aceita até 6 pedaços próximos, porque a leitura do PDF às vezes troca a ordem das
   colunas); o site mostra o trecho como está no documento, e não como a IA copiou; todo número da resposta precisa
   estar nesses trechos (20,00% e 20% contam como o mesmo número; se a IA cortou o trecho logo antes do número, como
   no "Até 20%" da coluna ao lado numa tabela, o trecho é esticado até ele, no máximo uns 200 caracteres); palavras
   de recomendação ou previsão reprovam.
   Resposta reprovada não vai para o site (as reprovadas da rodada ficam em reprovadas.json, para conferir).
   Até LIMITE_RESPOSTAS fundos por rodada; as respostas só são refeitas quando o regulamento muda.

O resultado entra em site/dados/fundos/<cnpj>.json (campo "regulamento"): link e data do documento na CVM e as
respostas aprovadas, com a página de onde saiu cada trecho. Os textos e as respostas ficam em data/textos/regulamentos/
(dentro da pasta de textos que o GitHub Actions já guarda no cache de um dia para o outro).

A chave da API vem de ANTHROPIC_API_KEY (no GitHub, dos Secrets); sem ela, só os downloads e as respostas já
guardadas são usados.

Uso (de dentro da pasta raio-x-fundos, depois de gerar_site.py):
    $env:ANTHROPIC_API_KEY = "..."
    $env:LIMITE_DOWNLOADS = "20"
    $env:LIMITE_RESPOSTAS = "20"
    python -u src/ler_regulamentos.py | Tee-Object saida_fase7c.txt
"""
import base64
import concurrent.futures
import datetime
import gzip
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile

import duckdb

logging.getLogger("pypdf").setLevel(logging.ERROR)   # sem os milhares de avisos de PDF malformado no registro

from explorar_cadastro import salvar_utf8
from gerar_textos import escrever_api

BANCO = "data/fundos.duckdb"
PAGINAS = "site/dados/fundos"
PASTA = "data/textos/regulamentos"
TEXTOS = os.path.join(PASTA, "texto")
RESPOSTAS = os.path.join(PASTA, "respostas.json")
FALHAS = os.path.join(PASTA, "falhas.json")        # documentos que não deu para ler: só tenta de novo se mudarem
REPROVADAS = os.path.join(PASTA, "reprovadas.json")   # respostas reprovadas na última rodada, com o motivo
URL_LISTA = "https://dados.cvm.gov.br/dados/FI/DOC/EVENTUAL/DADOS/eventual_fi_{ano}.csv"
CABECALHO = {"User-Agent": "raio-x-fundos (projeto de estudante, sem fins comerciais; github.com/nunes144)"}
LIMITE_DOWNLOADS = int(os.environ.get("LIMITE_DOWNLOADS", "300"))
LIMITE_RESPOSTAS = int(os.environ.get("LIMITE_RESPOSTAS", "300"))
PAUSA = 1.0                                    # segundos entre um download e outro (para não sobrecarregar a CVM)
MAX_CARACTERES = 150_000                       # o que a IA lê de cada regulamento (o resto é cortado)
TRABALHADORES = 4
# A conta da API aceita até 500 mil tokens de entrada por minuto no Haiku; com 4 pedidos de uns 24 mil tokens ao mesmo
# tempo, isso estoura em segundos (aconteceu no teste com 40 fundos). O script espera antes de cada pedido para ficar
# abaixo deste limite. Antes do pedido, os tokens são estimados pelo tamanho do texto (2,5 caracteres por token, por
# segurança); depois, a estimativa é trocada pelo número que a API informou. Se mesmo assim vier o erro 429 (limite),
# o pedido espera um minuto e tenta de novo, até 4 vezes.
TOKENS_POR_MINUTO = int(os.environ.get("TOKENS_POR_MINUTO", "350000"))
PRECO_ENTRADA, PRECO_SAIDA = 0.10, 0.50        # US$ por milhão de tokens (Haiku 5.5, prompts até 100 mil tokens)
COMECO = time.time()
# Palavras de recomendação ou previsão. A lista é menor que a dos textos dos fundos: num regulamento, "garantia"
# (margem de garantia), "compra", "venda a descoberto" e "operações compromissadas" são termos normais.
PROIBIDAS = [r"recomend", r"aconselh", r"\bsugir", r"\bsugest", r"vai (subir|cair|render|continuar)", r"promissor",
             r"\bdeve(r[aá])? (render|subir|cair)", r"melhor fundo", r"pior fundo", r"vale a pena", r"\bvoc[eê] deve",
             r"imperd[ií]vel", r"\bseguro para\b"]

PERGUNTAS = [
    ("exterior", "Exterior",
     "O fundo pode investir em ativos no exterior? Até quanto do patrimônio?"),
    ("credito", "Crédito privado",
     "Até quanto do patrimônio o fundo pode ter em crédito privado (títulos de empresas ou bancos que não são o "
     "governo)? Há limite por emissor?"),
    ("alavancagem", "Alavancagem e derivativos",
     "O fundo pode usar derivativos e se alavancar? Só para proteção (hedge) ou também para aumentar a exposição?"),
    ("resgate", "Resgate e saída",
     "Há carência, taxa de saída ou alguma regra especial para resgates (prazos diferentes, limite para resgates "
     "grandes, fechamento para resgates)?"),
]

SISTEMA = """Você lê o regulamento de um fundo de investimento brasileiro e responde perguntas para um site público
e gratuito, em português simples, para quem não entende de finanças.

Regras (todas obrigatórias):
- Responda só com base no TEXTO do regulamento recebido. Não use conhecimento de fora.
- O texto pode começar com uma ata de assembleia ou um instrumento de alteração; o regulamento consolidado costuma vir
  depois. Se houver mais de uma versão de uma regra, use a do regulamento consolidado mais recente no texto.
- Para cada pergunta, copie em "trechos" de 1 a 5 trechos do regulamento que sustentam a resposta (por exemplo, um
  para o prazo de cotização e outro para o de pagamento), cada um EXATAMENTE como está no texto: mesmas palavras e
  números, na mesma ordem, sem "..." no meio (pode cortar no começo e no fim), com até 400 caracteres cada.
- Todo número da resposta curta e da explicação precisa aparecer em algum trecho, escrito como no trecho, inclusive
  prazos ("D+0", "D+30", "5 dias úteis") e limites por emissor. Copie um trecho para cada número que escrever; se
  o número não estiver em nenhum dos trechos que você copiou, não escreva o número. Se o trecho escreve o número por
  extenso ("meio por cento"), escreva por extenso também. Não transforme palavras em números: "Vedado" não vira
  "0%", "Ilimitado" ou "Sem limite" não vira "100%".
- Se o regulamento não tratar do assunto, use "encontrado": false, "resposta_curta": "O regulamento não trata disso",
  e deixe "trechos" vazio e "explicacao" vazia.
- Não recomende, não sugira, não faça previsões, não diga se é bom ou ruim.
- "resposta_curta": até 80 caracteres (ex.: "Sim, até 20% do patrimônio"). "explicacao": 1 ou 2 frases simples.

Responda só com um JSON, sem texto antes ou depois, neste formato:
{"respostas": [{"id": "...", "encontrado": true, "resposta_curta": "...", "explicacao": "...", "trechos": ["..."]}]}"""


def versao():
    """Muda quando as perguntas ou as regras mudam: aí todas as respostas são refeitas."""
    return hashlib.sha256((SISTEMA + json.dumps(PERGUNTAS, ensure_ascii=False)).encode()).hexdigest()[:12]


class Limitador:
    """Segura os pedidos para que a soma dos tokens enviados nos últimos 60 segundos fique abaixo do limite."""

    def __init__(self, por_minuto):
        self.por_minuto, self.enviados, self.trava = por_minuto, [], threading.Lock()

    def esperar(self, tokens):
        """Espera até caber; devolve o registro do pedido, para corrigir depois com os tokens de verdade."""
        tokens = min(tokens, self.por_minuto)
        while True:
            with self.trava:
                agora = time.time()
                self.enviados = [r for r in self.enviados if agora - r[0] < 60]
                if sum(r[1] for r in self.enviados) + tokens <= self.por_minuto:
                    registro = [agora, tokens]
                    self.enviados.append(registro)
                    return registro
                espera = 60 - (agora - self.enviados[0][0]) + 0.5
            time.sleep(espera)

    def corrigir(self, registro, tokens):
        with self.trava:
            registro[1] = tokens


LIMITADOR = Limitador(TOKENS_POR_MINUTO)


def etapa(texto):
    print(f"\n[{(time.time() - COMECO) / 60:.1f} min] {texto}...", flush=True)


# ---------------------------------------------------------------- 1. lista de regulamentos

def atualizar_lista(banco):
    """Guarda em Parquet só as linhas de regulamento de cada ano; o ano atual e o anterior são baixados de novo."""
    ano_atual = datetime.date.today().year
    for ano in range(2021, ano_atual + 1):
        destino = os.path.join(PASTA, f"lista_{ano}.parquet").replace("\\", "/")
        if os.path.exists(destino) and ano < ano_atual - 1:
            continue
        try:
            with urllib.request.urlopen(urllib.request.Request(URL_LISTA.format(ano=ano), headers=CABECALHO),
                                        timeout=300) as resposta:
                conteudo = resposta.read()
        except Exception as erro:
            print(f"  Não consegui baixar a lista de {ano} ({erro}); {'usando a guardada' if os.path.exists(destino) else 'ano ignorado'}.")
            continue
        csv = os.path.join(PASTA, "tmp_eventual.csv").replace("\\", "/")
        salvar_utf8(conteudo, csv)
        banco.execute(f"""
            COPY (SELECT regexp_replace(CNPJ_FUNDO_CLASSE, '[^0-9]', '', 'g') AS cnpj,
                         try_cast(DT_RECEB AS DATE) AS recebido, try_cast(DT_COMPTC AS DATE) AS data_ref,
                         try_cast(ID_DOC AS BIGINT) AS id_doc, LINK_ARQ AS link, NM_ARQ AS arquivo
                  FROM read_csv('{csv}', sep=';', header=true, all_varchar=true, quote='"', escape='"',
                                strict_mode=false, null_padding=true, parallel=false)
                  WHERE TP_DOC = 'REGUL FDO' AND LINK_ARQ IS NOT NULL)
            TO '{destino}' (FORMAT parquet)""")
        os.remove(csv)
        print(f"  Lista de {ano}: {len(conteudo) / 1e6:.0f} MB baixados.", flush=True)
    arquivos = [os.path.join(PASTA, f).replace("\\", "/") for f in os.listdir(PASTA) if f.startswith("lista_")]
    if not arquivos:
        return []
    with open(os.path.join("site", "dados", "indice.json"), encoding="utf-8") as arquivo:
        ordem = {f["c"]: i for i, f in enumerate(json.load(arquivo))}     # do maior para o menor patrimônio
    linhas = banco.sql(f"""
        SELECT cnpj, recebido, id_doc, link, arquivo FROM read_parquet({arquivos})
        QUALIFY row_number() OVER (PARTITION BY cnpj ORDER BY recebido DESC NULLS LAST, data_ref DESC NULLS LAST,
                                                         id_doc DESC NULLS LAST, link DESC) = 1""").fetchall()
    regulamentos = [dict(zip(("cnpj", "recebido", "id_doc", "link", "arquivo"), l)) for l in linhas if l[0] in ordem]
    for r in regulamentos:
        # A "identidade" do documento: o ID_DOC da CVM quando vem preenchido; senão, o próprio link (na primeira
        # rodada real o ID_DOC veio vazio em vários regulamentos, e o script confundia documentos diferentes). O
        # "link DESC" no fim da ordenação acima desempata dois regulamentos do mesmo dia sempre do mesmo jeito; sem
        # ele, cada rodada podia escolher um diferente e baixar tudo de novo.
        r["doc"] = str(r["id_doc"]) if r["id_doc"] is not None else r["link"]
    return sorted(regulamentos, key=lambda r: ordem[r["cnpj"]])


# ---------------------------------------------------------------- 2. texto de cada regulamento

def texto_do_arquivo(conteudo):
    """Texto com a marca de cada página ("[página N]"); levanta ValueError se o formato não for lido."""
    if conteudo[:6] == b"JVBERi":                                   # Fundos.NET: o PDF vem em base64
        conteudo = base64.b64decode(conteudo)
    if conteudo[:4] == b"%PDF":
        from pypdf import PdfReader
        leitor = PdfReader(io.BytesIO(conteudo))
        return "\n".join(f"[página {n}]\n{(p.extract_text() or '').strip()}" for n, p in enumerate(leitor.pages, 1))
    if conteudo[:2] == b"PK":                                       # DOCX (um ZIP com word/document.xml)
        with zipfile.ZipFile(io.BytesIO(conteudo)) as pacote:
            xml = pacote.read("word/document.xml").decode("utf-8", "replace")
        paragrafos = [re.sub(r"<[^>]+>", "", p) for p in re.split(r"</w:p>", xml)]
        return "[página 1]\n" + "\n".join(p for p in paragrafos if p.strip())
    raise ValueError(f"formato não lido (começa com {conteudo[:8]!r})")


def caminho_texto(cnpj):
    return os.path.join(TEXTOS, f"{cnpj}.txt.gz")


def ler_texto(cnpj):
    """(documento, texto) guardado, ou (None, None)."""
    if not os.path.exists(caminho_texto(cnpj)):
        return None, None
    with gzip.open(caminho_texto(cnpj), "rt", encoding="utf-8") as arquivo:
        primeira = arquivo.readline().rstrip("\n")
        if not primeira.startswith("doc="):
            return None, None                         # guardado por uma versão antiga deste script: baixa de novo
        return primeira[4:], arquivo.read()


def baixar_textos(regulamentos):
    falhou = {}
    if os.path.exists(FALHAS):
        with open(FALHAS, encoding="utf-8") as arquivo:
            falhou = json.load(arquivo)
    pendentes = [r for r in regulamentos if ler_texto(r["cnpj"])[0] != r["doc"]
                 and falhou.get(r["cnpj"]) != r["doc"]][:LIMITE_DOWNLOADS]
    print(f"  {len(pendentes)} regulamentos para baixar nesta rodada (LIMITE_DOWNLOADS = {LIMITE_DOWNLOADS}).",
          flush=True)
    ok, falhas = 0, {}
    for n, r in enumerate(pendentes, 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(r["link"], headers=CABECALHO), timeout=120) as resp:
                conteudo = resp.read()
            texto = texto_do_arquivo(conteudo)
            if len(texto) < 500:
                raise ValueError("quase sem texto (talvez escaneado)")
            with gzip.open(caminho_texto(r["cnpj"]), "wt", encoding="utf-8") as arquivo:
                arquivo.write(f"doc={r['doc']}\n{texto}")
            ok += 1
        except Exception as erro:
            motivo = str(erro).split("(")[0].strip()[:60] or erro.__class__.__name__
            falhas[motivo] = falhas.get(motivo, 0) + 1
            if not isinstance(erro, (urllib.error.URLError, TimeoutError, ConnectionError)):
                falhou[r["cnpj"]] = r["doc"]              # formato não lido ou sem texto: não adianta tentar amanhã
        if n % 100 == 0:
            print(f"  {n}/{len(pendentes)} baixados ({ok} com texto)", flush=True)
        time.sleep(PAUSA)
    with open(FALHAS, "w", encoding="utf-8") as arquivo:
        json.dump(falhou, arquivo)
    print(f"  Downloads: {ok} com texto, {sum(falhas.values())} falharam.", flush=True)
    for motivo, quantos in sorted(falhas.items(), key=lambda x: -x[1])[:8]:
        print(f"    {quantos} x {motivo}")


# ---------------------------------------------------------------- 3. perguntas

def compactar(texto):
    """Só letras e números, em minúsculas: a leitura do PDF bagunça espaços, quebras de linha, hifenização, aspas e
    colunas de tabela, mas não as letras. É assim que o trecho da IA é procurado no regulamento."""
    texto = unicodedata.normalize("NFKC", re.sub(r"\[página \d+\]", " ", texto)).lower()
    return re.sub(r"[^0-9a-zà-öø-ÿ]", "", texto)


def letra(c):
    return "a" <= c <= "z" or "0" <= c <= "9" or "à" <= c <= "ö" or "ø" <= c <= "ÿ"


class Regulamento:
    """O texto de um regulamento pronto para procurar trechos: a versão compacta (como em compactar) e, para cada
    letra dela, a posição no texto original, para mostrar o trecho como está no documento."""

    def __init__(self, texto):
        self.texto = re.sub(r"\[página \d+\]", lambda m: " " * len(m.group(0)), texto)   # mesmo tamanho
        self.paginas = [(m.start(), int(m.group(1))) for m in re.finditer(r"\[página (\d+)\]", texto)]
        letras, posicoes = [], []
        for i, ch in enumerate(self.texto):
            for c in unicodedata.normalize("NFKC", ch).lower():
                if letra(c):
                    letras.append(c)
                    posicoes.append(i)
        self.compacto, self.posicoes = "".join(letras), posicoes

    def original(self, inicio, fim):
        """Posições (começo, fim) no texto original do pedaço compacto[inicio:fim]."""
        final = self.posicoes[fim - 1] + 1
        while final < len(self.texto) and self.texto[final] in "%ºª)":    # "Até 50" -> "Até 50%"
            final += 1
        return self.posicoes[inicio], final

    def recorte(self, comeco, fim):
        """O texto original entre as duas posições, com os espaços arrumados e no máximo 900 caracteres."""
        texto = " ".join(self.texto[comeco:fim].split())
        return texto if len(texto) <= 900 else texto[:900] + "…"

    def pagina(self, posicao):
        return max((n for p, n in self.paginas if p <= posicao), default=None)

    def esticar(self, comeco, fim, faltando):
        """Estica o trecho (posições no texto original) até números que faltam e estão logo depois (até 200
        caracteres) ou logo antes (até 100). Devolve (comeco, fim) e tira de `faltando` os números achados."""
        for achou in re.finditer(r"\d+(?:[.,]\d+)*%?", self.texto[fim:fim + 200]):
            if numeros(achou.group(0)) & faltando:
                faltando -= numeros(achou.group(0))
                fim = fim + achou.end()
        inicio_janela = max(0, comeco - 100)
        for achou in re.finditer(r"\d+(?:[.,]\d+)*%?", self.texto[inicio_janela:comeco]):
            if numeros(achou.group(0)) & faltando:
                faltando -= numeros(achou.group(0))
                comeco = min(comeco, inicio_janela + achou.start())
        return comeco, fim

    def localizar(self, trecho):
        """(começo, fim) do trecho no texto original, ou None se o trecho não estiver no regulamento.
        Primeiro procura o trecho inteiro. Se não achar, aceita até 6 pedaços dele, de pelo menos 4 letras cada,
        todos a no máximo 600 letras uns dos outros: numa tabela, a leitura do PDF às vezes troca a ordem das
        colunas ("Até 50%" antes ou depois do nome da linha), mas não inventa palavras."""
        alvo = compactar(trecho)
        if len(alvo) < 15:
            return None
        inicio = self.compacto.find(alvo)
        if inicio >= 0:
            return self.original(inicio, inicio + len(alvo))
        ancora = maior_pedaco(alvo, self.compacto)
        if len(ancora) < 25:
            return None
        a = self.compacto.find(ancora)
        janela_inicio = max(0, a - 600)
        janela = self.compacto[janela_inicio:a + len(ancora) + 600]
        pedacos = partir(alvo, janela)
        if pedacos is None:
            return None
        lugares = []
        for pedaco in pedacos:
            achou = janela.find(pedaco)
            lugares += [janela_inicio + achou, janela_inicio + achou + len(pedaco)]
        return self.original(min(lugares), max(lugares))


def maior_prefixo(alvo, k, texto):
    """Tamanho do maior pedaço de alvo, a partir da posição k, que existe em texto (busca binária)."""
    menor, maior = 0, len(alvo) - k
    while menor < maior:
        meio = (menor + maior + 1) // 2
        if alvo[k:k + meio] in texto:
            menor = meio
        else:
            maior = meio - 1
    return menor


def maior_pedaco(alvo, texto):
    """O maior pedaço do alvo que existe no texto (aproximado: vai juntando pedaços da esquerda para a direita)."""
    melhor, k = "", 0
    while k < len(alvo):
        n = maior_prefixo(alvo, k, texto)
        if n > len(melhor):
            melhor = alvo[k:k + n]
        k += max(n, 1)
    return melhor


def partir(alvo, janela, maximo=6):
    """Divide o alvo em até `maximo` pedaços de pelo menos 4 letras que existem na janela, ou None. Se um corte
    deixar o próximo pedaço curto demais, tenta cortar um pouco antes (até 8 letras)."""
    def tentar(k, resto):
        if k == len(alvo):
            return []
        if resto == 0:
            return None
        n = maior_prefixo(alvo, k, janela)
        for tamanho in range(n, max(n - 8, 3), -1):
            seguinte = tentar(k + tamanho, resto - 1)
            if seguinte is not None:
                return [alvo[k:k + tamanho]] + seguinte
        return None
    return tentar(0, maximo)


def lista_trechos(r):
    """Os trechos de uma resposta (aceita também "trecho" com um só, se a IA usar o formato antigo)."""
    trechos = r.get("trechos")
    if trechos is None:
        trechos = [r.get("trecho")]
    if isinstance(trechos, str):
        trechos = [trechos]
    return [" ".join(t.split()) for t in trechos if isinstance(t, str) and t.strip()][:5]


def numeros(texto):
    """Os números de um texto, escritos de um jeito só: "20,00" e "20" viram "20"; "1.000.000" vira "1000000";
    "0,50" vira "0.5". Assim, "20%" na resposta bate com "20,00%" no regulamento."""
    saida = set()
    for n in re.findall(r"\d+(?:[.,]\d+)*", texto):
        if "," in n:
            n = n.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", n):
            n = n.replace(".", "")
        inteiro, _, decimal = n.partition(".")
        decimal = decimal.replace(".", "").rstrip("0")
        saida.add((inteiro.lstrip("0") or "0") + ("." + decimal if decimal else ""))
    return saida


def conferir_resposta(r, regulamento):
    """(motivo da reprovação ou None, trechos como estão no documento: lista de {"texto", "pagina"})."""
    if not r.get("encontrado"):
        return (None if r.get("resposta_curta") else "resposta vazia"), []
    trechos = lista_trechos(r)
    if not trechos:
        return "sem trecho", []
    lugares = [regulamento.localizar(t) for t in trechos]
    if any(lugar is None for lugar in lugares):
        return "o trecho não está no regulamento", []
    escrito = f"{r.get('resposta_curta', '')} {r.get('explicacao', '')}"
    faltando = numeros(escrito) - set().union(*(numeros(regulamento.recorte(*lugar)) for lugar in lugares))
    lugares = [regulamento.esticar(comeco, fim, faltando) if faltando else (comeco, fim) for comeco, fim in lugares]
    if faltando:
        return "número fora do trecho", []
    achados = [{"texto": regulamento.recorte(comeco, fim), "pagina": regulamento.pagina(comeco)}
               for comeco, fim in lugares]
    for proibida in PROIBIDAS:
        if re.search(proibida, escrito, re.IGNORECASE):
            return "palavra proibida", []
    if len(r.get("resposta_curta", "")) > 100:
        return "resposta curta longa demais", []
    return None, achados


def resposta_falsa(texto):
    """Respostas de teste montadas a partir do próprio texto (uma frase com a palavra-chave), sem chamar a API."""
    frases = re.split(r"(?<=[.;])\s+", " ".join(texto.split()))
    respostas = []
    for i, chave in (("exterior", "exterior"), ("credito", "crédito"), ("alavancagem", "derivativ"), ("resgate", "resgate")):
        frase = next((f for f in frases if chave in f.lower() and "[página" not in f), "")
        numeros = re.findall(r"\d+%", frase)
        respostas.append({"id": i, "encontrado": bool(frase),
                          "resposta_curta": (f"Sim, até {numeros[0]}" if numeros else "Sim") if frase
                          else "O regulamento não trata disso", "explicacao": "Teste." if frase else "",
                          "trechos": [frase[:400]] if frase else []})
    return json.dumps({"respostas": respostas}, ensure_ascii=False)


def pedir(mensagem, chave):
    """Um pedido à API, respeitando o limite de tokens por minuto; no erro 429, espera um minuto e tenta de novo."""
    for tentativa in range(4):
        registro = LIMITADOR.esperar(int((len(SISTEMA) + len(mensagem)) / 2.5))
        try:
            resposta, a, b = escrever_api(SISTEMA, mensagem, chave, max_tokens=2500)
            LIMITADOR.corrigir(registro, a)
            return resposta, a, b
        except RuntimeError as erro:
            if "429" not in str(erro) or tentativa == 3:
                raise
            time.sleep(60)


def responder(cnpj, texto, chave):
    """Pede as respostas à IA (até 2 tentativas se o JSON vier quebrado).
    Devolve (aprovadas, motivos, reprovadas, tokens)."""
    perguntas = "\n".join(f'- id "{i}": {p}' for i, _, p in PERGUNTAS)
    mensagem = f"PERGUNTAS:\n{perguntas}\n\nTEXTO DO REGULAMENTO:\n{texto[:MAX_CARACTERES]}"
    t_in = t_out = 0
    for _ in range(2):
        if os.environ.get("RAIOX_TEXTO_FALSO"):     # só para testar o fluxo sem gastar (não vai para o site real)
            resposta, a, b = resposta_falsa(texto), 0, 0
        else:
            resposta, a, b = pedir(mensagem, chave)
        t_in, t_out = t_in + a, t_out + b
        achou = re.search(r"\{.*\}", resposta, re.DOTALL)
        try:
            dados = json.loads(achou.group(0)) if achou else None
            if dados and isinstance(dados.get("respostas"), list):
                break
        except json.JSONDecodeError:
            pass
    else:
        return [], {"JSON inválido": 1}, [], (t_in, t_out)
    regulamento, aprovadas, motivos, reprovadas = Regulamento(texto), [], {}, []
    titulos = {i: t for i, t, _ in PERGUNTAS}
    for r in dados["respostas"]:
        if r.get("id") not in titulos:
            continue
        motivo, achados = conferir_resposta(r, regulamento)
        if motivo:
            motivos[motivo] = motivos.get(motivo, 0) + 1
            reprovadas.append({"cnpj": cnpj, "id": r["id"], "motivo": motivo, "resposta": r.get("resposta_curta"),
                               "explicacao": r.get("explicacao"), "trechos": lista_trechos(r)})
            continue
        aprovadas.append({"id": r["id"], "pergunta": titulos[r["id"]], "encontrado": bool(r.get("encontrado")),
                          "resposta": r.get("resposta_curta", "").strip(), "explicacao": r.get("explicacao", "").strip(),
                          "trechos": achados})
    ordem = [i for i, _, _ in PERGUNTAS]
    return sorted(aprovadas, key=lambda r: ordem.index(r["id"])), motivos, reprovadas, (t_in, t_out)


def main():
    if not os.path.exists(PAGINAS):
        raise SystemExit("Rode antes: python -u src/gerar_site.py")
    os.makedirs(TEXTOS, exist_ok=True)
    banco = duckdb.connect()
    chave = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    falso = bool(os.environ.get("RAIOX_TEXTO_FALSO"))

    etapa("Lista de regulamentos da CVM")
    regulamentos = atualizar_lista(banco)
    print(f"  {len(regulamentos)} classes do site com regulamento na lista.", flush=True)

    etapa("Baixando os regulamentos novos ou que mudaram")
    baixar_textos(regulamentos)

    etapa("Respondendo as perguntas")
    guardadas = {}
    if os.path.exists(RESPOSTAS):
        with open(RESPOSTAS, encoding="utf-8") as arquivo:
            guardadas = json.load(arquivo)
    pendentes = []
    for r in regulamentos:
        doc_texto, texto = ler_texto(r["cnpj"])
        g = guardadas.get(r["cnpj"])
        if texto and doc_texto == r["doc"] and (not g or g.get("doc") != r["doc"] or g.get("versao") != versao()
                                                or g.get("falso", False) != falso):
            pendentes.append(r)
    pendentes = pendentes[:LIMITE_RESPOSTAS] if (chave or falso) else []
    if not chave and not falso:
        print("  Sem ANTHROPIC_API_KEY: só as respostas já guardadas vão para as páginas.")
    print(f"  {len(pendentes)} fundos para responder nesta rodada (LIMITE_RESPOSTAS = {LIMITE_RESPOSTAS}).", flush=True)

    def tarefa(r):
        return r, *responder(r["cnpj"], ler_texto(r["cnpj"])[1], chave)

    def guardar():
        with open(RESPOSTAS, "w", encoding="utf-8") as arquivo:
            json.dump(guardadas, arquivo, ensure_ascii=False, indent=1)

    entrada = saida = 0
    motivos_total, reprovadas_total, respondidos, parar = {}, [], 0, False
    with concurrent.futures.ThreadPoolExecutor(TRABALHADORES) as executor:
        futuros = [executor.submit(tarefa, r) for r in pendentes]
        for n, futuro in enumerate(concurrent.futures.as_completed(futuros), 1):
            # Um erro da API (falta de saldo, limite, fora do ar) para os pedidos novos, mas não derruba o script:
            # as respostas já feitas são guardadas e o site é publicado com o que tiver. Os pedidos cancelados
            # também passam por aqui (CancelledError), e são só pulados.
            try:
                r, aprovadas, motivos, reprovadas, (t_in, t_out) = futuro.result()
            except concurrent.futures.CancelledError:
                continue
            except RuntimeError as erro:
                if not parar:
                    print(f"  Erro na API, parando os pedidos novos: {erro}", flush=True)
                parar = True
                for outro in futuros:
                    outro.cancel()
                continue
            entrada, saida = entrada + t_in, saida + t_out
            for m, q in motivos.items():
                motivos_total[m] = motivos_total.get(m, 0) + q
            reprovadas_total += reprovadas
            guardadas[r["cnpj"]] = {"doc": r["doc"], "versao": versao(), "respostas": aprovadas,
                                    "gerado_em": time.strftime("%Y-%m-%d"), "falso": falso}
            respondidos += 1
            if n % 50 == 0:
                guardar()                               # de 50 em 50, para não perder nada se a rodada cair
                print(f"  {n}/{len(pendentes)} fundos respondidos", flush=True)
    guardar()
    with open(REPROVADAS, "w", encoding="utf-8") as arquivo:
        json.dump(reprovadas_total, arquivo, ensure_ascii=False, indent=1)

    etapa("Colocando nas páginas")
    por_cnpj = {r["cnpj"]: r for r in regulamentos}
    com_respostas = 0
    for nome in os.listdir(PAGINAS):
        cnpj = nome[:-5]
        r, g = por_cnpj.get(cnpj), guardadas.get(cnpj)
        bloco = None
        if r:
            valido = bool(g) and g.get("doc") == r["doc"] and g.get("falso", False) == falso
            bloco = {"link": r["link"], "recebido": r["recebido"].isoformat() if r["recebido"] else None,
                     "respostas": g["respostas"] if valido else []}
            com_respostas += bool(bloco["respostas"])
        caminho = os.path.join(PAGINAS, nome)
        with open(caminho, encoding="utf-8") as arquivo:
            pagina = json.load(arquivo)
        pagina["regulamento"] = bloco
        with open(caminho, "w", encoding="utf-8") as arquivo:
            json.dump(pagina, arquivo, ensure_ascii=False, separators=(",", ":"))

    custo = entrada / 1e6 * PRECO_ENTRADA + saida / 1e6 * PRECO_SAIDA
    milhar = lambda n: f"{n:,}".replace(",", ".")
    print(f"\nNesta rodada: {respondidos} fundos respondidos; {milhar(entrada)} tokens de entrada e {milhar(saida)} de "
          f"saída (cerca de US$ {custo:.2f}).".replace(f"{custo:.2f}", f"{custo:.2f}".replace(".", ",")))
    total = sum(len(g["respostas"]) for c, g in guardadas.items() if c in {r["cnpj"] for r in pendentes})
    if pendentes:
        print(f"Respostas aprovadas: {total} de {4 * respondidos} ({100 * total / max(1, 4 * respondidos):.0f}%).")
    if motivos_total:
        print("Respostas reprovadas pelo conferidor: " + "; ".join(f"{q} x {m}" for m, q in
                                                                    sorted(motivos_total.items(), key=lambda x: -x[1])))
        print(f"Algumas reprovadas (todas em {REPROVADAS}):")
        for rep in reprovadas_total[:6]:
            print(f"  {rep['cnpj']} {rep['id']} [{rep['motivo']}]: {rep['resposta']} {rep['explicacao']}")
            for t in rep["trechos"]:
                print(f"    trecho: \"{t[:250]}\"")
    exemplos = [r["cnpj"] for r in pendentes if guardadas.get(r["cnpj"], {}).get("respostas")][:2]
    for cnpj in exemplos:
        print(f"\nExemplo ({cnpj}):")
        for resp in guardadas[cnpj]["respostas"]:
            print(f"  {resp['pergunta']}: {resp['resposta']} {resp['explicacao']}")
            for t in resp["trechos"]:
                print(f"    trecho (p. {t['pagina']}): \"{t['texto'][:200]}\"")
    print(f"\nPáginas com o link do regulamento: {sum(1 for c in por_cnpj)}; com respostas: {com_respostas}. "
          f"Pronto em {(time.time() - COMECO) / 60:.1f} min.")


if __name__ == "__main__":
    main()