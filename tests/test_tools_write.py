"""Tests for Tier 2 write tools."""

from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture
def mock_sy():
    with patch("mcp_siyuan.tools.write.sy") as mock:
        mock.call = AsyncMock()
        yield mock


@pytest.mark.asyncio
async def test_create_notebook(mock_sy):
    """create_notebook returns notebook object with ID."""
    from mcp_siyuan.tools.write import create_notebook

    mock_sy.call.return_value = {
        "notebook": {"id": "20260326100000-abc1234", "name": "Test Notebook"}
    }
    result = await create_notebook(name="Test Notebook")
    # The kernel's notebook object is preserved verbatim via extra="allow".
    assert result.model_dump()["notebook"]["id"] == "20260326100000-abc1234"
    mock_sy.call.assert_called_once_with(
        "/api/notebook/createNotebook",
        name="Test Notebook",
    )


@pytest.mark.asyncio
async def test_create_notebook_null_response(mock_sy):
    """create_notebook handles null data response."""
    from mcp_siyuan.tools.write import create_notebook

    mock_sy.call.return_value = None
    result = await create_notebook(name="Another Notebook")
    assert result.ok is True


@pytest.mark.asyncio
async def test_rename_notebook(mock_sy):
    """rename_notebook sends notebook ID and new name."""
    from mcp_siyuan.tools.write import rename_notebook

    mock_sy.call.return_value = None
    result = await rename_notebook(notebook="nb1", name="New Name")
    assert result.ok is True
    mock_sy.call.assert_called_once_with(
        "/api/notebook/renameNotebook",
        notebook="nb1",
        name="New Name",
    )


@pytest.mark.asyncio
async def test_remove_notebook(mock_sy):
    """remove_notebook sends notebook ID."""
    from mcp_siyuan.tools.write import remove_notebook

    mock_sy.call.return_value = None
    result = await remove_notebook(notebook="nb1")
    assert result.ok is True
    mock_sy.call.assert_called_once_with(
        "/api/notebook/removeNotebook",
        notebook="nb1",
    )


@pytest.mark.asyncio
async def test_create_document(mock_sy):
    """create_document returns new doc ID."""
    from mcp_siyuan.tools.write import create_document

    mock_sy.call.return_value = "20210914223645-oj2vnx2"
    result = await create_document(
        notebook="nb1", path="/test/doc", markdown="# Hello"
    )
    assert result == "20210914223645-oj2vnx2"
    mock_sy.call.assert_called_once_with(
        "/api/filetree/createDocWithMd",
        notebook="nb1",
        path="/test/doc",
        markdown="# Hello",
    )


@pytest.mark.asyncio
async def test_create_document_empty(mock_sy):
    """create_document works without markdown content."""
    from mcp_siyuan.tools.write import create_document

    mock_sy.call.return_value = "doc-id-123"
    result = await create_document(notebook="nb1", path="/empty")
    assert result == "doc-id-123"


@pytest.mark.asyncio
async def test_update_block(mock_sy):
    """update_block sends correct payload and wraps list result."""
    from mcp_siyuan.tools.write import update_block

    mock_sy.call.return_value = [{"doOperations": [{"action": "update"}]}]
    result = await update_block(id="b1", data="updated text")
    assert result.ok is True
    assert result.id == "b1"
    mock_sy.call.assert_called_once_with(
        "/api/block/updateBlock",
        id="b1",
        data="updated text",
        dataType="markdown",
    )


