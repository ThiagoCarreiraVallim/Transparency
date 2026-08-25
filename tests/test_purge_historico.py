"""Teste unitário do expurgo LGPD do histórico de conversas."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from app.models.conversa import ConversationMessage
from app.scraper.scheduler import purge_conversation_history


@pytest.fixture
async def history_factory(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.db import Base

    engine = create_async_engine(
        "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except SQLAlchemyError:
        await engine.dispose()
        pytest.skip("Postgres local (5433) indisponível")

    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _cleanup() -> None:

        async with factory() as session:
            await session.execute(
                delete(ConversationMessage).where(ConversationMessage.chat_id == "purge-teste")
            )
            await session.commit()

    await _cleanup()
    monkeypatch.setattr("app.scraper.scheduler.SessionFactory", factory)
    yield factory
    await _cleanup()
    await engine.dispose()


@pytest.mark.integration
async def test_purge_deletes_old_keeps_recent(history_factory):
    factory = history_factory
    now_ts = datetime.now(UTC)
    async with factory() as session:
        session.add(
            ConversationMessage(
                chat_id="purge-teste",
                papel="usuario",
                conteudo="velha",
                criado_em=now_ts - timedelta(days=40),
            )
        )
        session.add(
            ConversationMessage(
                chat_id="purge-teste",
                papel="usuario",
                conteudo="recente",
                criado_em=now_ts - timedelta(days=1),
            )
        )
        await session.commit()

    deleted_count = await purge_conversation_history()
    assert deleted_count >= 1

    async with factory() as session:
        restantes = (
            (
                await session.execute(
                    select(ConversationMessage).where(ConversationMessage.chat_id == "purge-teste")
                )
            )
            .scalars()
            .all()
        )
    assert [m.conteudo for m in restantes] == ["recente"]
