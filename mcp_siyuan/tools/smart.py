"""High-level, LLM-ergonomic tools for SiYuan."""

from __future__ import annotations

import logging
from typing import Annotated, Any

import anyio
from fastmcp.exceptions import ToolError
from pydantic import Field

from mcp_siyuan.client import SiYuanError, sy
from mcp_siyuan.models import (
    Backlink,
    BlockChildren,
    CaptureTaskResult,
    ContextSearchHit,
    DocExistsResult,
    DocSummary,
    HealthDoc,
    ListedDoc,
    OutlineHeading,
    RecentDoc,
    TagCount,
    TaggedBlock,
    TaskItem,
)
from mcp_siyuan.tools.read import _hpath, _sanitize, get_block
from mcp_siyuan.tools.write import _op_id

logger = logging.getLogger(__name__)

async def get_recent_docs(
    limit: Annotated[int, Field(ge=1, le=50)] = 10,
    notebook: str = "",
) -> list[RecentDoc]:
    """[notes] Get recently modified documents, newest first.

    Great for understanding what the user has been working on lately.

    Args:
        limit: Max number of documents to return (default 10, max 50).
        notebook: Optional notebook ID to filter by. Empty = all notebooks.
    """
    where = "WHERE type = 'd'"
    if notebook:
        where += f" AND box = '{_sanitize(notebook)}'"
    stmt = f"SELECT id, content AS title, box, hpath, updated FROM blocks {where} ORDER BY updated DESC LIMIT {limit}"
    data = await sy.call("/api/query/sql", stmt=stmt)
    rows = data if isinstance(data, list) else []
    return [RecentDoc(**row) for row in rows]


async def list_documents(
    title_contains: str = "",
    notebook: str = "",
    limit: Annotated[int, Field(ge=1, le=200)] = 50,
    path: str = "",
) -> list[ListedDoc]:
    """[notes] List documents, optionally filtered by path or a substring of the title.

    A typed alternative to a raw ``sql_query`` for the common "find documents
    by title" need. Crucially, the ``name`` column on the blocks table is almost
    always empty for documents — a document's human-readable title lives in the
    ``content`` column — so a hand-written SQL SELECT of ``name`` returns blanks
    (CDI-1093). This helper projects the title into BOTH ``title`` and ``name``
    so callers always get a populated label without a follow-up lookup.

    Args:
        title_contains: Case-sensitive substring to match against the document
            title. Empty = list all documents (newest first).
        notebook: Optional notebook ID to scope the listing. Empty = all notebooks.
        limit: Max documents to return (default 50, max 200).
        path: Optional document hpath, e.g. ``/Projects/Foo``: lists that
            document and everything below it. Empty = everywhere.
    """
    where = "WHERE type = 'd'"
    if notebook:
        where += f" AND box = '{_sanitize(notebook)}'"
    if hpath := _hpath(path):
        # substr, not LIKE: a "_" or "%" in a title is a wildcard there.
        where += f" AND substr(hpath || '/', 1, {len(hpath) + 1}) = '{hpath}/'"
    if title_contains:
        where += f" AND content LIKE '%{_sanitize(title_contains)}%'"
    stmt = (
        f"SELECT id, content AS title, box, hpath, updated "
        f"FROM blocks {where} ORDER BY updated DESC LIMIT {limit}"
    )
    data = await sy.call("/api/query/sql", stmt=stmt)
    rows = data if isinstance(data, list) else []
    docs: list[ListedDoc] = []
    for row in rows:
        title = row.get("title", "") or ""
        # Populate `name` with the title so it's never blank (the raw `name`
        # column would be), while keeping every other projected key intact.
        docs.append(ListedDoc(name=title, **row))
    return docs


