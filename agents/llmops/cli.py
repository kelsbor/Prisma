"""Linha de comando do LLMOps: python -m llmops {gate|portao|rodar|comparar|grafico|resumo}."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import tempfile

from llmops import comparar as comp
from llmops import gate, grafico, historico
from llmops.tipos import ARQUIVOS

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


def _json_do_texto(texto: str) -> dict | None:
    """Pega o objeto JSON de uma saída com ruído de log (do primeiro `{` ao último `}`)."""
    ini, fim = texto.find("{"), texto.rfind("}")
    if ini < 0 or fim <= ini:
        return None
    try:
        dado = json.loads(texto[ini:fim + 1])
    except ValueError:
        return None
    return dado if isinstance(dado, dict) else None


def _rodar_python(comando: list[str], saida: Path, raiz: Path = RAIZ) -> bool:
    """Roda um benchmark em `raiz` (a pasta agents/ de um checkout) e confere o JSON de saída.

    Apaga o arquivo antigo antes: um resultado velho não pode mascarar uma execução que quebrou. Se o
    checkout for antigo e não conhecer `--saida` (argparse sai com 2), repete com `--json` e extrai o
    JSON da saída padrão."""
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.unlink(missing_ok=True)
    env = {**os.environ, "PYTHONPATH": str(raiz), "PYTHONIOENCODING": "utf-8"}
    env_real = RAIZ / ".env"            # um worktree não tem o .env (fora do git): usa o do projeto
    if raiz != RAIZ and env_real.exists() and "PRISMA_ENV_FILE" not in env:
        env["PRISMA_ENV_FILE"] = str(env_real)
    r = subprocess.run([sys.executable, *comando, "--saida", str(saida)], cwd=raiz, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not saida.exists() and r.returncode == 2:
        r = subprocess.run([sys.executable, *[c for c in comando if c != "--json"], "--json"], cwd=raiz, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        dado = _json_do_texto(r.stdout or "")
        if dado is not None:
            saida.write_text(json.dumps(dado, ensure_ascii=False, indent=2), encoding="utf-8")
    # o benchmark pode terminar com código 1 quando há casos reprovados; o que importa é ter o JSON
    return saida.exists()


def executar_benchmarks(pasta: Path, raiz: Path = RAIZ, com_juiz: bool = False, rag: bool = False,
                        sql: bool = False) -> bool:
    pasta = Path(pasta).resolve()
    ok = _rodar_python(["-m", "orquestrador", "avaliar", "--json"], pasta / ARQUIVOS["roteamento"], raiz)
    pap = ["-m", "orquestrador", "avaliar-ponta-a-ponta", "--json"] + ([] if com_juiz else ["--sem-juiz"])
    ok = _rodar_python(pap, pasta / ARQUIVOS["ponta_a_ponta"], raiz) and ok
    if rag:
        ok = _rodar_python(["-m", "especialista", "avaliar", "--json"], pasta / ARQUIVOS["rag"], raiz) and ok
    if sql:
        ok = _rodar_python(["agente_sql/avaliar.py"], pasta / ARQUIVOS["sql"], raiz) and ok
    return ok


def rodar(args) -> int:
    return 0 if executar_benchmarks(args.saida, RAIZ, args.com_juiz, args.rag, args.sql) else 1


def _git_topo() -> Path:
    return Path(_git("rev-parse", "--show-toplevel") or RAIZ.parent)


def _criar_worktree(ref: str, tmp: Path) -> Path:
    """Checkout limpo de `ref` numa pasta temporária; devolve o agents/ dele."""
    topo = _git_topo()
    destino = Path(tmp) / f"wt-{abs(hash(ref)) % 10**6}"
    subprocess.run(["git", "worktree", "add", "--detach", str(destino), ref], cwd=topo, check=True,
                   capture_output=True, text=True)
    agents = destino / RAIZ.relative_to(topo)
    if not agents.is_dir():
        subprocess.run(["git", "worktree", "remove", "--force", str(destino)], cwd=topo, capture_output=True)
        raise RuntimeError(f"A ref '{ref}' não tem a pasta {RAIZ.relative_to(topo)}/ (estrutura antiga ou branch "
                           "local desatualizada). Use uma ref atual, como origin/main, depois de `git fetch`.")
    return agents


def _remover_worktree(raiz_agents: Path) -> None:
    topo = _git_topo()
    destino = raiz_agents
    for _ in range(len(RAIZ.relative_to(topo).parts)):
        destino = destino.parent
    subprocess.run(["git", "worktree", "remove", "--force", str(destino)], cwd=topo, capture_output=True, text=True)


def _lado(nome: str, ref: str, pronto: Path | None, args, base: Path, tmp: Path) -> list[Path] | None:
    """Pastas de resultado de um lado da comparação (None se algum benchmark quebrou)."""
    if pronto:
        return [Path(pronto)]
    atual = ref in ("", "atual")
    try:
        raiz = RAIZ if atual else _criar_worktree(ref, tmp)
    except (RuntimeError, subprocess.CalledProcessError) as erro:
        detalhe = erro.stderr.strip() if isinstance(erro, subprocess.CalledProcessError) and erro.stderr else erro
        print(f"Não foi possível abrir a ref '{ref}': {detalhe}", file=sys.stderr)
        return None
    try:
        pastas = []
        for i in range(args.repeticoes):
            pasta = base / nome / f"rep{i + 1}"
            print(f"[{nome}] {'checkout atual' if atual else ref}: repetição {i + 1} de {args.repeticoes}...",
                  flush=True)
            if not executar_benchmarks(pasta, raiz, args.com_juiz, args.rag, args.sql):
                print(f"Falha ao medir o lado '{nome}' ({ref}).", file=sys.stderr)
                return None
            pastas.append(pasta)
        return pastas
    finally:
        if not atual:
            _remover_worktree(raiz)


def comparar_cmd(args) -> int:
    base = Path(args.saida).resolve()
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        antes = _lado("antes", args.antes, args.resultados_antes, args, base, Path(tmp))
        depois = _lado("depois", args.depois, args.resultados_depois, args, base, Path(tmp)) if antes else None
    if not antes or not depois:
        return 1
    limiares = _limiares(args.limiares)
    linhas = comp.comparar(comp.mediana_de(antes), comp.mediana_de(depois), limiares)
    if not any(li["veredito"] != comp.SEM_PAR for li in linhas):
        print("Nenhuma métrica em comum entre antes e depois.", file=sys.stderr)
        return 1
    rotulo_antes = "resultados informados" if args.resultados_antes else (args.antes or "atual")
    rotulo_depois = "resultados informados" if args.resultados_depois else (args.depois or "atual")
    titulo = args.titulo or f"{rotulo_antes} x {rotulo_depois}" + (
        f" (mediana de {args.repeticoes})" if args.repeticoes > 1 else "")
    png = comp.gerar_grafico(linhas, limiares, base / "comparacao.png", titulo, args.aviso)
    tabela = comp.tabela_markdown(linhas)
    (base / "comparacao.md").write_text(f"### Antes x depois: {titulo}\n\n{tabela}\n", encoding="utf-8")
    (base / "comparacao.json").write_text(json.dumps(linhas, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"### Antes x depois: {titulo}\n\n{tabela}\n\nGráfico: {png}")
    _resumo_do_job(f"### Antes x depois: {titulo}\n\n{tabela}")
    if args.falhar_se_piorar and comp.resumo(linhas)[comp.PIOROU]:
        return 1
    return 0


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

    c = sub.add_parser("comparar", help="antes x depois de uma mudança: roda os benchmarks nos dois lados e "
                                        "gera o gráfico de barras e a tabela")
    c.add_argument("--antes", default="origin/main", help="ref git do 'antes' (padrão: origin/main; faça "
                                                        "`git fetch` antes, a main local pode estar velha)")
    c.add_argument("--depois", default="atual", help="ref git do 'depois' ou 'atual' = esta pasta, com as "
                                                      "alterações não commitadas (padrão)")
    c.add_argument("--resultados-antes", type=Path, help="usa esta pasta de resultados em vez de rodar o 'antes'")
    c.add_argument("--resultados-depois", type=Path, help="usa esta pasta de resultados em vez de rodar o 'depois'")
    c.add_argument("--repeticoes", type=int, default=1, help="repete cada lado N vezes e compara a mediana (o "
                                                              "Gemini varia entre execuções; 3 é um bom valor)")
    c.add_argument("--saida", type=Path, default=historico.pasta_padrao().parent / "comparacao")
    c.add_argument("--limiares", type=Path, default=gate.LIMIARES)
    c.add_argument("--titulo", default="")
    c.add_argument("--aviso", default=None, help="marca d'água (use em exemplos com dados fictícios)")
    c.add_argument("--com-juiz", action="store_true")
    c.add_argument("--rag", action="store_true")
    c.add_argument("--sql", action="store_true")
    c.add_argument("--falhar-se-piorar", action="store_true", help="sai com 1 se alguma métrica piorar")
    c.set_defaults(func=comparar_cmd)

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
