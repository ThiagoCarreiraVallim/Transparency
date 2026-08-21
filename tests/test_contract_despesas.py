"""Teste de contrato: fixture salva vs schema esperado (detecta drift da API)."""

import json
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixtures" / "despesas_ug1_2024_01_p1.json"

# Contrato observado no diagnóstico real (UG=1, exercício=2024, mês=1, página=1):
# raiz é um ARRAY de objetos com exatamente estes campos.
CAMPOS_ESPERADOS = {
    "orgao_descricao",
    "vlr_empenhado",
    "vlr_liquidado",
    "vlr_pago",
}


def test_fixture_raiz_e_array_de_objetos():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert isinstance(data, list), "Contrato quebrou: raiz deixou de ser lista JSON"
    assert len(data) > 0
    assert all(isinstance(r, dict) for r in data)


def test_fixture_campos_batem_com_contrato():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    chaves_unidas: set[str] = set()
    for registro in data:
        chaves_unidas |= set(registro)

    inesperadas = chaves_unidas - CAMPOS_ESPERADOS
    faltantes = CAMPOS_ESPERADOS - chaves_unidas
    assert not faltantes, f"Campos esperados sumiram da API: {faltantes}"
    assert not inesperadas, (
        f"API ganhou campos novos (drift de schema): {inesperadas}. "
        "Atualize CAMPOS_ESPERADOS, a fixture e os modelos."
    )


def test_fixture_tipos_dos_campos():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for registro in data[:100]:  # amostra suficiente para detectar drift de tipo
        assert isinstance(registro["orgao_descricao"], str)
        for campo in ("vlr_empenhado", "vlr_liquidado", "vlr_pago"):
            valor = registro[campo]
            assert isinstance(valor, (int, float)) and not isinstance(valor, bool), (
                f"{campo} mudou de tipo numérico para {type(valor).__name__}"
            )
