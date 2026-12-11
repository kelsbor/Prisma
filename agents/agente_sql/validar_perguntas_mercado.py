"""Valida as consultas determinísticas de gastos por categoria de mercado."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import agente
from metricas import MetricasExecucao


PERGUNTAS = (
    ("setembro", "quanto gastei com mercado em setembro de 2026?"),
    ("setembro repetido", "quanto gastei com mercado em setembro de 2026?"),
    ("setembro com categoria", "Quanto eu gastei na categoria mercado no mês de setembro de 2026?"),
    ("setembro supermercado", "quanto gastei com supermercado em setembro de 2026?"),
    ("outubro", "quanto gastei com mercado em outubro de 2026?"),
    ("outubro supermercado", "Quanto eu gastei na categoria supermercado no mês de outubro de 2026?"),
    ("sem registros", "quanto gastei com mercado em janeiro de 1900?"),
)


def main() -> None:
    resultados = []
    with tempfile.TemporaryDirectory(prefix="prisma-validacao-") as pasta:
        caminho_metricas = Path(pasta) / "metricas.db"
        with (
            patch.object(agente, "MetricasExecucao",
                         side_effect=lambda: MetricasExecucao(caminho_metricas)),
            patch.object(agente, "perguntar_ao_llm",
                         side_effect=AssertionError("A validação determinística não deve chamar o Gemini.")),
        ):
            for nome, pergunta in PERGUNTAS:
                resultado = agente.responder_detalhado(pergunta)
                assert resultado["status"] == "sucesso", f"{nome}: consulta não concluída"
                assert "lower(categoria) LIKE '%mercado%'" in resultado["sql"], f"{nome}: filtro de categoria ausente"
                assert "descricao" not in resultado["sql"], f"{nome}: filtro de descrição inesperado"
                assert "estabelecimento" not in resultado["sql"], f"{nome}: filtro de estabelecimento inesperado"
                resultados.append((nome, pergunta, resultado))

    setembro = resultados[0][2]
    for nome, _, resultado in resultados[1:4]:
        assert resultado["sql"] == setembro["sql"], f"{nome}: o SQL de setembro variou"
        assert resultado["dados"]["linhas"] == setembro["dados"]["linhas"], f"{nome}: os dados de setembro variaram"
        assert resultado["resposta"] == setembro["resposta"], f"{nome}: a resposta de setembro variou"

    outubro = resultados[4][2]
    variante_outubro = resultados[5][2]
    assert variante_outubro["sql"] == outubro["sql"], "As variantes de outubro geraram SQL diferente."
    assert variante_outubro["dados"]["linhas"] == outubro["dados"]["linhas"], "Os dados de outubro variaram."
    assert variante_outubro["resposta"] == outubro["resposta"], "As respostas de outubro variaram."

    vazio = resultados[6][2]
    assert vazio["dados"]["linhas"] == [[0, 0]], "O mês sem registros deveria retornar zero."
    assert vazio["resposta"] == "Não encontrei gastos na categoria Mercado em janeiro de 1900."

    for nome, pergunta, resultado in resultados:
        print(f"Pergunta: {pergunta}")
        print(f"Resposta: {resultado['resposta']}")
        print()
    print(f"OK: {len(resultados)} perguntas; critérios de categoria e consistência confirmados.")


if __name__ == "__main__":
    main()
