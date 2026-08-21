# Revisão código e padrões Fase 0 (@general subagent)

**Session ID:** ses_fda241236ffeXhh8Ny0saF7NaQ
**Directory:** /home/thiago/Documentos/thiago/Transparency
**Created:** 2026-08-21T19:46:05.385000Z
**Updated:** 2026-08-21T19:49:57.430000Z

---

## User

Você é o AGENTE REVISOR DE CÓDIGO E PADRÕES da Fase 0 (Fundação) do projeto em /home/thiago/Documentos/thiago/Transparency. Tarefa de AUDITORIA DE QUALIDADE: leia o código criado e aponte problemas. NÃO modifique nenhum arquivo — apenas analise e reporte.

Escopo da Fase 0: app/main.py, app/core/{config.py,db.py,logging_config.py}, alembic/env.py + alembic.ini, tests/, docker-compose.yml, Dockerfile, pyproject.toml, .env.example, .gitignore. (extrator_despesas_sinop.py é legado fora do escopo.)

Contexto: esqueleto FastAPI + SQLAlchemy 2.0 async (asyncpg) + Alembic que servirá de base para scraper ETL, API REST e agente IA nas próximas fases. Python 3.13.

Avalie:
1. **Padrões Python/FastAPI modernos**: type hints consistentes, async correto (sem bloqueio de event loop), lifespan vs deprecated on_event, dependency injection adequada
2. **SQLAlchemy 2.0 idiomático**: DeclarativeBase, sessionmaker async, get_session como dependency com cleanup garantido (commit/rollback/close mesmo com exceção)
3. **Alembic**: env.py async correto, sem credenciais no ini, migrations futuras funcionarão
4. **Organização**: separação core/app clara para crescer (scraper/, agent/, api/ virão depois), imports limpos, nomes coerentes
5. **Configuração**: pydantic-settings idiomático, cache de settings, .env.example completo e coerente com config.py E com docker-compose.yml (portas! o builder deslocou host ports para 5433/6380)
6. **Testes**: conftest define env antes dos imports? TestClient usado corretamente? Testes realmente verificam comportamento (não só status code)?
7. **Docker/compose**: healthchecks corretos, volumes nomeados, interpolação de env consistente entre .env.example e compose

Para cada achado classifique severidade: [BLOQUEANTE] (deve corrigir antes de aprovar), [MELHORIA] (vale fazer mas não bloqueia), [NITPICK] (estilo). Seja específico (arquivo:linha) e objetivo. No fim dê veredito: APROVADO ou REPROVADO (com lista mínima de correções obrigatórias). Não invente problemas: se está bom, aprove.

---

## Assistant (general · x-preview-f-free · 3.4s)

_Thinking:_

Let me start by exploring the repository structure to understand what was created in Phase 0.

**Tool: bash** find /home/thiago/Documentos/thiago/Transparency -type f -not -path "*/node_modules/*" -not -path "*/.git/*" -not -path "*/__pycache__/*" -not -path "*/.venv/*" -not -path "*/venv/*" | sort

---

## Assistant (general · x-preview-f-free · 2.8s)

**Tool: read** app/main.py

**Tool: read** app/core/config.py

**Tool: read** app/core/db.py

**Tool: read** app/core/logging_config.py

---

## Assistant (general · x-preview-f-free · 3.5s)

**Tool: read** alembic/env.py

**Tool: read** alembic.ini

**Tool: read** tests/test_health.py

---

## Assistant (general · x-preview-f-free · 3.3s)

**Tool: read** tests/conftest.py

**Tool: read** docker-compose.yml

**Tool: read** Dockerfile

**Tool: read** pyproject.toml

---

## Assistant (general · x-preview-f-free · 4.9s)

**Tool: read** README.md

**Tool: bash** cat .env 2>/dev/null; echo "---"; ls alembic/versions/

---

## Assistant (general · x-preview-f-free · 2.7s)

**Tool: read** .env.example

**Tool: read** .gitignore

---

## Assistant (general · x-preview-f-free · 68.6s)

_Thinking:_

