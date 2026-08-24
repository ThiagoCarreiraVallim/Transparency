"""Sessão de navegador headless (Playwright) para relatórios sem API REST.

Import LAZY de ``playwright``: quem não usa scraping de browser não precisa
ter o Chromium instalado. Erros de runtime viram ``BrowserNotAvailableError``
com instrução de instalação.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Self

logger = logging.getLogger(__name__)

# Exceção de timeout do Playwright, resolvida LAZY-compatible: sem o pacote
# (testes com fakes), cai no TimeoutError padrão do asyncio.
try:
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError
except ImportError:  # pragma: no cover - ambiente sem extra scraping
    PlaywrightTimeoutError = asyncio.TimeoutError

INSTALL_HINT = (
    "Playwright/Chromium indisponível. Instale com: "
    "`uv sync --extra scraping` (ou `uv pip install playwright`) "
    "e depois `playwright install chromium`."
)

# Polidez: intervalo mínimo entre cargas de página/ações que disparam rede.
MIN_ACTION_INTERVAL_SECONDS = 1.0

DEFAULT_TIMEOUT_MS = 180_000


class BrowserNotAvailableError(RuntimeError):
    """Playwright ou o navegador Chromium não está instalado no ambiente."""


class BrowserSession:
    """Wrapper async do Chromium headless com captura de respostas JSON.

    Uso::

        async with BrowserSession() as bs:
            await bs.goto(url)
            await bs.select("#vEXERCICIO", "2025")
            corpo = await bs.capture_json(acao=lambda: bs.click('[title="Pesquisar"]'),
                                          contem="sdt_receitas")
    """

    def __init__(self, *, headless: bool = True, timeout_ms: int = DEFAULT_TIMEOUT_MS):
        self.headless = headless
        self.timeout_ms = timeout_ms
        self._pw: Any = None
        self._browser: Any = None
        self._page: Any = None
        self._json_bodies: list[tuple[str, str]] = []
        self._last_action_at: float = 0.0

    # -- ciclo de vida -----------------------------------------------------

    async def __aenter__(self) -> Self:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pacote não instalado
            raise BrowserNotAvailableError(INSTALL_HINT) from exc

        try:
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(headless=self.headless)
            context = await self._browser.new_context()
            self._page = await context.new_page()
            self.attach(self._page)
        except Exception as exc:
            await self.close()
            if type(exc).__module__.startswith("playwright"):
                raise BrowserNotAvailableError(f"{INSTALL_HINT} ({exc})") from exc
            raise
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Fecha tudo; seguro chamar múltiplas vezes."""
        for obj in (getattr(self, "_browser", None), getattr(self, "_pw", None)):
            if obj is not None:
                try:
                    await obj.close()
                except Exception:
                    logger.debug("falha ao fechar recurso do browser", exc_info=True)
        self._browser = None
        self._pw = None
        self._page = None

    def attach(self, page: Any) -> None:
        """Registra a captura de rede em uma página (útil também para fakes)."""
        self._page = page
        page.set_default_timeout(self.timeout_ms)
        page.on("response", self._on_response)

    @property
    def page(self) -> Any:
        """Página ativa (``None`` fora do contexto)."""
        return self._page

    # -- captura de rede ---------------------------------------------------

    async def _on_response(self, response: Any) -> None:
        """Guarda corpos de respostas JSON assim que chegam."""
        try:
            ct = response.headers.get("content-type", "")
            if "json" not in ct.lower():
                return
            body = await response.text()
        except Exception:  # noqa: BLE001 - corpo pode sumir após navegação
            return
        if "handtalk" in response.url:  # plugin de acessibilidade: ruído
            return
        self._json_bodies.append((response.url, body))

    # -- ações -------------------------------------------------------------

    async def _polite_wait(self) -> None:
        loop = asyncio.get_running_loop()
        elapsed = loop.time() - self._last_action_at
        if elapsed < MIN_ACTION_INTERVAL_SECONDS and self._last_action_at > 0:
            await asyncio.sleep(MIN_ACTION_INTERVAL_SECONDS - elapsed)
        self._last_action_at = loop.time()

    async def goto(self, url: str) -> None:
        """Navega e espera a rede assentar (com fallback por timeout)."""
        assert self._page is not None, "BrowserSession fora do contexto"
        await self._polite_wait()
        try:
            await self._page.goto(url, wait_until="networkidle", timeout=self.timeout_ms)
        except PlaywrightTimeoutError:
            # Timeout de networkidle não invalida a página; erros reais de
            # navegação propagam (não mascarar falha de DNS/rede como "timeout").
            logger.warning("networkidle não atingiu; seguindo com estado atual")
        await self._page.wait_for_timeout(1500)

    async def select(self, selector: str, value: str, *, by_label: bool = False) -> None:
        """Seleciona opção em um ``<select>`` (dispara eventos GX onchange)."""
        assert self._page is not None, "BrowserSession fora do contexto"
        await self._polite_wait()
        if by_label:
            await self._page.select_option(selector, label=value)
        else:
            await self._page.select_option(selector, value)
        # GeneXus faz postback AJAX no onchange; dá tempo para assentar.
        await self._page.wait_for_timeout(3000)

    async def fill(self, selector: str, value: str) -> None:
        """Preenche um ``<input>`` de texto/número (dispara eventos GX onchange)."""
        assert self._page is not None, "BrowserSession fora do contexto"
        await self._polite_wait()
        await self._page.fill(selector, value)
        await self._page.wait_for_timeout(3000)

    async def click(self, selector: str) -> None:
        """Clica em um elemento da página."""
        assert self._page is not None, "BrowserSession fora do contexto"
        await self._polite_wait()
        await self._page.locator(selector).first.click()

    async def capture_json(
        self,
        acao: Callable[[], Awaitable[None]],
        *,
        contem: str | None = None,
        timeout_s: float = 120.0,
    ) -> tuple[str, str]:
        """Executa ``acao`` e espera a próxima resposta JSON capturada.

        Quando ``contem`` é informado, ignora respostas sem o substring (ex.:
        postbacks intermediários do GX). Retorna ``(url, corpo)``.
        Levanta ``TimeoutError`` se nada chegar em ``timeout_s``.
        """
        mark = len(self._json_bodies)
        await acao()
        deadline = asyncio.get_running_loop().time() + timeout_s
        while asyncio.get_running_loop().time() < deadline:
            for url, body in self._json_bodies[mark:]:
                if contem is None or contem in body:
                    return url, body
            await asyncio.sleep(1.0)
        raise TimeoutError(
            f"nenhuma resposta JSON {'contendo ' + contem!r} em {timeout_s:.0f}s"
        )
