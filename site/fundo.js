// raio-x-fundos: a página de um fundo. Lê dados/fundos/<cnpj>.json e monta tudo em português simples.
const NOME_JANELA = { 12: "12 meses", 36: "3 anos", 60: "5 anos" };
const PUBLICO = { "Público Geral": "Público geral", "Qualificado": "Investidor qualificado" };
let fundo = null;

function cartao(rotulo, valor, explica, classe = "") {
  return `<div class="cartao"><div class="rotulo">${rotulo}</div>
    <div class="valor ${classe}">${valor}</div><div class="explica">${explica}</div></div>`;
}

function barra(percentil, esquerda, direita) {
  return `<div class="barra"><div class="marcador" style="left:${percentil}%"></div></div>
    <div class="barra-legenda"><span>${esquerda}</span><span>${direita}</span></div>`;
}

function cartoes(j) {
  const nome = NOME_JANELA[j.meses];
  const anual = j.meses > 12 ? ` (${pct(j.retorno_anual)} ao ano)` : "";
  let html = cartao(`Retorno em ${nome}`, pct(j.retorno), `já descontadas todas as taxas${anual}`, sinalClasse(j.retorno));
  // Com retorno negativo, "% do CDI" vira um número sem sentido (ex.: -125% do CDI); aí o texto diz só que ficou abaixo.
  html += j.retorno < 0
    ? cartao("Contra o CDI", "abaixo do CDI", `o fundo caiu ${pct(j.retorno)}; o CDI rendeu ${pct(j.cdi)} no mesmo período`, "negativo")
    : cartao("Contra o CDI", j.pct_cdi === null ? "—" : `${Math.round(100 * j.pct_cdi)}% do CDI`,
      `o CDI rendeu ${pct(j.cdi)} no mesmo período`);
  if (fundo.referencia !== "CDI") {
    const dif = j.diferenca_referencia;
    html += cartao(`Contra o ${fundo.referencia}`, `${dif > 0 ? "+" : ""}${(100 * dif).toLocaleString(BR, { maximumFractionDigits: 1 })} p.p.`,
      `o ${fundo.referencia} variou ${pct(j.retorno_referencia)}; p.p. é a diferença em pontos percentuais`, sinalClasse(dif));
  }
  html += cartao("Oscilação", pct(j.volatilidade, null, false) + " ao ano",
    "o quanto a cota sobe e desce no dia a dia (volatilidade); quanto maior, mais solavancos");
  html += cartao("Pior queda", pct(j.pior_queda),
    "a maior perda de quem entrou num pico e saiu no ponto mais baixo seguinte", sinalClasse(j.pior_queda));
  return html;
}

function posicao(j) {
  if (j.percentil_retorno === null) {
    const motivo = (fundo.patrimonio ?? 0) < 1e7
      ? "o patrimônio está abaixo de R$ 10 milhões"
      : "não há pelo menos 10 fundos parecidos com histórico completo para comparar";
    return `<p>Este fundo não entra na comparação com fundos parecidos nesta janela: ${motivo}.</p>`;
  }
  return `<p>Comparado com os <strong>${inteiro(j.tamanho_grupo)} fundos</strong> do grupo
      <strong>${escapar(j.grupo)}</strong> (com ${NOME_JANELA[j.meses]} de histórico e pelo menos R$ 10 milhões;
      um fundo e os seus espelhos contam como um só):</p>
    <div class="posicao">Rendeu mais que <strong>${j.percentil_retorno}%</strong> deles.
      ${barra(j.percentil_retorno, "rendeu menos", "rendeu mais")}</div>
    <div class="posicao">Oscilou menos que <strong>${j.percentil_volatilidade}%</strong> deles.
      ${barra(j.percentil_volatilidade, "oscilou mais", "oscilou menos")}</div>
    <div class="posicao">Teve uma pior queda menor que <strong>${j.percentil_pior_queda}%</strong> deles.
      ${barra(j.percentil_pior_queda, "caiu mais", "caiu menos")}</div>
    <p class="sub">Isso mostra onde o fundo ficou no passado, não onde vai ficar.</p>${sobreviventes(j.meses)}`;
}

