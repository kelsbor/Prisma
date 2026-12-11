import json
from datetime import datetime, timezone

import pytest

from llmops import cli, gate, grafico, historico

LIM = {"ponta_a_ponta": {"min": {"cobertura_fatos": 0.8}, "max": {"latencia_p95_ms": 60000}}}


def reg(dia, fatos, codigo=0, lat=1000):
    return historico.registro(
        "ponta_a_ponta", {"cobertura_fatos": fatos, "latencia_p95_ms": lat, "texto": "R$ 10,00", "linhas": [1]},
        codigo, sha="abc1234def", branch="main", nivel="2",
        quando=datetime(2026, 12, dia, 10, tzinfo=timezone.utc))


def test_registro_guarda_so_metricas_numericas():
    r = reg(3, 0.85)
    assert r["metricas"] == {"cobertura_fatos": 0.85, "latencia_p95_ms": 1000}
    assert r["status"] == "aprovado"
    assert "R$" not in json.dumps(r)
    assert historico.registro("x", {}, 3)["status"] == "inconclusivo"
    assert historico.registro("x", {}, 1)["status"] == "falhou"


def test_gravar_carregar_e_ordenar(tmp_path):
    for dia, fatos in ((5, 0.9), (3, 0.8), (4, 0.85)):
        historico.gravar(reg(dia, fatos), tmp_path)
    historico.atualizar_indice(tmp_path)
    regs = historico.carregar(tmp_path)
    assert [r["metricas"]["cobertura_fatos"] for r in regs] == [0.8, 0.85, 0.9]
    assert len(historico.carregar(tmp_path, ultimas=2)) == 2
    assert len(json.loads((tmp_path / "indice.json").read_text())["arquivos"]) == 3


def test_carregar_ignora_lixo_e_pasta_inexistente(tmp_path):
    (tmp_path / "ruim.json").write_text("{nao e json")
    assert historico.carregar(tmp_path) == []
    assert historico.carregar(tmp_path / "nao_existe") == []


def test_pasta_padrao_usa_prisma_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("PRISMA_DIR", str(tmp_path))
    assert historico.pasta_padrao() == tmp_path / "llmops" / "historico"


def test_tabela_markdown():
    texto = grafico.tabela_markdown([reg(3, 0.8), reg(4, 0.9)], LIM)
    assert "cobertura_fatos" in texto and "latencia_p95_ms" in texto
    assert texto.index("0.9") < texto.index("0.8")      # mais recente primeiro
    assert "sem histórico" in grafico.tabela_markdown([], LIM).lower()


def test_grafico_gera_png(tmp_path):
    pytest.importorskip("matplotlib")
    regs = [reg(3, 0.8), reg(4, 0.9, codigo=1), reg(5, 0.85, codigo=3)]
    png = grafico.gerar(regs, LIM, tmp_path / "g.png")
    assert png.exists() and png.read_bytes()[:4] == b"\x89PNG"
    com_aviso = grafico.gerar(regs, LIM, tmp_path / "aviso.png", aviso="EXEMPLO")
    assert com_aviso.read_bytes()[:4] == b"\x89PNG" and com_aviso.read_bytes() != png.read_bytes()
    with pytest.raises(ValueError):
        grafico.gerar([], LIM, tmp_path / "vazio.png")


def test_portao_registra_e_combina_codigos(tmp_path, capsys):
    res = tmp_path / "res"
    res.mkdir()
    (res / "ponta_a_ponta.json").write_text(json.dumps({
        "acuracia_rota": 1, "acuracia_destinos": 0.9, "sucesso_agentes": 1, "cobertura_fatos": 0.9,
        "cobertura_termos_fontes": 1, "numeric_grounding_rate": 1, "latencia_p95_ms": 5000}))
    hist = tmp_path / "hist"
    codigo = cli.main(["portao", str(res), "--baseline", str(tmp_path / "x.json"), "--registrar",
                       "--historico", str(hist), "--sha", "abc1234", "--branch", "main"])
    assert codigo == 0
    assert len(historico.carregar(hist)) == 1
    assert cli._combinar([0, 3]) == 3 and cli._combinar([3, 1]) == 1 and cli._combinar([0]) == 0


def test_portao_sem_resultados_reprova(tmp_path):
    assert cli.main(["portao", str(tmp_path)]) == 1


def test_resumo_do_job_escreve_no_arquivo(monkeypatch, tmp_path):
    destino = tmp_path / "resumo.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(destino))
    cli._resumo_do_job("olá")
    assert "olá" in destino.read_text(encoding="utf-8")


def test_gate_subcomando_repassa(tmp_path):
    arq = tmp_path / "vazio.json"
    arq.write_text("{}")
    assert cli.main(["gate", "rag", str(arq)]) == gate.main(["rag", str(arq)]) == 1