Now let me analyze everything carefully. Let me also check the `__init__.py` files and run the tests to verify behavior.

Let me check a few technical points:

1. **app/main.py**:
   - Uses lifespan (modern) ✓
   - `AsyncGenerator[None]` — in Python 3.13, `AsyncGenerator` requires two type params? Actually `AsyncGenerator[YieldType, SendType]` — with defaults since 3.13 (PEP 696), `AsyncGenerator[None]` is valid in Python 3.13 (SendType defaults to None). Yes, PEP 696 made AsyncGenerator's SendType default to None in typeshed for 3.13. So it's fine.
   - `check_database` uses `asyncio.timeout` ✓ (3.11+)
   - Health endpoint returns dict[str, str] ✓
   - `create_app()` pattern with module-level `app = create_app()` — fine.
   - One issue: the health endpoint doesn't use DI; check_database uses SessionFactory directly. Minor.
   - The lifespan doesn't do startup DB check; fine.

2. **app/core/config.py**:
   - pydantic-settings with lru_cache ✓ idiomatic.
   - `env_file=".env"` relative path — works if run from project root; in Docker WORKDIR /srv/transparency there's no .env copied, so env vars must be passed. Fine but worth noting.
   - No validation of log_level or app_env via Literal — nitpick/melhoria.
   - DATABASE_URL default points to localhost:5432 while compose maps host 5433. If someone runs without .env, default 5432 mismatches. .env.example has 5433 which matches compose host port. The default in config.py points to 5432 (standard). This is an inconsistency-ish but arguably intentional (default = standard port; .env overrides to 5433). Worth a MELHORIA note: default URL port (5432) differs from compose host mapping (5433); running app locally without .env will fail to connect. Actually that's exactly why .env exists and .env.example sets 5433. It's coherent-ish. I'll flag as NITPICK/MELHORIA.

3. **app/core/db.py**:
   - Module-level engine created at import time from get_settings() — standard pattern; conftest sets env before import ✓.
   - `get_session`: commit after yield, rollback on exception, close via context manager ✓ cleanup guaranteed. Good idiom. Some would argue commit-on-success dependency is opinionated but acceptable and documented as requested by prompt ("commit/rollback/close mesmo com exceção" — yes).
   - `expire_on_commit=False` ✓ good for async.
   - Missing `pool_pre_ping`... no it has pool_pre_ping=True ✓.
   - Engine at import time means importing app.main connects nothing (lazy) ✓.
   - Type hint `AsyncGenerator[AsyncSession]` — again PEP 696 default send type None, valid on 3.13.

4. **alembic/env.py**:
   - Async template correct: async_engine_from_config, NullPool, run_sync ✓.
   - URL injected from settings, not in ini ✓.
   - `config.set_main_option("sqlalchemy.url", ...)` — set_main_option escapes % signs? Actually ConfigParser set_main_option does interpolation escaping? Alembic's set_main_option docs say values are escaped for % interpolation? Let me recall: alembic Config.set_main_option "the options here are parsed by configparser"... There is a known issue: passwords containing % break because of configparser interpolation. Known caveat: `set_main_option` does NOT escape `%`. Passwords with % would fail. Here password is "transparency", no %. MELHORIA/NITPICK at most. Not blocking.
   - Offline mode uses url directly ✓.
   - fileConfig logging ✓.

5. **alembic.ini**: no credentials ✓, has prepend_sys_path = . ✓ so imports of app work when running from root. path_separator = os is new-style (alembic 1.13+?) fine.

