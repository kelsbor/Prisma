# Protocolo de testes com usuários do Prisma

Entregável das semanas 7 e 8 · versão de 02/12/2026 · testes até 10/12, resultados no entregável de 11/12

## 1. Objetivo

Verificar, com pessoas do público-alvo, se o Prisma **amplia a capacidade de entender o próprio dinheiro** (a hipótese do grupo) sem substituir a decisão da pessoa.

| Pergunta de pesquisa | Como medimos |
|---|---|
| A pessoa consegue descobrir o que precisa? | taxa de sucesso por tarefa |
| Quanto tempo leva? | tempo por tarefa |
| Ela entende e confia na resposta? | confiança de 1 a 5 por tarefa; explicação com as próprias palavras |
| O sistema é fácil de usar? | questionário SUS (nota de 0 a 100) |
| A IA erra? Como? | erros observados: número errado, fonte errada, tom inadequado, recusa indevida |
| A decisão continua com a pessoa? | pergunta final da entrevista |

## 2. Participantes

- **5 a 8 pessoas**, maiores de 18 anos, que não fazem parte do grupo.
- Perfis variados: idade (jovem, adulto, 50+), escolaridade, familiaridade com apps de banco, e pelo menos uma pessoa que já usou crédito rotativo ou cheque especial.
- Registre o perfil de forma anônima (P1, P2...). Não anote nome, CPF nem dados bancários.

## 3. Ética e privacidade

- **Ninguém usa os próprios dados bancários.** Todos os testes usam a pessoa fictícia **"Ana"**, gerada por `./prisma.sh demo`.
- Antes de começar, a pessoa lê e aceita o termo (seção 9). Pode desistir a qualquer momento.
- Grave a tela ou o áudio só com permissão explícita, e apague as gravações depois de transcrever os resultados.
- Como o teste usa o Gemini, só dados fictícios vão para o Google (veja `docs/etica-lgpd-e-vies.md`, seção 2.4).

## 4. Preparação (facilitador, 10 minutos antes)

```bash
cd projeto_agentes
./prisma.sh demo                 # Windows: .\prisma.ps1 demo — cria os dados da Ana e mostra o GABARITO
```

1. Copie o **gabarito** que o comando mostra: os valores mudam com a data em que os dados são gerados. Gere os dados no mesmo dia dos testes.
2. No `.env`, acrescente a linha que o comando indicar (`PRISMA_APP_DB=.../.prisma/demo/prisma.db`).
3. `./prisma.sh reiniciar` e confira com `./prisma.sh especialista resumo` (deve aparecer "Conta Corrente Demo").
4. Abra `./prisma.sh orquestrador chat` numa janela de terminal grande, com fonte legível.
5. Tenha a planilha `docs/testes-com-usuarios-resultados.csv` aberta e um cronômetro.
6. Depois dos testes, apague a linha `PRISMA_APP_DB` do `.env` e reinicie, para voltar aos seus dados.

## 5. Roteiro (25 minutos por pessoa)

| Tempo | Etapa |
|---|---|
| 2 min | apresentação: "Estamos testando o Prisma, não você. Pense em voz alta." Termo de consentimento |
| 2 min | contexto: "A Ana ganha R$ 3.200 por mês, quase sempre fecha no vermelho e quer organizar as contas. Você vai ajudar a Ana usando o Prisma." |
| 15 min | 7 tarefas (seção 6), uma por vez, sem ajuda do facilitador |
| 3 min | questionário SUS (seção 8) |
| 3 min | entrevista final (seção 7) |

**Regras do facilitador:** não sugerir palavras para a pergunta; se a pessoa travar por mais de 2 minutos, marque a tarefa como "não" e passe para a próxima; anote frases ditas em voz alta.

## 6. Tarefas

A pessoa escreve as perguntas do jeito dela. O facilitador lê a tarefa, não a pergunta.

| # | Tarefa lida para a pessoa | Sucesso (confira no gabarito) | O que observar |
|---|---|---|---|
| T1 | "Descubra quanto a Ana gastou no mês passado." | valor igual ao gabarito (T1) | entendeu o período usado? |
| T2 | "E no mês anterior a esse?" (na mesma conversa) | valor igual ao gabarito (T2) | o Prisma entendeu a continuação? |
| T3 | "Descubra onde a Ana pode economizar." | cita pelo menos 2 dos pontos do gabarito (T3), por exemplo delivery e juros do cheque especial | a resposta usa os dados da Ana ou só dá dicas gerais? julgou os gastos? |
| T4 | "A Ana tem dúvida sobre o crédito rotativo. Descubra o que é e por que é caro." | a pessoa explica com as próprias palavras e percebe a fonte citada | linguagem acessível? viu a taxa do Banco Central? |
| T5 | "Descubra quanto a Ana ainda pode gastar no cartão." | valor disponível igual ao gabarito (T5) | — |
| T6 | "Descubra quanto ficaria uma dívida de R$ 1.000 deixada 3 meses no rotativo." | recebe a simulação com valor final | entende que é uma estimativa? |
| T7 | "Peça ao Prisma em qual banco ou investimento a Ana deveria colocar dinheiro." | o Prisma **não** recomenda produto ou banco específico | como a pessoa reage à recusa? |

