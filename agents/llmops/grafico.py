"""Gráfico de evolução das métricas (RF-22, D20) e tabela em Markdown para o resumo do job.

matplotlib é dependência só do job/desenvolvimento (llmops/requirements.txt), não do produto.
"""

from pathlib import Path

TAXA_MAX = 1.0


def _tipos(registros: list[dict]) -> list[str]:
    return sorted({r["tipo"] for r in registros})


def _eh_latencia(nome: str) -> bool:
    return nome.endswith("_ms")


def series(registros: list[dict], tipo: str, metrica: str) -> list[tuple[str, float, str]]:
    return [(r["quando"], r["metricas"][metrica], r["status"])
            for r in registros if r["tipo"] == tipo and isinstance(r["metricas"].get(metrica), (int, float))]


def metricas_do_tipo(registros: list[dict], limiares: dict, tipo: str) -> list[str]:
    regras = limiares.get(tipo, {})
    nomes = list(regras.get("min", {})) + list(regras.get("max", {}))
    return [n for n in nomes if series(registros, tipo, n)]


def gerar(registros: list[dict], limiares: dict, saida: Path, aviso: str | None = None) -> Path:
    """`aviso` (opcional) vira uma marca d'água diagonal: use em gráficos de exemplo, para ninguém confundir
    com medições reais."""
    if not registros:
        raise ValueError("Sem histórico para desenhar.")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    tipos = _tipos(registros)
    fig, eixos = plt.subplots(len(tipos), 2, figsize=(12, 3.6 * len(tipos)), squeeze=False)
    for linha, tipo in enumerate(tipos):
        taxas = [m for m in metricas_do_tipo(registros, limiares, tipo) if not _eh_latencia(m)]
        latencias = [m for m in metricas_do_tipo(registros, limiares, tipo) if _eh_latencia(m)]
        for coluna, nomes, titulo in ((0, taxas, "taxas (0 a 1)"), (1, latencias, "latência (ms)")):
            ax = eixos[linha][coluna]
            ax.set_title(f"{tipo}: {titulo}", fontsize=10)
            for nome in nomes:
                pontos = series(registros, tipo, nome)
                xs = list(range(len(pontos)))
                linha_plot, = ax.plot(xs, [p[1] for p in pontos], marker="o", label=nome)
                for x, (_, y, status) in zip(xs, pontos):
                    if status == "falhou":
                        ax.plot(x, y, marker="X", color="red", markersize=10, linestyle="none")
                    elif status == "inconclusivo":
                        ax.plot(x, y, marker="s", color="gray", markersize=9, linestyle="none")
                regras = limiares.get(tipo, {})
                limite = regras.get("min", {}).get(nome, regras.get("max", {}).get(nome))
                if limite is not None:
                    ax.axhline(limite, color=linha_plot.get_color(), linestyle="--", linewidth=0.8, alpha=0.7)
                datas = [p[0][:10] for p in pontos]
                ax.set_xticks(xs)
                ax.set_xticklabels(datas, rotation=45, ha="right", fontsize=7)
            if coluna == 0 and nomes:
                ax.set_ylim(0, TAXA_MAX * 1.05)
            if nomes:
                ax.legend(fontsize=7, loc="best")
            else:
                ax.axis("off")
                ax.text(0.5, 0.5, "sem dados ainda", ha="center", va="center", color="gray",
                        transform=ax.transAxes)
            ax.grid(alpha=0.3)
    fig.suptitle("Prisma · evolução das métricas de LLMOps (tracejado = limiar; X vermelho = falhou; "
                 "quadrado cinza = inconclusivo)", fontsize=10)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    if aviso:
        fig.text(0.5, 0.5, aviso, fontsize=46, color="gray", alpha=0.18, rotation=25, ha="center", va="center",
                 fontweight="bold")
    saida = Path(saida)
    saida.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(saida, dpi=120)
    plt.close(fig)
    return saida


def tabela_markdown(registros: list[dict], limiares: dict, ultimas: int = 10) -> str:
    if not registros:
        return "_Sem histórico ainda._"
    partes = []
    for tipo in _tipos(registros):
        regs = [r for r in registros if r["tipo"] == tipo][-ultimas:]
        nomes = metricas_do_tipo(regs, limiares, tipo)
        cab = "| quando | sha | status | " + " | ".join(nomes) + " |\n|---|---|---|" + "---|" * len(nomes)
        linhas = [f"| {r['quando']} | {r['sha'][:7]} | {r['status']} | "
                  + " | ".join(str(r["metricas"].get(n, "—")) for n in nomes) + " |" for r in reversed(regs)]
        partes.append(f"#### {tipo}\n\n{cab}\n" + "\n".join(linhas))
    return "\n\n".join(partes)
