"""Histórico de conversas do agente (contexto multi-turn por chat_id)."""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class ConversationMessage(Base):
    """Uma mensagem (do usuário ou do agente) dentro de um chat."""

    __tablename__ = "mensagens_conversa"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    chat_id: Mapped[str] = mapped_column(Text, nullable=False)
    papel: Mapped[str] = mapped_column(Text, nullable=False)
    conteudo: Mapped[str] = mapped_column(Text, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint("papel IN ('usuario', 'agente')", name="ck_mensagens_conversa_papel"),
        Index("ix_mensagens_conversa_chat_id", "chat_id"),
    )
