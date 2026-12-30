"""Tests for high-level smart tools."""

import sqlite3
from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture
def mock_sy():
    # get_block_children reuses read.get_block, so both modules share the mock.
    with patch("mcp_siyuan.tools.smart.sy") as mock, patch("mcp_siyuan.tools.read.sy", mock):
        mock.call = AsyncMock()
        yield mock


@pytest.mark.asyncio
async def test_get_recent_docs(mock_sy):
    """get_recent_docs returns recent documents."""
    from mcp_siyuan.tools.smart import get_recent_docs

    mock_sy.call.return_value = [
        {"id": "d1", "title": "Meeting Notes", "box": "nb1", "hpath": "/notes", "updated": "20260320"},
        {"id": "d2", "title": "TODO List", "box": "nb1", "hpath": "/tasks", "updated": "20260319"},
    ]
    result = await get_recent_docs(limit=5)
    assert len(result) == 2
    assert result[0].title == "Meeting Notes"


@pytest.mark.asyncio
async def test_get_recent_docs_filtered_by_notebook(mock_sy):
    """get_recent_docs filters by notebook when provided."""
    from mcp_siyuan.tools.smart import get_recent_docs

    mock_sy.call.return_value = []
    await get_recent_docs(notebook="nb1")
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    assert "nb1" in stmt


@pytest.mark.asyncio
async def test_list_documents_populates_name(mock_sy):
    """list_documents projects the title into both title and name (CDI-1093)."""
    from mcp_siyuan.tools.smart import list_documents

    mock_sy.call.return_value = [
        {"id": "d1", "title": "Quarterly Review", "box": "nb1", "hpath": "/q", "updated": "20260601"},
    ]
    result = await list_documents()
    assert len(result) == 1
    assert result[0].title == "Quarterly Review"
    # name is never blank — it mirrors the title (raw SQL name column would be empty).
    assert result[0].name == "Quarterly Review"
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    assert "type = 'd'" in stmt


@pytest.mark.asyncio
async def test_list_documents_filters_by_title_and_notebook(mock_sy):
    """list_documents builds a title LIKE + notebook filter."""
    from mcp_siyuan.tools.smart import list_documents

    mock_sy.call.return_value = []
    await list_documents(title_contains="Review", notebook="nb1")
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    assert "content LIKE '%Review%'" in stmt
    assert "box = 'nb1'" in stmt


@pytest.mark.asyncio
async def test_list_documents_rejects_injection(mock_sy):
    """list_documents sanitizes the title filter (CDI-1093)."""
    from mcp_siyuan.tools.smart import list_documents

    with pytest.raises(ValueError, match="Unsafe characters"):
        await list_documents(title_contains="'; DROP TABLE blocks; --")
    mock_sy.call.assert_not_called()


@pytest.mark.asyncio
async def test_find_tasks_open(mock_sy):
    """find_tasks returns open tasks with doc_title."""
    from mcp_siyuan.tools.smart import find_tasks

    mock_sy.call.return_value = [
        {"id": "t1", "content": "Buy groceries", "box": "nb1", "hpath": "/daily/2026-03-20", "root_id": "r1", "updated": "20260320", "doc_title": "Daily Note"},
    ]
    result = await find_tasks()
    assert len(result) == 1
    assert result[0].content == "Buy groceries"
    assert result[0].doc_title == "Daily Note"
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    assert "'t'" in stmt  # unchecked subtype
    assert "doc_title" in stmt  # JOIN for doc title


@pytest.mark.asyncio
async def test_find_tasks_checked(mock_sy):
    """find_tasks can return completed tasks."""
    from mcp_siyuan.tools.smart import find_tasks

    mock_sy.call.return_value = []
    await find_tasks(checked=True)
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    assert "'d'" in stmt  # checked subtype


