"""Comparação antes x depois: mostra, métrica a métrica, o efeito de uma mudança nos agentes.

`antes` e `depois` são pastas de resultados (roteamento.json, ponta_a_ponta.json, ...) ou várias pastas
por lado (repetições: vale a mediana, porque o Gemini varia entre execuções).
"""

import json
import statistics
from pathlib import Path

from llmops import historico
from llmops.tipos import ARQUIVOS

TOLERANCIA_TAXA = 0.02          # variação absoluta abaixo disso conta como "igual"
TOLERANCIA_LATENCIA = 0.10      # variação relativa abaixo disso conta como "igual"
MELHOROU, IGUAL, PIOROU, SEM_PAR = "melhorou", "igual", "piorou", "sem comparação"


def _eh_latencia(nome: str) -> bool:
    return nome.endswith("_ms")


def metricas_de(pasta: Path) -> dict[str, dict[str, float]]:
    """{tipo: {métrica: valor}} com as métricas numéricas dos JSON de uma pasta."""
    saida = {}
    for tipo, nome in ARQUIVOS.items():
        arq = Path(pasta) / nome
        if arq.exists():
            saida[tipo] = historico.metricas_numericas(json.loads(arq.read_text(encoding="utf-8")))
    return saida


def mediana_de(pastas: list[Path]) -> dict[str, dict[str, float]]:
    """Mediana de cada métrica entre as repetições (uma pasta por repetição)."""
    por_tipo: dict[str, dict[str, list[float]]] = {}
    for pasta in pastas:
        for tipo, metricas in metricas_de(pasta).items():
            for nome, valor in metricas.items():
                por_tipo.setdefault(tipo, {}).setdefault(nome, []).append(valor)
    return {t: {n: round(statistics.median(v), 4) for n, v in m.items()} for t, m in por_tipo.items()}


def _metricas_do_portao(limiares: dict, tipo: str) -> list[str]:
    regras = limiares.get(tipo, {})
    return list(regras.get("min", {})) + list(regras.get("max", {}))


def veredito(metrica: str, antes: float | None, depois: float | None) -> str:
    if antes is None or depois is None:
        return SEM_PAR
    if _eh_latencia(metrica):                       # menor é melhor
        variacao = (depois - antes) / antes if antes else 0.0
        if variacao <= -TOLERANCIA_LATENCIA:
            return MELHOROU
        return PIOROU if variacao >= TOLERANCIA_LATENCIA else IGUAL
    variacao = depois - antes                       # taxas: maior é melhor
    if variacao >= TOLERANCIA_TAXA:
        return MELHOROU
    return PIOROU if variacao <= -TOLERANCIA_TAXA else IGUAL


def comparar(antes: dict, depois: dict, limiares: dict) -> list[dict]:
    linhas = []
    for tipo in sorted(set(antes) | set(depois)):
        for metrica in _metricas_do_portao(limiares, tipo):
            a, d = antes.get(tipo, {}).get(metrica), depois.get(tipo, {}).get(metrica)
            if a is None and d is None:
                continue
            linhas.append({"tipo": tipo, "metrica": metrica, "antes": a, "depois": d,
                           "variacao": None if a is None or d is None else round(d - a, 4),
                           "veredito": veredito(metrica, a, d)})
    return linhas


def resumo(linhas: list[dict]) -> dict[str, int]:
    return {v: sum(li["veredito"] == v for li in linhas) for v in (MELHOROU, IGUAL, PIOROU, SEM_PAR)}


def tabela_markdown(linhas: list[dict]) -> str:
    if not linhas:
        return "_Nenhuma métrica em comum para comparar._"
    seta = {MELHOROU: "▲ melhorou", PIOROU: "▼ piorou", IGUAL: "= igual", SEM_PAR: "— sem comparação"}

    def v(x):
        return "—" if x is None else x

    cab = "| benchmark | métrica | antes | depois | variação | veredito |\n|---|---|---|---|---|---|\n"
    corpo = "\n".join(f"| {li['tipo']} | {li['metrica']} | {v(li['antes'])} | {v(li['depois'])} "
                      f"| {v(li['variacao'])} | {seta[li['veredito']]} |" for li in linhas)
    r = resumo(linhas)
    return (cab + corpo + f"\n\n**Resumo:** {r[MELHOROU]} melhoraram, {r[IGUAL]} iguais, {r[PIOROU]} pioraram"
            + (f", {r[SEM_PAR]} sem comparação." if r[SEM_PAR] else "."))


