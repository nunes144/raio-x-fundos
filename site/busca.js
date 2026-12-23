// raio-x-fundos: busca de fundos na página inicial.
const MAXIMO = 50;
let fundos = [];

function normalizar(texto) {
  return String(texto ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function mostrar() {
  const termos = normalizar(document.getElementById("texto").value).split(/\s+/).filter(Boolean);
  const digitos = document.getElementById("texto").value.replace(/\D/g, "");
  const tipo = document.getElementById("tipo").value;
  const publico = document.getElementById("publico").value;
  const achados = fundos.filter((f) =>
    (!tipo || f.t === tipo) &&
    (!publico || f.q === publico) &&
    (digitos.length >= 8 ? f.c.includes(digitos) : termos.every((t) => f.busca.includes(t))));
  const contagem = document.getElementById("contagem");
  contagem.textContent = achados.length === 0
    ? "Nenhum fundo encontrado. Tente outra palavra ou só uma parte do nome."
    : `${inteiro(achados.length)} fundos encontrados` +
      (achados.length > MAXIMO ? `; mostrando os ${MAXIMO} maiores. Escreva mais para filtrar.` : ".");
  document.getElementById("lista").innerHTML = achados.slice(0, MAXIMO).map((f) => `
    <li><a href="fundo.html?cnpj=${f.c}">
      <span class="nome">${escapar(f.n)}</span>
      <span class="numero ${sinalClasse(f.r)}">${f.r === null ? "—" : pct(f.r)} <span class="detalhe">em 12 meses</span></span>
      <span class="detalhe">${escapar(f.a || f.t)} · ${escapar(f.g || "gestora não informada")}${f.e ? " · espelho de outro fundo" : ""}${f.m ? " · recebe o dinheiro de outros fundos" : ""}</span>
      <span class="numero detalhe">${reais(f.p)}</span>
    </a></li>`).join("");
}

async function iniciar() {
  rodape();
  try {
    fundos = await carregar("dados/indice.json");
  } catch (erro) {
    document.getElementById("contagem").textContent = "Não consegui carregar a lista de fundos. " + erro.message;
    return;
  }
  fundos.forEach((f) => { f.busca = normalizar(`${f.n} ${f.g} ${f.c}`); });
  ["texto", "tipo", "publico"].forEach((id) => document.getElementById(id).addEventListener("input", mostrar));
  mostrar();
}

iniciar();