@pytest.mark.asyncio
async def test_find_tasks_scoped_to_notebook(mock_sy):
    """find_tasks filters by notebook."""
    from mcp_siyuan.tools.smart import find_tasks

    mock_sy.call.return_value = []
    await find_tasks(notebook="nb1")
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    assert "nb1" in stmt


@pytest.mark.asyncio
async def test_get_backlinks(mock_sy):
    """get_backlinks reads the refs table; kernel 3.9 answers /api/ref/getBacklink with nothing."""
    from mcp_siyuan.tools.smart import get_backlinks

    mock_sy.call.return_value = [
        {"id": "b1", "content": "see this", "type": "p", "hpath": "/A", "box": "nb", "doc_title": "A"},
        {"id": "b2", "content": "and this", "type": "p", "hpath": "/B", "box": "nb", "doc_title": None},
    ]
    result = await get_backlinks(id="doc1")
    assert [(r.id, r.doc_title) for r in result] == [("b1", "A"), ("b2", "")]
    assert "FROM refs" in mock_sy.call.call_args.kwargs["stmt"]


@pytest.mark.asyncio
async def test_get_backlinks_empty(mock_sy):
    """get_backlinks returns empty list when no refs."""
    from mcp_siyuan.tools.smart import get_backlinks

    mock_sy.call.return_value = []
    assert await get_backlinks(id="orphan") == []


@pytest.mark.asyncio
async def test_get_tags(mock_sy):
    """get_tags counts tag spans; nested tags keep their full path."""
    from mcp_siyuan.tools.smart import get_tags

    mock_sy.call.return_value = [{"tag": "work/cdit", "count": 3}, {"tag": "home", "count": 1}]
    result = await get_tags()
    assert [(t.tag, t.count) for t in result] == [("work/cdit", 3), ("home", 1)]


@pytest.mark.asyncio
async def test_get_tags_empty(mock_sy):
    """get_tags returns empty list when no tags."""
    from mcp_siyuan.tools.smart import get_tags

    mock_sy.call.return_value = {"tags": []}
    result = await get_tags()
    assert result == []


@pytest.mark.asyncio
async def test_search_by_tag(mock_sy):
    """search_by_tag finds blocks with the given tag."""
    from mcp_siyuan.tools.smart import search_by_tag

    mock_sy.call.return_value = [
        {"id": "b1", "content": "911 GT3 RS", "type": "p", "box": "nb1", "hpath": "/cars", "updated": "20260320"},
    ]
    result = await search_by_tag(tag="porsche")
    assert len(result) == 1
    assert result[0].content == "911 GT3 RS"
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    assert "porsche" in stmt


@pytest.mark.asyncio
async def test_search_by_tag_matches_textmark_variants(mock_sy):
    """search_by_tag covers API-created textmark tag spans, not just legacy 'tag' (CDI-1228)."""
    from mcp_siyuan.tools.smart import search_by_tag

    mock_sy.call.return_value = []
    await search_by_tag(tag="decision")
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    # Predicate must cover all known tag span types, not only the legacy bare 'tag'.
    assert "spans.type IN ('tag', 'textmark tag', 'textmark em tag')" in stmt
    # No blind LIKE '%tag%' on the span type.
    assert "spans.type = 'tag'" not in stmt


@pytest.mark.asyncio
async def test_search_by_tag_exact_name_match(mock_sy):
    """search_by_tag anchors the tag name exactly on span content — no substring leak (CDI-1228)."""
    from mcp_siyuan.tools.smart import search_by_tag

    mock_sy.call.return_value = []
    await search_by_tag(tag="decision")
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    # Exact equality on content, not a substring LIKE that would also match 'decisions'.
    assert "spans.content = 'decision'" in stmt
    assert "LIKE" not in stmt.upper()


@pytest.mark.asyncio
async def test_search_by_tag_rejects_injection(mock_sy):
    """search_by_tag rejects SQL injection attempts."""
    from mcp_siyuan.tools.smart import search_by_tag

    with pytest.raises(ValueError, match="Unsafe characters"):
        await search_by_tag(tag="'; DROP TABLE blocks; --")
    mock_sy.call.assert_not_called()


