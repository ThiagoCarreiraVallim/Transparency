# Deploy no Dokploy

Guia de produção em VPS com [Dokploy](https://dokploy.com/). O Postgres e o Redis são serviços criados **dentro do Dokploy** (mesma rede Docker); o `compose.prod.yml` sobe apenas a aplicação (`app`) e a Evolution API.

## Pré-requisitos (VPS)

- VPS com Docker e Dokploy instalados.
- Domínio/subdomínio apontando para a VPS (o HTTPS vem do proxy do Dokploy).
- Pelo menos ~2 GB de RAM (Chromium headless + Postgres + app no mesmo host).

## 1. Criar Postgres e Redis no Dokploy

Crie dois serviços **Database** no Dokploy:

1. **Postgres** — anote: usuário, **senha forte gerada por você**, database `transparency` e o nome do serviço (ex.: `postgres`). Crie também um database `evolution` na mesma instância (para a Evolution API).
2. **Redis** — anote o nome do serviço (ex.: `redis`).

Na rede do Dokploy os hosts são os nomes dos serviços; as URLs ficam assim (ajuste aos seus nomes):

```
DATABASE_URL=postgresql+asyncpg://<usuario>:<senha>@postgres:5432/transparency
AGENT_DATABASE_URL=postgresql+asyncpg://agente_ro:<outra-senha-forte>@postgres:5432/transparency
REDIS_URL=redis://redis:6379/0
```

## 2. Importar o compose

No Dokploy: **Services → Compose → Create** e importe o `compose.prod.yml` do repositório. Ele define:

- `app` — build do `Dockerfile`, healthcheck em `/health`, porta interna 8000;
- `evolution-api` — instância WhatsApp persistindo em `evolution_instances`.

## 3. Preencher o `.env`

Variáveis obrigatórias em produção (`APP_ENV=prod` faz **fail-fast**: sem qualquer uma delas o app não sobe):

| Variável | Valor |
|---|---|
| `APP_ENV` | `prod` |
| `DATABASE_URL` | URL do Postgres criado acima |
| `AGENT_DATABASE_URL` | URL com a role read-only `agente_ro` (**não** reuse credenciais owner) |
| `REDIS_URL` | URL do Redis criado acima |
| `ADMIN_API_KEY` | Chave forte para `X-Admin-Key` |
| `OPENROUTER_API_KEY` | Chave da OpenRouter |
| `LLM_MODEL` | Modelo escolhido |
| `WHATSAPP_WEBHOOK_SECRET` | String longa aleatória (validada no header `webhook-secret`) |
| `EVOLUTION_API_URL` | `http://evolution-api:8080` (nome do serviço dentro da rede) |
| `EVOLUTION_API_KEY` | Mesma string que será usada como `AUTHENTICATION_API_KEY` do compose |
| `EVOLUTION_INSTANCE` | Ex.: `transparencia` |
| `PUBLIC_BASE_URL` | `https://seu-dominio` (usado pela Evolution para chamar o webhook) |
| `WHATSAPP_NUMEROS_PERMITIDOS` | Números autorizados, CSV |
| `SCRAPER_ENABLED` | `true` (scheduler mensal) |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_HOST` | Usados pelo serviço `evolution-api` do compose para montar sua própria connection URI |

Opcionalmente defina também a senha da role `agente_ro` via env antes do passo 5 (o script aceita override).

## 4. Deploy

Faça o deploy do compose no Dokploy. O entrypoint do container aplica migrations automaticamente (`alembic upgrade head`) antes de subir o uvicorn.

> **Single-replica obrigatório enquanto `SCRAPER_ENABLED=true`**: o scheduler é in-process (APScheduler) e não tem lock distribuído. Duas réplicas = coleta duplicada. Escale apenas leitura desativando o scraper nas demais.

## 5. Pós-deploy

### 5.1 Criar e verificar a role read-only do agente

```bash
docker compose -f compose.prod.yml exec app python -m scripts.criar_role_agente --verificar
```

O script cria (idempotente) a role `agente_ro` com `SELECT` apenas nas tabelas analíticas e `statement_timeout = '8s'`; o modo `--verificar` prova que SELECT funciona e escrita falha.

### 5.2 Configurar a Evolution API e escanear o QR Code

```bash
docker compose -f compose.prod.yml exec app python -m scripts.configurar_evolution
```

O script cria a instância, registra o webhook (`PUBLIC_BASE_URL/api/webhooks/evolution`) e imprime o **QR Code** — escaneie com o número de WhatsApp que atenderá o público.

### 5.3 HTTPS

Configure o domínio no Dokploy (**Web → app → Domains**) com proxy apontando para `app:8000`. O certificado é emitido pelo próprio Dokploy (Let's Encrypt). O webhook precisa de HTTPS válido.

### 5.4 Backup

Faça backup regular do volume `evolution_instances` — perder esse volume significa re-parear o WhatsApp (novo QR Code). O banco (`transparency`) pode ser reconstruído por extração, mas backups de Postgres evitam refazer backfill.

## Verificação rápida pós-deploy

```bash
curl https://seu-dominio/health
curl -H "X-Admin-Key: $ADMIN_API_KEY" https://seu-dominio/api/extracoes/status
```

> **pg_trgm**: a migration `f2b8e6a1d9c4` executa `CREATE EXTENSION IF NOT EXISTS pg_trgm`.
> Em Postgres gerenciado sem superusuário, crie a extensão antes do deploy
> (ou conceda o privilégio ao usuário do banco).
