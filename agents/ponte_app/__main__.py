"""python -m ponte_app [--port 8012]: sobe a ponte do chat do app para o orquestrador."""

import argparse

from comum import telemetria
from ponte_app.servidor import PORTA_PADRAO, rodar

ap = argparse.ArgumentParser(prog="python -m ponte_app",
                             description="Prisma · ponte do chat do PrismaAPP para o orquestrador")
ap.add_argument("--port", type=int, default=PORTA_PADRAO)
args = ap.parse_args()
telemetria.iniciar_arize()
rodar(args.port)