6. **tests/conftest.py**:
   - Sets os.environ BEFORE importing app ✓ (E402 ignored in ruff config accordingly — thoughtful).
   - TestClient used as context manager → lifespan runs → engine.dispose called ✓.
   - BUT: critical issue — module-level engine in db.py is created at first import using get_settings(). Since conftest sets DATABASE_URL before importing app.main, the test engine points to transparency_test which doesn't exist → health returns down → test asserts degraded ✓. That works.
   - However: `client` fixture creates app via create_app() — fine.
   - Test quality: test 1 only checks keys presence ("status" in body), could assert status == "ok"/"degraded". Weak-ish but second test checks actual behavior. Acceptable; suggest strengthening test 1 to assert body["database"] value consistency. MELHORIA.
   - Potential flakiness: test_health_stays_200_when_database_is_down relies on connection failure being fast. asyncpg connect to localhost:5432 where something might be listening! If the developer has Postgres running on 5432 with a database named transparency_test accessible with those creds... unlikely but possible. Also asyncio.timeout(2s) guards hangs. OK.
   - Wait — one real issue: tests hit the real network (localhost:5432). In CI without postgres, connect fails fast → down ✓ deterministic enough. Fine.

7. **docker-compose.yml**:
   - pgvector/pgvector:pg16 image — good choice given pgvector dep for future phases.
   - Host ports shifted 5433/6380, documented ✓ consistent with .env.example (DATABASE_URL uses 5433 ✓).
   - Redis: no volume persistence — data lost on container removal. For cache probably fine; MELHORIA/nitpick.
   - Redis healthcheck `redis-cli ping` ✓. Note: redis-cli ping returns PONG even without auth; no password set — redis exposed on host 6380 without password. Local dev only; nitpick.
   - Interpolation `${POSTGRES_USER:-transparency}` ✓ consistent with .env.example vars.
   - healthcheck uses ${POSTGRES_USER:-transparency} inside CMD-SHELL — compose interpolates these before passing, fine.
   - No app service in compose — Phase 0 scope maybe intentional (Dockerfile exists though). Dockerfile copies only pyproject.toml + app, runs pip install . — hatchling needs README? hatchling requires readme? No, readme optional. But wait: `[build-system] requires hatchling`, and project has description etc. Hatchling builds wheel with packages=["app"] ✓. But COPY pyproject.toml ./ and app/ — alembic and migrations not in image, fine for now. Also uvicorn comes from dependencies ✓.
   - Dockerfile: `pip install --no-cache-dir .` installs the project itself including deps ✓. No lockfile pinning — versions unpinned → non-reproducible builds. MELHORIA: pin deps or use lock (uv). 
   - Dockerfile runs as appuser created after install ✓ good practice. EXPOSE/CMD fine.
   - Missing HEALTHCHECK in Dockerfile — minor, compose has none for app either (no app service). NITPICK.

8. **pyproject.toml**:
   - requires-python >=3.13 ✓.
   - greenlet explicitly listed — needed for SQLAlchemy async ✓ (good foresight).
   - dev group: pytest, httpx, ruff — httpx needed for TestClient ✓ (starlette TestClient requires httpx).
   - pytest-asyncio missing — future async tests will need it; currently sync tests only. MELHORIA note.
   - per-file-ignores E402 for conftest ✓ acknowledges import-after-env pattern.
   - No [tool.pytest] asyncio config needed yet.
   - mypy absent — not required.

9. **.gitignore**: covers .env ✓, caches ✓, dist ✓. Could add `.python-version`, IDE dirs — nitpick.

10. **.env.example**: complete & coherent: POSTGRES_* match compose interpolation ✓, DATABASE_URL port 5433 matches host mapping ✓, APP_ENV/LOG_LEVEL match Settings fields ✓ (pydantic-settings maps case-insensitively ✓).

11. Check: does `.env` get committed? .gitignore has .env ✓. Let me verify git tracking quickly. Also verify tests pass and ruff clean. Running tests requires deps installed — let me try. Also confirm no other issues like `app/core/__init__.py` empty ✓.

One more potential issue in main.py: `lifespan(_: FastAPI)` param unused — fine, required signature.

Another subtle thing: `check_database` opens a session from SessionFactory — on DB down, asyncpg raises inside session creation/connect → caught broadly → "down" ✓. Timeout 2s prevents hang ✓. Good.

Potential BLOQUEANTE candidates? Let me think hard:

