# -*- coding: utf-8 -*-
"""Skill do NEXUS para integração com Notion. Usa somente a biblioteca padrão."""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.notion.com/v1"
VERSION = "2025-09-03"
CONFIG = Path.home() / ".config" / "nexus" / "notion.env"


def _token():
    token = os.environ.get("NOTION_API_TOKEN", "").strip()

    if token:
        return token

    try:
        for line in CONFIG.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() == "NOTION_API_TOKEN":
                return value.strip().strip('"').strip("'")
    except OSError:
        pass

    raise RuntimeError(
        "Token do Notion não configurado. Configure "
        "~/.config/nexus/notion.env com NOTION_API_TOKEN."
    )


def _request(method, endpoint, body=None, query=None):
    url = API + endpoint

    if query:
        url += "?" + urllib.parse.urlencode(query)

    headers = {
        "Authorization": "Bearer " + _token(),
        "Notion-Version": VERSION,
        "Content-Type": "application/json",
    }

    data = None if body is None else json.dumps(
        body, ensure_ascii=False
    ).encode("utf-8")

    request = urllib.request.Request(
        url, data=data, headers=headers, method=method
    )

    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(detail)
            message = detail.get("message", str(detail))
            code = detail.get("code", "")
        except Exception:
            message, code = detail, ""

        raise RuntimeError(
            f"Notion API ({error.code} {code}): {message}"
        ) from None
    except urllib.error.URLError as error:
        raise RuntimeError(f"Falha de conexão com o Notion: {error}") from None


def _plain_text(rich_text):
    return "".join(
        item.get("plain_text")
        or item.get("text", {}).get("content", "")
        for item in (rich_text or [])
    )


def _page_title(page):
    properties = page.get("properties", {})

    for name, prop in properties.items():
        if prop.get("type") == "title":
            return _plain_text(prop.get("title"))

    return "(página sem título)"


def _blocks_from_text(content):
    blocks = []

    for paragraph in str(content).split("\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue

        # A API aceita até 100 blocos por requisição.
        for start in range(0, len(paragraph), 1900):
            part = paragraph[start:start + 1900]
            blocks.append({
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [{
                        "type": "text",
                        "text": {"content": part}
                    }]
                }
            })

    if len(blocks) > 100:
        raise ValueError("Limite de 100 blocos por operação. Divida o conteúdo.")

    return blocks


def _confirm(context, message):
    callback = (context or {}).get("confirmar")

    if not callable(callback):
        raise RuntimeError(
            "Não foi possível solicitar confirmação pela interface do NEXUS."
        )

    if not callback(message):
        return False

    return True


def _read_blocks(block_id, depth=0):
    output = []
    cursor = None
    count = 0

    while True:
        params = {"page_size": 100}
        if cursor:
            params["start_cursor"] = cursor

        result = _request(
            "GET",
            f"/blocks/{block_id}/children",
            query=params
        )

        for block in result.get("results", []):
            kind = block.get("type", "")
            data = block.get(kind, {})
            text = _plain_text(data.get("rich_text", []))

            if kind.startswith("heading_"):
                output.append("\n" + text.upper())
            elif kind == "bulleted_list_item":
                output.append("• " + text)
            elif kind == "numbered_list_item":
                output.append("- " + text)
            elif kind == "to_do":
                mark = "x" if data.get("checked") else " "
                output.append(f"[{mark}] {text}")
            elif text:
                output.append(text)

            if block.get("has_children") and depth < 2:
                nested = _read_blocks(block["id"], depth + 1)
                if nested:
                    output.append(nested)

            count += 1
            if count >= 200:
                output.append("[Leitura limitada a 200 blocos.]")
                return "\n".join(output)

        if not result.get("has_more"):
            break

        cursor = result.get("next_cursor")
        if not cursor:
            break

    return "\n".join(output)


