"""Fase 6: confere os dados do site antes de publicar. Se alguma conferência falhar, o script termina com erro e o
GitHub Actions NÃO publica: o site no ar continua com a versão do dia anterior. Assim, um dia em que a CVM ou o
Banco Central mandarem dados quebrados não vira um site com números errados.

Conferências (os limites são largos de propósito: pegam o absurdo, não a variação normal):
1. Pelo menos 7.000 fundos na busca, e um arquivo de página para cada um.
2. Dados recentes: o último dia com cota tem no máximo 10 dias (feriados de fim de ano incluídos).
3. CDI de 12 meses entre 4% e 30% ao ano.
4. Pelo menos 70% dos fundos com retorno de 12 meses.
5. Os 5 maiores fundos de renda fixa com 12 meses de histórico: a mediana deles fica entre 85% e 115% do CDI (fundos
   DI grandes ficam perto de 100%; muito longe disso, alguma conta quebrou). Usa a mediana de 5, e não só o maior,
   porque um fundo de aplicação automática pode render bem menos que o CDI sem que nada esteja errado.

Uso (de dentro da pasta raio-x-fundos, depois de gerar_site.py):
    python -u src/conferir_site.py
"""
import datetime
import json
import os
import sys

DADOS = "site/dados"


def ler(caminho):
    with open(os.path.join(DADOS, caminho), encoding="utf-8") as arquivo:
        return json.load(arquivo)


def main():
    resultados = []

    def conferir(nome, ok, detalhe):
        resultados.append(ok)
        print(f"  [{'ok' if ok else 'FALHOU'}] {nome}: {detalhe}")

    try:
        geral, indice = ler("geral.json"), ler("indice.json")
    except (OSError, ValueError) as erro:
        print(f"Não consegui ler os dados do site ({erro}). Rode antes: python src/gerar_site.py")
        sys.exit(1)
    paginas = len(os.listdir(os.path.join(DADOS, "fundos")))
    print("Conferindo os dados do site antes de publicar:")
    conferir("fundos na busca", len(indice) >= 7000 and paginas == len(indice),
             f"{len(indice)} fundos na busca e {paginas} páginas (mínimo 7.000, e os dois números iguais)")
    data_ref = datetime.date.fromisoformat(geral["data_referencia"])
    idade = (datetime.date.today() - data_ref).days
    conferir("dados recentes", idade <= 10, f"último dia com cota: {data_ref} ({idade} dias atrás; máximo 10)")
    cdi = next((r["cdi"] for r in geral["referencias"] if r["meses"] == 12), None)
    conferir("CDI de 12 meses", cdi is not None and 0.04 <= cdi <= 0.30,
             f"{100 * cdi:.2f}% (entre 4% e 30%)" if cdi is not None else "não encontrado")
    com_12m = sum(1 for f in indice if f["r"] is not None) / max(len(indice), 1)
    conferir("fundos com 12 meses", com_12m >= 0.70, f"{100 * com_12m:.0f}% dos fundos (mínimo 70%)")
    renda_fixa = sorted((f for f in indice if f["t"] == "Renda Fixa" and f["r"] is not None and f["p"]),
                        key=lambda f: f["p"], reverse=True)[:5]
    pcts = []
    for f in renda_fixa:
        doze = next((j for j in ler(os.path.join("fundos", f"{f['c']}.json"))["janelas"] if j["meses"] == 12), {})
        if doze.get("pct_cdi") is not None:
            pcts.append(doze["pct_cdi"])
    if pcts:
        mediana = sorted(pcts)[len(pcts) // 2]
        conferir("maiores fundos de renda fixa", 0.85 <= mediana <= 1.15,
                 f"mediana de {len(pcts)} fundos: {100 * mediana:.0f}% do CDI (entre 85% e 115%)")
    else:
        conferir("maiores fundos de renda fixa", False, "nenhum fundo de renda fixa com 12 meses")
    if all(resultados):
        print("Tudo certo: pode publicar.")
    else:
        print("Alguma conferência falhou: o site NÃO será atualizado hoje (continua a versão anterior).")
        sys.exit(1)


if __name__ == "__main__":
    main()