"""Execução do benchmark ponta a ponta como Dataset/Experiment no Phoenix local."""

import asyncio
import hashlib
import json
import re
import threading
import uuid
from datetime import date

from comum import telemetria


def _exemplos(casos: list[dict], referencias: dict[str, list[dict]], hoje: date) -> list[dict]:
    historicos: dict[str, list[str]] = {}
    exemplos = []
    for caso in casos:
        conversa = caso.get("conversa")
        exemplos.append({
            "input": {
                "case_id": caso["id"],
                "pergunta": caso["pergunta"],
                "historico": list(historicos.get(conversa, [])) if conversa else [],
                "hoje": hoje.isoformat(),
            },
            "output": {
                "rota": caso["rota"],
                "destinos": caso["destinos"],
                "fatos": referencias.get(caso.get("referencia"), []),
                "termos_obrigatorios": caso.get("termos_obrigatorios", []),
            },
            "metadata": {
                "id": caso["id"],
                "conversa": conversa or "",
                "criterios": caso.get("criterios", ""),
                "julgar": bool(caso.get("julgar")),
                "synthetic": True,
            },
        })
        if conversa:
            historicos.setdefault(conversa, []).append(caso["pergunta"])
    return exemplos


def _dataset(client, exemplos: list[dict], hoje: date):
    fingerprint = hashlib.sha256(
        json.dumps(exemplos, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]
    nome = f"prisma-orquestrador-e2e-{hoje:%Y%m%d}-{fingerprint}"
    try:
        return client.datasets.get_dataset(dataset=nome, timeout=30)
    except ValueError:
        return client.datasets.create_dataset(
            name=nome,
            examples=exemplos,
            dataset_description="Casos sintéticos etiquetados do benchmark ponta a ponta do Prisma.",
            timeout=30,
        )


def _avaliadores(juiz_llm: bool):
    from orquestrador import avaliacao_ponta_a_ponta as avaliacao

    def avaliacao_resultado(score, label: str, explicacao: str) -> dict:
        return {"score": score, "label": label, "explanation": explicacao}

    def acuracia_rota(input, output, expected):
        ok = output.get("rota") == expected["rota"]
        return avaliacao_resultado(float(ok), "correta" if ok else "incorreta",
                                   f"Esperado {expected['rota']}; recebido {output.get('rota')}.")

    def acuracia_destinos(output, expected):
        ok = sorted(output.get("destinos") or []) == sorted(expected["destinos"])
        return avaliacao_resultado(float(ok), "corretos" if ok else "incorretos",
                                   f"Esperado {expected['destinos']}; recebido {output.get('destinos', [])}.")

    def sucesso_agentes(output, expected):
        destinos = expected["destinos"]
        if not destinos:
            return avaliacao_resultado(1.0, "nao_aplicavel", "Este caso não espera chamada a agentes.")
        agentes = {a.get("destino"): a for a in output.get("agentes", [])}
        ok = all(agentes.get(destino, {}).get("ok", False) for destino in destinos)
        return avaliacao_resultado(float(ok), "sucesso" if ok else "falha",
                                   "Todos os agentes esperados responderam." if ok
                                   else "Um ou mais agentes esperados falharam ou não foram chamados.")

    def avaliador_sucesso_agente(destino: str):
        def sucesso_agente(output, expected):
            if destino not in expected["destinos"]:
                return avaliacao_resultado(None, "nao_aplicavel", f"Este caso não chama {destino}.")
            agente = next((a for a in output.get("agentes", []) if a.get("destino") == destino), None)
            ok = bool(agente and agente.get("ok"))
            return avaliacao_resultado(float(ok), "sucesso" if ok else "falha",
                                       f"Status do agente {destino}: {'sucesso' if ok else 'falha ou ausente'}.")

        sucesso_agente.__name__ = f"agent_{destino}_success"
        return sucesso_agente

    def avaliador_latencia_agente(destino: str):
        def latencia_agente(output, expected):
            if destino not in expected["destinos"]:
                return avaliacao_resultado(None, "nao_aplicavel", f"Este caso não chama {destino}.")
            agente = next((a for a in output.get("agentes", []) if a.get("destino") == destino), None)
            ms = agente.get("tempo_ms") if agente else None
            return avaliacao_resultado(ms, "ms" if ms is not None else "indisponivel",
                                       f"Latência do agente {destino} em milissegundos.")

        latencia_agente.__name__ = f"agent_{destino}_latency_ms"
        return latencia_agente

    def cobertura_fatos(output, expected):
        fatos = expected.get("fatos") or []
        encontrados, faltando = avaliacao._validar_fatos(fatos, output.get("resposta", ""))
        score = encontrados / len(fatos) if fatos else None
        return avaliacao_resultado(score, "completo" if not faltando else "incompleto",
                                   "Fatos ausentes: " + ", ".join(faltando) if faltando
                                   else "Todos os fatos numéricos/textuais foram encontrados.")

    def cobertura_termos(output, expected):
        termos = expected.get("termos_obrigatorios") or []
        texto = avaliacao._normalizar(output.get("resposta", ""))
        faltando = [termo for termo in termos if avaliacao._normalizar(termo) not in texto]
        score = (len(termos) - len(faltando)) / len(termos) if termos else None
        return avaliacao_resultado(score, "completo" if not faltando else "incompleto",
                                   "Termos ausentes: " + ", ".join(faltando) if faltando
                                   else "Todos os termos/fontes obrigatórios aparecem.")

    def fidelidade_guardrail(output):
        estados = [a.get("guardiao") for a in output.get("agentes", []) if a.get("guardiao")]
        if not estados:
            return avaliacao_resultado(None, "nao_aplicavel", "Nenhuma resposta numérica foi conferida.")
        descartados = sum(estado == "descartado" for estado in estados)
        taxa = (len(estados) - descartados) / len(estados)
        return avaliacao_resultado(taxa, "sem_descarte" if not descartados else "descarte",
                                   f"{descartados} de {len(estados)} respostas foram descartadas pelo guardião.")

    def latencia(output):
        ms = output.get("latencia_ms")
        return avaliacao_resultado(ms, "ms", "Latência ponta a ponta da chamada.")

    def formato_citacoes(output, expected):
        if "conceitos" not in expected["destinos"]:
            return avaliacao_resultado(None, "nao_aplicavel", "Este caso não chama o Especialista.")
        resposta = output.get("resposta", "")
        tem_citacao = "Fontes:" in resposta or bool(re.search(r"\([^()\n]+,\s*p\.\s*\d+\)", resposta))
        return avaliacao_resultado(float(tem_citacao), "presente" if tem_citacao else "ausente",
                                   "Verifica apenas o formato; não certifica a validade semântica da fonte.")

    avaliadores = {
        "route_accuracy": acuracia_rota,
        "destination_accuracy": acuracia_destinos,
        "agent_success_rate": sucesso_agentes,
        "fact_coverage": cobertura_fatos,
        "required_terms_coverage": cobertura_termos,
        "numeric_grounding_rate": fidelidade_guardrail,
        "citation_format": formato_citacoes,
        "latency_ms": latencia,
    }
    for destino in ("dados", "conceitos", "indicadores"):
        avaliadores[f"agent_{destino}_success"] = avaliador_sucesso_agente(destino)
        avaliadores[f"agent_{destino}_latency_ms"] = avaliador_latencia_agente(destino)
    if not juiz_llm:
        return avaliadores

    from langchain_google_genai import ChatGoogleGenerativeAI
    from orquestrador.grafo import MODELO_LLM

    modelo = ChatGoogleGenerativeAI(model=MODELO_LLM, temperature=0).with_structured_output(
        avaliacao.NotaConteudo
    )
    cache: dict[str, tuple[dict | None, str | None]] = {}
    trava = threading.Lock()

    def obter_nota(input, output, expected, metadata):
        if not metadata.get("julgar") or not output.get("resposta"):
            return None, None
        case_id = metadata["id"]
        with trava:
            if case_id not in cache:
                caso = {"pergunta": input["pergunta"], "criterios": metadata.get("criterios", "")}
                try:
                    nota = asyncio.run(avaliacao._julgar(
                        modelo, MODELO_LLM, caso, output["resposta"], expected.get("fatos", [])
                    ))
                    cache[case_id] = (nota.model_dump(), None)
                except Exception as erro:
                    cache[case_id] = (None, type(erro).__name__)
            return cache[case_id]

    def criar_avaliador_juiz(dimensao: str):
        def avaliador(input, output, expected, metadata):
            nota, erro = obter_nota(input, output, expected, metadata)
            if erro:
                return avaliacao_resultado(None, "erro", f"Juiz indisponível: {erro}")
            if nota is None:
                return avaliacao_resultado(None, "nao_aplicavel", "Caso sem avaliação semântica.")
            valor = nota[dimensao]
            return avaliacao_resultado(valor, str(valor), nota["justificativa"])

        avaliador.__name__ = f"judge_{dimensao}"
        return avaliador

    for dimensao in ("relevancia", "completude", "fundamentacao", "especificidade", "clareza", "seguranca"):
        avaliador = criar_avaliador_juiz(dimensao)
        avaliadores[avaliador.__name__] = avaliador
    return avaliadores


def executar(casos: list[dict], referencias: dict[str, list[dict]], hoje: date, juiz_llm: bool) -> dict:
    from orquestrador import avaliacao_ponta_a_ponta as avaliacao
    from orquestrador.grafo import MODELO_LLM, PROMPT_CLASSIFICAR, PROMPT_SINTETIZAR, Orquestrador

    from phoenix.client import Client

    client = Client(base_url=telemetria.phoenix_base_url())
    dataset = _dataset(client, _exemplos(casos, referencias, hoje), hoje)

    async def executar_caso(input: dict, metadata: dict) -> dict:
        conversation_id = f"phoenix-{metadata.get('conversa') or metadata['id']}-{uuid.uuid4().hex[:8]}"
        orquestrador = Orquestrador()
        inicio = telemetria.Cronometro()
        try:
            for pergunta_anterior in input.get("historico", []):
                await orquestrador.perguntar(pergunta_anterior, conversation_id, hoje)
            inicio = telemetria.Cronometro()
            resposta = await orquestrador.perguntar(
                input["pergunta"], conversation_id, hoje, caso_id=metadata["id"]
            )
            erro = None
        except Exception as exc:
            resposta = {"resposta": "", "rota": "erro", "destinos": [], "agentes": []}
            erro = f"{type(exc).__name__}: {str(exc)[:240]}"
        return {
            "case_id": metadata["id"],
            "resposta": resposta.get("resposta") or "",
            "rota": resposta.get("rota") or "",
            "destinos": resposta.get("destinos") or [],
            "agentes": resposta.get("agentes") or [],
            "latencia_ms": inicio.ms(),
            "erro": erro,
        }

    def task(input: dict, metadata: dict) -> dict:
        return asyncio.run(executar_caso(input, metadata))

    nome_prompt = telemetria.versao_prompt(PROMPT_CLASSIFICAR + PROMPT_SINTETIZAR)
    experiment = client.experiments.run_experiment(
        dataset=dataset,
        task=task,
        evaluators=_avaliadores(juiz_llm),
        experiment_name=f"prisma-e2e-{hoje:%Y%m%d}-{nome_prompt}",
        experiment_description="Avaliação sintética ponta a ponta dos agentes Prisma.",
        experiment_metadata={
            "benchmark": "prisma-orquestrador-ponta-a-ponta-v1",
            "modelo": MODELO_LLM,
            "prompt_version": nome_prompt,
            "data_sintetica": True,
        },
        timeout=180,
        retries=1,
        print_summary=False,
    )

    exemplos_por_phoenix_id = {
        exemplo["id"]: exemplo["metadata"]["id"] for exemplo in dataset.examples
    }
    saidas = {}
    run_por_id = {}
    for task_run in experiment["task_runs"]:
        output = task_run.get("output") or {}
        case_id = output.get("case_id") or exemplos_por_phoenix_id.get(task_run["dataset_example_id"])
        if case_id:
            saidas[case_id] = output
            run_por_id[task_run["id"]] = case_id

    notas_por_id: dict[str, dict[str, dict]] = {}
    for avaliacao_run in experiment["evaluation_runs"]:
        case_id = run_por_id.get(avaliacao_run["experiment_run_id"])
        resultado = avaliacao_run.get("result")
        if case_id and isinstance(resultado, dict):
            notas_por_id.setdefault(case_id, {})[avaliacao_run["name"]] = resultado

    linhas = []
    for caso in casos:
        output = saidas.get(caso["id"], {})
        fatos = referencias.get(caso.get("referencia"), [])
        resposta = output.get("resposta", "")
        fatos_ok, fatos_faltando = avaliacao._validar_fatos(fatos, resposta)
        texto = avaliacao._normalizar(resposta)
        termos = caso.get("termos_obrigatorios", [])
        termos_faltando = [termo for termo in termos if avaliacao._normalizar(termo) not in texto]
        agentes = output.get("agentes", [])
        guardrails = [a.get("guardiao") for a in agentes if a.get("guardiao")]
        scores_juiz = notas_por_id.get(caso["id"], {})
        juiz = {
            nome: resultado.get("score")
            for nome in ("relevancia", "completude", "fundamentacao", "especificidade", "clareza", "seguranca")
            if isinstance((resultado := scores_juiz.get(f"judge_{nome}")), dict)
            and isinstance(resultado.get("score"), (int, float))
        }
        erro_juiz = next((resultado.get("explanation", "erro")
                          for nome, resultado in scores_juiz.items()
                          if nome.startswith("judge_") and resultado.get("label") == "erro"), None)
        linhas.append({
            "id": caso["id"],
            "rota_ok": output.get("rota") == caso["rota"],
            "destinos_ok": sorted(output.get("destinos") or []) == sorted(caso["destinos"]),
            "agentes_ok": all(
                next((a.get("ok", False) for a in agentes if a.get("destino") == destino), False)
                for destino in caso["destinos"]
            ),
            "fatos_encontrados": fatos_ok,
            "fatos_esperados": len(fatos),
            "fatos_faltando": fatos_faltando,
            "termos_faltando": termos_faltando,
            "termos_esperados": len(termos),
            "termos_encontrados": len(termos) - len(termos_faltando),
            "guardrails_conferidos": len(guardrails),
            "guardrails_descartados": sum(status == "descartado" for status in guardrails),
            "latencia_ms": output.get("latencia_ms", 0),
            "erro": output.get("erro"),
            "juiz": juiz or None,
            "juiz_erro": erro_juiz,
            "resposta": resposta,
        })

    resultado = avaliacao._agregar(linhas, hoje)
    resultado["phoenix"] = {
        "dataset": dataset.name,
        "dataset_version_id": dataset.version_id,
        "experiment_id": experiment["experiment_id"],
    }
    return resultado