async def find_tasks(
    notebook: str = "",
    checked: bool = False,
    days: Annotated[int, Field(ge=1, le=365)] = 7,
    limit: Annotated[int, Field(ge=1, le=100)] = 50,
) -> list[TaskItem]:
    """[notes] Find task/TODO items across SiYuan notes.

    Searches for task list items (checkbox blocks). Perfect for extracting
    TODOs from daily notes for export to task managers.

    Returns each task with its parent document title (doc_title) so you
    don't need a follow-up call to identify which note it belongs to.

    Args:
        notebook: Optional notebook ID to scope the search. Empty = all notebooks.
        checked: If True, return completed tasks. If False (default), return open/unchecked tasks.
        days: Look back this many days (default 7).
        limit: Max results (default 50, max 100).
    """
    subtype_filter = "'t'" if not checked else "'d'"
    where = f"WHERE b.type = 'i' AND b.subtype = {subtype_filter}"
    if notebook:
        where += f" AND b.box = '{_sanitize(notebook)}'"
    where += f" AND b.updated >= strftime('%Y%m%d%H%M%S', datetime('now', '-{days} days'))"

    stmt = (
        f"SELECT b.id, b.content, b.box, b.hpath, b.root_id, b.updated, "
        f"d.content AS doc_title "
        f"FROM blocks b "
        f"LEFT JOIN blocks d ON d.id = b.root_id AND d.type = 'd' "
        f"{where} ORDER BY b.updated DESC LIMIT {limit}"
    )
    data = await sy.call("/api/query/sql", stmt=stmt)
    rows = data if isinstance(data, list) else []
    return [TaskItem(**row) for row in rows]


async def get_backlinks(id: str) -> list[Backlink]:
    """[notes] Get all blocks that reference (link to) a given block or document.

    Essential for understanding how content is connected in the knowledge graph.
    Returns each backlink with its document title (doc_title) for context.

    Args:
        id: The block or document ID to find references to.
    """
    safe_id = _sanitize(id)
    stmt = (
        f"SELECT DISTINCT b.id, b.content, b.type, b.hpath, b.box, b.updated, "
        f"d.content AS doc_title "
        f"FROM refs r JOIN blocks b ON b.id = r.block_id "
        f"LEFT JOIN blocks d ON d.id = b.root_id "
        f"WHERE r.def_block_id = '{safe_id}' OR r.def_block_root_id = '{safe_id}' "
        f"ORDER BY b.updated DESC LIMIT 200"
    )
    data = await sy.call("/api/query/sql", stmt=stmt)
    return [
        Backlink(**{k: r.get(k) or "" for k in ("id", "content", "type", "hpath", "box", "doc_title")})
        for r in (data if isinstance(data, list) else [])
    ]


async def get_tags() -> list[TagCount]:
    """[notes] List all tags used across the workspace with their usage count.

    Useful for discovering how content is organized and finding tag-based entry points.
    """
    stmt = (
        f"SELECT content AS tag, COUNT(*) AS count FROM spans "
        f"WHERE type IN ({_TAG_TYPES_SQL}) GROUP BY content ORDER BY count DESC, tag LIMIT 1000"
    )
    data = await sy.call("/api/query/sql", stmt=stmt)
    return [TagCount(**row) for row in (data if isinstance(data, list) else [])]


# Span types SiYuan uses for an inline tag. Legacy content uses the bare
# 'tag'; spans written through the kernel API (our own create_document /
# update_block, and recent SiYuan builds) carry the compound textmark form,
# e.g. 'textmark tag' or 'textmark em tag' when the tag also has emphasis.
# CDI-1228: matching only the legacy 'tag' made search_by_tag blind to every
# tag this MCP creates. We enumerate the known variants explicitly rather than
# a blind LIKE '%tag%' so we never catch an unrelated future span type whose
# name merely contains "tag".
_TAG_SPAN_TYPES = ("tag", "textmark tag", "textmark em tag")
_TAG_TYPES_SQL = ", ".join(f"'{t}'" for t in _TAG_SPAN_TYPES)


