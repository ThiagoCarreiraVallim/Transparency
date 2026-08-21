"""Classificador keyword-based de descrições de órgãos em categorias analíticas.

Cada categoria tem uma tupla de palavras-chave avaliadas por substring sobre a
descrição normalizada (minúsculas, sem acentos). A ordem de :data:`REGRAS`
define a prioridade: vence a primeira categoria com qualquer palavra-chave
presente.

Limitação conhecida: descrições genéricas (ex.: ``ENCARGOS ESPECIAIS``,
``DESPESAS``) não contêm pistas lexicais e caem em ``outras``. As regras são
incrementáveis — basta estender :data:`REGRAS` com novos pares
(categoria, palavras-chave) ou acrescentar termos a uma tupla existente.
"""

import unicodedata

CATEGORIA_OUTRAS = "outras"

REGRAS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("saude", ("saude", "hospital", "farmacia", "medicamento", "atencao basica")),
    ("educacao", ("educacao", "escola", "ensino", "professor", "creche", "merenda")),
    (
        "infraestrutura",
        ("obra", "pavimentacao", "infraestrutura", "estrada", "iluminacao", "asfalto"),
    ),
    ("assistencia_social", ("social", "cras", "creas", "assistencia")),
    ("seguranca", ("seguranca", "guarda", "transito")),
    ("cultura_esporte", ("cultura", "esporte", "lazer", "turismo", "festa")),
    (
        "administracao",
        (
            "administrativa",
            "gabinete",
            "recursos humanos",
            "servicos administrativos",
            "pagamento",
            "precatorio",
        ),
    ),
)


# Seed fixo (id estáveis): usado pela migration e, defensivamente, pelo consolidar.
SEED_CATEGORIAS: tuple[tuple[int, str, str], ...] = (
    (1, "saude", "Saúde"),
    (2, "educacao", "Educação"),
    (3, "infraestrutura", "Infraestrutura"),
    (4, "assistencia_social", "Assistência Social"),
    (5, "seguranca", "Segurança"),
    (6, "cultura_esporte", "Cultura e Esporte"),
    (7, "administracao", "Administração"),
    (8, "outras", "Outras"),
)


def _normalizar(texto: str) -> str:
    """Minúsculas sem acentos (NFD descarta as marcas diacríticas)."""
    decomposto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


def classificar(descricao: str) -> str:
    """Retorna o slug da categoria para uma descrição de órgão/projeto.

    Função pura; comparação case/acento-insensitive por substring seguindo a
    prioridade de :data:`REGRAS`. Sem correspondência → ``outras``.
    """
    normalizado = _normalizar(descricao)
    for slug, palavras_chave in REGRAS:
        if any(palavra in normalizado for palavra in palavras_chave):
            return slug
    return CATEGORIA_OUTRAS