- conftest env-before-import works ONLY if pytest imports conftest before app. Yes, conftest is imported first. But: if any other test module or plugin imports app before conftest runs... conftest always loads first. OK.
- However, there IS a subtle issue: `os.environ` set in conftest affects the whole process; get_settings cached via lru_cache — first call happens after env set ✓.
- TestClient fixture: `with TestClient(create_app())` triggers lifespan on enter ✓ dispose on exit ✓. But engine is module-level shared across apps; disposing between tests kills pool; next test recreates connections lazily ✓ fine.

- Alembic: `async_engine_from_config(config.get_section(...))` — the section includes sqlalchemy.url set via set_main_option ✓. NullPool ✓. dispose ✓. Correct per SQLAlchemy docs.

- One genuine gap: `alembic/versions/.gitkeep` present, no initial migration — expected for Phase 0 (no models yet). Fine.

- docker-compose healthcheck for pgvector image: pg_isready available ✓.

- Compose: no `name:` or version key — version deprecated anyway ✓ modern.

- Redis port 6380 documented in comment ✓ but REDIS_URL not in .env.example nor Settings — future phase will add; nitpick inconsistency: compose provides redis but config lacks REDIS_URL. MELHORIA (minor): document planned REDIS_URL in .env.example to keep coherence.

Let me run the tests and ruff to verify claims. Need to check if venv exists / uv available.

Agora deixe-me verificar se o ambiente executa os testes e o lint para validar as afirmações sobre comportamento.

**Tool: bash** git log --oneline -5 2>/dev/null; git status --short 2>/dev/null

---

## Assistant (general · x-preview-f-free · 2.4s)

**Tool: bash** ls .venv/bin 2>/dev/null | head -5; which uv uvicorn pytest ruff 2>/dev/null; python3 --version

---

## Assistant (general · x-preview-f-free · 15.3s)

**Tool: bash** uv sync --quiet 2>&1 | tail -3 && uv run pytest -q 2>&1 | tail -8

---

## Assistant (general · x-preview-f-free · 4.8s)

**Tool: bash** uv run ruff check . 2>&1 | tail -5; echo "---"; uv run python -c "
from app.core.config import get_settings
import os
# valida coerência .env.example <-> config.py <-> compose
s = get_settings()
print('db url:', s.database_url)
import sqlalchemy, fastapi, pydantic_settings
print('sqlalchemy', sqlalchemy.__version__, '| fastapi', fastapi.__version__, '| pydantic-settings', pydantic_settings.__version__)
"

---

## Assistant (general · x-preview-f-free · 13.8s)

_Thinking:_

The 5 ruff errors — are they in the legacy file? Let me check which files.

**Tool: bash** uv run ruff check app tests alembic 2>&1 | tail -5; echo "=== legacy file errors ==="; uv run ruff check . 2>&1 | grep -oP '^\S+\.py' | sort -u

---

## Assistant (general · x-preview-f-free · 2.5s)

**Tool: bash** uv run ruff check app tests alembic 2>&1 | head -15

---

## Assistant (general · x-preview-f-free · 9.5s)

_Thinking:_