async def search_by_tag(tag: str) -> list[TaggedBlock]:
    """[notes] Find all blocks with a specific tag.

    Matches inline tags regardless of how they were authored — both the legacy
    ``type='tag'`` spans and the compound ``'textmark tag'`` / ``'textmark em
    tag'`` spans the kernel API writes (CDI-1228). The tag name is matched
    exactly on the span ``content`` (no substring leakage), so searching
    'decision' will not also return 'decisions'.

    Args:
        tag: The tag to search for (without #). e.g. 'porsche', 'wishlist'.
    """
    safe_tag = _sanitize(tag)
    stmt = (
        f"SELECT blocks.id, blocks.content, blocks.type, blocks.box, "
        f"blocks.hpath, blocks.updated "
        f"FROM spans INNER JOIN blocks ON spans.block_id = blocks.id "
        f"WHERE spans.type IN ({_TAG_TYPES_SQL}) AND spans.content = '{safe_tag}' "
        f"ORDER BY blocks.updated DESC LIMIT 50"
    )
    data = await sy.call("/api/query/sql", stmt=stmt)
    rows = data if isinstance(data, list) else []
    return [TaggedBlock(**row) for row in rows]


# Only these hold child blocks in the kernel tree. A heading is a leaf here:
# getChildBlocks on a heading returns its section, which is already listed
# as the heading's siblings.
_CONTAINER_TYPES = {"d", "l", "i", "b", "s"}


async def _child_blocks(id: str) -> list[dict[str, Any]]:
    """Direct child blocks in document order, from the kernel.

    The SQL index cannot answer this: it lags, its ``parent_id`` hangs blocks
    under their heading and its ``sort`` is a block-type weight.
    """
    raw = await sy.call("/api/block/getChildBlocks", id=id)
    return [
        {
            "id": k.get("id", ""),
            "type": k.get("type", ""),
            "subtype": k.get("subType", ""),
            "content": k.get("content") or k.get("markdown") or "",
        }
        for k in (raw if isinstance(raw, list) else [])
    ]


async def get_block_children(
    id: str,
    depth: Annotated[int, Field(ge=1, le=5)] = 2,
) -> BlockChildren:
    """[notes] Get a block and its child blocks as a tree, in document order.

    Useful for understanding document outline or navigating into a section.
    Children come from the kernel (current even when the search index lags);
    each node has id, type, subtype, content, parent_id, sort (its position
    among its siblings) and children. Headings are listed as siblings of the
    blocks below them, as in the document, so they have no children — except
    when the heading itself is ``id``: then its section is returned.

    Args:
        id: The block or document ID to get children for.
        depth: How many levels deep to traverse (default 2, max 5).
    """
    root = await get_block(_sanitize(id))

    async def _kids(parent: dict[str, Any], level: int) -> None:
        parent["children"] = [
            {**k, "parent_id": parent["id"], "sort": i, "children": []}
            for i, k in enumerate(await _child_blocks(parent["id"]))
        ]
        if level < depth:
            async with anyio.create_task_group() as tg:
                for child in parent["children"]:
                    if child["type"] in _CONTAINER_TYPES:
                        tg.start_soon(_kids, child, level + 1)

    tree: dict[str, Any] = {"id": id}
    await _kids(tree, 1)
    return BlockChildren(
        id=id, content=root.content, type=root.type, children=tree["children"]
    )


