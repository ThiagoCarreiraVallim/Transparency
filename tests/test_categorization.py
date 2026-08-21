"""Testes [UNIT] do classificador keyword-based de categorias (sem banco)."""

import pytest

from app.analytics.categorization import REGRAS, SEED_CATEGORIAS, classificar


@pytest.mark.parametrize(
    ("descricao", "esperado"),
    [
        # saude — cobre acento e caixa alta/baixa
        ("Secretaria Municipal de Saúde", "saude"),
        ("SAÚDE", "saude"),
        ("Hospital e Maternidade Municipal", "saude"),
        ("Farmácia Básica", "saude"),
        ("Distribuição de Medicamentos", "saude"),
        ("Atenção Básica", "saude"),
        ("Posto de Saúde na Escola", "saude"),  # prioridade: saúde > educação
        # educacao
        ("Educação Infantil", "educacao"),
        ("ESCOLA MUNICIPAL", "educacao"),
        ("Ensino Fundamental", "educacao"),
        ("Pagamento de Professores", "educacao"),  # prioridade: educação > administração
        ("Creche Comunitária", "educacao"),
        ("Merenda Escolar", "educacao"),
        # infraestrutura
        ("Obras de Pavimentação", "infraestrutura"),
        ("ILUMINAÇÃO PÚBLICA", "infraestrutura"),
        ("Manutenção de Estradas", "infraestrutura"),
        ("Plano de Asfalto e Drenagem", "infraestrutura"),
        # assistencia_social
        ("CRAS da Região Norte", "assistencia_social"),
        ("CREAS Municipal", "assistencia_social"),
        ("Assistência Social", "assistencia_social"),
        ("Ação Social do Município", "assistencia_social"),
        # Limitação conhecida: "farmacêutica" não contém "farmacia"
        ("Assistência Farmacêutica", "assistencia_social"),
        # seguranca
        ("Segurança Institucional", "seguranca"),
        ("GUARDA MUNICIPAL", "seguranca"),
        ("Fiscalização de Trânsito", "seguranca"),
        # cultura_esporte
        ("Secretaria de Cultura", "cultura_esporte"),
        ("Esporte e Lazer", "cultura_esporte"),
        ("Turismo Regional", "cultura_esporte"),
        ("Festa do Padroeiro", "cultura_esporte"),
        # administracao
        ("Gabinete do Prefeito", "administracao"),
        ("Recursos Humanos", "administracao"),
        ("Serviços Administrativos", "administracao"),
        ("Pagamento de Fornecedores", "administracao"),
        ("Sentenças Judiciais e Precatórios", "administracao"),
        # outras — descrições genéricas sem pista lexical
        ("Despesas", "outras"),
        ("Encargos Especiais", "outras"),
        ("Sinop em Movimento", "outras"),
        ("Prefeitura de Sinop", "outras"),
        ("", "outras"),
    ],
)
def test_classificar(descricao: str, esperado: str) -> None:
    assert classificar(descricao) == esperado


def test_regras_tem_slugs_unicos() -> None:
    slugs = [slug for slug, _ in REGRAS]
    assert len(slugs) == len(set(slugs))


def test_seed_cobre_todas_as_regras_mais_outras() -> None:
    slugs_seed = {slug for _, slug, _ in SEED_CATEGORIAS}
    assert slugs_seed == {slug for slug, _ in REGRAS} | {"outras"}
