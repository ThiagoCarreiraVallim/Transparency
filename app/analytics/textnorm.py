"""Normalização canônica de descrições para deduplicação de órgãos.

A API do portal devolve o mesmo órgão com variações de acento ("CAMARA" vs
"CÂMARA", "MUNICÍPIO" vs "MUNICÍPÍO"); sem normalizar, cada variante vira uma
dimensão distinta e o mesmo gasto é contado em separado.

A MESMA tabela de transliteração é usada pela função Python
:func:`normalize_description` e pela expressão SQL equivalente definida na
migração ``descricao_norm`` — a unicidade ``(ug, descricao_norm)`` depende
disso.
"""

LOWER_ACCENTED = "áàâãäéèêëíìîïóòôõöúùûüç"
ASCII_EQUIV = "aaaaaeeeeiiiiooooouuuuc"

_TABLE = str.maketrans(LOWER_ACCENTED, ASCII_EQUIV)


def normalize_description(text: str) -> str:
    """Minúsculas sem acentos (mesmo resultado da expressão SQL equivalente)."""
    return text.lower().translate(_TABLE).strip()