The only ruff error in scope is I001 (import sorting) in alembic/env.py — `from logging.config import fileConfig` vs `import asyncio` ordering (isort wants `import asyncio` then... actually it's a stdlib group: `asyncio` and `logging.config` — isort would want them sorted: `import asyncio` before `from logging.config import fileConfig`? Ruff's isort puts plain imports before from-imports within the same section by default? No — default force-sort-within-sections=false means straight imports first, then from imports, each alphabetical. So `import asyncio` / `from logging.config import fileConfig` — that looks right... The issue may be that `alembic` and `sqlalchemy` are first-party/third-party grouping. Actually alembic + sqlalchemy are third-party; app is first-party but there's no `[tool.ruff.lint.isort] known-first-party = ["app"]`, so app might be classified as third-party too — that wouldn't error though. The fixable diff: let me see what ruff suggests. Not critical — it's auto-fixable. It's a NITPICK/MELHORIA since ruff check fails on scoped code (CI hygiene).

Let me quickly see the suggested fix to describe accurately.

**Tool: bash** uv run ruff check app tests alembic --diff 2>&1 | head -30

---

## Assistant (general · x-preview-f-free · 94.6s)

_Thinking:_

Interesting: ruff classifies `alembic` as first-party (because the local `alembic/` directory exists!) and `sqlalchemy` as third-party. So it wants `from alembic import context` grouped with app imports. That's a side effect of naming the migrations dir `alembic` — a known cosmetic wrinkle. Auto-fixable but the "fixed" order is arguably worse semantically. Worth mentioning as NITPICK (could add `[tool.ruff.lint.isort] known-first-party` or just accept).

Now let me double-check a few technical claims before writing the report:

1. `AsyncGenerator[None]` single-param on 3.13 — PEP 696 defaults, valid. Ruff didn't complain.

2. Test isolation issue: conftest sets DATABASE_URL env → engine module-level created at import of app.main (first test collection). Both tests share one app instance? No — each test gets fresh client fixture, but engine is shared module-level. Fine.

3. One thing worth checking: does `test_health_stays_200_when_database_is_down` actually take ~connection-refused time or hang 2s timeout? It ran in 0.07s total, so connection refused instantly. Good.

4. Dockerfile concern: `COPY pyproject.toml ./` + `pip install .` — hatchling needs the package dir present ✓ (app copied before install). But wait: order is COPY pyproject.toml, COPY app, then pip install . — no layer caching benefit for deps (deps reinstall on any app change). MELHORIA for build caching (copy pyproject first, install deps only, e.g., via uv export/requirements). Minor since no lockfile anyway.

5. Compose: redis has no volume; also no REDIS_URL anywhere in config/.env.example. The prompt says compose includes redis (6380) and asks about coherence. Flag MELHORIA: add REDIS_URL=redis://localhost:6380/0 to .env.example + Settings field when needed (future phase), or note it.

6. config.py default database_url uses port 5432 while compose host port is 5433 — deliberate fallback mismatch: without .env, local run hits wrong port. But .env.example exists precisely to be copied. NITPICK/MELHORIA. I'd call it NITPICK since .env workflow covers it, but mention.

7. pydantic-settings: could use Literal for APP_ENV/LOG_LEVEL validation — MELHORIA/NITPICK.

8. main.py health endpoint defined inside create_app closure — fine, standard factory pattern. check_database not injectable — for tests they rely on real connection failure instead of mocking; works but couples test to environment. The second test's docstring acknowledges this. Acceptable; suggest monkeypatching SessionFactory in future. NITPICK/MELHORIA.

9. get_session commit-always pattern: committing after yield even for GET-only usage commits nothing harmful; but auto-commit-per-request can surprise with read-only flows... standard trade-off, fine for foundation.

10. Missing `pytest-asyncio` — future async service tests will need it. MELHORIA (not blocking now, all tests sync).

11. Alembic env.py: `config.set_main_option` — if password contains `%`, configparser interpolation error. Known gotcha; password currently plain. NITPICK.

12. alembic.ini `path_separator = os` — valid in alembic >= 1.13/1.14. Check installed version quickly? Not necessary; uv sync installed latest alembic. Fine.

13. `.env.example` lacks LOG_LEVEL comment etc. fine.

14. gitignore missing `.python-version`? There's a .venv ignored ✓. Is there a .python-version file? Not in listing. OK. Also missing common entries like `.idea/`, `.vscode/` — nitpick, skip. Also `dist/` covered ✓. Note: `.pytest_cache/CACHEDIR.TAG` files exist locally but cache dirs are ignored ✓. Wait — is `.pytest_cache` itself untracked? git status shows only intended untracked files, caches not listed because ignored ✓ good.

15. requirements.txt deleted (D status) — legacy cleanup consistent with pyproject adoption. Fine, out of scope-ish.

16. One more potential real issue: docker-compose db healthcheck interpolates `${POSTGRES_USER:-transparency}` — compose interpolation happens at file parse; correct.

17. Dockerfile: no HEALTHCHECK; app not in compose at all. For Phase 0 skeleton acceptable; note as MELHORIA that compose doesn't orchestrate the app despite Dockerfile existing (can't verify image builds/runs end-to-end).