def _update_mock(calls, root_id="doc1"):
    """Kernel stub: getBlockInfo + updateBlock + insertBlock echoing a new id."""
    counter = iter(range(1, 100))

    async def mock_call(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        if endpoint == "/api/block/getBlockInfo":
            return {"rootID": root_id, "box": "nb"}
        if endpoint == "/api/block/insertBlock":
            return [{"doOperations": [{"action": "insert", "id": f"new{next(counter)}"}]}]
        return [{"doOperations": [{"action": "update", "id": kwargs.get("id")}]}]

    return mock_call


@pytest.mark.asyncio
async def test_update_block_multi_block_keeps_every_block(mock_sy):
    """Multi-block markdown: first block updates the target, the rest are
    inserted after it in order (SiYuan's updateBlock keeps only the first)."""
    from mcp_siyuan.tools.write import update_block

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _update_mock(calls)
    md = "First para.\n\n## A heading\nSecond para.\n\n```py\nx = 1\n\ny = 2\n```\n\n- a\n\n- b"
    result = await update_block(id="b1", data=md)

    update = [c for c in calls if c[0] == "/api/block/updateBlock"]
    inserts = [c for c in calls if c[0] == "/api/block/insertBlock"]
    assert update[0][1]["id"] == "b1"
    assert update[0][1]["data"] == "First para."
    assert [c[1]["data"] for c in inserts] == [
        "## A heading",
        "Second para.",
        "```py\nx = 1\n\ny = 2\n```",
        "- a\n\n- b",
    ]
    # Each insert anchors on the block before it, so order is preserved.
    assert [c[1]["previousID"] for c in inserts] == ["b1", "new1", "new2", "new3"]
    assert result.inserted_ids == ["new1", "new2", "new3", "new4"]


@pytest.mark.asyncio
async def test_update_block_multi_block_on_document_passes_through(mock_sy):
    """A document root takes the whole markdown in one updateBlock."""
    from mcp_siyuan.tools.write import update_block

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _update_mock(calls, root_id="doc1")
    await update_block(id="doc1", data="one\n\ntwo")
    assert [c[0] for c in calls] == ["/api/block/getBlockInfo", "/api/block/updateBlock"]
    assert calls[1][1]["data"] == "one\n\ntwo"


@pytest.mark.asyncio
async def test_update_block_single_block_skips_lookup(mock_sy):
    """Single-block markdown stays one kernel call."""
    from mcp_siyuan.tools.write import update_block

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _update_mock(calls)
    result = await update_block(id="b1", data="just one\nline wrap")
    assert [c[0] for c in calls] == ["/api/block/updateBlock"]
    assert result.inserted_ids is None


@pytest.mark.asyncio
async def test_insert_block_after_new_interface(mock_sy):
    """insert_block with position='after' and anchor_id."""
    from mcp_siyuan.tools.write import insert_block

    mock_sy.call.return_value = [{"doOperations": [{"action": "insert", "id": "new1"}]}]
    await insert_block(data="new paragraph", position="after", anchor_id="b1")
    call_kwargs = mock_sy.call.call_args
    assert call_kwargs.kwargs.get("previousID") == "b1"


@pytest.mark.asyncio
async def test_insert_block_before_new_interface(mock_sy):
    """insert_block with position='before' and anchor_id."""
    from mcp_siyuan.tools.write import insert_block

    mock_sy.call.return_value = {"ok": True}
    await insert_block(data="before this", position="before", anchor_id="b2")
    call_kwargs = mock_sy.call.call_args
    assert call_kwargs.kwargs.get("nextID") == "b2"


@pytest.mark.asyncio
async def test_insert_block_child_new_interface(mock_sy):
    """insert_block with position='child' and anchor_id."""
    from mcp_siyuan.tools.write import insert_block

    mock_sy.call.return_value = {"ok": True}
    await insert_block(data="child block", position="child", anchor_id="doc1")
    call_kwargs = mock_sy.call.call_args
    assert call_kwargs.kwargs.get("parentID") == "doc1"


@pytest.mark.asyncio
async def test_insert_block_legacy_previous_id(mock_sy):
    """insert_block still works with legacy previous_id param."""
    from mcp_siyuan.tools.write import insert_block

    mock_sy.call.return_value = [{"doOperations": [{"action": "insert", "id": "new1"}]}]
    await insert_block(data="new paragraph", previous_id="b1")
    call_kwargs = mock_sy.call.call_args
    assert call_kwargs.kwargs.get("previousID") == "b1"


@pytest.mark.asyncio
async def test_insert_block_legacy_next_id(mock_sy):
    """insert_block still works with legacy next_id param."""
    from mcp_siyuan.tools.write import insert_block

    mock_sy.call.return_value = {"ok": True}
    await insert_block(data="before this", next_id="b2")
    call_kwargs = mock_sy.call.call_args
    assert call_kwargs.kwargs.get("nextID") == "b2"


@pytest.mark.asyncio
async def test_insert_block_legacy_parent_id(mock_sy):
    """insert_block still works with legacy parent_id param."""
    from mcp_siyuan.tools.write import insert_block

    mock_sy.call.return_value = {"ok": True}
    await insert_block(data="child block", parent_id="doc1")
    call_kwargs = mock_sy.call.call_args
    assert call_kwargs.kwargs.get("parentID") == "doc1"


@pytest.mark.asyncio
async def test_append_block(mock_sy):
    """append_block sends parent_id correctly."""
    from mcp_siyuan.tools.write import append_block

    mock_sy.call.return_value = {"ok": True}
    await append_block(parent_id="doc1", data="appended text")
    mock_sy.call.assert_called_once_with(
        "/api/block/appendBlock",
        data="appended text",
        dataType="markdown",
        parentID="doc1",
    )


@pytest.mark.asyncio
async def test_delete_block(mock_sy):
    """delete_block sends correct payload."""
    from mcp_siyuan.tools.write import delete_block

    mock_sy.call.return_value = [{"doOperations": [{"action": "delete"}]}]
    result = await delete_block(id="b1")
    assert result.ok is True
    mock_sy.call.assert_called_once_with("/api/block/deleteBlock", id="b1")


@pytest.mark.asyncio
async def test_delete_block_already_absent(mock_sy):
    """delete_block returns success when block is already gone (idempotent)."""
    from mcp_siyuan.client import SiYuanError
    from mcp_siyuan.tools.write import delete_block

    mock_sy.call.side_effect = SiYuanError("block not found", code=-1)
    result = await delete_block(id="missing-block")
    assert result.ok is True
    assert result.already_absent is True


@pytest.mark.asyncio
async def test_delete_block_idempotency_key(mock_sy):
    """delete_block with idempotency_key replays from cache on second call."""
    from mcp_siyuan.idempotency import cache as idempotency_cache
    from mcp_siyuan.tools.write import delete_block

    idempotency_cache.reset_for_tests(ttl_seconds=300)
    mock_sy.call.return_value = [{"doOperations": [{"action": "delete"}]}]

    result1 = await delete_block(id="b2", idempotency_key="del-b2-v1")
    result2 = await delete_block(id="b2", idempotency_key="del-b2-v1")

    assert result1.ok is True
    assert result2.ok is True
    # Second call hits cache — kernel is only called once
    mock_sy.call.assert_called_once()


@pytest.mark.asyncio
async def test_set_block_attrs(mock_sy):
    """set_block_attrs sends attrs dict."""
    from mcp_siyuan.tools.write import set_block_attrs

    mock_sy.call.return_value = None
    await set_block_attrs(id="b1", attrs={"custom-status": "done"})
    mock_sy.call.assert_called_once_with(
        "/api/attr/setBlockAttrs",
        id="b1",
        attrs={"custom-status": "done"},
    )


@pytest.mark.asyncio
async def test_move_doc_single(mock_sy):
    """move_doc sends single doc ID to moveDocsByID."""
    from mcp_siyuan.tools.write import move_doc

    mock_sy.call.return_value = None
    result = await move_doc(from_ids=["doc1"], to_id="notebook1")
    assert result.ok is True
    mock_sy.call.assert_called_once_with(
        "/api/filetree/moveDocsByID",
        fromIDs=["doc1"],
        toID="notebook1",
    )


@pytest.mark.asyncio
async def test_move_doc_multiple(mock_sy):
    """move_doc supports moving multiple documents at once."""
    from mcp_siyuan.tools.write import move_doc

    mock_sy.call.return_value = None
    result = await move_doc(from_ids=["doc1", "doc2"], to_id="parent-doc")
    assert result.ok is True
    mock_sy.call.assert_called_once_with(
        "/api/filetree/moveDocsByID",
        fromIDs=["doc1", "doc2"],
        toID="parent-doc",
    )


@pytest.mark.asyncio
async def test_move_doc_with_new_title_renames(mock_sy):
    """move_doc with new_title issues a follow-up rename (CDI-1093)."""
    from mcp_siyuan.tools.write import move_doc

    mock_sy.call.return_value = None
    result = await move_doc(from_ids=["doc1"], to_id="nb2", new_title="Renamed")
    assert result.ok is True
    assert result.warnings == []
    endpoints = [c.args[0] for c in mock_sy.call.call_args_list]
    assert "/api/filetree/moveDocsByID" in endpoints
    assert "/api/filetree/renameDocByID" in endpoints


@pytest.mark.asyncio
async def test_move_doc_new_title_rejects_multiple(mock_sy):
    """new_title with multiple from_ids is rejected before any kernel call (CDI-1093)."""
    from mcp_siyuan.tools.write import move_doc

    with pytest.raises(ValueError, match="exactly one document"):
        await move_doc(from_ids=["d1", "d2"], to_id="nb2", new_title="X")
    mock_sy.call.assert_not_called()


@pytest.mark.asyncio
async def test_move_doc_rename_failure_warns_not_raises(mock_sy):
    """A failed post-move rename surfaces as a warning; the move still succeeds (CDI-1093)."""
    from mcp_siyuan.client import SiYuanError
    from mcp_siyuan.tools.write import move_doc

    async def mock_call(endpoint, **kwargs):
        if endpoint == "/api/filetree/renameDocByID":
            raise SiYuanError("rename failed", code=1)
        return None

    mock_sy.call.side_effect = mock_call
    result = await move_doc(from_ids=["doc1"], to_id="nb2", new_title="Renamed")
    assert result.ok is True
    assert len(result.warnings) == 1
    assert "rename" in result.warnings[0].lower()


@pytest.mark.asyncio
async def test_rename_doc(mock_sy):
    """rename_doc sends id and title to renameDocByID."""
    from mcp_siyuan.tools.write import rename_doc

    mock_sy.call.return_value = None
    result = await rename_doc(id="doc1", title="New Title")
    assert result.ok is True
    mock_sy.call.assert_called_once_with(
        "/api/filetree/renameDocByID",
        id="doc1",
        title="New Title",
    )


@pytest.mark.asyncio
async def test_move_block_previous(mock_sy):
    """move_block with previous_id sends correct payload."""
    from mcp_siyuan.tools.write import move_block

    mock_sy.call.return_value = [{"doOperations": [{"action": "move"}]}]
    result = await move_block(id="block1", previous_id="sibling1")
    assert result.ok is True
    mock_sy.call.assert_called_once_with(
        "/api/block/moveBlock",
        id="block1",
        parentID="",
        previousID="sibling1",
    )


@pytest.mark.asyncio
async def test_move_block_parent(mock_sy):
    """move_block with parent_id sends correct payload."""
    from mcp_siyuan.tools.write import move_block

    mock_sy.call.return_value = [{"doOperations": [{"action": "move"}]}]
    result = await move_block(id="block1", parent_id="parent1")
    assert result.ok is True
    mock_sy.call.assert_called_once_with(
        "/api/block/moveBlock",
        id="block1",
        parentID="parent1",
        previousID="",
    )


@pytest.mark.asyncio
async def test_move_block_both(mock_sy):
    """move_block with both previous_id and parent_id sends both."""
    from mcp_siyuan.tools.write import move_block

    mock_sy.call.return_value = [{"doOperations": [{"action": "move"}]}]
    result = await move_block(
        id="block1", previous_id="sibling1", parent_id="parent1"
    )
    assert result.ok is True
    mock_sy.call.assert_called_once_with(
        "/api/block/moveBlock",
        id="block1",
        parentID="parent1",
        previousID="sibling1",
    )


@pytest.mark.asyncio
async def test_move_block_no_anchor(mock_sy):
    """move_block raises ValueError when no anchor is provided."""
    from mcp_siyuan.tools.write import move_block

    with pytest.raises(ValueError, match="At least one of"):
        await move_block(id="block1")


@pytest.mark.asyncio
async def test_daily_note(mock_sy):
    """daily_note returns document ID."""
    from mcp_siyuan.tools.write import daily_note

    mock_sy.call.return_value = "daily-note-id"
    result = await daily_note(notebook="nb1")
    assert result == "daily-note-id"
    mock_sy.call.assert_called_once_with(
        "/api/filetree/createDailyNote",
        notebook="nb1",
    )


@pytest.mark.asyncio
async def test_daily_note_auto_notebook(mock_sy):
    """daily_note picks first open notebook when none specified."""
    from mcp_siyuan.tools.write import daily_note

    calls = []
    async def mock_call(endpoint, **kwargs):
        calls.append(endpoint)
        if endpoint == "/api/notebook/lsNotebooks":
            return {"notebooks": [
                {"id": "nb1", "name": "Work", "closed": False},
                {"id": "nb2", "name": "Archive", "closed": True},
            ]}
        elif endpoint == "/api/filetree/createDailyNote":
            assert kwargs["notebook"] == "nb1"
            return "daily-auto-id"
        return None

    mock_sy.call = mock_call
    result = await daily_note()
    assert result == "daily-auto-id"


# --- bulk operations (CDI-1053) ---


@pytest.mark.asyncio
async def test_bulk_create_documents_mixed_results(mock_sy):
    """bulk_create_documents reports per-item status; failures don't abort."""
    from mcp_siyuan.client import SiYuanError
    from mcp_siyuan.tools.write import bulk_create_documents

    # First create returns an ID; second raises; third returns an ID.
    call_iter = iter([
        "id-a",
        SiYuanError("conflict", code=-1),
        "id-c",
    ])

    async def mock_call(endpoint, **kwargs):
        nxt = next(call_iter)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    mock_sy.call = mock_call
    results = await bulk_create_documents(documents=[
        {"notebook": "nb1", "path": "/a", "markdown": "A"},
        {"notebook": "nb1", "path": "/b"},
        {"notebook": "nb1", "path": "/c"},
    ])
    assert [r.status for r in results] == ["ok", "error", "ok"]
    assert results[0].block_id == "id-a"
    assert "conflict" in (results[1].error or "")
    assert results[2].block_id == "id-c"


@pytest.mark.asyncio
async def test_bulk_create_documents_missing_fields(mock_sy):
    """bulk_create_documents reports validation errors per-item."""
    from mcp_siyuan.tools.write import bulk_create_documents

    mock_sy.call = AsyncMock(return_value="never-called")
    results = await bulk_create_documents(documents=[
        {"notebook": "", "path": "/a"},
        {"notebook": "nb1", "path": ""},
    ])
    assert all(r.status == "error" for r in results)
    assert "required" in (results[0].error or "")


@pytest.mark.asyncio
async def test_bulk_create_documents_caps_size(mock_sy):
    """Batches over 50 items are rejected."""
    from mcp_siyuan.tools.write import bulk_create_documents

    docs = [{"notebook": "nb1", "path": f"/d{i}"} for i in range(51)]
    with pytest.raises(ValueError, match="exceeds limit"):
        await bulk_create_documents(documents=docs)


@pytest.mark.asyncio
async def test_bulk_set_attrs_mixed_results(mock_sy):
    """bulk_set_attrs reports per-item success/failure."""
    from mcp_siyuan.client import SiYuanError
    from mcp_siyuan.tools.write import bulk_set_attrs

    call_iter = iter([None, SiYuanError("bad attr", code=-1)])

    async def mock_call(endpoint, **kwargs):
        nxt = next(call_iter)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    mock_sy.call = mock_call
    results = await bulk_set_attrs(items=[
        {"block_id": "b1", "attrs": {"custom-x": "1"}},
        {"block_id": "b2", "attrs": {"custom-y": "2"}},
    ])
    assert [r.status for r in results] == ["ok", "error"]
    assert results[1].block_id == "b2"


# --- upsert_section + append_to_section (CDI-1050 / CDI-1052 / CDI-1712) ---


# Fixture mirrors real SiYuan shape (verified against the live kernel):
#   * every heading in a doc hangs off the doc's single H1, not off the doc,
#     so `parent_id = <doc>` sees only the H1;
#   * `blocks.sort` is a block-TYPE weight — every heading is sort 5 — so it
#     cannot delimit a section;
#   * `/api/block/getChildBlocks(<heading>)` is the ordered section body.
_DOC_HEADINGS = [
    {"id": "h0", "type": "h", "subtype": "h1", "content": "CDIT MCP Server Standards"},
    {"id": "h1", "type": "h", "subtype": "h2", "content": "Project Identity"},
    {"id": "h2", "type": "h", "subtype": "h3", "content": "Sub"},
    {"id": "h3", "type": "h", "subtype": "h2", "content": "DoD"},
    # Real-world offenders from doc 20260412124804-e6idjg9 (CDI-1712).
    {"id": "h6", "type": "h", "subtype": "h2",
     "content": "6. Server Assembly (server.py)"},
    {"id": "h15", "type": "h", "subtype": "h2", "content": "15. Corrections log"},
]

_SECTION_BODIES = {
    "h1": [
        {"id": "p1", "type": "p", "content": "line one"},
        {"id": "h2", "type": "h", "subtype": "h3", "content": "Sub"},
        {"id": "p2", "type": "p", "content": "sub line"},
    ],
    "h6": [{"id": "p6", "type": "p", "content": "assembly body"}],
    "h15": [{"id": "p15", "type": "p", "content": "corrections body"}],
}


def _section_mock(calls, headings=None, bodies=None):
    """Build a mock sy.call that speaks the two endpoints _find_section uses."""
    headings = _DOC_HEADINGS if headings is None else headings
    bodies = _SECTION_BODIES if bodies is None else bodies

    async def mock_call(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        if endpoint == "/api/query/sql":
            return headings
        if endpoint == "/api/block/getChildBlocks":
            return bodies.get(kwargs.get("id"), [])
        return None

    return mock_call


@pytest.mark.asyncio
async def test_upsert_section_replaces_existing(mock_sy):
    """upsert_section deletes existing section blocks and inserts new content."""
    from mcp_siyuan.tools.write import upsert_section

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _section_mock(calls)
    result = await upsert_section(
        doc_id="doc1",
        section_heading="Project Identity",
        markdown="New content here",
    )
    assert result.ok is True
    assert result.action == "replaced"
    assert result.heading_id == "h1"

    deletes = [c for c in calls if c[0] == "/api/block/deleteBlock"]
    # Section body of h1 runs to the next h2 and includes the nested h3.
    assert {d[1]["id"] for d in deletes} == {"p1", "h2", "p2"}

    inserts = [c for c in calls if c[0] == "/api/block/insertBlock"]
    assert inserts
    assert inserts[0][1]["previousID"] == "h1"
    assert inserts[0][1]["data"] == "New content here"


@pytest.mark.asyncio
async def test_upsert_section_creates_when_missing(mock_sy):
    """upsert_section appends a new heading + body when no match."""
    from mcp_siyuan.tools.write import upsert_section

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _section_mock(calls)
    result = await upsert_section(
        doc_id="doc1",
        section_heading="Brand New",
        markdown="Body",
        heading_level=2,
    )
    assert result.action == "created"
    appends = [c for c in calls if c[0] == "/api/block/appendBlock"]
    assert appends
    appended = appends[0][1]["data"]
    assert appended.startswith("## Brand New")
    assert "Body" in appended
    assert appends[0][1]["parentID"] == "doc1"


@pytest.mark.asyncio
async def test_upsert_section_fresh_doc_uses_kernel_not_lagging_index(mock_sy):
    """A doc the SQL index hasn't caught up on: the heading exists in the
    kernel, so upsert must replace it, not append a duplicate section."""
    from mcp_siyuan.tools.write import upsert_section

    calls: list[tuple[str, dict]] = []
    bodies = {
        "doc1": [
            {"id": "hN", "type": "h", "subType": "h2", "content": "Notes"},
            {"id": "pN", "type": "p", "content": "old"},
        ],
        "hN": [{"id": "pN", "type": "p", "content": "old"}],
    }
    mock_sy.call = _section_mock(calls, headings=[], bodies=bodies)
    result = await upsert_section(doc_id="doc1", section_heading="Notes", markdown="new")
    assert result.action == "replaced"
    assert result.heading_id == "hN"
    assert not [c for c in calls if c[0] == "/api/block/appendBlock"]
    assert [c[1]["id"] for c in calls if c[0] == "/api/block/deleteBlock"] == ["pN"]


@pytest.mark.asyncio
async def test_upsert_section_case_and_whitespace_tolerant(mock_sy):
    """Heading match is case-insensitive and whitespace-tolerant."""
    from mcp_siyuan.tools.write import upsert_section

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _section_mock(calls)
    result = await upsert_section(
        doc_id="doc1",
        section_heading="  project   IDENTITY ",
        markdown="X",
    )
    assert result.action == "replaced"
    assert result.heading_id == "h1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("heading", "expected_id"),
    [
        # CDI-1712: both failed live against doc 20260412124804-e6idjg9.
        ("6. Server Assembly (server.py)", "h6"),  # ordinal + parentheses
        ("15. Corrections log", "h15"),  # leading ordinal
        ("Project Identity", "h1"),  # plain heading — guard the normal path
    ],
)
async def test_upsert_section_matches_nested_headings(
    mock_sy, heading, expected_id
):
    """Headings nested under a doc's H1 must still be found, not duplicated.

    Regression for CDI-1712: `_find_section` scoped its lookup to
    `parent_id = <doc>`, but SiYuan parents a heading to the heading above it.
    In a doc wrapped in a single H1 that made every H2/H3 invisible, so
    upsert_section appended a second identical heading and reported
    `{"ok": true, "action": "created"}`.
    """
    from mcp_siyuan.tools.write import upsert_section

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _section_mock(calls)
    result = await upsert_section(
        doc_id="doc1", section_heading=heading, markdown="fresh body"
    )
    assert result.action == "replaced"
    assert result.heading_id == expected_id
    # The whole point: no second heading is appended.
    assert not [c for c in calls if c[0] == "/api/block/appendBlock"]

    # The lookup must be scoped by root_id, never parent_id.
    sql = next(c for c in calls if c[0] == "/api/query/sql")[1]["stmt"]
    assert "root_id = 'doc1'" in sql
    assert "parent_id" not in sql


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("heading", "expected_anchor"),
    [
        ("6. Server Assembly (server.py)", "p6"),
        ("15. Corrections log", "p15"),
        ("Project Identity", "p2"),
    ],
)
async def test_append_to_section_matches_nested_headings(
    mock_sy, heading, expected_anchor
):
    """append_to_section must find the same nested headings (CDI-1712).

    Live symptom: `Section heading '15. Corrections log' not found` raised
    against a document that visibly contained that heading.
    """
    from mcp_siyuan.tools.write import append_to_section

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _section_mock(calls)
    result = await append_to_section(
        doc_id="doc1", section_heading=heading, markdown="appended line"
    )
    assert result.ok is True
    assert result.anchor_id == expected_anchor
    inserts = [c for c in calls if c[0] == "/api/block/insertBlock"]
    assert inserts and inserts[0][1]["previousID"] == expected_anchor


