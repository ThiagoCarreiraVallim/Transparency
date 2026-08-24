"""Testes [UNIT] do wrapper BrowserSession com page fake (sem browser real)."""

import asyncio

import pytest

from app.scraper.browser import BrowserNotAvailableError, BrowserSession


class FakeLocator:
    def __init__(self, page: "FakePage"):
        self._page = page

    async def click(self) -> None:
        self._page.clicks.append(1)


class FakePage:
    """O suficiente da API usada pelo wrapper para testar a orquestração."""

    def __init__(self):
        self.clicks: list[int] = []
        self.selects: list[tuple[str, str]] = []
        self.fills: list[tuple[str, str]] = []
        self.navigated: list[str] = []
        self.handlers: dict = {}

    def set_default_timeout(self, ms: int) -> None:
        self.timeout_ms = ms

    def on(self, event: str, handler) -> None:
        self.handlers[event] = handler

    async def goto(self, url: str, **_) -> None:
        self.navigated.append(url)

    async def wait_for_timeout(self, ms: int) -> None:  # polidez: não dorme no fake
        return None

    async def select_option(self, selector: str, value=None, *, label=None) -> None:
        self.selects.append((selector, label if label is not None else value))

    async def fill(self, selector: str, value: str) -> None:
        self.fills.append((selector, value))

    def locator(self, _selector: str) -> FakeLocator:
        return FakeLocator(self)

    # helper do teste: simula chegada de resposta JSON
    async def emit_json_response(self, url: str, body: str) -> None:
        response = type(
            "R", (), {"headers": {"content-type": "application/json"}, "url": url}
        )()
        response.text = lambda b=body: asyncio.sleep(0, result=b)
        await self.handlers["response"](response)


@pytest.fixture
async def session_with_fake_page():
    bs = BrowserSession()
    page = FakePage()
    bs.attach(page)  # injeção direta: não abre browser de verdade
    yield bs, page


async def test_goto_navega_e_registra_url(session_with_fake_page):
    bs, page = session_with_fake_page

    await bs.goto("https://exemplo/receitas_v2?1")

    assert page.navigated == ["https://exemplo/receitas_v2?1"]


async def test_select_delega_para_page(session_with_fake_page):
    bs, page = session_with_fake_page

    await bs.select("#vEXERCICIO", "2025")
    await bs.select("#vMES", "Janeiro", by_label=True)

    assert ("#vEXERCICIO", "2025") in page.selects
    assert ("#vMES", "Janeiro") in page.selects


async def test_fill_delega_para_page(session_with_fake_page):
    """Inputs numéricos do GX (ex.: #vEXERCICIO_ANO de licitacoes_v2) usam fill."""
    bs, page = session_with_fake_page

    await bs.fill("#vEXERCICIO_ANO", "2025")

    assert page.fills == [("#vEXERCICIO_ANO", "2025")]


async def test_capture_json_espera_resposta_com_marcador(session_with_fake_page):
    bs, page = session_with_fake_page

    async def acao():
        await page.emit_json_response("https://x/ajax", '{"gxValues": []}')  # ignorada
        await page.emit_json_response("https://x/dados", '{"AV19sdt_receitas": [{}]}')

    url, body = await asyncio.wait_for(
        bs.capture_json(acao, contem="AV19sdt_receitas"), timeout=10
    )

    assert "AV19sdt_receitas" in body and "/dados" in url


async def test_capture_json_timeout_quando_nada_chega(session_with_fake_page):
    bs, _ = session_with_fake_page

    with pytest.raises(TimeoutError):
        await bs.capture_json(lambda: asyncio.sleep(0), contem="nunca", timeout_s=0.05)


async def test_close_garantido_e_idempotente():
    bs = BrowserSession()

    await bs.close()  # fora de contexto / sem recursos: não deve levantar
    await bs.close()
    assert bs.page is None


def test_import_sem_playwright_levanta_erro_claro(monkeypatch):
    """Sem o pacote playwright, __aenter__ vira BrowserNotAvailableError."""
    import builtins

    real_import = builtins.__import__

    def bloqueia(name, *args, **kwargs):
        if name.startswith("playwright"):
            raise ImportError("No module named 'playwright'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", bloqueia)

    async def tenta():
        async with BrowserSession():
            pass

    with pytest.raises(BrowserNotAvailableError) as exc_info:
        asyncio.run(tenta())

    assert "playwright install chromium" in str(exc_info.value)
