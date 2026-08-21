"""Testes do CoplanClient com httpx.MockTransport (sem rede real)."""

import json

import httpx
import pytest

from app.scraper.client import CoplanClient, PortalApiError


def _response(request: httpx.Request) -> dict:
    payload = json.loads(request.content.decode())
    return {"pagina": payload["pagina"], "relatorio": payload["relatorio"]}


async def test_iter_pages_3_paginas_e_fim_por_repeticao():
    """API devolve 3 páginas distintas; a 4ª repete a 3ª (pagina ignorada) → para."""
    paginas = [
        [{"id": 1}],
        [{"id": 2}],
        [{"id": 3}],
    ]
    chamadas: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        chamadas.append(body)
        n = min(body["pagina"], len(paginas))
        # Página além da 3 repete a última — comportamento real observado.
        return httpx.Response(200, json=paginas[n - 1])

    client = CoplanClient(min_interval=0, transport=httpx.MockTransport(handler))
    async with client:
        coletadas = [data async for _, data in client.iter_pages("despesas_v1", {"pagina": 1})]

    assert coletadas == paginas
    assert len(chamadas) == 4  # 3 páginas + 1 tentativa repetida


async def test_iter_records_para_em_pagina_vazia():
    """Página vazia encerra a iteração sem erro."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        registros = [] if body["pagina"] >= 2 else [{"a": 1}, {"a": 2}]
        return httpx.Response(200, json=registros)

    client = CoplanClient(min_interval=0, transport=httpx.MockTransport(handler))
    async with client:
        registros = [r async for r in client.iter_records("despesas_v1", {"pagina": 1})]

    assert registros == [{"a": 1}, {"a": 2}]


async def test_iter_pages_respeita_total_paginas_do_envelope():
    """Se a API informar total_paginas, paramos nele sem requisição extra."""
    respostas = {
        1: {"total_paginas": 2, "dados": [{"p": 1}]},
        2: {"total_paginas": 2, "dados": [{"p": 2}]},
    }
    chamadas: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        chamadas.append(body["pagina"])
        return httpx.Response(200, json=respostas[body["pagina"]])

    client = CoplanClient(min_interval=0, transport=httpx.MockTransport(handler))
    async with client:
        paginas = [n async for n, _ in client.iter_pages("despesas_v1", {"pagina": 1})]

    assert paginas == [1, 2]
    assert chamadas == [1, 2]


async def test_fetch_page_retry_em_500_depois_200(monkeypatch):
    """500 nas duas primeiras tentativas e 200 na terceira → sucesso."""
    tentativas: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        tentativas.append(1)
        if len(tentativas) < 3:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json=_response(request))

    client = CoplanClient(
        min_interval=0,
        attempts=3,
        wait_min=0.001,
        wait_max=0.002,
        transport=httpx.MockTransport(handler),
    )
    async with client:
        data = await client.fetch_page("despesas_v1", {"pagina": 7})

    assert data == {"pagina": 7, "relatorio": "despesas_v1"}
    assert len(tentativas) == 3


async def test_fetch_page_esgota_retries_e_levanta_portal_api_error():
    """5xx persistente em todas as tentativas → PortalApiError."""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    client = CoplanClient(
        min_interval=0,
        attempts=3,
        wait_min=0.001,
        wait_max=0.002,
        transport=httpx.MockTransport(handler),
    )
    async with client:
        with pytest.raises(PortalApiError):
            await client.fetch_page("despesas_v1", {"pagina": 1})


async def test_fetch_page_nao_retenta_erro_4xx():
    """400 não é transitório: uma única chamada e falha imediata."""
    tentativas: list[int] = []

    def handler(_: httpx.Request) -> httpx.Response:
        tentativas.append(1)
        return httpx.Response(400, text="bad request")

    client = CoplanClient(
        min_interval=0,
        attempts=3,
        wait_min=0.001,
        wait_max=0.002,
        transport=httpx.MockTransport(handler),
    )
    async with client:
        with pytest.raises(PortalApiError):
            await client.fetch_page("despesas_v1", {"pagina": 1})
    assert len(tentativas) == 1


async def test_rate_limit_zerado_nao_trava_e_intervalo_positivo_espera():
    """min_interval=0 não dorme; intervalo pequeno registra espera entre chamadas."""
    import time

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_response(request))

    client = CoplanClient(min_interval=0, transport=httpx.MockTransport(handler))
    inicio = time.monotonic()
    async with client:
        for _ in range(3):
            await client.fetch_page("despesas_v1", {"pagina": 1})
    assert time.monotonic() - inicio < 2.0  # sem travar

    client_lento = CoplanClient(min_interval=0.05, transport=httpx.MockTransport(handler))
    async with client_lento:
        t0 = time.monotonic()
        await client_lento.fetch_page("despesas_v1", {"pagina": 1})
        await client_lento.fetch_page("despesas_v1", {"pagina": 1})
        decorrido = time.monotonic() - t0
    assert decorrido >= 0.05  # respeitou o intervalo mínimo


async def test_timeout_e_retentativo_com_sucesso():
    """Timeout na 1ª tentativa é retentável; 2ª tenta com sucesso."""

    chamadas = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            raise httpx.ConnectTimeout("timeout simulado")
        return httpx.Response(200, json=_response(request))

    client = CoplanClient(
        min_interval=0,
        attempts=3,
        wait_min=0.001,
        wait_max=0.002,
        transport=httpx.MockTransport(handler),
    )
    async with client:
        data = await client.fetch_page("despesas_v1", {"pagina": 1})

    assert data == {"pagina": 1, "relatorio": "despesas_v1"}
    assert chamadas["n"] == 2


async def test_transport_error_exausto_levanta_portal_api_error():
    """Erros de transporte persistentes esgotam retries e viram PortalApiError."""
    tentativas: list[int] = []

    def handler(_: httpx.Request) -> httpx.Response:
        tentativas.append(1)
        raise httpx.ConnectError("conexão recusada")

    client = CoplanClient(
        min_interval=0,
        attempts=3,
        wait_min=0.001,
        wait_max=0.002,
        transport=httpx.MockTransport(handler),
    )
    async with client:
        with pytest.raises(PortalApiError):
            await client.fetch_page("despesas_v1", {"pagina": 1})
    assert len(tentativas) == 3


async def test_iter_pages_para_no_max_pages_sem_criterio_de_parada():
    """API que nunca repete conteúdo nem fica vazia não pode gerar loop infinito."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        # Conteúdo sempre novo → hash nunca repete; página nunca vazia.
        return httpx.Response(200, json=[{"p": body["pagina"]}])

    client = CoplanClient(
        min_interval=0,
        max_pages=5,
        transport=httpx.MockTransport(handler),
    )
    async with client:
        with pytest.raises(PortalApiError, match="max_pages"):
            coletadas = [data async for _, data in client.iter_pages("despesas_v1", {"pagina": 1})]
            assert len(coletadas) == 5