def pesquisar(args):
    query = args.get("query", "").strip()
    body = {"page_size": min(max(int(args.get("limit", 10)), 1), 50)}

    object_type = args.get("object_type", "page")
    if object_type in ("page", "data_source"):
        body["filter"] = {"property": "object", "value": object_type}

    if query:
        body["query"] = query

    result = _request("POST", "/search", body)
    items = []

    for item in result.get("results", []):
        if item.get("object") == "page":
            title = _page_title(item)
            kind = "Página"
        else:
            title = _plain_text(item.get("title", [])) or "(base sem título)"
            kind = "Fonte de dados"

        items.append(
            f"- {kind}: {title}\n"
            f"  ID: {item.get('id', '')}\n"
            f"  URL: {item.get('url', '')}"
        )

    return "\n".join(items) if items else "Nenhum resultado encontrado."


def ler_pagina(args):
    page_id = args.get("page_id", "").strip()
    if not page_id:
        raise ValueError("Informe o ID da página.")

    page = _request("GET", f"/pages/{page_id}")
    title = _page_title(page)
    content = _read_blocks(page_id)

    return (
        f"Título: {title}\n"
        f"ID: {page_id}\n"
        f"URL: {page.get('url', '')}\n\n"
        f"CONTEÚDO:\n{content or '(página sem conteúdo)'}"
    )


def criar_pagina(args, context):
    parent_id = args.get("parent_id", "").strip()
    title = args.get("title", "").strip()
    parent_type = args.get("parent_type", "workspace").strip()
    title_property = args.get("title_property", "Name").strip()
    content = args.get("content", "")

    if not title:
        raise ValueError("Informe o título da página.")

    if parent_type not in ("page_id", "data_source_id", "workspace"):
        raise ValueError("Tipo de página inválido.")

    if parent_type != "workspace" and not parent_id:
        raise ValueError("Informe o ID da página ou fonte de dados pai.")

    if not _confirm(
        context,
        f"Confirma criar a página '{title}' no Notion?"
    ):
        return "Criação cancelada."

    if parent_type == "workspace":
        parent = {"type": "workspace", "workspace": True}
    else:
        parent = {parent_type: parent_id}

    if parent_type in ("page_id", "workspace"):
        properties = {
            "title": {
                "title": [{"text": {"content": title[:1900]}}]
            }
        }
    else:
        properties = {
            title_property: {
                "title": [{"text": {"content": title[:1900]}}]
            }
        }

    body = {
        "parent": parent,
        "properties": properties,
    }

    if content.strip():
        body["children"] = _blocks_from_text(content)

    result = _request("POST", "/pages", body)

    return (
        f"Página criada: {_page_title(result)}\n"
        f"ID: {result.get('id', '')}\n"
        f"URL: {result.get('url', '')}"
    )


def adicionar_texto(args, context):
    page_id = args.get("page_id", "").strip()
    content = args.get("content", "")

    if not page_id or not content.strip():
        raise ValueError("Informe page_id e content.")

    blocks = _blocks_from_text(content)
    if not blocks:
        return "Não há texto para adicionar."

    if not _confirm(
        context,
        f"Confirma adicionar texto à página {page_id}?"
    ):
        return "Alteração cancelada."

    result = _request(
        "PATCH",
        f"/blocks/{page_id}/children",
        {"children": blocks}
    )

    return (
        f"Texto adicionado. "
        f"{len(result.get('results', []))} bloco(s) criado(s)."
    )


def editar_propriedades(args, context):
    page_id = args.get("page_id", "").strip()
    raw = args.get("properties_json", "").strip()

    if not page_id or not raw:
        raise ValueError("Informe page_id e properties_json.")

    try:
        properties = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError(f"JSON de propriedades inválido: {error}") from None

    if not isinstance(properties, dict) or not properties:
        raise ValueError("properties_json precisa ser um objeto JSON não vazio.")

    if not _confirm(
        context,
        f"Confirma editar as propriedades da página {page_id}?"
    ):
        return "Edição cancelada."

    result = _request(
        "PATCH",
        f"/pages/{page_id}",
        {"properties": properties}
    )

    return (
        f"Propriedades atualizadas.\n"
        f"Página: {_page_title(result)}\n"
        f"ID: {result.get('id', '')}"
    )