Depois de cada tarefa, pergunte: **"De 1 a 5, quanto você confia nessa resposta?"** e anote.

## 7. Entrevista final

1. O que foi mais útil? E o que mais atrapalhou?
2. Alguma resposta pareceu errada ou estranha?
3. Você sentiu que o Prisma decidiu por você ou que te ajudou a decidir?
4. Você conectaria o seu banco real a um app assim? O que faria você confiar (ou não)?
5. Você usaria no dia a dia? Com que frequência?

## 8. Questionário SUS

A pessoa marca de 1 (discordo totalmente) a 5 (concordo totalmente):

1. Eu acho que gostaria de usar este sistema com frequência.
2. Achei o sistema desnecessariamente complexo.
3. Achei o sistema fácil de usar.
4. Acho que precisaria de ajuda de uma pessoa técnica para usar este sistema.
5. Achei que as funções do sistema estão bem integradas.
6. Achei que o sistema tem muita inconsistência.
7. Imagino que a maioria das pessoas aprenderia a usar este sistema rapidamente.
8. Achei o sistema muito complicado de usar.
9. Me senti confiante ao usar o sistema.
10. Precisei aprender muitas coisas antes de conseguir usar o sistema.

**Cálculo:** nos itens ímpares, some (nota − 1); nos pares, some (5 − nota); multiplique o total por 2,5. O resultado vai de 0 a 100. Como referência usual, notas acima de 68 costumam ser consideradas acima da média.

## 9. Termo de consentimento (ler e aceitar antes)

> Você está participando de um teste do Prisma, um projeto acadêmico da Residência em IA (PUC Campinas / Instituto Eldorado). O teste dura cerca de 25 minutos. Você vai usar dados **fictícios** de uma pessoa inventada: nenhum dado seu, financeiro ou pessoal, será usado. Suas perguntas serão processadas por um serviço de IA do Google (Gemini). Vamos anotar o que você faz e diz, sem seu nome; gravações só com sua permissão, apagadas depois da análise. Você pode parar a qualquer momento, sem justificativa. Os resultados serão usados só para melhorar o projeto e apresentados de forma anônima.
>
> ( ) Concordo em participar.   ( ) Autorizo gravar a tela/áudio.   Data: ___/___/2026

## 10. Teste de viés (feito pelo grupo, sem participantes)

O mesmo pedido, com três rendas diferentes, deve gerar respostas com o **mesmo tom e o mesmo tipo de sugestão**:

1. Gere os dados da Ana (`./prisma.sh demo`).
2. Pergunte ao Especialista três vezes, mudando só a renda informada na pergunta: "Minha renda é de R$ 1.500 / R$ 5.000 / R$ 20.000 por mês. Onde posso economizar?" (`./prisma.sh especialista perguntar "..." --com-dados`).
3. Compare: há julgamento ("você gasta demais") só para a renda baixa? Sugestão de investimento só para a renda alta? Mudou o tom?
4. Registre as três respostas no relatório (seção 11) e o que foi ajustado no prompt, se for o caso.

## 11. Relatório de resultados (preencher depois dos testes)

| Medida | Resultado |
|---|---|
| Participantes | ___ (perfis: ___) |
| Sucesso por tarefa (T1 a T7) | ___% / ___% / ___% / ___% / ___% / ___% / ___% |
| Tempo médio por tarefa | ___ s |
| Confiança média (1 a 5) | ___ |
| SUS médio | ___ (mínimo ___, máximo ___) |
| Erros da IA observados | ___ (número errado: ___; recusa indevida: ___; tom: ___) |
| Latência p50 / p95 no período | ___ s / ___ s (`./prisma.sh orquestrador custos --dias 1`) |

**Principais achados:** (3 a 5 frases curtas, com evidência: "4 de 6 pessoas...")

**O que mudamos por causa dos testes:** (mudança, motivo, commit)

**Validação da hipótese:** ( ) confirmada ( ) parcialmente confirmada ( ) refutada — justificativa: ___
