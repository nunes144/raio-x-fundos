# Raio-X dos Fundos

Site público e gratuito que mostra, para qualquer investidor, o raio-X do seu fundo de investimento: quanto ele
rendeu de verdade contra o CDI, se é consistente, quanto arrisca, onde o dinheiro está de fato, se é só um "Ibovespa
disfarçado" e como se compara com fundos parecidos. Tudo com dados oficiais da CVM, atualizado sozinho todo dia, e
explicado em português simples.

**Site: https://nunes144.github.io/raio-x-fundos/** (atualizado sozinho de segunda a sábado de manhã)

**Análise informativa, não recomendação de investimento.** O site mostra fatos e comparações; não diz para comprar,
vender ou manter nenhum fundo.

## Regras do projeto

- **Só dados oficiais.** Cadastro, cotas, patrimônio e carteiras vêm do Portal de Dados Abertos da CVM; CDI e Selic,
  do Banco Central. Cada número mostra a fonte e a data.
- **O código calcula, a IA explica, o código confere.** Nenhum número escrito pela IA vai para o site sem bater com o
  número calculado.
- **Sem esconder o viés de sobrevivência.** Fundos que fecharam continuam na base; o site mostra, ao lado de cada
  comparação, quantos fundos do grupo ficaram pelo caminho e como iam antes de fechar.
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
python -u src/calcular_sobrevivencia.py
python -u src/calcular_parecido_indice.py
python -u src/gerar_site.py
python -u src/gerar_textos.py        (precisa da variável ANTHROPIC_API_KEY; sem ela, pula os textos novos)
python -u src/ler_regulamentos.py    (também usa a ANTHROPIC_API_KEY; sem ela, só baixa os regulamentos)
python -u src/gerar_mudancas.py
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
| 3 | Métricas: retorno contra o CDI, consistência, risco, comparação com pares, viés de sobrevivência | feita |
| 4 | Carteira (CDA): fundos espelho, fundos que recebem o dinheiro de outros fundos e o teste do "Ibovespa disfarçado" | feita |
| 5 | Site, primeira versão: busca e página do fundo no GitHub Pages | feita |
| 6 | Automação: GitHub Actions atualizando tudo todo dia | feita |
| 7 | IA: explicação de cada fundo com os números conferidos; busca nos regulamentos | feita (textos dos fundos e perguntas aos regulamentos) |
| 8 | Uso real: medir o uso e avisar sobre mudanças importantes | feita |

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

**Viés de sobrevivência.** O ranking compara cada fundo com os que existem hoje, mas muitos ficam pelo caminho.
`src/investigar_sobreviventes.py` e `src/calcular_sobrevivencia.py` usam o informe diário (que guarda também os fundos
que fecharam) e os cadastros novo e antigo da CVM para medir isso. Das classes parecidas com as do site que tinham
R$ 10 milhões ou mais há 5 anos, fecharam ou foram incorporadas 51% dos multimercados, 31% dos fundos de ações e 16%
dos de renda fixa (em 3 anos: 34%, 16% e 8%; em 12 meses, quase nenhuma). E quem fechou costumava ir mal: no último
ano antes de fechar, estava em média no percentil 34 a 43 do grupo, e cerca de dois terços abaixo do meio. Então o
grupo dos sobreviventes é melhor do que o grupo completo era. O site não muda o percentil, mas mostra esses números
ao lado da comparação: ficar no meio dos que sobraram vale um pouco mais do que parece. Os fundos de condomínio
fechado (que acabam no vencimento) não contam como fechamento.

## Fase 4: as carteiras e os fundos espelho

`src/baixar_carteiras.py` baixa a carteira mensal dos fundos (CDA) e acha os **fundos espelho**: fundos de cotas com
95% ou mais do patrimônio num único outro fundo. São 3 mil classes do site, mais de um terço delas; o fundo
principal com mais espelhos tem 35. No ranking, um fundo e os seus espelhos formam uma **família** e contam uma vez só (as
6.062 classes do ranking de 12 meses são 3.901 famílias); no site, cada espelho aponta para o fundo principal, e o
principal lista os seus espelhos.