async def search_with_context(
    query: str,
    context_blocks: Annotated[int, Field(ge=0, le=10)] = 2,
    limit: Annotated[int, Field(ge=1, le=50)] = 10,
) -> list[ContextSearchHit]:
    """[notes] Search SiYuan and return results with surrounding context blocks.

    Unlike basic search, this returns the blocks before and after each match,
    in document order, giving the LLM enough context to understand what was
    found. When the page itself matches (by title), the context is its first
    blocks.

    Args:
        query: Search query string.
        context_blocks: Number of sibling blocks to include before and after each match (default 2).
        limit: Max search results (default 10, max 50).
    """
    data = await sy.call(
        "/api/search/fullTextSearchBlock",
        query=query,
        method=0,
        types={"document": True, "heading": True, "paragraph": True, "list": True, "listItem": True},
        page=1,
        pageSize=limit,
    )
    blocks = data.get("blocks", []) if data else []

    cache: dict[str, list[dict[str, Any]]] = {}  # several hits often share a page

    async def _siblings(parent: str) -> list[dict[str, Any]]:
        if parent not in cache:
            try:
                cache[parent] = await _child_blocks(parent)
            except (SiYuanError, ValueError):  # the index can still list a deleted page
                cache[parent] = []
        return cache[parent]

    results: list[ContextSearchHit] = []
    for b in blocks:
        block_id = b.get("id", "")
        root_id = b.get("rootID", "")
        context: list[dict[str, Any]] = []

        if context_blocks > 0 and block_id:
            siblings = await _siblings(root_id)
            if block_id == root_id:
                context = siblings[:context_blocks]
            else:
                if all(s["id"] != block_id for s in siblings):
                    # Not at the top level of the page: inside a list, a quote, ...
                    siblings = await _siblings(b.get("parentID", ""))
                idx = next((i for i, s in enumerate(siblings) if s["id"] == block_id), -1)
                if idx >= 0:
                    context = siblings[max(0, idx - context_blocks) : idx + context_blocks + 1]

        results.append(ContextSearchHit(
            id=block_id,
            content=b.get("content", ""),
            type=b.get("type", ""),
            hpath=b.get("hPath", ""),
            box=b.get("box", ""),
            root_id=root_id,
            context=context,
        ))

    return results


async def capture_task(
    text: str,
    notebook: str = "",
) -> CaptureTaskResult:
    """[notes] Append a new task checkbox to today's daily note.

    This is a high-level convenience tool that combines listing notebooks,
    creating/opening the daily note, and appending a task — all in one call.

    Args:
        text: The task text (without checkbox markup — it will be added automatically).
        notebook: Optional notebook ID. If empty, uses the first open notebook.

    Returns:
        The daily note document ID and the appended block info.
    """
    # Resolve notebook if not provided
    if not notebook:
        nb_data = await sy.call("/api/notebook/lsNotebooks")
        notebooks = nb_data.get("notebooks", []) if nb_data else []
        open_nbs = [nb for nb in notebooks if not nb.get("closed", False)]
        if not open_nbs:
            raise ToolError("No open notebooks found")
        notebook = open_nbs[0]["id"]

    # Create or open today's daily note
    daily_id = await sy.call("/api/filetree/createDailyNote", notebook=notebook)
    if not daily_id:
        raise ToolError("Failed to create daily note")
    doc_id = daily_id if isinstance(daily_id, str) else str(daily_id)

    # Append the task
    task_md = f"* [ ] {text}"
    result = await sy.call(
        "/api/block/appendBlock",
        data=task_md,
        dataType="markdown",
        parentID=doc_id,
    )

    return CaptureTaskResult(
        ok=True,
        daily_note_id=doc_id,
        notebook=notebook,
        task=text,
        id=_op_id(result),
    )


