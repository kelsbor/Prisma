"""Portão de qualidade: compara o JSON de uma avaliação com os limiares e com o baseline.

Uso: python -m llmops gate TIPO resultado.json [--limiares L.json] [--baseline B.json]

Códigos de saída:
  0  aprovado
  1  reprovado (métrica abaixo/acima do limiar, ausente, ou regressão contra o baseline)
  2  uso incorreto
  3  inconclusivo (falha externa, como Gemini ou BCB fora do ar): é um AVISO e não bloqueia o merge (D15)

Regras:
  - Métrica ausente (ou None) REPROVA (D5): quem não mede não passa.
  - `min`: valor >= limite. `max`: valor <= limite.
  - `inconclusivo_se_maior_que`: se a métrica passar do limite, a execução é inconclusiva (não reprova).
  - Baseline (D8): `min` não pode cair mais que `tolerancia.min` (absoluta) abaixo do baseline;
    `max` não pode subir mais que `tolerancia.max_relativa` (fração) acima do baseline.
  - Uma reprovação sempre vence o inconclusivo.
Escreve a tabela em Markdown no stdout (serve para o resumo do job no GitHub Actions).
"""

import argparse
import json
import sys
from pathlib import Path

LIMIARES = Path(__file__).with_name("limiares.json")
BASELINE = Path(__file__).with_name("baseline.json")

TOLERANCIA_PADRAO = {"min": 0.05, "max_relativa": 0.5}

OK, FALHOU, AUSENTE, REGREDIU, INCONCLUSIVO = "ok", "FALHOU", "AUSENTE", "REGREDIU", "INCONCLUSIVO"
REPROVAM = {FALHOU, AUSENTE, REGREDIU}


def _numero(valor) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def verificar(tipo: str, resultado: dict, limiares: dict, baseline: dict | None = None) -> list[dict]:
    if tipo not in limiares:
        raise KeyError(tipo)
    regras = limiares[tipo]
    tolerancia = {**TOLERANCIA_PADRAO, **limiares.get("tolerancia", {})}
    base = (baseline or {}).get(tipo, {})
    linhas = []

    def linha(metrica, regra, limite, valor, situacao, ref=None):
        linhas.append({"metrica": metrica, "regra": regra, "limite": limite, "valor": valor,
                       "baseline": ref, "situacao": situacao})

    for regra, cumpre in (("min", lambda v, lim: v >= lim), ("max", lambda v, lim: v <= lim)):
        for metrica, limite in regras.get(regra, {}).items():
            valor = resultado.get(metrica)
            ref = base.get(metrica)
            if not _numero(valor):
                linha(metrica, regra, limite, valor, AUSENTE, ref)
            elif not cumpre(valor, limite):
                linha(metrica, regra, limite, valor, FALHOU, ref)
            elif _numero(ref) and regra == "min" and valor < ref - tolerancia["min"]:
                linha(metrica, regra, limite, valor, REGREDIU, ref)
            elif _numero(ref) and regra == "max" and valor > ref * (1 + tolerancia["max_relativa"]):
                linha(metrica, regra, limite, valor, REGREDIU, ref)
            else:
                linha(metrica, regra, limite, valor, OK, ref)

    for metrica, limite in regras.get("inconclusivo_se_maior_que", {}).items():
        valor = resultado.get(metrica)
        if _numero(valor) and valor > limite:
            linha(metrica, "inconclusivo", limite, valor, INCONCLUSIVO)
    return linhas


def codigo_de_saida(linhas: list[dict]) -> int:
    situacoes = {li["situacao"] for li in linhas}
    if situacoes & REPROVAM:
        return 1
    return 3 if INCONCLUSIVO in situacoes else 0


def tabela(linhas: list[dict]) -> str:
    cabecalho = "| métrica | regra | limite | valor | baseline | situação |\n|---|---|---|---|---|---|\n"
    def v(x):
        return "—" if x is None else x
    return cabecalho + "\n".join(
        f"| {li['metrica']} | {li['regra']} | {li['limite']} | {v(li['valor'])} | {v(li['baseline'])} "
        f"| {li['situacao']} |" for li in linhas)


def avaliar(tipo: str, resultado_json: Path, limiares_json: Path = LIMIARES,
            baseline_json: Path | None = BASELINE) -> tuple[int, list[dict]]:
    resultado = json.loads(Path(resultado_json).read_text(encoding="utf-8"))
    limiares = json.loads(Path(limiares_json).read_text(encoding="utf-8"))
    baseline = None
    if baseline_json and Path(baseline_json).exists():
        baseline = json.loads(Path(baseline_json).read_text(encoding="utf-8"))
    linhas = verificar(tipo, resultado, limiares, baseline)
    return codigo_de_saida(linhas), linhas


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="llmops gate", description=__doc__.split("\n")[0])
    ap.add_argument("tipo")
    ap.add_argument("resultado", type=Path)
    ap.add_argument("--limiares", type=Path, default=LIMIARES)
    ap.add_argument("--baseline", type=Path, default=BASELINE)
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return 2
    try:
        codigo, linhas = avaliar(args.tipo, args.resultado, args.limiares, args.baseline)
    except KeyError as erro:
        print(f"Tipo desconhecido nos limiares: {erro}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as erro:
        print(f"Não foi possível ler o resultado ou os limiares: {erro}", file=sys.stderr)
        return 2
    print(f"### Portão de qualidade: {args.tipo}\n\n{tabela(linhas)}")
    if codigo == 3:
        print("\n> Inconclusivo: falha externa nesta execução. Reexecute; não bloqueia o merge.")
    return codigo


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