**Fundos que recebem o dinheiro de outros fundos.** Quando 90% ou mais do patrimônio de um fundo vem de outros fundos
(1.845 classes do site), quem investe de fato entra por um desses fundos. A aplicação mínima, as taxas e os prazos da
página do fundo principal (às vezes R$ 0 e D+0) são as condições para os fundos que investem nele, não para a pessoa;
a página avisa isso.

**O teste do "Ibovespa disfarçado".** `src/calcular_parecido_indice.py` mede, semana a semana, o quanto cada fundo
de ações andou junto com o Ibovespa em 12 meses e 3 anos: o R² (quanto do sobe e desce acompanhou o índice), o beta e
a distância do índice (tracking error). Semana a semana, e não dia a dia, porque muitos fundos de ações usam a cota
de abertura. Um fundo ganha o aviso quando fica a 4% ao ano ou menos do Ibovespa (com R² de 92% ou mais), não é um
fundo de índice declarado e cobra 1% ao ano ou mais. Em dezembro de 2026 foram 37 de 966 fundos ativos, quase todos
fundos de ações tradicionais de bancos, alguns cobrando 4% ao ano; os fundos de índice do Ibovespa cobram, na
mediana, 0,93%. O aviso só mostra os números: quem lê decide se a taxa vale.

## Fase 5: o site

`src/gerar_site.py` escreve os dados do site em `site/dados/` (um arquivo por fundo, mais a lista da busca), e as
páginas em `site/` leem esses arquivos. É um site estático: sem servidor e sem banco de dados no ar. Cada página
mostra os números com uma frase explicando o que querem dizer, a posição entre fundos parecidos, o gráfico de
"quanto viraram R$ 100", custos e prazos, e avisos automáticos (fundo pequeno, histórico curto, informe atrasado,
salto de cota suspeito, taxa não informada separadamente, fundo que recebe o dinheiro de outros fundos, fundo parecido
com o Ibovespa).

## Fase 6: no ar, todo dia

O GitHub Actions (`.github/workflows/atualizar.yml`) roda de segunda a sábado às 8h17 de Brasília: baixa só o que
falta (os dados dos dias anteriores ficam guardados no cache do GitHub), roda as Fases 1 a 5 e publica no GitHub
Pages. Antes de publicar, `src/conferir_site.py` confere o número de fundos, a data dos dados, o CDI de 12 meses, a
fração de fundos com 12 meses de dados e o % do CDI mediano dos 5 maiores fundos de renda fixa; se algo vier
absurdo, nada é publicado e o site continua com a versão anterior.

## Fase 7: o texto de cada fundo

`src/gerar_textos.py` escreve, para cada fundo, um parágrafo curto em português simples ("Em poucas palavras", no
topo da página), com o Claude Haiku 5.5 da Anthropic. A regra é a do projeto: o código calcula, a IA explica, o código
confere.

- **Ficha.** A IA não vê o banco de dados: recebe só uma ficha com números já calculados, escritos como na página
  ("+12,6%", "90% do CDI", "1,25% ao ano"), a posição no grupo em palavras ("entre os 25% que menos renderam") e os
  avisos do fundo.
- **Regras.** Só fatos da ficha; nada sobre estratégia ou carteira (a ficha não diz); sem recomendar, sem prever, sem
  datas; de 3 a 5 frases.
- **Conferência.** Todo número do texto precisa estar na ficha; palavras de recomendação ou previsão ("recomendo",
  "compre", "vai subir", "garantido", "vale a pena") reprovam o texto; tamanho e formato também são checados. Um texto
  reprovado ganha uma segunda tentativa e, se falhar de novo, a página fica sem texto. No primeiro teste, a conferência
  barrou um número que a IA tinha calculado por conta própria.
- **Custo.** Os textos ficam guardados e só são refeitos quando muda a faixa no grupo, um aviso ou as taxas, ou quando
  os números mudaram e o texto tem 7 dias. Cada texto custa uma fração de centavo de dólar; o GitHub Actions faz até
  1.000 por dia, dos maiores fundos para os menores. A chave da API fica nos Secrets do repositório, nunca no código.

## Fase 7: o que diz o regulamento

