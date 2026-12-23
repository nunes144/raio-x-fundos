# raio-x-fundos

Site público e gratuito que mostra, para qualquer investidor, o raio-X do seu fundo de investimento: quanto ele
rendeu de verdade contra o CDI, se é consistente, quanto arrisca, o que tem dentro, se é só um "Ibovespa disfarçado"
e como se compara com fundos parecidos. Tudo com dados oficiais da CVM, atualizado sozinho todo dia, e explicado em
português simples.

**Análise informativa, não recomendação de investimento.** O site mostra fatos e comparações; não diz para comprar,
vender ou manter nenhum fundo.

## Regras do projeto

- **Só dados oficiais.** Cadastro, cotas, patrimônio e carteiras vêm do Portal de Dados Abertos da CVM; CDI e Selic,
  do Banco Central. Cada número mostra a fonte e a data.
- **O código calcula, a IA explica, o código confere.** Nenhum número escrito pela IA vai para o site sem bater com o
  número calculado.
- **Sem viés de sobrevivência.** Fundos que fecharam continuam na base e entram nas comparações.
- **Sem olhar o futuro.** Cada comparação usa só o que já era público na data.
- **Créditos da fonte.** Os dados da CVM são publicados sob a licença ODbL: o site cita a CVM como fonte, e uma base
  de dados derivada, se publicada, fica sob a mesma licença.

## Como rodar

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python src/explorar_cadastro.py
```

Os dados ficam em `data/` e as saídas em `outputs/`. As duas pastas não vão para o GitHub.

## Fases

| Fase | O que faz | Situação |
|---|---|---|
| 0 | Escopo e regras: quais fundos entram, quais métricas, como escrever para leigos sem recomendar | em andamento |
| 1 | Cadastro: juntar o formato antigo e o novo (fundo, classe e subclasse da RCVM 175) | |
| 2 | Cotas diárias: histórico de cota, patrimônio, aplicações, resgates e cotistas, conferido | |
| 3 | Métricas: retorno contra o CDI, consistência, risco, comparação com pares, viés de sobrevivência | |
| 4 | Carteira (CDA): o que tem dentro e o teste do "Ibovespa disfarçado" | |
| 5 | Site, primeira versão: busca e página do fundo no GitHub Pages | |
| 6 | Automação: GitHub Actions atualizando tudo todo dia | |
| 7 | IA: explicação de cada fundo com os números conferidos; busca nos regulamentos | |
| 8 | Uso real: medir o uso e avisar sobre mudanças importantes | |

## Por que a unidade é a classe de cotas

Desde a Resolução CVM 175, um fundo pode ter várias classes de cotas, e cada classe tem carteira, cota e regras
próprias, funcionando quase como um fundo separado. Para o investidor, "o meu fundo" é uma classe (ou uma subclasse,
quando a diferença é só a taxa ou o público). Por isso, o site analisa classes.

## Licença

Código sob a licença MIT. Dados: Portal de Dados Abertos da CVM, sob a licença ODbL.