"""`llmops rodar` e a opção --saida dos benchmarks, sem Gemini (o subprocesso é trocado por um falso)."""

import json
import os
import subprocess
import sys
from pathlib import Path

from llmops import cli

RAIZ = Path(__file__).resolve().parents[1]


def _falso(escreve: dict[str, dict]):
    """Substitui subprocess.run: grava o JSON de cada benchmark que 'deu certo'."""
    chamadas = []

    def run(comando, **kw):
        chamadas.append(comando)
        saida = Path(comando[comando.index("--saida") + 1])
        for chave, dado in escreve.items():
            if chave in " ".join(comando):
                saida.write_text(json.dumps(dado), encoding="utf-8")
        return subprocess.CompletedProcess(comando, 0, "", "")
    return run, chamadas


class Args:
    def __init__(self, saida, com_juiz=False, rag=False, sql=False):
        self.saida, self.com_juiz, self.rag, self.sql = saida, com_juiz, rag, sql


def test_rodar_sucesso_chama_os_benchmarks_com_saida(monkeypatch, tmp_path):
    run, chamadas = _falso({"avaliar-ponta-a-ponta": {"a": 1}, "avaliar --json": {"b": 1}})
    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.rodar(Args(tmp_path)) == 0
    assert (tmp_path / "roteamento.json").exists() and (tmp_path / "ponta_a_ponta.json").exists()
    assert "--sem-juiz" in chamadas[1] and all("--saida" in c for c in chamadas)


def test_rodar_com_sql_e_rag(monkeypatch, tmp_path):
    run, chamadas = _falso({"avaliar": {"x": 1}, "avaliar.py": {"x": 1}})
    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.rodar(Args(tmp_path, rag=True, sql=True)) == 0
    assert any("agente_sql/avaliar.py" in c for c in chamadas)
    assert (tmp_path / "sql.json").exists() and (tmp_path / "rag.json").exists()


def test_arquivo_antigo_nao_mascara_uma_falha(monkeypatch, tmp_path):
    (tmp_path / "roteamento.json").write_text('{"velho": true}')
    (tmp_path / "ponta_a_ponta.json").write_text('{"velho": true}')
    run, _ = _falso({})                       # os benchmarks "quebram": não escrevem nada
    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.rodar(Args(tmp_path)) == 1
    assert not (tmp_path / "roteamento.json").exists()


def test_benchmarks_aceitam_saida(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(RAIZ), "PYTHONIOENCODING": "utf-8", "PRISMA_ARIZE": "0",
           "PRISMA_DIR": str(tmp_path)}
    env.pop("GOOGLE_API_KEY", None)
    for modulo in (["-m", "orquestrador", "avaliar"], ["-m", "orquestrador", "avaliar-ponta-a-ponta"],
                   ["-m", "especialista", "avaliar"], ["agente_sql/avaliar.py"]):
        r = subprocess.run([sys.executable, *modulo, "--help"], capture_output=True, text=True, cwd=RAIZ, env=env)
        assert "--saida" in r.stdout, f"{modulo}: {r.stderr[-200:]}"


def test_ponta_a_ponta_usa_data_fixa_da_ana():
    from datetime import date
    from orquestrador import avaliacao_ponta_a_ponta
    assert avaliacao_ponta_a_ponta.HOJE_ANA == date(2026, 12, 5)


def test_checkout_antigo_sem_saida_usa_o_json_da_saida_padrao(monkeypatch, tmp_path):
    """Uma ref antiga (ex.: main antes do --saida) não conhece a opção: o runner refaz com --json."""
    chamadas = []

    def run(comando, **kw):
        chamadas.append(comando)
        if "--saida" in comando:
            return subprocess.CompletedProcess(comando, 2, "", "unrecognized arguments: --saida")
        return subprocess.CompletedProcess(comando, 0, 'ruído de log\n{"acerto_total": 0.9}\nmais ruído', "")

    monkeypatch.setattr(cli.subprocess, "run", run)
    saida = tmp_path / "roteamento.json"
    assert cli._rodar_python(["-m", "orquestrador", "avaliar", "--json"], saida) is True
    assert json.loads(saida.read_text(encoding="utf-8")) == {"acerto_total": 0.9}
    assert len(chamadas) == 2 and "--saida" not in chamadas[1]


def test_saida_padrao_sem_json_nao_cria_arquivo(monkeypatch, tmp_path):
    def run(comando, **kw):
        return subprocess.CompletedProcess(comando, 2 if "--saida" in comando else 0, "só texto", "")

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli._rodar_python(["-m", "x"], tmp_path / "r.json") is False
    assert cli._json_do_texto("{ nao json }") is None and cli._json_do_texto("") is None
