"""Reexporta a Base declarativa e os modelos ORM da aplicação."""

from app.analytics.models import DimCategoria, DimOrgUnit, ExpenseFact
from app.core.db import Base
from app.models.conversa import ConversationMessage
from app.scraper.models import (
    ContratoStaging,
    DespesaDetalheStaging,
    ExpenseStaging,
    ExtractionCheckpoint,
    ExtractionRun,
    FolhaStaging,
    LicitacaoStaging,
    RawExtraction,
    ReceitaStaging,
    RemuneracaoStaging,
)

__all__ = [
    "Base",
    "ContratoStaging",
    "ConversationMessage",
    "DespesaDetalheStaging",
    "DimCategoria",
    "DimOrgUnit",
    "ExpenseFact",
    "ExpenseStaging",
    "ExtractionCheckpoint",
    "ExtractionRun",
    "FolhaStaging",
    "LicitacaoStaging",
    "RawExtraction",
    "ReceitaStaging",
    "RemuneracaoStaging",
]
