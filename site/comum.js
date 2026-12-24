// raio-x-fundos: funções usadas pelas duas páginas (formatação de números e leitura dos dados).
const BR = "pt-BR";

function pct(valor, casas = null, sinal = true) {
  // casas = null: 1 casa decimal, ou 2 quando o número é pequeno (menos de 1%), para não virar "0,0%".
  if (valor === null || valor === undefined) return "—";
  if (casas === null) casas = Math.abs(valor) < 0.01 ? 2 : 1;
  const texto = (100 * valor).toLocaleString(BR, { minimumFractionDigits: casas, maximumFractionDigits: casas });
  return (sinal && valor > 0 ? "+" : "") + texto + "%";
}

function reais(valor) {
  if (valor === null || valor === undefined) return "—";
  const abs = Math.abs(valor);
  const sinal = valor < 0 ? "−" : "";
  if (abs >= 1e9) return sinal + "R$ " + (abs / 1e9).toLocaleString(BR, { maximumFractionDigits: 1 }) + " bilhões";
  if (abs >= 1e6) return sinal + "R$ " + (abs / 1e6).toLocaleString(BR, { maximumFractionDigits: 1 }) + " milhões";
  return sinal + "R$ " + abs.toLocaleString(BR, { maximumFractionDigits: 0 });
}

function inteiro(valor) {
  return valor === null || valor === undefined ? "—" : valor.toLocaleString(BR);
}

function data(texto) {
  if (!texto) return "—";
  const [a, m, d] = texto.split("-");
  return `${d}/${m}/${a}`;
}

function cnpj(texto) {
  return texto.replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, "$1.$2.$3/$4-$5");
}

function sinalClasse(valor) {
  return valor > 0 ? "positivo" : valor < 0 ? "negativo" : "";
}

function escapar(texto) {
  return String(texto ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

async function carregar(caminho) {
  const resposta = await fetch(caminho);
  if (!resposta.ok) throw new Error(`Não consegui ler ${caminho} (${resposta.status})`);
  return resposta.json();
}

// Fase 8: o site conta visitas com o GoatCounter (sem cookies e sem guardar dados pessoais); o rodapé avisa.
const AVISO_VISITAS = "Este site conta as visitas com o GoatCounter, sem cookies e sem guardar dados pessoais.";

async function rodape() {
  try {
    const geral = await carregar("dados/geral.json");
    document.getElementById("rodape").innerHTML =
      geral.avisos.map((a) => `<p><strong>${escapar(a)}</strong></p>`).join("") +
      `<p>${escapar(geral.fonte)}</p>` +
      `<p>Dados até ${data(geral.data_referencia)}. Atualizado em ${escapar(geral.gerado_em)}.</p>` +
      `<p>${AVISO_VISITAS}</p>`;
    return geral;
  } catch (erro) {
    document.getElementById("rodape").textContent =
      "Análise informativa, não recomendação de investimento. " + AVISO_VISITAS;
    return null;
  }
}

// Fase 8: uma mudança registrada (gerar_mudancas.py) em uma frase, para a página "O que mudou" e a de cada fundo.
function descreverMudanca(m) {
  if (m.campo === "entrou") return "Entrou no site.";
  if (m.campo === "saiu") return "Saiu do site: foi encerrado, incorporado por outro fundo ou deixou de cumprir os critérios do site.";
  if (m.campo === "regulamento") {
    const respostas = (m.respostas_que_mudaram || []).map((r) => `<li>${escapar(r)}</li>`).join("");
    return `Regulamento novo enviado à CVM em ${data(m.agora)} (o anterior era de ${data(m.antes)}).
      <a href="${escapar(m.link)}" target="_blank" rel="noopener">Abrir o documento</a>.
      ${respostas ? `<ul>${respostas}</ul>` : ""}`;
  }
  return `${escapar(m.rotulo)}: ${escapar(m.antes)} → <strong>${escapar(m.agora)}</strong>.`;
}