import argparse
import asyncio
import json

from comum import telemetria

telemetria.iniciar_arize()

from especialista import agente, dados, rag
from especialista.app import mcp


def mostrar(x):
    print(json.dumps(x, ensure_ascii=False, indent=2))


parser = argparse.ArgumentParser(prog="python -m especialista", description="Prisma · Agente Especialista")
sub = parser.add_subparsers(dest="comando")
sv = sub.add_parser("servidor", help="servidor MCP (stdio; com --http, serviço local)")
sv.add_argument("--http", action="store_true", help="servir via HTTP em 127.0.0.1, com token")
sv.add_argument("--port", type=int, default=8002)
sub.add_parser("status", help="o que está indexado e o que falta")
i = sub.add_parser("indexar", help="indexa arquivos novos ou alterados da base")
i.add_argument("--refazer", action="store_true", help="apaga o índice e indexa tudo de novo")
b = sub.add_parser("buscar", help="mostra os trechos mais relevantes para uma pergunta")
b.add_argument("pergunta")
b.add_argument("-k", type=int, default=4, help="quantos trechos mostrar (padrão: 4)")
r = sub.add_parser("resumo", help="resumo do mês com os dados da Pluggy")
r.add_argument("--periodo")
p = sub.add_parser("perguntar", help="resposta do especialista (RAG + dados + Gemini)")
p.add_argument("pergunta")
p.add_argument("--com-dados", action="store_true", help="inclui o resumo do mês (dados da Pluggy) na resposta")
p.add_argument("--periodo")
lp = sub.add_parser("prompts", help="mostra os últimos prompts registrados (~/.prisma/logs/prompts.jsonl)")
lp.add_argument("-n", type=int, default=1, help="quantos (padrão: o último)")
lp.add_argument("--json", action="store_true", help="registros completos em JSON")
av = sub.add_parser("avaliar", help="mede a busca com perguntas de teste e sugere a nota mínima")
av.add_argument("-k", type=int, default=4)
av.add_argument("--json", action="store_true")
av.add_argument("--saida", help="grava o resultado em JSON limpo neste arquivo")
args = parser.parse_args()

def executar():
    if args.comando is None or (args.comando == "servidor" and not args.http):
        mcp.run(transport="stdio")                      # servidor MCP
    elif args.comando == "servidor":
        from comum.servidor_http import app_com_token, rodar
        rodar(app_com_token(mcp, "agente-especialista"), "agente-especialista", args.port)
    elif args.comando == "status":
        mostrar(rag.status())
    elif args.comando == "indexar":
        mostrar(rag.indexar(refazer=args.refazer))
    elif args.comando == "buscar":
        for t in rag.buscar(args.pergunta, args.k):
            print(f"\n[{t['nota']:.3f}] {t['fonte']}, p. {t['pagina']}\n{t['texto']}")   # trecho inteiro
    elif args.comando == "resumo":
        mostrar(dados.resumo(args.periodo))
    elif args.comando == "prompts":
        from especialista import log_prompts
        regs = log_prompts.ultimos(args.n)
        if not regs:
            print(f"Nenhum prompt registrado ainda em {log_prompts.ARQUIVO}")
        for r in regs:
            if args.json:
                mostrar(r)
                continue
            print(f"\n===== {r['quando']} · {r.get('gerado_por')} · {r.get('segundos', '?')} s =====")
            print(f"Pergunta: {r['pergunta']}")
            for t in r.get("trechos", []):
                print(f"  [{t['nota']:.3f}] {'usado ' if t['usado'] else 'abaixo'} {t['fonte']}, p. {t['pagina']}")
            print("\n----- prompt -----")
            print(r.get("prompt") or "(não montado)")
            print("----- resposta -----")
            print(r.get("resposta"))
    elif args.comando == "avaliar":
        from especialista import avaliacao
        r = avaliacao.avaliar(args.k)
        if args.saida:
            from pathlib import Path
            Path(args.saida).parent.mkdir(parents=True, exist_ok=True)
            Path(args.saida).write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
        mostrar(r) if args.json else avaliacao.imprimir(r)
    elif args.comando == "perguntar":
        resumo = dados.resumo(args.periodo) if args.com_dados else None
        mostrar(agente.perguntar(args.pergunta, resumo, asyncio.run(dados.indicadores())))


try:
    executar()
except RuntimeError as erro:             # ex.: GOOGLE_API_KEY ausente, SQLite antigo
    raise SystemExit(f"Erro: {erro}")