def gerar_grafico(linhas: list[dict], limiares: dict, saida: Path, titulo: str = "antes x depois",
                  aviso: str | None = None) -> Path:
    """Barras agrupadas (antes x depois) por benchmark: taxas à esquerda, latência (s) à direita."""
    if not linhas:
        raise ValueError("Nada para comparar.")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cores = {MELHOROU: "#2e9e5b", PIOROU: "#d64545", IGUAL: "#4c78a8", SEM_PAR: "#9aa0a6"}
    tipos = sorted({li["tipo"] for li in linhas})
    fig, eixos = plt.subplots(len(tipos), 2, figsize=(12, 3.8 * len(tipos)), squeeze=False)
    for i, tipo in enumerate(tipos):
        deste = [li for li in linhas if li["tipo"] == tipo]
        for j, (nomes_lat, rotulo) in enumerate(((False, "taxas (0 a 1)"), (True, "latência (s)"))):
            ax = eixos[i][j]
            grupo = [li for li in deste if _eh_latencia(li["metrica"]) == nomes_lat]
            ax.set_title(f"{tipo}: {rotulo}", fontsize=10)
            if not grupo:
                ax.axis("off")
                ax.text(0.5, 0.5, "sem dados", ha="center", va="center", color="gray", transform=ax.transAxes)
                continue
            escala = 1000 if nomes_lat else 1
            xs = range(len(grupo))
            larg = 0.38
            ax.bar([x - larg / 2 for x in xs], [(li["antes"] or 0) / escala for li in grupo], larg,
                   color="#b8c1cc", label="antes")
            ax.bar([x + larg / 2 for x in xs], [(li["depois"] or 0) / escala for li in grupo], larg,
                   color=[cores[li["veredito"]] for li in grupo], label="depois")
            for x, li in zip(xs, grupo):
                regras = limiares.get(tipo, {})
                limite = regras.get("min", {}).get(li["metrica"], regras.get("max", {}).get(li["metrica"]))
                if limite is not None:
                    ax.hlines(limite / escala, x - 0.45, x + 0.45, colors="black", linestyles="--", linewidth=0.9)
                if li["variacao"] is not None:
                    topo = max(li["antes"] or 0, li["depois"] or 0) / escala
                    texto = f"{li['variacao'] / escala:+.3g}"
                    ax.annotate(texto, (x, topo), ha="center", va="bottom", fontsize=8,
                                xytext=(0, 3), textcoords="offset points", color=cores[li["veredito"]])
            ax.set_xticks(list(xs))
            ax.set_xticklabels([li["metrica"] for li in grupo], rotation=25, ha="right", fontsize=8)
            if not nomes_lat:
                ax.set_ylim(0, 1.12)
            ax.grid(axis="y", alpha=0.3)
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    fig.legend(handles=[Patch(color="#b8c1cc", label="antes"), Patch(color=cores[MELHOROU], label="depois: melhorou"),
                        Patch(color=cores[PIOROU], label="depois: piorou"),
                        Patch(color=cores[IGUAL], label="depois: igual"),
                        Line2D([0], [0], color="black", linestyle="--", linewidth=0.9, label="limiar do portão")],
               loc="lower center", ncol=5, fontsize=8, frameon=False)
    fig.suptitle(f"Prisma · LLMOps · {titulo}", fontsize=10)
    fig.tight_layout(rect=(0, 0.04, 1, 0.96))
    if aviso:
        fig.text(0.5, 0.5, aviso, fontsize=46, color="gray", alpha=0.18, rotation=25, ha="center", va="center",
                 fontweight="bold")
    saida = Path(saida)
    saida.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(saida, dpi=120)
    plt.close(fig)
    return saida