@pytest.mark.asyncio
async def test_section_tools_refuse_ambiguous_heading(mock_sy):
    """Two headings with the same text = refuse loudly, never pick one.

    This is the state a document is left in once the CDI-1712 duplicate has
    been written; silently editing one of the two copies would compound it.
    """
    from mcp_siyuan.tools.write import append_to_section, upsert_section

    dupes = [
        {"id": "hA", "type": "h", "subtype": "h2", "content": "15. Corrections log"},
        {"id": "hB", "type": "h", "subtype": "h2", "content": "15. Corrections Log"},
    ]
    calls: list[tuple[str, dict]] = []
    mock_sy.call = _section_mock(calls, headings=dupes)

    with pytest.raises(ValueError, match="matches 2 headings"):
        await upsert_section(
            doc_id="doc1", section_heading="15. Corrections log", markdown="x"
        )
    with pytest.raises(ValueError, match="matches 2 headings"):
        await append_to_section(
            doc_id="doc1", section_heading="15. Corrections log", markdown="x"
        )
    # Nothing was written.
    assert not [c for c in calls if c[0].startswith("/api/block/")]


@pytest.mark.asyncio
async def test_append_to_section_inserts_after_last_block(mock_sy):
    """append_to_section inserts after the last block in the section."""
    from mcp_siyuan.tools.write import append_to_section

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _section_mock(calls)
    result = await append_to_section(
        doc_id="doc1",
        section_heading="Project Identity",
        markdown="appended line",
    )
    assert result.ok is True
    # Last block of "Project Identity" section is p2 (next h2 ends section).
    assert result.anchor_id == "p2"
    inserts = [c for c in calls if c[0] == "/api/block/insertBlock"]
    assert inserts and inserts[0][1]["previousID"] == "p2"
    assert inserts[0][1]["data"] == "appended line"


