import json
import subprocess

import pytest

from llmops import cli, comparar

LIM = {"roteamento": {"min": {"acerto_total": 0.85}, "max": {"p95_ms": 30000}},
       "ponta_a_ponta": {"min": {"cobertura_fatos": 0.8}}}


def grava(pasta, tipo, **metricas):
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / f"{tipo}.json").write_text(json.dumps(metricas), encoding="utf-8")
    return pasta


def test_veredito_de_taxas_e_latencia():
    assert comparar.veredito("acerto_total", 0.80, 0.90) == "melhorou"
    assert comparar.veredito("acerto_total", 0.90, 0.80) == "piorou"
    assert comparar.veredito("acerto_total", 0.90, 0.91) == "igual"          # dentro de 0,02
    assert comparar.veredito("p95_ms", 20000, 15000) == "melhorou"           # menor é melhor
    assert comparar.veredito("p95_ms", 20000, 26000) == "piorou"
    assert comparar.veredito("p95_ms", 20000, 21000) == "igual"              # dentro de 10%
    assert comparar.veredito("acerto_total", None, 0.9) == "sem comparação"


def test_mediana_entre_repeticoes(tmp_path):
    pastas = [grava(tmp_path / f"r{i}", "roteamento", acerto_total=v, p95_ms=1000 * i)
              for i, v in ((1, 0.80), (2, 0.90), (3, 0.99))]
    m = comparar.mediana_de(pastas)
    assert m["roteamento"]["acerto_total"] == 0.9 and m["roteamento"]["p95_ms"] == 2000


def test_comparar_usa_so_metricas_do_portao_e_calcula_variacao(tmp_path):
    antes = {"roteamento": {"acerto_total": 0.80, "p95_ms": 20000, "casos": 29},
             "ponta_a_ponta": {"cobertura_fatos": 0.85}}
    depois = {"roteamento": {"acerto_total": 0.95, "p95_ms": 26000, "casos": 29},
              "ponta_a_ponta": {"cobertura_fatos": 0.85}}
    linhas = {(li["tipo"], li["metrica"]): li for li in comparar.comparar(antes, depois, LIM)}
    assert ("roteamento", "casos") not in linhas                      # sem limiar: fora do gráfico
    assert linhas[("roteamento", "acerto_total")]["variacao"] == 0.15
    assert linhas[("roteamento", "acerto_total")]["veredito"] == "melhorou"
    assert linhas[("roteamento", "p95_ms")]["veredito"] == "piorou"
    assert linhas[("ponta_a_ponta", "cobertura_fatos")]["veredito"] == "igual"
    r = comparar.resumo(list(linhas.values()))
    assert (r["melhorou"], r["igual"], r["piorou"]) == (1, 1, 1)


def test_tabela_markdown():
    linhas = comparar.comparar({"roteamento": {"acerto_total": 0.8}}, {"roteamento": {"acerto_total": 0.9}}, LIM)
    texto = comparar.tabela_markdown(linhas)
    assert "▲ melhorou" in texto and "1 melhoraram" in texto
    assert "Nenhuma métrica" in comparar.tabela_markdown([])


def test_grafico_de_barras_gera_png(tmp_path):
    pytest.importorskip("matplotlib")
    linhas = comparar.comparar(
        {"roteamento": {"acerto_total": 0.8, "p95_ms": 20000}, "ponta_a_ponta": {"cobertura_fatos": 0.85}},
        {"roteamento": {"acerto_total": 0.95, "p95_ms": 26000}, "ponta_a_ponta": {"cobertura_fatos": 0.7}}, LIM)
    png = comparar.gerar_grafico(linhas, LIM, tmp_path / "c.png", "teste", aviso="EXEMPLO")
    assert png.exists() and png.read_bytes()[:4] == b"\x89PNG"
    with pytest.raises(ValueError):
        comparar.gerar_grafico([], LIM, tmp_path / "vazio.png")


def args_cli(tmp_path, **extra):
    base = ["comparar", "--saida", str(tmp_path / "saida")]
    for k, v in extra.items():
        base += [f"--{k.replace('_', '-')}", str(v)] if v is not True else [f"--{k.replace('_', '-')}"]
    return base


