"""python -m llmops {gate|portao|rodar|registrar|grafico|resumo}  (ver README.md)."""

import sys

from llmops import cli

for fluxo in (sys.stdout, sys.stderr):
    if hasattr(fluxo, "reconfigure"):
        fluxo.reconfigure(encoding="utf-8")

if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[1:]))
