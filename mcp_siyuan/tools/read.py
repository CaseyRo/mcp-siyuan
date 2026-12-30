"""Tier 1 — Read / Query tools for SiYuan."""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Any

from fastmcp.exceptions import ToolError
from pydantic import Field

from mcp_siyuan.client import sy
from mcp_siyuan.config import settings
from mcp_siyuan.models import BlockInfo, NotebookInfo, SearchHit, SqlRow

_ALLOWED_STMT_RE = re.compile(r"^\s*SELECT\b", re.IGNORECASE)
_MAX_SQL_ROWS = 200
_NOTEBOOK_ID_RE = re.compile(r"\d{14}-[a-z0-9]{7}")

# --- SQL safety helpers (also used by smart.py) ---

_UNSAFE_SQL_RE = re.compile(r"['\";]|--|/\*")


def _sanitize(value: str) -> str:
    """Reject values that could break out of a SQL string literal."""
    if _UNSAFE_SQL_RE.search(value):
        raise ValueError(f"Unsafe characters in SQL parameter: {value!r}")
    return value


def _hpath(path: str) -> str:
    """``Projects/Foo/`` -> ``/Projects/Foo``, checked for use in SQL. Empty for the top level."""
    path = _sanitize(path.strip("/"))
    return f"/{path}" if path else ""


async def list_notebooks() -> list[NotebookInfo]:
    """[notes] List all notebooks in the SiYuan workspace.

    Use this first to discover notebook IDs before creating documents or daily notes.
    Notebooks with closed=true cannot accept new documents.
    """
    from mcp_siyuan.models import Notebook

    data = await sy.call("/api/notebook/lsNotebooks")
    raw = data.get("notebooks", []) if data else []
    return [NotebookInfo(**Notebook(**nb).model_dump()) for nb in raw]


async def sql_query(
    stmt: Annotated[str | None, Field(description="The SQL SELECT statement to run.")] = None,
    sql: Annotated[str | None, Field(description="Alias of `stmt`: the SELECT statement.")] = None,
    query: Annotated[str | None, Field(description="Alias of `stmt`: the SELECT statement.")] = None,
) -> list[SqlRow]:
    """[notes] Execute a read-only SQL SELECT against SiYuan's internal database.

    Pass the SELECT statement as `stmt`; `sql` and `query` are accepted aliases.
    Give exactly one of them.

    Only SELECT statements are permitted. A LIMIT is enforced if not provided.

    Tables and key columns:
      blocks: id, parent_id, root_id, box, path, hpath, name, content,
              markdown, type, subtype, sort, created, updated
      spans:  id, block_id, content, type (e.g. 'tag', 'a')
      refs:   id, block_id, def_block_id, content, type
      attributes: id, block_id, name, value

    Block types: d=document, h=heading, p=paragraph, l=list, i=listItem,
                 c=code, m=math, t=table, s=superBlock, b=blockquote

    Example: SELECT id, content FROM blocks WHERE content LIKE '%TODO%' LIMIT 10
    """
    # CDI-2079: callers often name the statement `sql` or `query`; accept both.
    given = [s for s in (stmt, sql, query) if s is not None]
    if len(given) != 1:
        raise ToolError(
            "Pass the SELECT statement in exactly one of `stmt`, `sql` or `query` "
            f"(got {len(given)})."
        )
    stmt = given[0]
    if not _ALLOWED_STMT_RE.match(stmt):
        raise ValueError("Only SELECT statements are permitted.")
    if not re.search(r"\bLIMIT\s+\d+", stmt, re.IGNORECASE):
        stmt = stmt.rstrip("; \t\n") + f" LIMIT {_MAX_SQL_ROWS}"
    data = await sy.call("/api/query/sql", stmt=stmt)
    rows = data if isinstance(data, list) else []
    return [SqlRow(**row) for row in rows]


async def get_document(
    id: str,
    max_length: Annotated[int, Field(ge=1, le=524288)] = 65536,
) -> str:
    """[notes] Get a document's markdown content by its block ID.

    Args:
        id: The document block ID.
        max_length: Maximum characters to return (default 65536, max 524288). Content exceeding this is truncated.
    """
    if settings.siyuan_notebook is None:
        data = await sy.call("/api/export/exportMdContent", id=id)
        content = data.get("content", "") if data else ""
    else:  # the export renders embeds and refs from other notebooks; the source does not
        data = await sy.call("/api/block/getBlockKramdown", id=id)
        content = _IAL_RE.sub("", (data or {}).get("kramdown") or "")
        content = re.sub(r"\n\s*\n+", "\n\n", content).strip()
    if len(content) > max_length:
        content = content[:max_length] + f"\n\n[... truncated at {max_length} chars]"
    return content