18. Security: default credentials transparency/transparency committed in .env.example — dev-only defaults, standard practice. Fine.

Verdict: nothing BLOQUEANTE found. Everything runs: tests pass (2 passed), ruff clean except auto-fixable import-order nit caused by alembic/ dir shadowing classification. I'll give APROVADO with melhorias listed.

Wait — one more careful look at conftest E402 suppression: ruff per-file-ignores only lists E402 for conftest.py, and indeed imports after os.environ lines trigger E402 — suppressed deliberately ✓ coherent.

Also `tests/__init__.py` exists — makes tests a package; harmless.

Also check: `app/core/db.py` engine created at import time means importing app.main in ANY context (e.g., alembic env imports Base from app.core.db!) triggers engine creation with settings — alembic env.py imports `from app.core.db import Base` → creates an unused engine+pool (lazy connections so no actual connect). Harmless but slightly wasteful; lazy engine creation via property would be cleaner. NITPICK.

Let me also confirm AsyncGenerator[None] typing validity claim by checking ruff/pyright? No mypy configured; skip — it's valid PEP 696.

Report structure: findings by category with severity + file:line, then verdict. Keep concise but complete.

Auditoria concluída. Executei `uv sync`, `pytest` (2 passed em 0.07s) e `ruff check` para validar afirmações antes de reportar.

---

# RELATÓRIO DE AUDITORIA — Fase 0 (Fundação)

## 1. Padrões Python/FastAPI

**✅ Bom:** lifespan moderno (`main.py:17-20`) com `engine.dispose()` garantido; `asyncio.timeout` (`main.py:26`); type hints consistentes; factory pattern com `create_app()`.

- **[NITPICK] `app/main.py:23-31`** — `check_database()` acessa `SessionFactory` global em vez de receber a session via DI (`Depends(get_session)`). Funciona, mas dificulta mock futuro. Aceitável para o health check.
- **[MELHORIA] `app/main.py:29`** — `except Exception` pega tudo inclusive `TimeoutError`/cancelamento. Para um health check é defensável (comentado no código), mas considere capturar `(OSError, sqlalchemy.exc.DBAPIError)` explicitamente quando o projeto crescer.

## 2. SQLAlchemy 2.0

**✅ Bom:** `DeclarativeBase` idiomático (`db.py:19`), `async_sessionmaker` com `expire_on_commit=False` (`db.py:16`), `pool_pre_ping=True` (`db.py:14`). `get_session` (`db.py:23-30`) garante cleanup: `commit` pós-yield, `rollback` + `raise` na exceção, close pelo context manager. Correto.

- **[NITPICK] `app/core/db.py:14-16`** — engine criado no import do módulo. Como `alembic/env.py:12` importa `Base` de `app.core.db`, o Alembic cria um engine ocioso sem necessidade. Lazy (função/property) seria mais limpo, mas sem impacto real hoje.

## 3. Alembic

**✅ Bom:** template async correto (`async_engine_from_config` + `NullPool` + `run_sync` + `dispose`, `env.py:41-49`); URL injetada das Settings, **zero credenciais no ini** ✓; `prepend_sys_path = .` garante imports.

- **[NITPICK] `alembic/env.py:19`** — se a senha futuramente conter `%`, o `ConfigParser` quebra por interpolação. Guarda para depois.

## 4. Organização

**✅ Bom:** `app/core/` coeso, nomes claros, docstrings em pt-BR consistentes. Pronto para receber `scraper/`, `agent/`, `api/`.

## 5. Configuração

**✅ Bom:** pydantic-settings + `@lru_cache` (`config.py:18-20`); `.env.example` coerente com `config.py` (case-insensitive match de todos os campos) **e** com o compose — validei: `DATABASE_URL` usa porta **5433** = mapeamento host do compose ✓; `POSTGRES_*` casam com a interpolação `${POSTGRES_USER:-transparency}` ✓.