def _search_kernel(mock_sy, hits, children):
    """Fake kernel for search_with_context. Returns the ids getChildBlocks was asked for."""
    asked: list[str] = []

    async def mock_call(endpoint, **kwargs):
        if endpoint == "/api/search/fullTextSearchBlock":
            return {"blocks": hits}
        assert endpoint == "/api/block/getChildBlocks", endpoint  # never the SQL index
        asked.append(kwargs["id"])
        found = children[kwargs["id"]]
        if isinstance(found, Exception):
            raise found
        return found

    mock_sy.call = mock_call
    return asked


@pytest.mark.asyncio
async def test_search_with_context_neighbours_in_document_order(mock_sy):
    """The index hangs p2 under its heading and sorts by type; the reader sees p1, h, p2, l."""
    from mcp_siyuan.tools.smart import search_with_context

    page = [
        {"id": "p1", "type": "p", "content": "Before the heading"},
        {"id": "h", "type": "h", "subType": "h2", "content": "German cars"},
        {"id": "p2", "type": "p", "content": "Porsche 911"},
        {"id": "l", "type": "l", "content": "", "markdown": "- fast"},
        {"id": "p3", "type": "p", "content": "Far away"},
    ]
    hits = [
        {"id": "p2", "content": "Porsche 911", "rootID": "doc", "parentID": "h"},
        {"id": "p1", "content": "Before the heading", "rootID": "doc", "parentID": "doc"},
    ]
    asked = _search_kernel(mock_sy, hits, {"doc": page})
    first, second = await search_with_context(query="Porsche", context_blocks=1)
    assert [c["id"] for c in first.context] == ["h", "p2", "l"]
    assert first.context[2]["content"] == "- fast"
    assert [c["id"] for c in second.context] == ["p1", "h"]
    assert asked == ["doc"]  # one kernel read per page, not one per hit


@pytest.mark.asyncio
async def test_search_with_context_nested_page_and_deleted_hits(mock_sy):
    """A list item gets its neighbours in the list, a page its first blocks, a deleted page nothing."""
    from mcp_siyuan.client import SiYuanError
    from mcp_siyuan.tools.smart import search_with_context

    children = {
        "doc": [{"id": "p1", "type": "p"}, {"id": "l", "type": "l"}, {"id": "p2", "type": "p"}],
        "l": [{"id": "i1", "type": "i"}, {"id": "i2", "type": "i"}],
        "gone": SiYuanError("not found", code=-1),
    }
    hits = [
        {"id": "i2", "rootID": "doc", "parentID": "l"},
        {"id": "doc", "rootID": "doc", "parentID": ""},
        {"id": "x", "rootID": "gone", "parentID": "gone"},
    ]
    _search_kernel(mock_sy, hits, children)
    item, page, deleted = await search_with_context(query="x", context_blocks=2)
    assert [c["id"] for c in item.context] == ["i1", "i2"]
    assert [c["id"] for c in page.context] == ["p1", "l"]
    assert deleted.context == []


@pytest.mark.asyncio
async def test_search_with_context_no_context(mock_sy):
    """search_with_context works with context_blocks=0."""
    from mcp_siyuan.tools.smart import search_with_context

    mock_sy.call.return_value = {
        "blocks": [
            {"id": "b1", "content": "test", "type": "p", "hPath": "/", "box": "nb1", "rootID": "r1"},
        ]
    }
    result = await search_with_context(query="test", context_blocks=0)
    assert len(result) == 1
    # With context_blocks=0, no siblings are fetched; context defaults to [].
    assert result[0].context == []


