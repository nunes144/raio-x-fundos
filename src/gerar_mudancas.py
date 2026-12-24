"""Fase 8: o que mudou nos fundos. Compara o retrato de hoje com o da rodada anterior e guarda as mudanças.

Roda no fim da atualização, depois de gerar_site.py, gerar_textos.py e ler_regulamentos.py, e lê só as páginas já
prontas (site/dados/fundos/<cnpj>.json). Para cada fundo, guarda um "retrato" com o que importa para quem investe:

- taxa de administração, taxa de performance e taxa de saída;
- aplicação mínima e prazo de resgate;
- gestora e administradora;
- o regulamento na CVM (um regulamento novo vira um aviso, com o link) e, quando o regulamento muda, as respostas
  das quatro perguntas (exterior, crédito privado, alavancagem, resgate) que mudaram junto;
- se o fundo entrou ou saiu do site.

A cada rodada, o retrato novo é comparado com o anterior (data/textos/historico/retrato.json, dentro da pasta que o
GitHub Actions guarda no cache) e cada diferença vira uma mudança, com a data, o valor de antes e o de agora. As
mudanças dos últimos 180 dias ficam em data/textos/historico/mudancas.json; as dos últimos 90 vão para o site, numa
lista geral (site/dados/mudancas.json, a página "O que mudou") e na página de cada fundo (campo "mudancas").

Cuidados para não dar alarme falso:
- um campo que ficou vazio (a CVM não informou naquele dia) não conta como mudança, nem a volta dele;
- se um mesmo campo mudar em mais de 10% dos fundos de uma vez, isso quase sempre é uma mudança no arquivo da CVM,
  não nos fundos: o campo é pulado naquela rodada, com um aviso no resumo;
- na primeira rodada (sem retrato anterior), nada é registrado: o retrato só é guardado.

Uso (de dentro da pasta raio-x-fundos, depois dos outros scripts):
    python -u src/gerar_mudancas.py | Tee-Object saida_fase8a.txt
"""
import datetime
import json
import os

PAGINAS = "site/dados/fundos"
INDICE = "site/dados/indice.json"
GERAL = "site/dados/geral.json"
PASTA = "data/textos/historico"
RETRATO = os.path.join(PASTA, "retrato.json")
HISTORICO = os.path.join(PASTA, "mudancas.json")
SAIDA = "site/dados/mudancas.json"
DIAS_GUARDADOS = 180
DIAS_NO_SITE = 90
LIMITE_SUSPEITO = 0.10           # mais que isso dos fundos mudando o mesmo campo no mesmo dia = problema nos dados

ROTULOS = {
    "taxa_adm": "Taxa de administração",
    "taxa_performance": "Taxa de performance",
    "taxa_saida": "Taxa de saída",
    "aplicacao_minima": "Aplicação mínima",
    "resgate": "Prazo de resgate",
    "gestor": "Gestora",
    "administrador": "Administradora",
    "regulamento": "Regulamento novo na CVM",
    "entrou": "Entrou no site",
    "saiu": "Saiu do site",
}


def numero(valor, casas=2):
    texto = f"{valor:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return texto.rstrip("0").rstrip(",") if "," in texto else texto


def reais(valor):
    if valor >= 1e6:
        return f"R$ {numero(valor / 1e6, 1)} milhões"
    return f"R$ {numero(valor, 0)}"


def retrato(f):
    """O que comparamos de um fundo, já escrito como aparece na página (None = a CVM não informou)."""
    if f.get("taxa_adm_nao_separada"):
        taxa_adm = "não informada separadamente"
    else:
        taxa_adm = None if f.get("taxa_adm") is None else f"{numero(f['taxa_adm'])}% ao ano"
    if f.get("tem_taxa_performance") is None:
        performance = None
    elif f["tem_taxa_performance"]:
        indice = f.get("indice_performance") or "outro índice"
        performance = f"{numero(f.get('taxa_performance') or 0, 1)}% do que passar de {indice}"
    else:
        performance = "não cobra"
    resgate = None
    if f.get("dias_pagamento_resgate") is not None:
        resgate = (f"dinheiro em D+{f['dias_pagamento_resgate']} (cota de D+{f.get('dias_cotizacao_resgate') or 0})")
    regulamento = f.get("regulamento") or {}
    return {
        "nome": f["nome"],
        "taxa_adm": taxa_adm,
        "taxa_performance": performance,
        "taxa_saida": None if f.get("tem_taxa_saida") is None else ("cobra" if f["tem_taxa_saida"] else "não cobra"),
        "aplicacao_minima": None if f.get("aplicacao_minima") is None else reais(f["aplicacao_minima"]),
        "resgate": resgate,
        "gestor": f.get("gestor") or None,
        "administrador": f.get("administrador") or None,
        "regulamento": regulamento.get("link"),
        "regulamento_recebido": regulamento.get("recebido"),
        "respostas": {r["pergunta"]: r["resposta"] for r in regulamento.get("respostas") or [] if r.get("resposta")},
    }


def comparar(antes, agora):
    """Lista de (campo, antes, agora, extra) de um fundo que estava nos dois retratos."""
    saida = []
    for campo in ("taxa_adm", "taxa_performance", "taxa_saida", "aplicacao_minima", "resgate", "gestor",
                  "administrador"):
        a, b = antes.get(campo), agora.get(campo)
        if a is not None and b is not None and a != b:
            saida.append((campo, a, b, None))
    if antes.get("regulamento") and agora.get("regulamento") and antes["regulamento"] != agora["regulamento"]:
        mudou = [f"{p}: antes \"{antes['respostas'][p]}\", agora \"{r}\""
                 for p, r in agora["respostas"].items() if p in antes["respostas"] and antes["respostas"][p] != r]
        saida.append(("regulamento", antes.get("regulamento_recebido"), agora.get("regulamento_recebido"),
                      {"link": agora["regulamento"], "respostas_que_mudaram": mudou}))
    return saida