- **[MELHORIA] `app/core/config.py:13-15`** — o *default* hardcoded aponta para `localhost:5432`, mas o compose expõe **5433**. Quem rodar sem `.env` leva ConnectionRefused silencioso (o health disfarça como "down"). Sugestão: remover o default ou alinhá-lo a 5433.
- **[MELHORIA]** — compose sobe Redis na 6380, mas não existe `REDIS_URL` nem no `.env.example` nem nas Settings. Se Redis é parte da fundação (fila/cache para scraper), documente a variável agora; se não, ok.

## 6. Testes

**✅ Bom:** `conftest.py:3-6` define env **antes** dos imports de app (padrão correto, e o `per-file-ignores E402` em `pyproject.toml:28-29` documenta isso conscientemente); `TestClient` usado como context manager (`conftest.py:16`) → lifespan roda e `engine.dispose()` é executado. O teste degradado (`test_health.py:10-16`) verifica comportamento real (banco inexistente → `database: down` + `status: degraded`), não só status code.

- **[MELHORIA] `tests/test_health.py:4-7`** — primeiro teste fraco: só checa presença de chaves. Deveria afirmar consistência: `body["database"] == "up"` implica `body["status"] == "ok"`. Hoje um health sempre-degraded passaria nesse teste.
- **[MELHORIA]** — falta `pytest-asyncio` no grupo dev; os serviços async das próximas fases vão precisar.

## 7. Docker/compose

**✅ Bom:** imagem `pgvector/pgvector:pg16` coerente com a dep `pgvector`; healthchecks corretos nos dois serviços (`pg_isready -U ... -d ...` valida DB específico); volume nomeado `pgdata`; deslocamento de portas documentado inline (`docker-compose.yml:5`). `Dockerfile` roda como non-root (`appuser`) ✓.

- **[MELHORIA] `Dockerfile:8-10`** — `COPY pyproject.toml` + `pip install .` reinstala todas as deps a qualquer mudança em `app/` (cache de layers inútil) e não há pinning de versões → builds não-reproduzíveis. Considere lockfile (uv/pip-tools) e instalar deps antes do código.
- **[MELHORIA]** — existe `Dockerfile` mas o compose não tem serviço `app`; impossível validar end-to-end (imagem builda? app conecta no host `db`?). Não bloqueia a Fase 0, mas é o próximo passo óbvio.
- **[NITPICK]** — Redis sem volume e sem senha (ok p/ dev local, só anotar).

## Extras encontrados

- **[NITPICK] `alembic/env.py:3-12`** — `ruff check` falha com 1 erro auto-fixável (`I001`): ruff classifica `alembic` como first-party (por causa do diretório `alembic/`) e quer reordenar imports. Resolva com `[tool.ruff.lint.isort] known-third-party = ["alembic"]` ou aceite o autofix. O resto do escopo está limpo (os outros 4 erros são do legado `extrator_despesas_sinop.py`, fora do escopo).
- **[NITPICK] `app/core/config.py:11-12`** — `app_env`/`log_level` como `str` soltos; `Literal["dev","test","prod"]` / validação de nível dariam fail-fast.
- `.gitignore` cobre `.env` ✓ (confirmei que `.env` local não está tracked).

---

# VEREDITO: **APROVADO** ✅

Fundação sólida e idiomática. Nenhum achado BLOQUEANTE: lifespan/DI/cleanup corretos, Alembic async sem credenciais, testes isolados com env-before-import funcionando (2/2 passing), coerência total entre `.env.example` ↔ compose ↔ config nas portas deslocadas (5433/6380).

**Correções recomendadas (não-bloqueantes, em ordem de valor):**
1. Alinhar/remover default de `DATABASE_URL` em `config.py:14` (5432 ≠ 5433 do compose)
2. Fortalecer `test_health_returns_200_with_expected_fields` para verificar valores, não só chaves
3. Adicionar `REDIS_URL` ao `.env.example`/Settings (ou justificar ausência)
4. Resolver o `I001` de `alembic/env.py` (ruff limpo = CI verde)
5. Planejar pinning de dependências + cache de layers no Dockerfile antes da primeira imagem real

---