@pytest.mark.asyncio
async def test_capture_task(mock_sy):
    """capture_task creates daily note and appends task."""
    from mcp_siyuan.tools.smart import capture_task

    call_count = 0
    async def mock_call(endpoint, **kwargs):
        nonlocal call_count
        call_count += 1
        if endpoint == "/api/notebook/lsNotebooks":
            return {"notebooks": [{"id": "nb1", "name": "Work", "closed": False}]}
        elif endpoint == "/api/filetree/createDailyNote":
            return "daily-id-123"
        elif endpoint == "/api/block/appendBlock":
            assert "* [ ] Buy groceries" in kwargs.get("data", "")
            return [{"doOperations": [{"action": "insert"}]}]
        return None

    mock_sy.call = mock_call
    result = await capture_task(text="Buy groceries")
    assert result.ok is True
    assert result.daily_note_id == "daily-id-123"
    assert result.task == "Buy groceries"


@pytest.mark.asyncio
async def test_capture_task_with_notebook(mock_sy):
    """capture_task skips notebook lookup when provided."""
    from mcp_siyuan.tools.smart import capture_task

    calls = []
    async def mock_call(endpoint, **kwargs):
        calls.append(endpoint)
        if endpoint == "/api/filetree/createDailyNote":
            return "daily-id-456"
        elif endpoint == "/api/block/appendBlock":
            return [{"doOperations": [{"action": "insert"}]}]
        return None

    mock_sy.call = mock_call
    result = await capture_task(text="Do stuff", notebook="nb2")
    assert result.ok is True
    assert "/api/notebook/lsNotebooks" not in calls


@pytest.mark.asyncio
async def test_get_document_outline(mock_sy):
    """Headings come back in document order, not blocks.sort order.

    Real index rows all carry sort=5 for headings, so SQL order is arbitrary;
    here the index returns them scrambled and the kernel child list is the
    truth. A heading nested in a blockquote (not a direct child) is kept.
    """
    from mcp_siyuan.tools.smart import get_document_outline

    kernel = [
        {"id": "h1", "type": "h", "subType": "h1", "content": "Introduction"},
        {"id": "p1", "type": "p", "content": "text"},
        {"id": "h2", "type": "h", "subType": "h2", "content": "Methods"},
        {"id": "h3", "type": "h", "subType": "h2", "content": "Results"},
    ]
    index = [
        {"id": "h3", "content": "Results", "level": "h2"},
        {"id": "hq", "content": "Quoted", "level": "h3"},
        {"id": "h1", "content": "Introduction", "level": "h1"},
        {"id": "h2", "content": "Methods", "level": "h2"},
    ]

    async def mock_call(endpoint, **kwargs):
        return kernel if endpoint == "/api/block/getChildBlocks" else index

    mock_sy.call = mock_call
    result = await get_document_outline(id="doc1")
    assert [h.content for h in result] == ["Introduction", "Methods", "Results", "Quoted"]
    assert [h.sort for h in result] == [0, 1, 2, 3]
    assert result[0].level == "h1"


@pytest.mark.asyncio
async def test_doc_exists_found(mock_sy):
    """doc_exists returns block_id when the doc is present."""
    from mcp_siyuan.tools.smart import doc_exists

    mock_sy.call.return_value = [{"id": "doc-abc"}]
    result = await doc_exists(notebook="nb1", path="/Projects/Foo")
    assert result.exists is True
    assert result.block_id == "doc-abc"
    assert result.hpath == "/Projects/Foo"
    assert result.error is None
    stmt = mock_sy.call.call_args.kwargs["stmt"]
    assert "box = 'nb1'" in stmt
    assert "hpath = '/Projects/Foo'" in stmt


@pytest.mark.asyncio
async def test_doc_exists_missing(mock_sy):
    """doc_exists returns exists=False when no match — no error."""
    from mcp_siyuan.tools.smart import doc_exists

    mock_sy.call.return_value = []
    result = await doc_exists(notebook="nb1", path="/missing")
    assert result.exists is False
    assert result.block_id is None
    assert result.hpath == "/missing"
    assert result.error is None