def main():
    if not os.path.exists(INDICE):
        raise SystemExit("Rode antes: python -u src/gerar_site.py")
    os.makedirs(PASTA, exist_ok=True)
    with open(GERAL, encoding="utf-8") as arquivo:
        hoje = json.load(arquivo)["data_referencia"]            # a data dos dados, não a do computador
    with open(INDICE, encoding="utf-8") as arquivo:
        ordem = [f["c"] for f in json.load(arquivo)]

    print(f"Lendo as páginas de {len(ordem)} fundos (dados de {hoje})...", flush=True)
    paginas, novo = {}, {}
    for cnpj in ordem:
        with open(os.path.join(PAGINAS, f"{cnpj}.json"), encoding="utf-8") as arquivo:
            paginas[cnpj] = json.load(arquivo)
        novo[cnpj] = retrato(paginas[cnpj])

    anterior, data_anterior, inicio = {}, None, hoje
    if os.path.exists(RETRATO):
        with open(RETRATO, encoding="utf-8") as arquivo:
            guardado = json.load(arquivo)
        anterior, data_anterior = guardado["fundos"], guardado["data"]
        inicio = guardado.get("inicio", data_anterior)        # o dia em que a comparação começou
    historico = []
    if os.path.exists(HISTORICO):
        with open(HISTORICO, encoding="utf-8") as arquivo:
            historico = json.load(arquivo)

    novas = []
    if not anterior:
        print("  Primeira rodada: guardando o retrato de hoje; as mudanças começam a aparecer a partir da próxima.")
    elif data_anterior == hoje:
        print(f"  Os dados ainda são de {hoje}, os mesmos da rodada anterior: nada a comparar.")
    else:
        candidatas = {}
        for cnpj, agora in novo.items():
            if cnpj in anterior:
                for campo, a, b, extra in comparar(anterior[cnpj], agora):
                    candidatas.setdefault(campo, []).append((cnpj, agora["nome"], a, b, extra))
            else:
                candidatas.setdefault("entrou", []).append((cnpj, agora["nome"], None, None, None))
        for cnpj, antes in anterior.items():
            if cnpj not in novo:
                candidatas.setdefault("saiu", []).append((cnpj, antes["nome"], None, None, None))
        for campo, lista in candidatas.items():
            if len(lista) > LIMITE_SUSPEITO * len(novo):
                print(f"  Aviso: {ROTULOS[campo]} mudou em {len(lista)} fundos de uma vez; parece mudança no arquivo "
                      f"da CVM, então foi pulado nesta rodada.")
                continue
            for cnpj, nome, a, b, extra in lista:
                mudanca = {"data": hoje, "cnpj": cnpj, "nome": nome, "campo": campo, "rotulo": ROTULOS[campo],
                           "antes": a, "agora": b, "no_site": cnpj in novo}
                if extra:
                    mudanca.update(extra)
                novas.append(mudanca)
        print(f"  Comparando {data_anterior} com {hoje}: {len(novas)} mudanças.")
        for rotulo in sorted({m["rotulo"] for m in novas}):
            print(f"    {sum(1 for m in novas if m['rotulo'] == rotulo)} x {rotulo}")

    # Guarda o retrato só quando os dados são de um dia novo (ou é o primeiro), para comparar sempre dia com dia.
    if data_anterior != hoje:
        with open(RETRATO, "w", encoding="utf-8") as arquivo:
            json.dump({"inicio": inicio, "data": hoje, "fundos": novo}, arquivo, ensure_ascii=False)
    limite = (datetime.date.fromisoformat(hoje) - datetime.timedelta(days=DIAS_GUARDADOS)).isoformat()
    historico = [m for m in historico if m["data"] >= limite] + novas
    historico.sort(key=lambda m: (m["data"], m["nome"]), reverse=True)
    with open(HISTORICO, "w", encoding="utf-8") as arquivo:
        json.dump(historico, arquivo, ensure_ascii=False, indent=1)

    # Para o site: a lista geral dos últimos 90 dias e, em cada página, as mudanças daquele fundo.
    corte = (datetime.date.fromisoformat(hoje) - datetime.timedelta(days=DIAS_NO_SITE)).isoformat()
    recentes = [m for m in historico if m["data"] >= corte]
    for m in recentes:
        m["no_site"] = m["cnpj"] in novo
    with open(SAIDA, "w", encoding="utf-8") as arquivo:
        json.dump({"acompanhando_desde": inicio, "atualizado": hoje, "dias": DIAS_NO_SITE, "mudancas": recentes},
                  arquivo, ensure_ascii=False, separators=(",", ":"))
    por_fundo = {}
    for m in recentes:
        por_fundo.setdefault(m["cnpj"], []).append(m)
    for cnpj, pagina in paginas.items():
        pagina["mudancas"] = por_fundo.get(cnpj, [])
        with open(os.path.join(PAGINAS, f"{cnpj}.json"), "w", encoding="utf-8") as arquivo:
            json.dump(pagina, arquivo, ensure_ascii=False, separators=(",", ":"))

    print(f"\nNo site: {len(recentes)} mudanças dos últimos {DIAS_NO_SITE} dias, em {len(por_fundo)} fundos.")
    for m in novas[:8]:
        print(f"  {m['nome'][:55]}: {m['rotulo']}" + (f": {m['antes']} -> {m['agora']}" if m["antes"] else ""))


if __name__ == "__main__":
    main()