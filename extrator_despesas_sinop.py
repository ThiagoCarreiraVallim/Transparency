"""
Extrator de Despesas - Portal da Transparência de Sinop-MT
API REST: https://www.gp.srv.br/transparencia_sinop/servlet/api_consulta

Descoberta via engenharia reversa:
- Os filtros devem estar na RAIZ do payload (não dentro de "filtros": {})
- O nome do relatório vai tanto na URL quanto no payload
"""

import requests
import pandas as pd
import json
import time

BASE_URL = "https://www.gp.srv.br/transparencia_sinop/servlet/api_consulta"
HEADERS = {"Content-Type": "application/json"}

# Unidades Gestoras disponíveis
UNIDADES_GESTORAS = {
    1: "PREFEITURA",
    4: "PREVI SINOP",
    5: "AGER SINOP",
    6: "CAMARA SINOP",
}


def fetch_despesas(unidade_gestora_id: int, exercicio: int, mes: int | None = None,
                   data_inicial: str | None = None, data_final: str | None = None,
                   pagina: int = 1) -> dict:
    """
    Faz requisição à API de despesas.

    A API aceita filtros de duas formas:
      - Por mês: campo 'mes' (int, 1-12)
      - Por período: campos 'data_inicial' e 'data_final' (formato dd/mm/aaaa)

    Retorna o JSON da resposta.
    """
    url = f"{BASE_URL}?despesas_v1"

    payload = {
        "relatorio": "despesas_v1",
        "unidade_gestora_id": unidade_gestora_id,
        "exercicio": exercicio,
        "pagina": pagina,
    }

    if mes is not None:
        payload["mes"] = mes
    elif data_inicial and data_final:
        payload["data_inicial"] = data_inicial
        payload["data_final"] = data_final

    response = requests.post(url, headers=HEADERS, json=payload, timeout=30)
    response.raise_for_status()
    return response.json()


def extrair_todos_os_dados(unidade_gestora_id: int, exercicio: int,
                           mes: int | None = None,
                           data_inicial: str | None = None,
                           data_final: str | None = None) -> list[dict]:
    """
    Extrai todas as páginas de dados da API (paginação automática).
    Assume que a API retorna um campo 'total_paginas' ou similar;
    caso contrário, para quando a página retornar lista vazia.
    """
    todos_registros = []
    pagina = 1

    print(f"\nIniciando extração — UG: {UNIDADES_GESTORAS.get(unidade_gestora_id, unidade_gestora_id)} | "
          f"Exercício: {exercicio}" + (f" | Mês: {mes}" if mes else ""))

    while True:
        print(f"  Buscando página {pagina}...", end=" ", flush=True)

        try:
            dados = fetch_despesas(
                unidade_gestora_id=unidade_gestora_id,
                exercicio=exercicio,
                mes=mes,
                data_inicial=data_inicial,
                data_final=data_final,
                pagina=pagina,
            )
        except requests.HTTPError as e:
            print(f"ERRO HTTP {e.response.status_code}: {e.response.text[:300]}")
            break
        except requests.RequestException as e:
            print(f"ERRO DE CONEXÃO: {e}")
            break

        # Inspeciona a estrutura retornada para identificar a lista de registros
        registros = _extrair_lista(dados)

        if not registros:
            print("sem dados (fim da paginação).")
            break

        todos_registros.extend(registros)
        print(f"{len(registros)} registros obtidos (total acumulado: {len(todos_registros)}).")

        # Verifica se há mais páginas
        total_paginas = dados.get("total_paginas") or dados.get("totalPaginas")
        if total_paginas and pagina >= int(total_paginas):
            print(f"  Última página ({total_paginas}) atingida.")
            break

        # Se a API não informar total de páginas, para quando receber menos registros
        # do que o esperado numa página cheia (heurística)
        pagina += 1
        time.sleep(0.3)  # pausa gentil para não sobrecarregar o servidor

    return todos_registros


def _extrair_lista(dados: dict | list) -> list[dict]:
    """
    Normaliza a resposta da API para sempre retornar uma lista de registros.
    A estrutura exata depende da API; inspecionamos as chaves mais comuns.
    """
    if isinstance(dados, list):
        return dados

    for chave in ("dados", "data", "registros", "items", "resultado", "despesas"):
        if chave in dados and isinstance(dados[chave], list):
            return dados[chave]

    # Fallback: retorna o próprio dict dentro de uma lista se não vier vazio
    if dados and not all(v == "" or v is None for v in dados.values()):
        return [dados]

    return []


def salvar_resultados(registros: list[dict], nome_base: str = "despesas_sinop") -> None:
    """Salva os dados em CSV e XLSX."""
    if not registros:
        print("\nNenhum registro para salvar.")
        return

    df = pd.DataFrame(registros)

    csv_path = f"{nome_base}.csv"
    xlsx_path = f"{nome_base}.xlsx"

    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    df.to_excel(xlsx_path, index=False, engine="openpyxl")

    print(f"\n{'='*50}")
    print(f"Dados salvos com sucesso!")
    print(f"  CSV : {csv_path}")
    print(f"  XLSX: {xlsx_path}")
    print(f"\nTotal de registros: {len(df)}")
    print(f"Colunas ({len(df.columns)}): {list(df.columns)}")
    print(f"\nAmostra (primeiras 3 linhas):")
    print(df.head(3).to_string())
    print("="*50)


def inspecionar_estrutura_api(unidade_gestora_id: int = 1,
                              exercicio: int = 2024, mes: int = 1) -> None:
    """
    Chamada de diagnóstico: mostra a estrutura bruta da resposta da API
    para a primeira página, útil para entender o schema retornado.
    """
    print("\n--- DIAGNÓSTICO: estrutura da resposta da API ---")
    try:
        dados = fetch_despesas(unidade_gestora_id, exercicio, mes=mes, pagina=1)
        print(json.dumps(dados, indent=2, ensure_ascii=False)[:2000])
    except requests.HTTPError as e:
        print(f"HTTP {e.response.status_code}: {e.response.text[:500]}")
    except Exception as e:
        print(f"Erro: {e}")
    print("--- fim do diagnóstico ---\n")


if __name__ == "__main__":
    # ── Configuração da extração ──────────────────────────────────────────────
    UNIDADE_GESTORA_ID = 1       # 1=Prefeitura, 4=Previ, 5=Ager, 6=Câmara
    EXERCICIO = 2024
    MES = 1                      # Janeiro; use None para buscar por data_inicial/data_final

    # Descomente a linha abaixo para ver a estrutura bruta da API antes de extrair:
    # inspecionar_estrutura_api(UNIDADE_GESTORA_ID, EXERCICIO, MES)

    # ── Extração ──────────────────────────────────────────────────────────────
    registros = extrair_todos_os_dados(
        unidade_gestora_id=UNIDADE_GESTORA_ID,
        exercicio=EXERCICIO,
        mes=MES,
    )

    # ── Persistência ──────────────────────────────────────────────────────────
    salvar_resultados(registros, nome_base="despesas_sinop")