@pytest.mark.asyncio
async def test_append_to_section_errors_on_missing_heading(mock_sy):
    """append_to_section raises when the heading is not found."""
    from mcp_siyuan.tools.write import append_to_section

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _section_mock(calls)
    with pytest.raises(ValueError, match="not found"):
        await append_to_section(
            doc_id="doc1", section_heading="Missing", markdown="x"
        )


@pytest.mark.asyncio
async def test_append_to_section_empty_section(mock_sy):
    """When section has no body blocks, anchor falls back to heading id."""
    from mcp_siyuan.tools.write import append_to_section

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _section_mock(
        calls,
        headings=[
            {"id": "h-only", "type": "h", "subtype": "h2", "content": "Empty"}
        ],
        bodies={},
    )
    result = await append_to_section(
        doc_id="doc1", section_heading="Empty", markdown="first"
    )
    assert result.anchor_id == "h-only"


# --- get_or_create_doc (CDI-1051) ---


@pytest.mark.asyncio
async def test_get_or_create_doc_creates_when_missing(mock_sy):
    """get_or_create_doc creates a new doc when none exists."""
    from mcp_siyuan.tools.write import get_or_create_doc

    responses = [
        [],  # SQL lookup returns empty
        "new-doc-id",  # createDocWithMd
    ]

    async def mock_call(endpoint, **kwargs):
        return responses.pop(0)

    mock_sy.call = mock_call
    result = await get_or_create_doc(
        notebook="nb1", path="/Projects/New", markdown="# New"
    )
    assert result.block_id == "new-doc-id"
    assert result.was_created is True
    assert result.was_updated is False
    assert result.hpath == "/Projects/New"