`src/ler_regulamentos.py` responde, para cada fundo, quatro perguntas sobre o regulamento: **exterior** (pode
investir lá fora? até quanto?), **crédito privado** (até quanto? há limite por emissor?), **alavancagem e
derivativos** (só proteção ou também para aumentar a exposição?) e **resgate e saída** (carência, taxa de saída,
regras para fechar o fundo a resgates). A investigação (`src/investigar_regulamentos.py`) mostrou que 99,9% das
classes do site têm regulamento nos dados abertos da CVM, com link para o arquivo, e que o texto sai dos PDFs sem OCR.

- **Download.** A lista de documentos da CVM aponta o regulamento mais recente de cada classe. O script baixa só os
  novos ou que mudaram, com um segundo de pausa entre um e outro, e guarda o texto comprimido. Lê PDF, DOCX e o PDF
  em base64 do Fundos.NET.
- **Respostas com prova.** A IA responde cada pergunta com uma resposta curta, uma explicação e até 5 trechos copiados
  do regulamento. O código procura cada trecho no texto, letra por letra (ignorando espaços e pontuação, que a leitura
  do PDF bagunça; numa tabela, aceita pedaços próximos fora de ordem, porque o PDF às vezes troca a ordem das
  colunas). A página mostra o trecho como está no documento, com o número da página, e não como a IA copiou.
- **Conferência.** Todo número da resposta precisa estar nos trechos (20,00% e 20% contam como o mesmo número);
  palavras de recomendação ou previsão reprovam. Resposta reprovada não vai para o site. Na primeira rodada completa,
  com os 600 maiores fundos, 91% das respostas passaram (2.175 de 2.400); as reprovadas eram quase todas prazos ou
  limites que a IA citou sem copiar o trecho que os comprova.
- **Custo.** Um regulamento tem uns 26 mil tokens. Cada rodada responde até 600 fundos por uns US$ 2; os 8 mil
  fundos ficam prontos em umas duas semanas, por uns US$ 25 no total. Depois, só os regulamentos que mudarem são lidos
  de novo. Os pedidos à IA são segurados para ficar abaixo do limite de tokens por minuto da conta da API, e um erro da
  API não derruba a rodada: as respostas já feitas são guardadas e o site é publicado com o que tiver.

## Fase 8: o que mudou nos fundos

`src/gerar_mudancas.py` compara, a cada atualização, o que cada fundo informa à CVM com o dia anterior: taxa de
administração, de performance e de saída, aplicação mínima, prazo de resgate, gestora, administradora, regulamento
novo (com as respostas às quatro perguntas que mudaram junto) e fundos que entraram ou saíram do site. As mudanças dos
últimos 90 dias aparecem na página "O que mudou nos fundos" e na página de cada fundo.

Para não dar alarme falso, um campo que a CVM deixou de informar num dia não conta como mudança, e um campo que mude
em mais de 10% dos fundos de uma vez (quase sempre uma mudança no arquivo da CVM, não nos fundos) é pulado naquela
rodada. O retrato do dia anterior fica guardado no cache do GitHub Actions; se o cache se perder, a comparação
recomeça no dia seguinte.

**Medir o uso.** As páginas contam as visitas com o [GoatCounter](https://www.goatcounter.com), que não usa cookies
nem guarda dados pessoais; o rodapé do site avisa isso. O painel (raio-x-fundos.goatcounter.com) mostra quantas
pessoas usam o site e quais fundos elas mais abrem, porque o endereço da página de cada fundo leva o CNPJ.

## Por que a unidade é a classe de cotas

Desde a Resolução CVM 175, um fundo pode ter várias classes de cotas, e cada classe tem carteira, cota e regras
próprias, funcionando quase como um fundo separado. Para o investidor, "o meu fundo" é uma classe (ou uma subclasse,
quando a diferença é só a taxa ou o público). Por isso, o site analisa classes.

## Licença

Código sob a licença MIT. Dados: Portal de Dados Abertos da CVM, sob a licença ODbL; os dados derivados publicados
no site (pasta `site/dados/`) ficam sob a mesma licença ODbL. CDI e dólar: Banco Central do Brasil. Ibovespa: B3.