@pytest.mark.asyncio
async def test_doc_exists_normalises_path(mock_sy):
    """doc_exists prepends a leading slash if missing."""
    from mcp_siyuan.tools.smart import doc_exists

    mock_sy.call.return_value = []
    result = await doc_exists(notebook="nb1", path="Projects/Foo")
    assert result.hpath == "/Projects/Foo"


def _doc_id(n: int) -> str:
    return f"20260101000000-{n:07d}"


@pytest.fixture
def sql_sy(mock_sy):
    """Runs the tools' SQL on real SQLite. Call it with (id, hpath, path); later rows are newer."""

    def load(docs):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE blocks (id, content, type, box, hpath, path, updated)")
        db.executemany(
            "INSERT INTO blocks VALUES (?, 'T', 'd', 'nb1', ?, ?, ?)",
            [(i, hpath, path, f"{n:014d}") for n, (i, hpath, path) in enumerate(docs)],
        )

        async def mock_call(endpoint, **kwargs):
            assert endpoint == "/api/query/sql"
            return [dict(r) for r in db.execute(kwargs["stmt"])]

        mock_sy.call = mock_call

    return load


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/a_b", "a_b/"])
async def test_list_documents_under_a_path(sql_sy, path):
    """The document and everything below it; "_" is no wildcard and "/a_bc" is a neighbour."""
    from mcp_siyuan.tools.smart import list_documents

    sql_sy([(p, p, "") for p in ("/a_b", "/a_b/x", "/a_b/x/y", "/a_bc", "/axb/z", "/q/a_b")])
    result = await list_documents(path=path)
    assert {d.hpath for d in result} == {"/a_b", "/a_b/x", "/a_b/x/y"}


@pytest.mark.asyncio
async def test_list_conflicts_checks_every_document(sql_sy):
    """Conflicts and malformed paths are found behind newer clean documents (CDI-1093)."""
    from mcp_siyuan.tools.smart import list_conflicts

    sql_sy(
        [
            (_doc_id(1), "/Notes (Conflict 2026-06)", f"/{_doc_id(1)}.sy"),
            (_doc_id(2), "", f"/{_doc_id(2)}.sy"),
        ]
        + [(_doc_id(n), "/Fine", f"/{_doc_id(n)}.sy") for n in range(3, 9)]
    )
    result = await list_conflicts(limit=5)
    assert {d.id: d.reason for d in result} == {
        _doc_id(1): "sync_conflict",
        _doc_id(2): "malformed_hpath",
    }


@pytest.mark.asyncio
async def test_list_orphans_checks_every_document(sql_sy):
    """A parent outside the newest ``limit`` documents is still a parent (CDI-1093)."""
    from mcp_siyuan.tools.smart import list_orphans

    top, child, lost, gone = _doc_id(1), _doc_id(2), _doc_id(3), _doc_id(99)
    sql_sy(
        [
            (top, "/Projects", f"/{top}.sy"),
            (lost, "/Gone/Bar", f"/{gone}/{lost}.sy"),
            (child, "/Projects/Foo", f"/{top}/{child}.sy"),
            (_doc_id(4), "/Projects/Foo/A", f"/{top}/{child}/{_doc_id(4)}.sy"),
        ]
    )
    result = await list_orphans(limit=1)
    assert [(d.id, d.reason) for d in result] == [(lost, "orphan")]


