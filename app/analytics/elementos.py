"""Elemento de despesa da dotação (Lei 4320/64) e sua categoria temática.

A dotação do portal tem 28 dígitos (7 segmentos pontilhados); o ELEMENTO DE
DESPESA são os dígitos 5-6 do último segmento (ex.: ``...3390300000`` → ``30``
= Material de Consumo). Padrão validado contra os empenhos reais de UG1
jan/2025: 30 casa com fornecedores de combustível/material, 39 com OST-PJ
(TJ-MT), 13 com contribuições patronais (INSS/IPSP), 07 com FBPREV
(contribuição a entidade fechada de previdência), 92 com Despesas de
Exercícios Anteriores, 51 (grupo capital) com obras.

:data:`ELEMENTOS` traz os NOMES OFICIAIS (SIOP/Tabela de Natureza do Gasto) dos
códigos observados e vizinhos mais comuns. :func:`categoria_do_elemento`
resolve o slug temático (mesmo vocabulário das dim_categorias) combinando o
classificador keyword-based (:func:`classify` sobre o nome) com um mapa
estático por código — ex.: nomes tipo "Publicidade e Propaganda" caem em
``marketing`` via RULES.
"""

from app.analytics.categorization import OTHER_CATEGORY, _normalize, classify

# Últimos 2 dígitos do item de despesa = elemento (posições 21-22 da dotação).
ELEMENTO_TAMANHO_DOTACAO = 24  # mínimo de dígitos para extrair com segurança

ELEMENTOS: dict[str, str] = {
    "01": "Aposentadorias do RPPS",
    "02": "Aposentadorias do RGPS",
    "03": "Pensões do RPPS",
    "04": "Contratação por Tempo Determinado",
    "05": "Obrigações Tributárias e Contributivas",
    "07": "Contribuições a Entidades Fechadas de Previdência",
    "08": "Aquisição de Equipamentos e Material Permanente",
    "10": "Segurança e Vigilância",
    "11": "Vencimentos e Vantagens Fixas – Pessoa Civil",
    "12": "Vencimentos e Vantagens Fixas – Pessoa Militar",
    "13": "Obrigações Patronais",
    "14": "Diárias – Civil",
    "15": "Diárias – Militar",
    "16": "Outros Serviços de Terceiros – Pessoa Física",
    "17": "Locação de Mão-de-Obra",
    "18": "Auxílio Financeiro a Estudantes",
    "19": "Obrigações Patronais – RPPS",
    "20": "Auxílio Financeiro a Pesquisadores",
    "21": "Despesas de Exercícios Anteriores",
    "23": "Auxílio Alimentação",
    "29": "Distribuição Constitucional ou Legal de Receitas",
    "30": "Material de Consumo",
    "31": "Sentenças Judiciais",
    "32": "Material, Bem ou Serviço para Distribuição Gratuita",
    "33": "Passagens e Despesas com Locomoção",
    "35": "Serviços de Consultoria",
    "36": "Outros Serviços de Terceiros – Pessoa Física",
    "39": "Outros Serviços de Terceiros – Pessoa Jurídica",
    "40": "Auxílios",
    "41": "Contribuições",
    "43": "Subvenções Sociais",
    "45": "Subvenções Econômicas",
    "46": "Auxílio Alimentação",
    "51": "Obras e Instalações",
    "52": "Equipamentos e Material Permanente",
    "71": "Principal da Dívida Contratual Resgatado",
    "81": "Distribuição Constitucional ou Legal de Receitas",
    "92": "Despesas de Exercícios Anteriores",
}

# Mapa estático código → slug temático (informativo na tool spend_by_element;
# mesmo vocabulário das dim_categorias). Nomes com keyword de marketing
# (publicidade/propaganda/mídia) já caem em "marketing" pelo classificador.
CATEGORIA_POR_CODIGO: dict[str, str] = {
    "07": "administracao",  # contribuições previdenciárias
    "08": "infraestrutura",  # equipamentos permanentes
    "10": "seguranca",
    "11": "administracao",
    "12": "administracao",
    "13": "administracao",  # encargos patronais
    "14": "administracao",  # diárias
    "17": "administracao",
    "19": "administracao",
    "21": "administracao",
    "30": "administracao",  # custeio/material
    "31": "administracao",  # sentenças judiciais
    "33": "administracao",
    "35": "administracao",
    "36": "administracao",  # OST-PJ
    "39": "administracao",  # OST-PJ
    "40": "assistencia_social",  # auxílios
    "41": "assistencia_social",  # contribuições
    "43": "assistencia_social",  # subvenções sociais
    "45": "assistencia_social",  # subvenções econômicas
    "51": "infraestrutura",  # obras e instalações
    "52": "infraestrutura",  # equipamentos (capital)
    "92": "administracao",  # despesas de exercícios anteriores
}


def extract_elemento_codigo(dotacao: str | None) -> str | None:
    """Extrai o código do elemento (2 dígitos) de uma dotação pontilhada ou não.

    Retorna ``None`` quando a dotação não tem dígitos suficientes para o
    recorte ser confiável (defensivo contra drift do portal).
    """
    if not dotacao:
        return None
    digitos = "".join(c for c in dotacao if c.isdigit())
    if len(digitos) < ELEMENTO_TAMANHO_DOTACAO:
        return None
    # Elemento = dígitos 5-6 do bloco final de 10 (= posições -6:-4 do total).
    return digitos[-6:-4]


def resolve_elementos(termo: str) -> list[tuple[str, str | None]]:
    """Resolve um termo em lista de elementos ``(codigo, nome)``.

    Casa por código (exato ou prefixo) OU por substring no nome normalizado
    (case/acento-insensitive). Termo puramente numérico de 1-2 dígitos é aceito
    mesmo sem nome cadastrado (dados podem trazer códigos fora do mapa).
    """
    termo_norm = _normalize(termo or "").strip()
    if not termo_norm:
        return []
    resultados: list[tuple[str, str | None]] = []
    vistos: set[str] = set()
    for codigo, nome in ELEMENTOS.items():
        if (codigo == termo_norm or termo_norm in _normalize(nome)) and codigo not in vistos:
            resultados.append((codigo, nome))
            vistos.add(codigo)
    if not resultados and termo_norm.isdigit() and len(termo_norm) <= 2:
        codigo = termo_norm.zfill(2)
        resultados.append((codigo, ELEMENTOS.get(codigo)))
    return resultados


def categoria_do_elemento(codigo: str | None, nome: str | None) -> str:
    """Slug temático do elemento: primeiro pelo nome (RULES), depois por código.

    Elementos de publicidade/propaganda/mídia (quando existirem no mapa ou
    chegarem como desdobramentos futuros) caem em ``marketing`` via keywords;
    códigos sem pista lexical usam :data:`CATEGORIA_POR_CODIGO`; resto →
    ``outras``.
    """
    if nome:
        slug = classify(nome)
        if slug != OTHER_CATEGORY:
            return slug
    if codigo is not None:
        return CATEGORIA_POR_CODIGO.get(codigo, OTHER_CATEGORY)
    return OTHER_CATEGORY


def nome_do_elemento(codigo: str | None) -> str | None:
    """Nome oficial do elemento (ou ``None`` para código fora do mapa)."""
    if codigo is None:
        return None
    return ELEMENTOS.get(codigo)