def test_comparar_com_resultados_prontos(tmp_path, capsys):
    pytest.importorskip("matplotlib")
    antes = grava(tmp_path / "antes", "roteamento", acerto_total=0.8, p95_ms=20000)
    depois = grava(tmp_path / "depois", "roteamento", acerto_total=0.95, p95_ms=15000)
    cod = cli.main(args_cli(tmp_path, resultados_antes=antes, resultados_depois=depois))
    assert cod == 0
    saida = tmp_path / "saida"
    assert (saida / "comparacao.png").exists() and (saida / "comparacao.md").exists()
    linhas = json.loads((saida / "comparacao.json").read_text(encoding="utf-8"))
    assert {li["veredito"] for li in linhas} == {"melhorou"}
    assert "melhoraram" in capsys.readouterr().out


def test_falhar_se_piorar(tmp_path):
    pytest.importorskip("matplotlib")
    antes = grava(tmp_path / "antes", "roteamento", acerto_total=0.95)
    depois = grava(tmp_path / "depois", "roteamento", acerto_total=0.80)
    base = args_cli(tmp_path, resultados_antes=antes, resultados_depois=depois)
    assert cli.main(base) == 0
    assert cli.main(base + ["--falhar-se-piorar"]) == 1


def test_sem_metricas_em_comum_falha(tmp_path):
    antes = grava(tmp_path / "antes", "roteamento", acerto_total=0.9)
    depois = grava(tmp_path / "depois", "ponta_a_ponta", cobertura_fatos=0.9)
    assert cli.main(args_cli(tmp_path, resultados_antes=antes, resultados_depois=depois)) == 1


def test_comparar_roda_os_dois_lados_com_repeticoes(monkeypatch, tmp_path):
    pytest.importorskip("matplotlib")
    chamadas = []

    def falso(pasta, raiz=None, com_juiz=False, rag=False, sql=False):
        chamadas.append(str(pasta))
        valor = 0.7 if "antes" in str(pasta) else 0.9
        grava(pasta, "roteamento", acerto_total=valor, p95_ms=10000)
        return True

    monkeypatch.setattr(cli, "executar_benchmarks", falso)
    cod = cli.main(args_cli(tmp_path, repeticoes=3, depois="atual", antes="atual"))
    assert cod == 0 and len(chamadas) == 6
    linhas = json.loads((tmp_path / "saida" / "comparacao.json").read_text(encoding="utf-8"))
    assert {li["metrica"]: li["veredito"] for li in linhas}["acerto_total"] == "melhorou"


def test_falha_em_um_lado_aborta(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "executar_benchmarks", lambda *a, **k: False)
    assert cli.main(args_cli(tmp_path, antes="atual")) == 1


def test_worktree_de_uma_ref(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    (repo / "agents").mkdir(parents=True)
    (repo / "agents" / "marca.txt").write_text("v1")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "add", "-A"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "v1"], cwd=repo, check=True)
    (repo / "agents" / "marca.txt").write_text("v2")        # alteração não commitada: o 'antes' não a vê
    monkeypatch.setattr(cli, "RAIZ", repo / "agents")
    monkeypatch.setattr(cli, "_git_topo", lambda: repo)
    raiz = cli._criar_worktree("HEAD", tmp_path / "wt")
    assert (raiz / "marca.txt").read_text() == "v1"
    cli._remover_worktree(raiz)
    assert not raiz.exists()


def test_ref_sem_a_pasta_agents_da_erro_claro(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    (repo / "outra").mkdir(parents=True)
    (repo / "outra" / "x.txt").write_text("1")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "add", "-A"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "velho"], cwd=repo, check=True)
    monkeypatch.setattr(cli, "RAIZ", repo / "agents")
    monkeypatch.setattr(cli, "_git_topo", lambda: repo)
    with pytest.raises(RuntimeError, match="origin/main"):
        cli._criar_worktree("HEAD", tmp_path / "wt")
    assert cli._lado("antes", "HEAD", None, type("A", (), {"repeticoes": 1})(), tmp_path, tmp_path / "wt2") is None