async def doc_exists(notebook: str, path: str) -> DocExistsResult:
    """[notes] Check if a document exists at ``notebook`` + ``hpath``.

    Lightweight existence check that does not error on miss. Saves a follow-up
    call by returning the matching ``block_id`` when found.

    Path matching uses SiYuan's canonical ``hpath`` format — the human-readable
    path without the ``.sy`` extension, e.g. ``/Projects/Foo`` (leading slash,
    no trailing slash). A path passed without a leading slash is treated as
    ``/<path>`` for convenience.

    Args:
        notebook: Notebook ID (the ``box`` column on the ``blocks`` table).
        path: Document hpath inside the notebook.

    Returns:
        ``{"exists": bool, "block_id": str | None, "hpath": str}``.
    """
    safe_nb = _sanitize(notebook)
    hpath = path if path.startswith("/") else f"/{path}"
    safe_hpath = _sanitize(hpath)
    stmt = (
        f"SELECT id FROM blocks "
        f"WHERE type = 'd' AND box = '{safe_nb}' AND hpath = '{safe_hpath}' "
        f"LIMIT 1"
    )
    data = await sy.call("/api/query/sql", stmt=stmt)
    rows = data if isinstance(data, list) else []
    if rows:
        return DocExistsResult(exists=True, block_id=rows[0].get("id"), hpath=hpath)
    return DocExistsResult(exists=False, block_id=None, hpath=hpath)


async def get_document_outline(
    id: str,
    limit: Annotated[int, Field(ge=1, le=200)] = 100,
) -> list[OutlineHeading]:
    """[notes] Get the heading outline of a document.

    Returns only heading blocks in document order (``sort`` is the position)
    — useful for understanding document structure without fetching the full
    content or making N+1 queries.

    Args:
        id: The document block ID.
        limit: Max headings to return (default 100, max 200).
    """
    safe_id = _sanitize(id)
    # blocks.sort is a block-type weight (every heading is 5), not document
    # order. The kernel's child list is the document order, and it is current
    # even when the SQL index lags.
    kids = await sy.call("/api/block/getChildBlocks", id=safe_id)
    ordered: list[dict[str, Any]] = [
        {"id": k.get("id", ""), "content": k.get("content", ""), "level": k.get("subType", "")}
        for k in (kids if isinstance(kids, list) else [])
        if k.get("type") == "h"
    ]
    # ponytail: headings nested inside containers (blockquote, superblock) are
    # not direct children; they come from the index and go last. Walk
    # container children if their position ever matters.
    seen = {h["id"] for h in ordered}
    stmt = (
        f"SELECT id, content, subtype AS level "
        f"FROM blocks WHERE root_id = '{safe_id}' AND type = 'h' LIMIT 200"
    )
    data = await sy.call("/api/query/sql", stmt=stmt)
    ordered += [r for r in (data if isinstance(data, list) else []) if r.get("id") not in seen]
    return [
        OutlineHeading(**{**h, "sort": i}) for i, h in enumerate(ordered[:limit])
    ]


# Substrings SiYuan appends to a doc's path/hpath when a sync produces a
# conflicting copy. Matching is case-insensitive and substring-based.
_CONFLICT_MARKERS = ("conflict", "冲突")


def _is_conflict(*values: str) -> bool:
    blob = " ".join(v.lower() for v in values if v)
    return any(marker in blob for marker in _CONFLICT_MARKERS)


async def list_conflicts(
    notebook: str = "",
    limit: Annotated[int, Field(ge=1, le=200)] = 50,
) -> list[HealthDoc]:
    """[notes] List documents that carry a sync-conflict suffix or a malformed hpath.

    A workspace-hygiene helper (CDI-1093). Flags documents whose ``path``/``hpath``
    contains a sync-conflict marker (SiYuan writes these when two devices edit the
    same doc), or whose ``hpath`` is empty / not a leading-slash path (malformed).

    Args:
        notebook: Optional notebook ID to scope the scan. Empty = all notebooks.
        limit: Max documents to return (default 50, max 200). All documents are checked.
    """
    # Same rules as the loop below; here so that LIMIT counts flagged documents.
    markers = " OR ".join(f"lower(hpath || ' ' || path) LIKE '%{m}%'" for m in _CONFLICT_MARKERS)
    where = f"WHERE type = 'd' AND ({markers} OR COALESCE(hpath, '') NOT LIKE '/%')"
    if notebook:
        where += f" AND box = '{_sanitize(notebook)}'"
    stmt = (
        f"SELECT id, content AS title, box, hpath, path "
        f"FROM blocks {where} ORDER BY updated DESC LIMIT {limit}"
    )
    data = await sy.call("/api/query/sql", stmt=stmt)
    rows = data if isinstance(data, list) else []
    flagged: list[HealthDoc] = []
    for row in rows:
        hpath = row.get("hpath") or ""
        path = row.get("path") or ""
        if _is_conflict(hpath, path):
            reason = "sync_conflict"
        elif not hpath or not hpath.startswith("/"):
            reason = "malformed_hpath"
        else:
            continue
        flagged.append(
            HealthDoc(
                id=row.get("id", ""),
                title=row.get("title", ""),
                box=row.get("box", ""),
                hpath=hpath,
                path=path,
                reason=reason,
            )
        )
    return flagged