async def search(
    query: str,
    limit: Annotated[int, Field(ge=1, le=100)] = 20,
    notebook: str = "",
    path: str = "",
    updated_since: date | None = None,
) -> list[SearchHit]:
    """[notes] Quick full-text search across all SiYuan content (no surrounding context).

    Disambiguation: For notes/documents → siyuan. For blog/writing content → writings.

    ``content`` is the excerpt around the match (marked with <mark>), ``updated``
    is YYYYMMDDHHMMSS. For richer results with surrounding blocks, use
    search_with_context instead.

    Args:
        query: Search query string.
        limit: Maximum number of results (default 20, max 100).
        notebook: Optional notebook ID to search in. Empty = all notebooks.
        path: Optional document hpath, e.g. ``/Projects/Foo``: searches that
            document and everything below it.
        updated_since: Optional date (YYYY-MM-DD): only blocks changed on or
            after that day, newest first.
    """
    options: dict[str, Any] = {}
    # The kernel ignores a malformed notebook and would search everywhere.
    if notebook and not _NOTEBOOK_ID_RE.fullmatch(notebook):
        raise ToolError(f"{notebook!r} is not a notebook ID; list_notebooks returns them.")
    if hpath := _hpath(path):
        stmt = f"SELECT box, path FROM blocks WHERE type = 'd' AND hpath = '{hpath}'"
        if notebook:
            stmt += f" AND box = '{notebook}'"
        docs = await sy.call("/api/query/sql", stmt=f"{stmt} LIMIT {_MAX_SQL_ROWS}")
        if not docs:
            raise ToolError("No document at this path.")
        # Without ".sy" the kernel matches the document and the folder of its subdocuments.
        options["paths"] = [d["box"] + d["path"].removesuffix(".sy") for d in docs]
    elif notebook:
        options["paths"] = [notebook]
    if updated_since:
        options["orderBy"] = 4  # updated, newest first, so the limit cuts off the oldest
    data = await sy.call(
        "/api/search/fullTextSearchBlock",
        query=query,
        method=0,
        types={"document": True, "heading": True, "paragraph": True, "list": True, "listItem": True},
        page=1,
        pageSize=limit,
        **options,
    )
    blocks = data.get("blocks", []) if data else []
    if updated_since:
        blocks = [b for b in blocks if b.get("updated", "") >= f"{updated_since:%Y%m%d}"]
    return [
        SearchHit(
            id=b.get("id", ""),
            content=b.get("content", ""),
            root_id=b.get("rootID", ""),
            box=b.get("box", ""),
            hpath=b.get("hPath", ""),
            updated=b.get("updated", ""),
        )
        for b in blocks
    ]


_BLOCK_FIELDS = ("id", "type", "content", "parent_id", "root_id", "box", "hpath", "updated")
# Kramdown inline attribute lists, e.g. {: id="2026..." updated="2026..."}
_IAL_RE = re.compile(r'\{: (?:[\w-]+="[^"]*"\s*)+\}')


async def get_block(id: str) -> BlockInfo:
    """[notes] Get a single block's content and metadata by ID.

    Returns id, type, content (plain text), markdown, parent_id, root_id, box,
    hpath and updated. Content comes from the kernel, so it is current even
    when the SQL index lags. For custom attributes (memo, alias, bookmark,
    etc.), use get_block_attrs instead.

    Args:
        id: The block ID to retrieve.
    """
    from mcp_siyuan.client import SiYuanError

    if any(c in id for c in ("'", '"', ";", "\n")):
        raise ToolError(f"Block {id} not found")
    rows = await sy.call(
        "/api/query/sql",
        stmt=f"SELECT {', '.join(_BLOCK_FIELDS)}, markdown FROM blocks "
        f"WHERE id = '{id}' LIMIT 1",
    )
    row = rows[0] if isinstance(rows, list) and rows else {}
    try:
        kd = await sy.call("/api/block/getBlockKramdown", id=id)
    except SiYuanError:
        kd = None
    markdown = _IAL_RE.sub("", (kd or {}).get("kramdown") or "").strip()
    if not row and not markdown:
        raise ToolError(f"Block {id} not found")

    fields: dict[str, Any] = {k: row.get(k) or "" for k in _BLOCK_FIELDS}
    if not row:
        # Not indexed yet: take what the kernel knows. parent/type stay empty.
        try:
            info = await sy.call("/api/block/getBlockInfo", id=id) or {}
        except SiYuanError:
            info = {}
        fields.update(id=id, root_id=info.get("rootID", ""), box=info.get("box", ""))
    fields["markdown"] = markdown or row.get("markdown") or ""
    fields["content"] = fields["content"] or fields["markdown"]
    return BlockInfo(**fields)


async def get_block_attrs(id: str) -> dict[str, str]:
    """[notes] Get all attributes (system and custom) for a block.

    Returns system and custom attributes. For block content and markdown,
    use get_block instead.

    Args:
        id: The block ID to retrieve attributes for.
    """
    data = await sy.call("/api/attr/getBlockAttrs", id=id)
    return data if isinstance(data, dict) else {}
