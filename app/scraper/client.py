"""Cliente HTTP da API do portal (Coplan) com rate limit e retry."""

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import AsyncGenerator
from typing import Any, Self

import httpx
from tenacity import (
    AsyncRetrying,
    RetryError,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Campos onde a lista de registros pode vir (contrato observado + defensivo).
_RECORD_KEYS = ("dados", "data", "registros", "items", "resultado", "despesas")
_TOTAL_PAGES_KEYS = ("total_paginas", "totalPaginas", "paginas")


class PortalApiError(Exception):
    """Falha definitiva ao falar com a API do portal (após esgotar retries)."""


def _is_transient(exc: BaseException) -> bool:
    """Erros de rede, timeout e 5xx merecem nova tentativa."""
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500
    return False


class CoplanClient:
    """Cliente async para ``api_consulta`` do portal da transparência de Sinop.

    - Rate limit: respeita no mínimo ``scraper_rate_limit_seconds`` entre chamadas.
    - Retry: 3 tentativas com backoff exponencial em erros de rede/5xx/timeout.
    - Timeout por requisição: ``scraper_timeout_seconds`` (a API pode ser lenta).
    """

    def __init__(
        self,
        *,
        min_interval: float | None = None,
        timeout: float | None = None,
        attempts: int = 3,
        wait_min: float = 1.0,
        wait_max: float = 10.0,
        max_pages: int = 500,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        settings = get_settings()
        self.min_interval = (
            settings.scraper_rate_limit_seconds if min_interval is None else min_interval
        )
        self.timeout = settings.scraper_timeout_seconds if timeout is None else timeout
        self.attempts = attempts
        self.wait_min = wait_min
        self.wait_max = wait_max
        self.max_pages = max_pages
        self.base_url = base_url or settings.portal_api_url
        # ``transport`` existe para testes (httpx.MockTransport).
        self._client = httpx.AsyncClient(timeout=self.timeout, transport=transport)
        self._last_request_at: float | None = None
        self._rate_lock = asyncio.Lock()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _throttle(self) -> None:
        """Garante intervalo mínimo entre requisições consecutivas."""
        if self.min_interval <= 0:
            return
        async with self._rate_lock:
            now = time.monotonic()
            if self._last_request_at is not None:
                elapsed = now - self._last_request_at
                remaining = self.min_interval - elapsed
                if remaining > 0:
                    logger.debug("Rate limit: aguardando %.3fs", remaining)
                    await asyncio.sleep(remaining)
            self._last_request_at = time.monotonic()

    async def _post_once(self, report: str, payload: dict[str, Any]) -> httpx.Response:
        body = {**payload, "relatorio": report}
        response = await self._client.post(
            f"{self.base_url}?{report}",
            json=body,
            headers={"Content-Type": "application/json"},
        )
        response.raise_for_status()
        return response

    async def fetch_page(self, report: str, payload: dict[str, Any]) -> Any:
        """Faz uma chamada à API e devolve o JSON decodificado (dict ou list)."""
        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(self.attempts),
                wait=wait_exponential(multiplier=self.wait_min, max=self.wait_max),
                retry=retry_if_exception(_is_transient),
                reraise=True,
            ):
                with attempt:
                    await self._throttle()
                    return (await self._post_once(report, payload)).json()
        except RetryError as err:  # pragma: no cover - reraise=True evita este caminho
            raise PortalApiError(str(err)) from err
        except (httpx.HTTPError, ValueError) as exc:
            # httpx.HTTPError cobre rede/status; ValueError cobre JSON malformado.
            # Outras exceções (bugs) propagam sem disfarce de PortalApiError.
            raise PortalApiError(f"API do portal falhou: {exc}") from exc

    @staticmethod
    def extract_records(data: Any) -> list[dict[str, Any]]:
        """Normaliza a resposta para uma lista de registros (dicts)."""
        if isinstance(data, list):
            return [r for r in data if isinstance(r, dict)]
        if isinstance(data, dict):
            for key in _RECORD_KEYS:
                value = data.get(key)
                if isinstance(value, list):
                    return [r for r in value if isinstance(r, dict)]
            return []
        return []

    @staticmethod
    def _extract_total_pages(data: Any) -> int | None:
        if not isinstance(data, dict):
            return None
        for key in _TOTAL_PAGES_KEYS:
            value = data.get(key)
            if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
                return int(value)
        return None

    @staticmethod
    def _page_fingerprint(records: list[dict[str, Any]]) -> str:
        canonical = json.dumps(records, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode()).hexdigest()

    async def iter_pages(
        self, report: str, payload: dict[str, Any]
    ) -> AsyncGenerator[tuple[int, Any]]:
        """Itera páginas cruas ``(pagina, json)`` até o fim.

        Critérios de parada (em ordem): ``total_paginas`` informado pela API;
        página vazia; ou página idêntica à anterior (a API real ignora o campo
        ``pagina`` — detectamos repetição por hash do conteúdo).

        Trade-off da detecção por hash: com paginação real futura e ordenação
        instável no servidor, duas páginas consecutivas legítimas idênticas
        encerrariam cedo (perda silenciosa). O ``max_pages`` protege contra o
        caminho inverso — API variando conteúdo a cada chamada, que nunca
        repetiria hash nem retornaria vazio (loop infinito).
        """
        page = int(payload.get("pagina", 1))
        previous_fingerprint: str | None = None
        total_records = 0

        while True:
            data = await self.fetch_page(report, {**payload, "pagina": page})
            records = self.extract_records(data)
            total_pages = self._extract_total_pages(data)

            fingerprint = self._page_fingerprint(records)
            repeated = bool(records) and fingerprint == previous_fingerprint
            if repeated or not records:
                reason = "página repetida (API ignorou pagina)" if repeated else "página vazia"
                logger.info("%s: fim da paginação na página %d (%s)", report, page, reason)
                break

            total_records += len(records)
            logger.info(
                "%s: página %d lida (%d registros, %d acumulados%s)",
                report,
                page,
                len(records),
                total_records,
                f", total_paginas={total_pages}" if total_pages else "",
            )
            yield page, data

            if total_pages is not None and page >= total_pages:
                break

            previous_fingerprint = fingerprint
            page += 1

            if page > self.max_pages:
                raise PortalApiError(
                    f"{report}: max_pages={self.max_pages} atingido sem critério de parada "
                    "(possível drift da API: paginação variando a cada chamada)"
                )

    async def iter_records(
        self, report: str, payload: dict[str, Any]
    ) -> AsyncGenerator[dict[str, Any]]:
        """Itera registros individuais sobre ``iter_pages``."""
        async for _, data in self.iter_pages(report, payload):
            for record in self.extract_records(data):
                yield record
