# Roteiro de 2 minutos: LLMOps no Prisma

Apresentação: `Apresentacao_LLMOps_2min.pptx` (6 slides). Fala total: cerca de 225 palavras, ritmo de 112 palavras por minuto.

Cada fala também está nas notas do apresentador de cada slide.

## Slide 1: Capa (0:00 a 0:10)

Oi, pessoal! Vou mostrar em dois minutos o LLMOps do Prisma: como a gente mede, compara e automatiza a qualidade dos nossos agentes.

## Slide 2: O que construímos (0:10 a 0:30)

Montamos um fluxo em cinco passos. Os benchmarks medem roteamento, respostas e busca. O portão reprova quando uma métrica falta, cai ou regride. O histórico guarda cada execução, os gráficos mostram a evolução, e o GitHub Actions roda tudo, sem Gemini real em pull request.

## Slide 3: Gráfico 1: evolução das métricas (0:30 a 0:55)

O primeiro gráfico mostra a evolução: cada linha é uma métrica, e o tracejado é o limiar do portão. X vermelho é uma execução que reprovou; quadrado cinza é inconclusivo, como um erro de cota do Gemini. Este exemplo é fictício.

## Slide 4: Gráfico 2: antes x depois (real) (0:55 a 1:20)

O segundo compara antes e depois. A barra cinza é a main; a do depois é verde se melhorou, vermelha se piorou e azul se ficou igual. Este é o resultado real, com Gemini: o roteamento ficou em cem por cento nos dois lados. A cobertura de fatos caiu só por causa de um caso que depende da data, não por mudança de código.

## Slide 5: Progresso (1:20 a 1:45)

Sobre o progresso: 12 de 16 itens, 75 por cento. Já temos portão, histórico, gráficos, comparação, segurança e o workflow. Faltam calibrar os limiares, cadastrar a chave do Gemini, os cenários em SQL e tornar o portão obrigatório.

## Slide 6: Resumindo (1:45 a 2:00)

Resumindo: medimos, comparamos e automatizamos. O PR quinze está aberto para revisão. Valeu, pessoal!

## Dicas para treinar

- Treine com cronômetro. Se passar de 2:00, corte primeiro a lista do slide 5 e depois a frase da cobertura de fatos.
- Slides 3 e 4 são os mais importantes: aponte para o símbolo enquanto fala (X vermelho, quadrado cinza, cor da barra).
- Diga "exemplo fictício" no slide 3 e "resultado real" no slide 4. A diferença é a parte mais fácil de se perder.
- Não leia o slide: ele só ajuda a lembrar. A fala é a que está acima.

## Perguntas prováveis (com resposta curta)

- **Por que a cobertura de fatos caiu se o código não mudou?** O caso `onde_economizar` falha nos dois lados, e o ponta a
  ponta agora usa data fixa (2026-12-05), enquanto a `main` usa a data do dia. Os gabaritos mudam com a data.
- **O Gemini roda no pull request?** Não. O Gemini real só roda agendado ou manual; no PR roda só o nível offline, sem chave.
- **Os limiares são definitivos?** Não, são provisórios (pior valor medido menos uma margem). Falta calibrar com mais medições.
- **Usamos Phoenix?** Não. Foi experimentado localmente e adiado; o Arize AX é opcional e fica desligado por padrão.
- **O que falta para valer como bloqueio de merge?** Cadastrar o secret `GOOGLE_API_KEY` e marcar o check `llmops-portao` como obrigatório.
