"""Classificador keyword-based de descrições de órgãos em categorias analíticas.

Cada categoria tem uma tupla de palavras-chave avaliadas por substring sobre a
descrição normalizada (minúsculas, sem acentos). A ordem de :data:`RULES`
define a prioridade: vence a primeira categoria com qualquer palavra-chave
presente.

Limitação conhecida: descrições genéricas (ex.: ``ENCARGOS ESPECIAIS``,
``DESPESAS``) não contêm pistas lexicais e caem em ``outras``. As regras são
incrementáveis — basta estender :data:`RULES` com novos pares
(categoria, palavras-chave) ou acrescentar termos a uma tupla existente.
"""

import unicodedata

OTHER_CATEGORY = "outras"

RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("saude", ("saude", "hospital", "farmacia", "farmaceutica", "medicamento", "atencao basica")),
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
    # v2: elementos de despesa de comunicação institucional caem em marketing
    # (ex.: "Publicidade e Propaganda", "Serviços de Publicidade Institucional").
    ("marketing", ("publicidade", "propaganda", "midia", "divulgacao", "campanha")),
)


# Seed fixo (id estáveis): usado pela migration e, defensivamente, pelo consolidar.
CATEGORY_SEEDS: tuple[tuple[int, str, str], ...] = (
    (1, "saude", "Saúde"),
    (2, "educacao", "Educação"),
    (3, "infraestrutura", "Infraestrutura"),
    (4, "assistencia_social", "Assistência Social"),
    (5, "seguranca", "Segurança"),
    (6, "cultura_esporte", "Cultura e Esporte"),
    (7, "administracao", "Administração"),
    (8, "outras", "Outras"),
    (9, "marketing", "Marketing"),
)


def _normalize(text: str) -> str:
    """Minúsculas sem acentos (NFD descarta as marcas diacríticas)."""
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def classify(description: str) -> str:
    """Retorna o slug da categoria para uma descrição de órgão/projeto.

    Função pura; comparação case/acento-insensitive por substring seguindo a
    prioridade de :data:`RULES`. Sem correspondência → ``outras``.
    """
    normalized = _normalize(description)
    for slug, keywords in RULES:
        if any(keyword in normalized for keyword in keywords):
            return slug
    return OTHER_CATEGORY