// Viés de sobrevivência: a comparação é só com os fundos que existem hoje; os que fecharam no caminho somem dela.
function sobreviventes(meses) {
  const s = (fundo.sobrevivencia || []).find((x) => x.meses === meses);
  if (!s || s.existiam < 30 || s.fracao_fecharam < 0.05) return "";
  const tempo = meses === 12 ? "12 meses" : `${meses / 12} anos`;
  const pior = s.fecharam >= 20 && s.fracao_fechadas_abaixo_do_meio >= 0.55;
  return `<p class="sub"><strong>Fundos que ficaram pelo caminho:</strong> dos fundos de ${escapar(fundo.classificacao)}
    que existiam há ${tempo} (com pelo menos R$ 10 milhões), ${Math.round(100 * s.fracao_fecharam)}% fecharam ou foram
    incorporados por outro fundo até hoje${pior ? `, e ${Math.round(100 * s.fracao_fechadas_abaixo_do_meio)}% deles
    rendiam menos que a maioria do grupo antes de fechar. Como a comparação acima é só com os que sobraram, ficar no
    meio deste grupo é um pouco melhor do que parece` : ". A comparação acima é só com os que sobraram"}.</p>`;
}

function consistencia() {
  if (!fundo.janelas_consistencia) return "";
  const anos = Math.round(fundo.janelas_consistencia / 12);
  return `<h2>Consistência</h2><div class="bloco"><p>Olhando cada período de 12 meses, mês a mês, nos últimos
    ${anos > 1 ? anos + " anos" : "meses"} (${fundo.janelas_consistencia} períodos), o fundo rendeu mais que o
    ${escapar(fundo.referencia)} em <strong>${fundo.consistencia_pct}%</strong> deles.</p>
    <p class="sub">Um número alto quer dizer que o fundo costuma ganhar da referência; um baixo, que ganhou poucas vezes
    (às vezes, um único ano bom puxa o retorno de 5 anos).</p></div>`;
}

function parecenca() {
  const p = fundo.parecenca_ibovespa || [];
  if (!p.length) return "";
  const col = (m) => p.find((x) => x.meses === m);
  const doze = col(12), tres = col(36);
  const celula = (x, f) => (x ? f(x) : "—");
  const linhas = [
    ["Quanto do sobe e desce acompanhou o Ibovespa (R²)", (x) => `${Math.round(100 * x.r2)}%`],
    ["Beta: quando o Ibovespa sobe 1%, o fundo sobe em média", (x) => `${x.beta.toLocaleString(BR, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`],
    ["Distância do índice (tracking error)", (x) => `${pct(x.distancia_indice, 1, false)} ao ano`],
  ];
  return `<h2>Parecido com o Ibovespa?</h2><div class="bloco"><table class="tabela">
    <tr><td></td><td><strong>12 meses</strong></td><td><strong>3 anos</strong></td></tr>
    ${linhas.map(([rotulo, f]) => `<tr><td>${rotulo}</td><td>${celula(doze, f)}</td><td>${celula(tres, f)}</td></tr>`).join("")}
    </table><p class="sub">Calculado semana a semana. R² perto de 100% e distância perto de zero querem dizer que o
    fundo anda quase igual ao índice, como um fundo de índice; um fundo de gestão ativa costuma se afastar mais.</p></div>`;
}