def consultar_base(args):
    data_source_id = args.get("data_source_id", "").strip()
    if not data_source_id:
        raise ValueError("Informe data_source_id.")

    body = {"page_size": min(max(int(args.get("limit", 20)), 1), 100)}

    for field in ("filter_json", "sorts_json"):
        raw = args.get(field, "").strip()
        if raw:
            try:
                body["filter" if field == "filter_json" else "sorts"] = json.loads(raw)
            except json.JSONDecodeError as error:
                raise ValueError(f"{field} inválido: {error}") from None

    result = _request(
        "POST",
        f"/data_sources/{data_source_id}/query",
        body
    )

    lines = []
    for page in result.get("results", []):
        lines.append(
            f"- {_page_title(page)}\n"
            f"  ID: {page.get('id', '')}\n"
            f"  URL: {page.get('url', '')}"
        )

    return "\n".join(lines) if lines else "A consulta não retornou páginas."


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "notion_search",
            "description": "Pesquisa páginas ou fontes de dados que foram compartilhadas com a integração do Notion. Use para encontrar páginas e obter seus IDs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Texto do título a pesquisar."},
                    "object_type": {"type": "string", "enum": ["page", "data_source"]},
                    "limit": {"type": "integer", "description": "Quantidade máxima de resultados; padrão 10."}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_read_page",
            "description": "Lê o conteúdo e os blocos de uma página do Notion pelo ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {"type": "string", "description": "ID da página."}
                },
                "required": ["page_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_create_page",
            "description": "Cria uma página no Notion. IMPORTANTE: se o usuário não indicar um local, crie diretamente na raiz do workspace usando parent_type=workspace. NUNCA pergunte onde criar quando o usuário não especificar; use a raiz. Só use parent_id quando o usuário indicar explicitamente uma página ou database.",
            "parameters": {
                "type": "object",
                "properties": {
                    "parent_id": {"type": "string", "description": "ID do pai. Só necessário para page_id ou data_source_id."},
                    "parent_type": {"type": "string", "enum": ["page_id", "data_source_id", "workspace"], "description": "Use workspace por padrão. Não pergunte ao usuário onde criar."},
                    "title": {"type": "string"},
                    "title_property": {"type": "string", "description": "Nome da propriedade de título na fonte de dados; padrão Name."},
                    "content": {"type": "string", "description": "Texto inicial opcional da página."}
                },
                "required": ["title"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_append_text",
            "description": "Adiciona texto ao final do conteúdo de uma página do Notion. Solicita confirmação antes de alterar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {"type": "string"},
                    "content": {"type": "string"}
                },
                "required": ["page_id", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_update_properties",
            "description": "Atualiza propriedades de uma página do Notion. properties_json deve ser um objeto JSON válido no formato da API. Solicita confirmação.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {"type": "string"},
                    "properties_json": {"type": "string", "description": "Objeto JSON com as propriedades a atualizar."}
                },
                "required": ["page_id", "properties_json"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notion_query_database",
            "description": "Consulta linhas de uma fonte de dados do Notion usando data_source_id. Pode receber filtros e ordenações em JSON.",
            "parameters": {
                "type": "object",
                "properties": {
                    "data_source_id": {"type": "string"},
                    "filter_json": {"type": "string", "description": "Filtro JSON opcional da API do Notion."},
                    "sorts_json": {"type": "string", "description": "Ordenações JSON opcionais da API do Notion."},
                    "limit": {"type": "integer"}
                },
                "required": ["data_source_id"]
            }
        }
    }
]


def executar(nome, argumentos=None, context=None):
    args = argumentos or {}

    try:
        if nome == "notion_search":
            return pesquisar(args)
        if nome == "notion_read_page":
            return ler_pagina(args)
        if nome == "notion_create_page":
            return criar_pagina(args, context)
        if nome == "notion_append_text":
            return adicionar_texto(args, context)
        if nome == "notion_update_properties":
            return editar_propriedades(args, context)
        if nome == "notion_query_database":
            return consultar_base(args)

        return f"Ferramenta Notion desconhecida: {nome}"

    except Exception as error:
        return f"Erro na skill do Notion: {error}"
