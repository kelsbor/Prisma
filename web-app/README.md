# Prisma Web

Interface local do Prisma, feita com React, TypeScript e Vite. A API Python permanece em
[`agents/web`](../agents/web) e atende a interface na porta 8011.

```bash
npm ci
npm run dev
```

O servidor Vite encaminha as chamadas `/api` para `http://127.0.0.1:8011`. Para iniciar
a API e servir a versão compilada, use `./prisma.sh web` na raiz do repositório.

Os testes da API Web estão em `tests/` e rodam com as dependências Python de `agents/`:

```bash
PYTHONPATH=../agents python -m pytest -q tests
```

Verificações locais:

```bash
npm run lint
npm run build
```