function grafico() {
  const g = fundo.grafico;
  if (!g) return "";
  const series = [{ nome: "Fundo", valores: g.fundo, cor: "#0f6e6e", largura: 2.5 },
    { nome: "CDI", valores: g.cdi, cor: "#8a93a6", largura: 1.5 }];
  if (g.referencia) series.push({ nome: fundo.referencia, valores: g.referencia, cor: "#d08a1c", largura: 1.5 });
  const todos = series.flatMap((s) => s.valores).filter((v) => v !== null);
  const min = Math.min(...todos), max = Math.max(...todos);
  const L = 800, A = 280, m = { e: 48, d: 12, c: 12, b: 26 };
  const x = (i) => m.e + (i / (g.datas.length - 1)) * (L - m.e - m.d);
  const y = (v) => m.c + (1 - (v - min) / (max - min || 1)) * (A - m.c - m.b);
  let svg = `<svg viewBox="0 0 ${L} ${A}" role="img" aria-label="Evolução de R$ 100 aplicados">`;
  for (let k = 0; k <= 4; k++) {
    const v = min + (k / 4) * (max - min);
    svg += `<line x1="${m.e}" x2="${L - m.d}" y1="${y(v)}" y2="${y(v)}" stroke="#e2e5eb"/>
      <text x="${m.e - 6}" y="${y(v) + 4}" font-size="13" text-anchor="end" fill="#5b6476">${Math.round(v)}</text>`;
  }
  let anoAnterior = "";
  g.datas.forEach((d, i) => {
    const ano = d.slice(0, 4);
    if (ano !== anoAnterior && i > 0) {
      svg += `<text x="${x(i)}" y="${A - 6}" font-size="13" text-anchor="middle" fill="#5b6476">${ano}</text>`;
    }
    anoAnterior = ano;
  });
  for (const s of series.slice().reverse()) {
    const pontos = s.valores.map((v, i) => (v === null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`)).filter(Boolean);
    svg += `<polyline fill="none" stroke="${s.cor}" stroke-width="${s.largura}" points="${pontos.join(" ")}"/>`;
  }
  svg += "</svg>";
  const legenda = series.map((s) => {
    const fim = s.valores.filter((v) => v !== null).at(-1);
    return `<span><i style="background:${s.cor}"></i>${escapar(s.nome)}: R$ ${fim.toLocaleString(BR, { maximumFractionDigits: 0 })}</span>`;
  }).join("");
  return `<h2>Quanto viraram R$ 100 aplicados em ${data(g.datas[0])}</h2>
    <div class="bloco grafico">${svg}<div class="legenda">${legenda}</div>
    <p class="sub">Valores semanais, já descontadas as taxas do fundo, sem imposto de renda.</p></div>`;
}

function ligados() {
  const f = fundo;
  if (f.espelho_de) {
    const e = f.espelho_de;
    const nome = e.no_site ? `<a href="fundo.html?cnpj=${e.cnpj}">${escapar(e.nome)}</a>` : escapar(e.nome);
    return `<h2>Onde o dinheiro está</h2><div class="bloco"><p>Este fundo é um <strong>espelho</strong>: investe
      ${Math.round(100 * Math.min(e.fracao, 1))}% do patrimônio em ${nome}${e.no_site ? "" : " (que não está no site)"}.
      Quem cuida da carteira é esse outro fundo; este aqui é outra porta de entrada para a mesma estratégia, em
      geral com taxa ou aplicação mínima diferente. O retorno mostrado aqui já desconta as taxas dos dois, e nas
      comparações com fundos parecidos os dois contam como um só.</p></div>`;
  }
  if (!f.espelhos.length) return "";
  // Mostra os 10 maiores; os outros ficam escondidos atrás de um botão que abre e fecha a lista.
  const item = (e) => `<li><a href="fundo.html?cnpj=${e.cnpj}">${escapar(e.nome)}</a></li>`;
  const primeiros = f.espelhos.slice(0, 10).map(item).join("");
  const outros = f.espelhos.slice(10);
  const resto = outros.length ? `<ul id="mais-espelhos" hidden>${outros.map(item).join("")}</ul>
    <button type="button" id="ver-espelhos" data-quantos="${outros.length}" aria-expanded="false" aria-controls="mais-espelhos"
      style="background:none;border:0;padding:0;font:inherit;color:var(--destaque);text-decoration:underline;cursor:pointer">
      Ver os outros ${inteiro(outros.length)}</button>` : "";
  return `<h2>Fundos espelho deste</h2><div class="bloco"><p>${inteiro(f.espelhos.length)}
    ${f.espelhos.length === 1 ? "fundo investe" : "fundos investem"} quase todo o dinheiro neste. São outras portas
    de entrada para a mesma estratégia, em geral com taxas ou aplicação mínima diferentes:</p><ul>${primeiros}</ul>${resto}</div>`;
}

function abrirFecharEspelhos() {
  const botao = document.getElementById("ver-espelhos");
  if (!botao) return;
  botao.addEventListener("click", () => {
    const lista = document.getElementById("mais-espelhos");
    const abrir = lista.hidden;
    lista.hidden = !abrir;
    botao.setAttribute("aria-expanded", String(abrir));
    botao.textContent = abrir ? "Mostrar menos" : `Ver os outros ${inteiro(Number(botao.dataset.quantos))}`;
  });
}

function custos() {
  const f = fundo;
  const adm = f.taxa_adm_nao_separada ? "não informada separadamente"
    : f.taxa_adm === null ? "não informada" : `${f.taxa_adm.toLocaleString(BR, { maximumFractionDigits: 2 })}% ao ano`;
  const perf = f.tem_taxa_performance
    ? `${(f.taxa_performance ?? 0).toLocaleString(BR, { maximumFractionDigits: 1 })}% do que passar de ${escapar(!f.indice_performance || f.indice_performance === "OUTROS" ? "outro índice (veja o regulamento)" : f.indice_performance)}`
    : f.tem_taxa_performance === false ? "não cobra" : "não informada";
  // Os dois prazos são tratados como contados a partir do pedido (a conferir com a lâmina de alguns fundos).
  const dias = f.dias_pagamento_resgate === null ? "não informado"
    : `o dinheiro cai na conta ${f.dias_pagamento_resgate} dias depois do pedido (D+${f.dias_pagamento_resgate}); `
      + `a cota usada no resgate é a de D+${f.dias_cotizacao_resgate ?? 0}`;
  const linhas = [
    ["Taxa de administração", adm],
    ["Taxa de performance", perf],
    ["Taxa de saída", f.tem_taxa_saida ? "cobra (confira o regulamento)" : "não cobra"],
    ["Aplicação mínima", f.aplicacao_minima === null ? "não informada" : reais(f.aplicacao_minima)],
    ["Resgate", dias],
  ];
  const nota = f.principal ? `<p class="sub">Estas são as condições deste fundo para os fundos que investem nele.
    Para quem investe, valem as do fundo por onde entrar${f.espelhos.length ? " (veja os espelhos acima)" : ""}.</p>` : "";
  return `<h2>Custos e regras</h2><div class="bloco"><table class="tabela">${linhas.map(([a, b]) =>
    `<tr><td>${a}</td><td>${b}</td></tr>`).join("")}</table>${nota}</div>`;
}

// O que diz o regulamento: respostas tiradas do próprio documento, sempre com o trecho original e o link na CVM.
function trechos(x) {
  const lista = x.trechos || [];
  if (!lista.length) return "";
  const paginas = [...new Set(lista.map((t) => t.pagina).filter(Boolean))].sort((a, b) => a - b);
  const titulo = (lista.length > 1 ? "Trechos do regulamento" : "Trecho do regulamento") +
    (paginas.length ? `, ${paginas.length > 1 ? "páginas" : "página"} ${paginas.join(" e ")}` : "");
  return `<details><summary>${titulo}</summary>${lista.map((t) =>
    `<p class="sub" style="border-left:3px solid var(--linha);padding-left:10px">“${escapar(t.texto)}”</p>`).join("")}</details>`;
}

function regulamento() {
  const r = fundo.regulamento;
  if (!r) return "";
  const ponto = (t) => (t && !/[.!?]$/.test(t) ? t + "." : t);
  const itens = (r.respostas || []).map((x) => `<div class="posicao"><p><strong>${escapar(x.pergunta)}:</strong>
    ${escapar(ponto(x.resposta))} ${escapar(ponto(x.explicacao))}</p>
    ${trechos(x)}
    </div>`).join("");
  const documento = `<p class="sub">Regulamento enviado à CVM em ${data(r.recebido)}.
    <a href="${escapar(r.link)}" target="_blank" rel="noopener">Abrir o documento completo</a>.
    ${itens ? "As respostas saem do próprio texto do regulamento; os trechos de cada uma estão logo abaixo dela." : ""}</p>`;
  return `<h2>O que diz o regulamento</h2><div class="bloco">${itens}${documento}</div>`;
}

// O que mudou neste fundo nos últimos 90 dias (Fase 8): taxas, prazos, gestora, regulamento novo.
function mudancas() {
  const lista = fundo.mudancas || [];
  if (!lista.length) return "";
  return `<h2>O que mudou recentemente</h2><div class="bloco"><table class="tabela">${lista.map((m) =>
    `<tr><td>${data(m.data)}</td><td>${descreverMudanca(m)}</td></tr>`).join("")}</table>
    <p class="sub">Mudanças nos dados que o fundo informa à CVM, comparadas dia a dia.
    <a href="mudancas.html">Ver as mudanças de todos os fundos</a>.</p></div>`;
}

function tamanho() {
  const f = fundo;
  const cotistas = f.cotistas_12m_atras
    ? `${inteiro(f.cotistas)} (eram ${inteiro(f.cotistas_12m_atras)} há 12 meses)` : inteiro(f.cotistas);
  const linhas = [
    ["Patrimônio", reais(f.patrimonio)],
    ["Cotistas", cotistas],
    ["Dinheiro que entrou menos o que saiu, em 12 meses", reais(f.captacao_liquida_12m)],
    ["Gestora", escapar(f.gestor || "não informada")],
    ["Administradora", escapar(f.administrador || "não informada")],
    ["Cotas no site desde", data(f.primeira_cota)],
    ["Registro da classe nas regras novas da CVM (RCVM 175)", data(f.data_inicio)],
    ["Último informe à CVM", data(f.ultima_cota)],
  ];
  return `<h2>Tamanho e quem cuida</h2><div class="bloco"><table class="tabela">${linhas.map(([a, b]) =>
    `<tr><td>${a}</td><td>${b}</td></tr>`).join("")}</table></div>`;
}

function trocarJanela(meses) {
  const j = fundo.janelas.find((x) => x.meses === meses);
  document.querySelectorAll(".janelas button").forEach((b) => b.classList.toggle("ativa", Number(b.dataset.meses) === meses));
  document.getElementById("cartoes").innerHTML = cartoes(j);
  document.getElementById("posicao").innerHTML = posicao(j);
  document.getElementById("periodo").textContent = `De ${data(j.inicio)} a ${data(j.fim)}.`;
}

async function iniciar() {
  rodape();
  const id = new URLSearchParams(location.search).get("cnpj") || "";
  const pagina = document.getElementById("pagina");
  try {
    fundo = await carregar(`dados/fundos/${id.replace(/\D/g, "")}.json`);
  } catch (erro) {
    pagina.innerHTML = `<p>Não encontrei esse fundo. <a href="index.html">Voltar para a busca</a>.</p>`;
    return;
  }
  document.title = `${fundo.nome} | Raio-X dos Fundos`;
  const f = fundo;
  const botoes = [12, 36, 60].map((m) => {
    const existe = f.janelas.some((j) => j.meses === m);
    return `<button data-meses="${m}" ${existe ? "" : "disabled title='histórico insuficiente'"}>${NOME_JANELA[m]}</button>`;
  }).join("");
  pagina.innerHTML = `
    <h1>${escapar(f.nome)}</h1>
    <p class="sub">CNPJ ${cnpj(f.cnpj)}${f.nome_fundo && f.nome_fundo !== f.nome ? " · fundo: " + escapar(f.nome_fundo) : ""}</p>
    <div class="etiquetas">
      <span class="etiqueta">${escapar(f.classificacao)}</span>
      ${f.anbima ? `<span class="etiqueta">${escapar(f.anbima)}</span>` : ""}
      <span class="etiqueta">${escapar(PUBLICO[f.publico] || f.publico)}</span>
      <span class="etiqueta">comparado com: ${escapar(f.referencia)}</span>
    </div>
    ${f.avisos.length ? `<div class="avisos"><strong>Atenção</strong><ul>${f.avisos.map((a) => `<li>${escapar(a)}</li>`).join("")}</ul></div>` : ""}
    ${f.explicacao ? `<h2>Em poucas palavras</h2><div class="bloco"><p>${escapar(f.explicacao)}</p></div>` : ""}
    ${f.janelas.length ? `
      <div class="janelas">${botoes}</div>
      <p class="sub" id="periodo"></p>
      <div class="cartoes" id="cartoes"></div>
      <h2>Entre fundos parecidos</h2><div class="bloco" id="posicao"></div>` : ""}
    ${consistencia()}
    ${parecenca()}
    ${ligados()}
    ${grafico()}
    ${custos()}
    ${mudancas()}
    ${regulamento()}
    ${tamanho()}`;
  document.querySelectorAll(".janelas button:not([disabled])").forEach((b) =>
    b.addEventListener("click", () => trocarJanela(Number(b.dataset.meses))));
  abrirFecharEspelhos();
  if (f.janelas.length) trocarJanela(f.janelas[0].meses);
}

iniciar();
