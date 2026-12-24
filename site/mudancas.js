// raio-x-fundos: a página "O que mudou nos fundos" (Fase 8). Lê dados/mudancas.json, feito por gerar_mudancas.py.
const MAXIMO_MUDANCAS = 300;
let dados = null;

function normalizar(texto) {
  return String(texto ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function mostrar() {
  const termos = normalizar(document.getElementById("texto").value).split(/\s+/).filter(Boolean);
  const campo = document.getElementById("campo").value;
  const achadas = dados.mudancas.filter((m) =>
    (!campo || m.campo === campo) &&
    termos.every((t) => normalizar(`${m.nome} ${m.antes ?? ""} ${m.agora ?? ""}`).includes(t)));
  document.getElementById("contagem").textContent = !dados.mudancas.length ? ""
    : achadas.length === 0 ? "Nenhuma mudança com esse filtro."
    : `${inteiro(achadas.length)} ${achadas.length === 1 ? "mudança" : "mudanças"}` +
      (achadas.length > MAXIMO_MUDANCAS ? `; mostrando as ${MAXIMO_MUDANCAS} mais recentes.` : ".");
  // Agrupa por dia, do mais recente para o mais antigo.
  const dias = {};
  achadas.slice(0, MAXIMO_MUDANCAS).forEach((m) => { (dias[m.data] = dias[m.data] || []).push(m); });
  document.getElementById("lista").innerHTML = Object.keys(dias).sort().reverse().map((dia) => `
    <h2>${data(dia)}</h2>
    <div class="bloco"><table class="tabela">${dias[dia].map((m) => `<tr>
      <td>${m.no_site ? `<a href="fundo.html?cnpj=${m.cnpj}">${escapar(m.nome)}</a>` : escapar(m.nome)}</td>
      <td>${descreverMudanca(m)}</td></tr>`).join("")}</table></div>`).join("");
}

async function iniciar() {
  rodape();
  const explica = document.getElementById("explica");
  try {
    dados = await carregar("dados/mudancas.json");
  } catch (erro) {
    explica.textContent = "Não consegui carregar as mudanças. " + erro.message;
    return;
  }
  explica.innerHTML = `Todo dia, o site compara o que cada fundo informa à CVM com o dia anterior: taxas, aplicação
    mínima, prazo de resgate, gestora, administradora e regulamento. Aqui estão as mudanças dos últimos
    ${dados.dias} dias (acompanhando desde ${data(dados.acompanhando_desde)}). Uma mudança no cadastro nem sempre vale
    na hora: confira a data de início no regulamento do fundo.`;
  if (!dados.mudancas.length) {
    document.getElementById("lista").innerHTML = `<p class="sub">Nenhuma mudança registrada ainda. A comparação
      começou em ${data(dados.acompanhando_desde)}; as mudanças aparecem a partir da próxima atualização.</p>`;
  }
  ["texto", "campo"].forEach((id) => document.getElementById(id).addEventListener("input", mostrar));
  mostrar();
}

iniciar();