@pytest.mark.asyncio
async def test_get_or_create_doc_returns_existing(mock_sy):
    """get_or_create_doc returns existing block_id without re-creating."""
    from mcp_siyuan.tools.write import get_or_create_doc

    calls: list[tuple[str, dict]] = []

    async def mock_call(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        if endpoint == "/api/query/sql":
            return [{"id": "existing-id"}]
        return None

    mock_sy.call = mock_call
    result = await get_or_create_doc(notebook="nb1", path="/Existing")
    assert result.block_id == "existing-id"
    assert result.was_created is False
    assert result.was_updated is False
    # No createDocWithMd call should have been made.
    assert "/api/filetree/createDocWithMd" not in [c[0] for c in calls]


@pytest.mark.asyncio
async def test_get_or_create_doc_updates_existing(mock_sy):
    """get_or_create_doc updates content when update_if_exists=True."""
    from mcp_siyuan.tools.write import get_or_create_doc

    calls: list[tuple[str, dict]] = []

    async def mock_call(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        if endpoint == "/api/query/sql":
            return [{"id": "existing-id"}]
        return None

    mock_sy.call = mock_call
    result = await get_or_create_doc(
        notebook="nb1",
        path="/Existing",
        markdown="# Updated content",
        update_if_exists=True,
    )
    assert result.was_created is False
    assert result.was_updated is True
    update_call = [c for c in calls if c[0] == "/api/block/updateBlock"]
    assert update_call and update_call[0][1]["data"] == "# Updated content"


@pytest.mark.asyncio
async def test_get_or_create_doc_rejects_unsafe_path(mock_sy):
    """get_or_create_doc rejects SQL-injection characters in path."""
    from mcp_siyuan.tools.write import get_or_create_doc

    with pytest.raises(ValueError, match="unsafe characters"):
        await get_or_create_doc(notebook="nb1", path="/foo'; DROP TABLE blocks; --")


# --- delete_doc (CDI-1092) ---

NOT_FOUND = "SiYuan /api/block/getBlockInfo: Content block with id [doc1] not found"


def _delete_doc_kernel(mock_sy, *, info=None, kids=(), remove=None):
    """Fake kernel: ``info`` answers getBlockInfo in turn (the last one repeats). The SQL
    index has no row for the page yet, as right after a create. Returns the endpoints called."""
    calls: list[str] = []
    infos = list(info or [{"rootID": "doc1", "box": "nb1"}])

    async def mock_call(endpoint, **kwargs):
        calls.append(endpoint)
        if endpoint == "/api/block/getBlockInfo":
            answer = infos.pop(0) if len(infos) > 1 else infos[0]
        else:
            answer = {
                "/api/query/sql": [],
                "/api/block/getChildBlocks": list(kids),
                "/api/filetree/removeDocByID": remove,
            }[endpoint]
        if isinstance(answer, Exception):
            raise answer
        return answer

    mock_sy.call = mock_call
    return calls


@pytest.mark.asyncio
async def test_delete_doc_deletes_a_page_the_index_does_not_know(mock_sy):
    """The kernel has the page and the index does not: it is deleted, not "already absent".

    removeDocByID is the last call: an SQL probe after it would race the index (CDI-1092).
    """
    from mcp_siyuan.tools.write import delete_doc

    calls = _delete_doc_kernel(mock_sy)
    result = await delete_doc(id="doc1")
    assert (result.ok, result.deleted_id, result.already_absent) == (True, "doc1", False)
    assert calls == ["/api/block/getBlockInfo", "/api/filetree/removeDocByID"]


@pytest.mark.asyncio
async def test_delete_doc_already_absent_on_lookup(mock_sy):
    """The kernel says there is no such block: success, and no delete call."""
    from mcp_siyuan.client import SiYuanError
    from mcp_siyuan.tools.write import delete_doc

    calls = _delete_doc_kernel(mock_sy, info=[SiYuanError(NOT_FOUND, code=-1)])
    result = await delete_doc(id="doc1")
    assert (result.ok, result.deleted_id, result.already_absent) == (True, "doc1", True)
    assert calls == ["/api/block/getBlockInfo"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "code", "retryable"), [
    ("Data indexing is in progress", 3, False),
    ("SiYuan /api/block/getBlockInfo: ", -1, False),  # the notebook is closed
    ("Cannot reach SiYuan", None, True),
])
async def test_delete_doc_lookup_error_is_not_absence(mock_sy, message, code, retryable):
    from mcp_siyuan.client import SiYuanError
    from mcp_siyuan.tools.write import delete_doc

    _delete_doc_kernel(mock_sy, info=[SiYuanError(message, code=code, retryable=retryable)])
    with pytest.raises(SiYuanError):
        await delete_doc(id="doc1")


@pytest.mark.asyncio
async def test_delete_doc_raises_when_the_kernel_refuses(mock_sy):
    """A refused delete is an error, not ok."""
    from mcp_siyuan.client import SiYuanError
    from mcp_siyuan.tools.write import delete_doc

    _delete_doc_kernel(mock_sy, remove=SiYuanError("cannot be removed or moved", code=-1))
    with pytest.raises(SiYuanError, match="cannot be removed"):
        await delete_doc(id="doc1")


@pytest.mark.asyncio
async def test_delete_doc_gone_after_a_failed_answer_is_success(mock_sy):
    """The client retries a lost answer; the second delete then finds nothing to remove."""
    from mcp_siyuan.client import SiYuanError
    from mcp_siyuan.tools.write import delete_doc

    _delete_doc_kernel(
        mock_sy,
        info=[{"rootID": "doc1"}, SiYuanError(NOT_FOUND, code=-1)],
        remove=SiYuanError("tree not found", code=-1),
    )
    result = await delete_doc(id="doc1")
    assert (result.ok, result.already_absent) == (True, True)


@pytest.mark.asyncio
async def test_delete_doc_rejects_non_document(mock_sy):
    """delete_doc raises ValueError when called on a non-document block."""
    from mcp_siyuan.tools.write import delete_doc

    calls = _delete_doc_kernel(mock_sy, info=[{"rootID": "doc1"}])
    with pytest.raises(ValueError, match="not a document"):
        await delete_doc(id="p1")
    assert "/api/filetree/removeDocByID" not in calls


@pytest.mark.asyncio
@pytest.mark.parametrize("kid", [
    {"id": "h1", "type": "h", "content": "Heading"},
    {"id": "p1", "type": "p", "content": "", "markdown": "![](assets/a.png)"},
])
async def test_delete_doc_require_empty_reads_the_kernel(mock_sy, kid):
    """The index knows no children yet, the kernel does: the page is not empty."""
    from mcp_siyuan.tools.write import delete_doc

    calls = _delete_doc_kernel(mock_sy, kids=[kid])
    with pytest.raises(ValueError, match="still has"):
        await delete_doc(id="doc1", require_empty=True)
    assert "/api/filetree/removeDocByID" not in calls


@pytest.mark.asyncio
async def test_delete_doc_require_empty_deletes_an_empty_page(mock_sy):
    from mcp_siyuan.tools.write import delete_doc

    calls = _delete_doc_kernel(mock_sy, kids=[{"id": "p1", "type": "p", "content": "", "markdown": ""}])
    assert (await delete_doc(id="doc1", require_empty=True)).ok is True
    assert calls[-1] == "/api/filetree/removeDocByID"


_DOM_ECHO = [{"doOperations": [{"action": "update", "id": "b1", "data": "<div>" + "x" * 4000 + "</div>"}]}]


@pytest.mark.asyncio
async def test_update_block_returns_ids_not_transactions(mock_sy):
    """The kernel's DOM echo (~4 KB) never reaches the client."""
    from mcp_siyuan.tools.write import update_block

    mock_sy.call.return_value = _DOM_ECHO
    dumped = (await update_block(id="b1", data="text")).model_dump()
    assert "transactions" not in dumped
    assert dumped["id"] == "b1"


@pytest.mark.asyncio
async def test_insert_and_append_return_new_id_not_transactions(mock_sy):
    from mcp_siyuan.tools.write import append_block, insert_block

    mock_sy.call.return_value = [
        {"doOperations": [{"action": "insert", "id": "new1", "data": "<div/>"}]}
    ]
    for result in (
        await insert_block(data="p", anchor_id="b1"),
        await append_block(parent_id="doc1", data="p"),
    ):
        assert result.id == "new1"
        assert "transactions" not in result.model_dump()


def _list_item_mock(calls, dom='<div data-marker="*" data-type="NodeListItem" class="li">'):
    counter = iter(range(1, 100))

    async def mock_call(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        if endpoint == "/api/block/getBlockDOM":
            if dom is None:
                from mcp_siyuan.client import SiYuanError

                raise SiYuanError("boom", -1)
            return {"id": kwargs["id"], "dom": dom + "<div data-type=\"NodeParagraph\">"}
        if endpoint == "/api/block/insertBlock":
            return [{"doOperations": [{"action": "insert", "id": f"li{next(counter)}"}]}]
        return [{"doOperations": [{"action": "update", "id": kwargs.get("id")}]}]

    return mock_call


@pytest.mark.asyncio
async def test_update_list_item_with_multi_item_list_keeps_every_item(mock_sy):
    """A multi-item list sent to one list item: the item takes the first entry,
    the rest land after it as sibling items (the kernel keeps only the first)."""
    from mcp_siyuan.tools.write import update_block

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _list_item_mock(calls)
    result = await update_block(id="i1", data="- one\n- two\n  - nested\n- three")

    update = [c[1] for c in calls if c[0] == "/api/block/updateBlock"]
    inserts = [c[1] for c in calls if c[0] == "/api/block/insertBlock"]
    assert update == [{"id": "i1", "data": "- one", "dataType": "markdown"}]
    assert [c["data"] for c in inserts] == ["- two\n  - nested", "- three"]
    assert [c["previousID"] for c in inserts] == ["i1", "li1"]
    assert result.inserted_ids == ["li1", "li2"]


@pytest.mark.asyncio
async def test_update_list_block_with_multi_item_list_passes_through(mock_sy):
    """A list block (not an item) takes the whole list in one update."""
    from mcp_siyuan.tools.write import update_block

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _list_item_mock(calls, dom='<div data-type="NodeList" class="list">')
    await update_block(id="l1", data="- one\n- two")
    assert [c[0] for c in calls] == ["/api/block/getBlockDOM", "/api/block/updateBlock"]
    assert calls[1][1]["data"] == "- one\n- two"


@pytest.mark.asyncio
async def test_update_multi_item_list_raises_when_type_unknown(mock_sy):
    """Can't tell whether the target is a list item: refuse rather than truncate."""
    from fastmcp.exceptions import ToolError

    from mcp_siyuan.tools.write import update_block

    calls: list[tuple[str, dict]] = []
    mock_sy.call = _list_item_mock(calls, dom=None)
    with pytest.raises(ToolError, match="parent list"):
        await update_block(id="i1", data="- one\n- two")
    assert not [c for c in calls if c[0] == "/api/block/updateBlock"]