async def list_orphans(
    notebook: str = "",
    limit: Annotated[int, Field(ge=1, le=200)] = 50,
) -> list[HealthDoc]:
    """[notes] List documents whose parent document no longer exists (orphans).

    A workspace-hygiene helper (CDI-1093). A document is an orphan when its
    file sits under a parent document that does not exist — typically the
    residue of a partial move or delete. Top-level documents are never orphans.

    Args:
        notebook: Optional notebook ID to scope the scan. Empty = all notebooks.
        limit: Max documents to return (default 50, max 200). All documents are checked.
    """
    where = "WHERE type = 'd'"
    if notebook:
        where += f" AND box = '{_sanitize(notebook)}'"
    # path is /<parent id>/<id>.sy, and an id is 22 characters: longer than
    # 26 means nested, and the parent's id starts 48 characters from the end.
    stmt = (
        f"SELECT id, content AS title, box, hpath, path FROM blocks {where} "
        f"AND length(path) > 26 "
        f"AND substr(path, -48, 22) NOT IN (SELECT id FROM blocks WHERE type = 'd') "
        f"ORDER BY updated DESC LIMIT {limit}"
    )
    data = await sy.call("/api/query/sql", stmt=stmt)
    return [HealthDoc(**row, reason="orphan") for row in (data if isinstance(data, list) else [])]


async def get_doc_summary(
    id: str,
    first_n_blocks: Annotated[int, Field(ge=1, le=50)] = 5,
    preview_chars: Annotated[int, Field(ge=0, le=4000)] = 500,
) -> DocSummary:
    """[notes] One-call overview of a document: title, location, size, and a preview.

    Returns the document's title and ``hpath``, its number of top-level blocks,
    a short content preview, and the first N of those blocks in document order
    (CDI-1093) — enough to orient on a document without fetching its full
    markdown.

    Args:
        id: The document block ID.
        first_n_blocks: How many top-level child blocks to include (default 5, max 50).
        preview_chars: Max characters of content preview (default 500, max 4000).
    """
    safe_id = _sanitize(id)

    # Document header (title, hpath, box).
    doc_rows = await sy.call(
        "/api/query/sql",
        stmt=(
            f"SELECT id, content AS title, hpath, box FROM blocks "
            f"WHERE id = '{safe_id}' AND type = 'd' LIMIT 1"
        ),
    )
    doc = doc_rows[0] if isinstance(doc_rows, list) and doc_rows else None
    if not doc:
        raise ToolError(f"Document {id} not found")

    kids = await _child_blocks(safe_id)
    first_blocks = [{**k, "sort": i} for i, k in enumerate(kids[:first_n_blocks])]

    preview = ""
    if preview_chars:
        preview = "\n".join(
            b.get("content", "") for b in first_blocks if b.get("content")
        )[:preview_chars]

    return DocSummary(
        id=doc.get("id", id),
        title=doc.get("title", ""),
        hpath=doc.get("hpath", ""),
        box=doc.get("box", ""),
        child_count=len(kids),
        content_preview=preview,
        first_blocks=first_blocks,
    )