@pytest.mark.asyncio
async def test_get_doc_summary(mock_sy):
    """Blocks come from the kernel: the index hangs them under their heading (CDI-1093)."""
    from mcp_siyuan.tools.smart import get_doc_summary

    async def mock_call(endpoint, **kwargs):
        if endpoint == "/api/block/getChildBlocks":
            return [
                {"id": "h1", "type": "h", "subType": "h1", "content": "Intro"},
                {"id": "p1", "type": "p", "content": "Body text"},
                {"id": "p2", "type": "p", "content": "More"},
            ]
        if "type = 'd'" in kwargs["stmt"]:
            return [{"id": "doc1", "title": "My Doc", "hpath": "/My Doc", "box": "nb1"}]
        if "COUNT(*)" in kwargs["stmt"]:
            return [{"n": 1}]
        return [{"id": "h1", "type": "h", "content": "Intro", "sort": 5}]

    mock_sy.call = mock_call
    result = await get_doc_summary(id="doc1", first_n_blocks=2)
    assert (result.title, result.hpath, result.error) == ("My Doc", "/My Doc", None)
    assert result.child_count == 3
    assert [(b["id"], b["sort"]) for b in result.first_blocks] == [("h1", 0), ("p1", 1)]
    assert result.content_preview == "Intro\nBody text"


@pytest.mark.asyncio
async def test_get_doc_summary_not_found(mock_sy):
    """get_doc_summary raises ToolError when the doc is missing (CDI-1093)."""
    from fastmcp.exceptions import ToolError

    from mcp_siyuan.tools.smart import get_doc_summary

    mock_sy.call.return_value = []
    with pytest.raises(ToolError, match="not found"):
        await get_doc_summary(id="nope")


@pytest.mark.asyncio
async def test_sanitize_rejects_sql_injection():
    """_sanitize blocks dangerous SQL characters."""
    from mcp_siyuan.tools.smart import _sanitize

    with pytest.raises(ValueError, match="Unsafe characters"):
        _sanitize("'; DROP TABLE blocks; --")

    with pytest.raises(ValueError, match="Unsafe characters"):
        _sanitize('foo"bar')

    with pytest.raises(ValueError, match="Unsafe characters"):
        _sanitize("foo /* comment */")

    # Clean values should pass through
    assert _sanitize("normal-notebook-id") == "normal-notebook-id"
    assert _sanitize("20260320152120-abc123") == "20260320152120-abc123"


@pytest.mark.asyncio
async def test_get_block_children_real_content_in_document_order(mock_sy):
    """Root carries real type/content (getBlockInfo has neither) and children
    come in document order from the kernel child list, not by ``sort`` (a
    block-type weight). Headings are leaves here: their section blocks are
    already siblings, so recursing would list them twice."""
    from mcp_siyuan.tools.smart import get_block_children

    kids = {
        "doc1": [
            {"id": "p0", "type": "p", "content": "Intro"},
            {"id": "h1", "type": "h", "subType": "h2", "content": "Heading"},
            {"id": "l1", "type": "l", "subType": "u", "content": ""},
        ],
        "l1": [{"id": "i1", "type": "i", "content": "", "markdown": "- item"}],
        "h1": [{"id": "l1", "type": "l"}],
    }

    async def mock_call(endpoint, **kwargs):
        if endpoint == "/api/query/sql":
            return [{"id": "doc1", "type": "d", "content": "My Document", "parent_id": ""}]
        if endpoint == "/api/block/getBlockKramdown":
            return {"id": "doc1", "kramdown": "My Document"}
        if endpoint == "/api/block/getChildBlocks":
            return kids.get(kwargs["id"], [])
        if endpoint == "/api/block/getBlockInfo":
            return {"rootID": "doc1", "box": "nb"}  # no type, no content
        raise AssertionError(endpoint)

    mock_sy.call = mock_call
    result = await get_block_children(id="doc1", depth=3)
    assert (result.type, result.content) == ("d", "My Document")
    assert [c["id"] for c in result.children] == ["p0", "h1", "l1"]
    assert [c["sort"] for c in result.children] == [0, 1, 2]
    assert result.children[0]["content"] == "Intro"
    assert result.children[1]["children"] == []
    item = result.children[2]["children"][0]
    assert (item["id"], item["content"], item["parent_id"]) == ("i1", "- item", "l1")
