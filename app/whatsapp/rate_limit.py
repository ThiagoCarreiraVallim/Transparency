"""Rate limit por janela fixa em Redis compartilhado (INCR + EXPIRE).

Substitui o freio in-memory do endpoint REST: aqui a key é derivada
server-side (``rl:{chat_id}``, chat_id = "wa:{remoteJid}" autenticado pelo
webhook) e o contador vive no Redis, sobrevivendo a restarts e sendo comum a
todos os workers. Erros de Redis falham ABERTOS (permite, loga): indisponibilidade
do cache não pode derrubar o atendimento — o limit é freio de abuso, não ACL.
"""

import logging

import redis.asyncio as aredis

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60
WARNING_TTL_SECONDS = 300


class RedisRateLimiter:
    """Contadores INCR/EXPIRE por janela fixa de 60s (atômicos via Lua)."""

    # INCR + EXPIRE NX em um único script: se a conexão morrer entre as duas
    # operações, a key sem TTL travaria o chat/global para sempre.
    _LUA_INCR_EXPIRE = """
    local n = redis.call('INCR', KEYS[1])
    if n == 1 then
        redis.call('EXPIRE', KEYS[1], ARGV[1])
    end
    return n
    """

    def __init__(self, client: aredis.Redis) -> None:
        self._r = client
        self._incr_expire = self._r.register_script(self._LUA_INCR_EXPIRE)

    async def _allowed(self, key: str, limit: int) -> bool:
        """INCR na janela corrente; expira na 1ª ocorrência; compara ao limit."""
        try:
            n = await self._incr_expire(keys=[key], args=[WINDOW_SECONDS])
            return int(n) <= limit
        except aredis.ResponseError as error:
            # Ambiente sem Lua (ex.: fakeredis sem lupa): cai para o caminho
            # não-atômico — produção com Redis real usa o script.
            if "unknown command" not in str(error).lower():
                raise
            logger.warning("Lua indisponível (%s); INCR+EXPIRE não-atômico", error)
        n = await self._r.incr(key)
        if n == 1:
            await self._r.expire(key, WINDOW_SECONDS)
        return n <= limit

    async def allow_chat(self, chat_id: str, *, chat_limit: int, global_limit: int) -> bool:
        """True se nem o teto global (``rl:__global__``) nem ``rl:{chat_id}`` estouraram."""
        try:
            if not await self._allowed("rl:__global__", global_limit):
                return False
            return await self._allowed(f"rl:{chat_id}", chat_limit)
        except Exception:
            logger.exception("Redis indisponível: rate limit falhou aberto")
            return True

    async def warn_once(self, chat_id: str) -> bool:
        """True só na 1ª vez dentro do TTL (evita spammar o aviso de limit)."""
        try:
            criada = await self._r.set(f"rl:aviso:{chat_id}", "1", nx=True, ex=WARNING_TTL_SECONDS)
            return bool(criada)
        except Exception:
            logger.exception("Redis indisponível ao marcar aviso de rate limit")
            return True

    async def aclose(self) -> None:
        """Fecha a conexão Redis."""
        await self._r.aclose()
