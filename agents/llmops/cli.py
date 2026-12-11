"""Linha de comando do LLMOps: python -m llmops {gate|portao|rodar|grafico|resumo}."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from llmops import gate, grafico, historico

ARQUIVOS = {"roteamento": "roteamento.json", "ponta_a_ponta": "ponta_a_ponta.json", "rag": "rag.json", "sql": "sql.json"}
RAIZ = Path(__file__).resolve().parents[1]      # agents/


def _resumo_do_job(texto: str) -> None:
    destino = os.getenv("GITHUB_STEP_SUMMARY")
    if destino:
        with open(destino, "a", encoding="utf-8") as f:
            f.write(texto + "\n\n")


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True, cwd=RAIZ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def _combinar(codigos: list[int]) -> int:
    if 1 in codigos:
        return 1
    return 3 if 3 in codigos else 0


def portao(args) -> int:
    pasta = Path(args.pasta)
    codigos = []
    for tipo, nome in ARQUIVOS.items():
        arq = pasta / nome
        if not arq.exists():
            continue
        codigo, linhas = gate.avaliar(tipo, arq, args.limiares, args.baseline)
        saida = f"### Portão de qualidade: {tipo}\n\n{gate.tabela(linhas)}"
        print(saida + "\n")
        _resumo_do_job(saida)
        codigos.append(codigo)
        if args.registrar:
            resultado = json.loads(arq.read_text(encoding="utf-8"))
            reg = historico.registro(tipo, resultado, codigo, sha=args.sha or _git("rev-parse", "HEAD") or "local",
                                     branch=args.branch or _git("rev-parse", "--abbrev-ref", "HEAD") or "local",
                                     nivel=args.nivel)
            print(f"Registrado: {historico.gravar(reg, args.historico)}")
    if not codigos:
        print(f"Nenhum resultado em {pasta} ({', '.join(ARQUIVOS.values())}): quem não mede não passa.",
              file=sys.stderr)
        return 1
    codigo = _combinar(codigos)
    if codigo == 3:
        aviso = "Execução inconclusiva (falha externa). Reexecute; não bloqueia o merge."
        print(f"::warning::{aviso}")
        _resumo_do_job(f"> ⚠️ {aviso}")
    return codigo


def _rodar_python(comando: list[str], saida: Path) -> bool:
    """Roda um benchmark e confere o JSON de saída. Apaga o arquivo antigo antes: um resultado velho
    não pode mascarar uma execução que quebrou."""
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.unlink(missing_ok=True)
    env = {**os.environ, "PYTHONPATH": str(RAIZ), "PYTHONIOENCODING": "utf-8"}
    subprocess.run([sys.executable, *comando, "--saida", str(saida)], cwd=RAIZ, env=env)
    # o benchmark pode terminar com código 1 quando há casos reprovados; o que importa é ter o JSON
    return saida.exists()


def rodar(args) -> int:
    pasta = Path(args.saida).resolve()
    ok = _rodar_python(["-m", "orquestrador", "avaliar", "--json"], pasta / ARQUIVOS["roteamento"])
    pap = ["-m", "orquestrador", "avaliar-ponta-a-ponta", "--json"] + ([] if args.com_juiz else ["--sem-juiz"])
    ok = _rodar_python(pap, pasta / ARQUIVOS["ponta_a_ponta"]) and ok
    if args.rag:
        ok = _rodar_python(["-m", "especialista", "avaliar", "--json"], pasta / ARQUIVOS["rag"]) and ok
    if args.sql:
        ok = _rodar_python(["agente_sql/avaliar.py"], pasta / ARQUIVOS["sql"]) and ok
    return 0 if ok else 1


def _limiares(caminho: Path) -> dict:
    return json.loads(Path(caminho).read_text(encoding="utf-8"))


def desenhar(args) -> int:
    regs = historico.carregar(args.historico, args.ultimas)
    if not regs:
        print("Sem histórico para desenhar.", file=sys.stderr)
        return 1
    print(f"Gráfico: {grafico.gerar(regs, _limiares(args.limiares), args.saida, args.aviso)}")
    return 0


def resumo(args) -> int:
    texto = grafico.tabela_markdown(historico.carregar(args.historico, args.ultimas * 3),
                                    _limiares(args.limiares), args.ultimas)
    print(texto)
    _resumo_do_job("### Histórico recente\n\n" + texto)
    return 0


def main(argv: list[str]) -> int:
    if argv and argv[0] == "gate":
        return gate.main(argv[1:])
    ap = argparse.ArgumentParser(prog="llmops", description="Portão, histórico e gráficos de LLMOps do Prisma.")
    sub = ap.add_subparsers(dest="comando", required=True)
    sub.add_parser("gate", help="portão de um resultado (python -m llmops gate TIPO resultado.json)")

    p = sub.add_parser("portao", help="aplica o portão a todos os JSON de uma pasta")
    p.add_argument("pasta", type=Path)
    p.add_argument("--limiares", type=Path, default=gate.LIMIARES)
    p.add_argument("--baseline", type=Path, default=gate.BASELINE)
    p.add_argument("--registrar", action="store_true", help="grava as métricas no histórico")
    p.add_argument("--historico", type=Path, default=None, help="pasta do histórico (padrão: ~/.prisma/llmops/historico)")
    p.add_argument("--nivel", default="2")
    p.add_argument("--sha", default="")
    p.add_argument("--branch", default="")
    p.set_defaults(func=portao)

    r = sub.add_parser("rodar", help="roda os benchmarks com Gemini real (nível 2) e salva os JSON")
    r.add_argument("--saida", type=Path, required=True, help="pasta dos resultados")
    r.add_argument("--com-juiz", action="store_true", help="liga o juiz LLM (informativo)")
    r.add_argument("--rag", action="store_true", help="inclui o benchmark do RAG (precisa do índice)")
    r.add_argument("--sql", action="store_true", help="inclui o benchmark do agente-sql (precisa do banco de referência)")
    r.set_defaults(func=rodar)

    g = sub.add_parser("grafico", help="PNG com a evolução das métricas (precisa de matplotlib)")
    g.add_argument("--historico", type=Path, default=None)
    g.add_argument("--limiares", type=Path, default=gate.LIMIARES)
    g.add_argument("--saida", type=Path, default=historico.pasta_padrao().parent / "grafico.png")
    g.add_argument("--ultimas", type=int, default=30)
    g.add_argument("--aviso", default=None, help="marca d'água no gráfico (use em exemplos com dados fictícios)")
    g.set_defaults(func=desenhar)

    t = sub.add_parser("resumo", help="tabela Markdown das últimas execuções")
    t.add_argument("--historico", type=Path, default=None)
    t.add_argument("--limiares", type=Path, default=gate.LIMIARES)
    t.add_argument("--ultimas", type=int, default=10)
    t.set_defaults(func=resumo)

    args = ap.parse_args(argv)
    return args.func(args)
