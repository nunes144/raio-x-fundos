# raio-x-fundos

Site público e gratuito que mostra, para qualquer investidor, o raio-X do seu fundo de investimento: quanto ele
rendeu de verdade contra o CDI, se é consistente, quanto arrisca, o que tem dentro, se é só um "Ibovespa disfarçado"
e como se compara com fundos parecidos. Tudo com dados oficiais da CVM, atualizado sozinho todo dia, e explicado em
português simples.

**Site: https://nunes144.github.io/raio-x-fundos/** (atualizado sozinho de segunda a sábado de manhã)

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
python src/montar_cadastro.py
python -u src/baixar_informes.py
python -u src/montar_cotas.py
python -u src/baixar_referencias.py
python -u src/baixar_carteiras.py
python -u src/calcular_metricas.py
python -u src/gerar_site.py
python -u src/conferir_site.py
python -m http.server 8000 --directory site
```

Depois do último comando, o site fica em http://localhost:8000. No GitHub, o arquivo
`.github/workflows/atualizar.yml` faz tudo isso sozinho todo dia e publica no GitHub Pages.

Os dados ficam em `data/` e as saídas em `outputs/`. As duas pastas não vão para o GitHub.

## Fases

| Fase | O que faz | Situação |
|---|---|---|
| 0 | Escopo e regras: quais fundos entram, quais métricas, como escrever para leigos sem recomendar | feita |
| 1 | Cadastro: uma linha por classe, com fundo, gestor, taxas, aplicação mínima e prazo de resgate | feita |
| 2 | Cotas diárias: histórico de cota, patrimônio, aplicações, resgates e cotistas, conferido | feita |
| 3 | Métricas: retorno contra o CDI, consistência, risco, comparação com pares, viés de sobrevivência | feita (falta o viés de sobrevivência no ranking) |
| 4 | Carteira (CDA): o que tem dentro e o teste do "Ibovespa disfarçado" | em andamento (fundos espelho feitos) |
| 5 | Site, primeira versão: busca e página do fundo no GitHub Pages | feita |
| 6 | Automação: GitHub Actions atualizando tudo todo dia | feita |
| 7 | IA: explicação de cada fundo com os números conferidos; busca nos regulamentos | |
| 8 | Uso real: medir o uso e avisar sobre mudanças importantes | |

## Fase 0: o escopo

O cadastro da CVM (dezembro de 2026) tem 37.240 classes de cotas; 25.364 são FIF (os fundos "comuns") em
funcionamento. Entram no site as classes FIF abertas e não exclusivas, para o público geral ou qualificado, de renda
fixa, multimercado, ações ou cambial: cerca de 8 mil classes. Ficam fora os fundos exclusivos e os para investidor
profissional (que quase ninguém pode comprar), os de previdência na primeira versão (só se compram por um plano
PGBL/VGBL) e os FMP-FGTS. Fundos encerrados continuam na base, para as comparações não terem viés de sobrevivência.

O dinheiro é muito concentrado: 104 classes somam metade do patrimônio dos candidatos e 1.643 somam 90%. Os fundos de
cotas (que investem em outro fundo) entram no site, mas o patrimônio deles não é somado duas vezes.

Cada fundo é comparado com a sua referência (CDI para renda fixa e multimercado, Ibovespa para ações, dólar para
cambial, sempre também com o CDI) e com os fundos parecidos, pela classificação ANBIMA. O site não dá nota nem
estrelas: mostra fatos e a posição do fundo no grupo. Todas as decisões, com o motivo, estão em `config/escopo.json`.

## Fase 1: o cadastro

`src/montar_cadastro.py` monta a tabela `classes`: uma linha por classe FIF, com o fundo, o gestor, o administrador,
as subclasses, as taxas e as condições de aplicação e resgate, e o motivo de cada classe que fica fora do site. Ficam
no site cerca de 8,1 mil classes (R$ 5,9 trilhões): 5 mil para o público geral e 3 mil para investidores qualificados.

O que apareceu no caminho:

- **Fundos repetidos.** O arquivo de fundos da CVM tem uma linha por gestor, então um fundo com dois gestores aparecia
  duas vezes. Os gestores agora são juntados numa linha só ("A / B"), e o script confere que nenhuma classe se repete.
- **Previdência escondida.** Muitos fundos de previdência não têm classificação ANBIMA de previdência: são os FIEs das
  seguradoras (por trás dos planos PGBL e VGBL) e os fundos "previdenciários" dos regimes próprios de servidores. A
  regra também olha o nome do fundo e o gestor, e tirou do site mais de R$ 100 bilhões que não são vendidos ao
  investidor comum.
- **Taxas.** A lâmina cobre menos de 20% das classes; o extrato de informações da CVM cobre cerca de 90% e é a fonte
  das taxas, da aplicação mínima e do prazo de resgate. Em uma de cada seis classes a taxa de administração vem zerada,
  porque desde a RCVM 175 ela pode estar dividida entre administração, gestão e distribuição: o site mostra "não
  informada separadamente", nunca 0%. O retorno não depende disso, porque a cota já é líquida de todas as taxas.
- **Histórico.** Os fundos adaptados à RCVM 175 saíram do cadastro antigo, e a data de início da classe é a do regime
  novo. A ligação com o passado de cada fundo foi resolvida na Fase 2, pela série de cotas do informe diário.

## Fase 2: as cotas

`src/baixar_informes.py` baixa o informe diário da CVM desde janeiro de 2021 (36,6 milhões de linhas, um arquivo
Parquet por mês) e `src/montar_cotas.py` monta a tabela `cotas`: uma linha por classe por dia útil, com cota,
patrimônio, captação, resgate, cotistas e o retorno do dia. São 9,4 milhões de linhas de 8,3 mil classes (as do site e
as encerradas, para as comparações não terem viés de sobrevivência).

As regras de limpeza saíram de uma investigação dos dados (`src/investigar_informe.py`), não de chute:

- **Histórico.** Em 91% do patrimônio do site, o CNPJ continuou o mesmo na adaptação à RCVM 175 e a série já vem
  ligada. Quase todas as outras classes são fundos novos de verdade; só 26 (R$ 11 bilhões) são adaptadas com a série
  começando na classe nova, e aparecem com o histórico que têm.
- **Linhas repetidas.** Desde outubro de 2024, um fundo de classe única informa duas linhas com o mesmo CNPJ: a do
  fundo e a da classe. A da classe é a certa (a do fundo chega a ter valores absurdos).
- **Cotas zeradas** saem: quase todas são de fundos fechando.
- **Erros de um dia** (a cota pula mais de 30% e volta no dia seguinte) saem.
- **Saltos grandes que ficam.** Em 26/10/2026, primeiro pregão depois do segundo turno, o Ibovespa caiu 13,88% e o
  índice de small caps 26,92%; 158 classes caíram mais de 30% no mesmo dia. Apagar esses saltos esconderia o risco
  real dos fundos. Um salto num dia em que 10 ou mais classes saltaram junto é de mercado; os outros ficam marcados
  como suspeitos, para revisão, sem serem apagados.

Conferências: nenhum dia repetido, nenhuma cota zerada, e os grandes fundos DI renderam de 14,1% a 14,3% em 12 meses,
perto do CDI do período.

## Fase 3: as métricas

`src/baixar_referencias.py` baixa o CDI e o dólar (PTAX) do Banco Central e o Ibovespa da B3, e monta um índice do
CDI acumulado: o CDI rendido entre duas datas é a divisão dos dois índices, como a cota de um fundo.
`src/calcular_metricas.py` calcula, para cada classe, em 12, 36 e 60 meses:

- **retorno** e **% do CDI**, e a diferença para a referência (Ibovespa para ações, dólar para cambial);
- **oscilação** (volatilidade anualizada) e **pior queda** (a maior perda de um pico até o ponto mais baixo seguinte);
- **posição entre fundos parecidos** (percentil no grupo ANBIMA; 100 = melhor). Entram no ranking só as classes com a
  janela completa e pelo menos R$ 10 milhões, em grupos com pelo menos 10 famílias de fundos;
- **consistência**: em quantas janelas de 12 meses, nos últimos 5 anos, o fundo ganhou da sua referência.

O que os números mostram (dezembro de 2026): só 37% dos fundos de ações ganharam do Ibovespa em 12 meses; a mediana
dos fundos de renda fixa conservadores fica em 98% do CDI; e o fundo DI típico perde do CDI em 3 de cada 4 janelas de
12 meses, porque a taxa come a diferença.

## Fase 4: as carteiras e os fundos espelho

`src/baixar_carteiras.py` baixa a carteira mensal dos fundos (CDA) e acha os **fundos espelho**: fundos de cotas com
95% ou mais do patrimônio num único outro fundo. São 3 mil classes do site, mais de um terço delas; o fundo
principal com mais espelhos tem 35. No ranking, um fundo e os seus espelhos formam uma **família** e contam uma vez só (as
6.062 classes do ranking de 12 meses são 3.901 famílias); no site, cada espelho aponta para o fundo principal, e o
principal lista os seus espelhos.

## Fase 5: o site

`src/gerar_site.py` escreve os dados do site em `site/dados/` (um arquivo por fundo, mais a lista da busca), e as
páginas em `site/` leem esses arquivos. É um site estático: sem servidor e sem banco de dados no ar. Cada página
mostra os números com uma frase explicando o que querem dizer, a posição entre fundos parecidos, o gráfico de
"quanto viraram R$ 100", custos e prazos, e avisos automáticos (fundo pequeno, histórico curto, informe atrasado,
salto de cota suspeito, taxa não informada separadamente).

## Fase 6: no ar, todo dia

O GitHub Actions (`.github/workflows/atualizar.yml`) roda de segunda a sábado às 8h17 de Brasília: baixa só o que
falta (os dados dos dias anteriores ficam guardados no cache do GitHub), roda as Fases 1 a 5 e publica no GitHub
Pages. Antes de publicar, `src/conferir_site.py` confere o número de fundos, a data dos dados, o CDI de 12 meses e o
maior fundo de renda fixa; se algo vier absurdo, nada é publicado e o site continua com a versão anterior.

## Por que a unidade é a classe de cotas

Desde a Resolução CVM 175, um fundo pode ter várias classes de cotas, e cada classe tem carteira, cota e regras
próprias, funcionando quase como um fundo separado. Para o investidor, "o meu fundo" é uma classe (ou uma subclasse,
quando a diferença é só a taxa ou o público). Por isso, o site analisa classes.

## Licença

Código sob a licença MIT. Dados: Portal de Dados Abertos da CVM, sob a licença ODbL; os dados derivados publicados
no site (pasta `site/dados/`) ficam sob a mesma licença ODbL. CDI e dólar: Banco Central do Brasil. Ibovespa: B3.