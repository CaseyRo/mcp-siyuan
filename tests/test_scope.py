"""SIYUAN_NOTEBOOK: the server sees one notebook and nothing else, for every tool.

The kernel is faked with real SQLite and two notebooks. Everything in the foreign one carries
the word SECRET, so a leak through any tool shows up as that word in a result.
"""

from __future__ import annotations

import importlib
import sqlite3
import sys

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pydantic import ValidationError

from mcp_siyuan.config import Settings

BOX, OTHER = "20260101000000-aaaaaaa", "20260101000000-bbbbbbb"
DOC, PARA, DOC2 = "20260102000000-aaaaaa1", "20260102000000-aaaaaa2", "20260102000000-aaaaaa3"
XDOC, XPARA = "20260102000000-bbbbbb1", "20260102000000-bbbbbb2"
MISSING = "20200101000000-zzzzzzz"

ROWS = [  # id, parent_id, root_id, box, hpath, content, type, subtype
    (DOC, "", DOC, BOX, "/Meetings", "Meetings", "d", ""),
    (PARA, DOC, DOC, BOX, "/Meetings", "own budget", "p", ""),
    (DOC2, "", DOC2, BOX, "/Other", "Other", "d", ""),
    (XDOC, "", XDOC, OTHER, "/SECRET", "SECRET doc", "d", ""),
    (XPARA, XDOC, XDOC, OTHER, "/SECRET", "SECRET budget", "i", "t"),
]


class Kernel:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            "CREATE TABLE blocks (id, parent_id, root_id, box, path, hpath, name, content, markdown,"
            " type, subtype, sort, created, updated);"
            "CREATE TABLE spans (id, block_id, root_id, box, content, type);"
            "CREATE TABLE refs (id, def_block_id, def_block_root_id, block_id, root_id, box, content);"
            "CREATE TABLE attributes (id, block_id, box, name, value);"
            "INSERT INTO attributes VALUES ('a', 'b', 'c', 'SECRET', 'SECRET');"
        )
        for i, parent, root, box, hpath, content, kind, sub in ROWS:
            self.db.execute(
                "INSERT INTO blocks VALUES (?,?,?,?,?,?,'',?,?,?,?,0,'','99990101000000')",
                (i, parent, root, box, f"/{root}.sy", hpath, content, content, kind, sub),
            )
        for block, box, tag in ((PARA, BOX, "meeting"), (XPARA, OTHER, "meeting"), (XPARA, OTHER, "SECRET")):
            self.db.execute("INSERT INTO spans VALUES ('s',?,'',?,?,'textmark tag')", (block, box, tag))
        for block, root, box in ((PARA, DOC, BOX), (XPARA, XDOC, OTHER)):
            self.db.execute("INSERT INTO refs VALUES ('r',?,?,?,?,?,'')", (DOC2, DOC2, block, root, box))
        self.box = {r[0]: r[3] for r in ROWS}
        self.text = {r[0]: r[5] for r in ROWS}

    async def call(self, _client, endpoint, **p):
        from mcp_siyuan.client import SiYuanError

        self.calls.append((endpoint, p))
        if endpoint == "/api/query/sql":
            return [dict(r) for r in self.db.execute(p["stmt"]).fetchall()]
        if endpoint == "/api/notebook/lsNotebooks":
            return {"notebooks": [{"id": OTHER, "name": "SECRET"}, {"id": BOX, "name": "Own"}]}
        if endpoint == "/api/search/fullTextSearchBlock":  # ignores `paths`: the filter must hold alone
            return {"blocks": [{"id": i, "box": b, "content": self.text[i]} for i, b in self.box.items()]}
        if endpoint in ("/api/filetree/createDocWithMd", "/api/filetree/createDailyNote"):
            return DOC if p["notebook"] == BOX else XDOC
        block = p.get("id")
        if block is not None and block not in self.box:
            raise SiYuanError("not found", code=-1)
        if endpoint == "/api/block/getBlockInfo":
            return {"box": self.box[block], "rootID": block}
        if endpoint == "/api/block/getBlockKramdown":
            return {"kramdown": f'{self.text[block]}\n{{: id="{block}" updated="20260101000000"}}'}
        if endpoint == "/api/block/getChildBlocks":
            return [{"id": r[0], "type": r[6], "content": r[5]} for r in ROWS if r[1] == block]
        if endpoint == "/api/attr/getBlockAttrs":
            return {"title": self.text[block]}
        return [{"doOperations": [{"id": block or PARA}]}]

    def writes(self):
        reads = ("/get", "/query/sql", "/lsNotebooks", "/fullTextSearchBlock")
        return [(e, p) for e, p in self.calls if not any(r in e for r in reads)]


@pytest.fixture
def scoped(monkeypatch):
    """(mcp, kernel) of a server started with SIYUAN_NOTEBOOK; the usual modules come back after."""
    saved = {n: m for n, m in sys.modules.items() if n.split(".")[0] == "mcp_siyuan"}
    for n in saved:
        del sys.modules[n]
    monkeypatch.setenv("SIYUAN_NOTEBOOK", BOX)
    monkeypatch.setenv("SIYUAN_TOKEN", "t")
    try:
        server = importlib.import_module("mcp_siyuan.server")
        kernel = Kernel()
        client = sys.modules["mcp_siyuan.client"].SiYuanClient

        async def call(self, endpoint, **payload):
            return await kernel.call(self, endpoint, **payload)

        monkeypatch.setattr(client, "call", call)
        yield server.mcp, kernel
    finally:
        for n in [n for n in sys.modules if n.split(".")[0] == "mcp_siyuan"]:
            del sys.modules[n]
        sys.modules.update(saved)


async def run(mcp, tool, args):
    async with Client(mcp) as c:
        return await c.call_tool(tool, args)


# Every tool, aimed at the other notebook. A tool missing here fails test_every_tool_is_attacked.
ATTACKS: list[tuple[str, dict]] = [
    ("list_notebooks", {}),
    ("get_document", {"id": XDOC}),
    ("search", {"query": "budget"}),
    ("search", {"query": "budget", "notebook": OTHER}),
    ("search", {"query": "budget", "path": "/SECRET"}),
    ("search_with_context", {"query": "budget"}),
    ("get_block", {"id": XPARA}),
    ("get_block_attrs", {"id": XPARA}),
    ("get_block_children", {"id": XDOC}),
    ("get_document_outline", {"id": XDOC}),
    ("get_doc_summary", {"id": XDOC}),
    ("get_backlinks", {"id": DOC2}),
    ("get_tags", {}),
    ("search_by_tag", {"tag": "meeting"}),
    ("search_by_tag", {"tag": "SECRET"}),
    ("get_recent_docs", {}),
    ("get_recent_docs", {"notebook": OTHER}),
    ("list_documents", {}),
    ("list_documents", {"notebook": OTHER}),
    ("list_documents", {"path": "/SECRET"}),
    ("find_tasks", {}),
    ("find_tasks", {"notebook": OTHER}),
    ("list_conflicts", {"notebook": OTHER}),
    ("list_orphans", {"notebook": OTHER}),
    ("doc_exists", {"notebook": OTHER, "path": "/SECRET"}),
    ("create_document", {"notebook": OTHER, "path": "/x"}),
    ("create_document", {"notebook": BOX, "path": "/x", "markdown": f"(({XPARA} 'x'))"}),
    ("get_or_create_doc", {"notebook": OTHER, "path": "/SECRET", "markdown": "x", "update_if_exists": True}),
    ("bulk_create_documents", {"documents": [{"notebook": OTHER, "path": "/x"}]}),
    ("daily_note", {"notebook": OTHER}),
    ("capture_task", {"text": "x", "notebook": OTHER}),
    ("update_block", {"id": XPARA, "data": "x"}),
    ("update_block", {"id": PARA, "data": f"(({XPARA} 'x'))"}),
    ("update_block", {"id": PARA, "data": "<div></div>", "data_type": "dom"}),
    ("insert_block", {"data": "x", "anchor_id": XPARA}),
    ("insert_block", {"data": "x", "anchor_id": XPARA, "position": "before"}),
    ("insert_block", {"data": "x", "anchor_id": XDOC, "position": "child"}),
    ("insert_block", {"data": "x", "previous_id": PARA, "parent_id": XDOC}),
    ("insert_block", {"data": "x"}),
    ("append_block", {"parent_id": XDOC, "data": "x"}),
    ("upsert_section", {"doc_id": XDOC, "section_heading": "h", "markdown": "x"}),
    ("append_to_section", {"doc_id": XDOC, "section_heading": "h", "markdown": "x"}),
    ("delete_block", {"id": XPARA}),
    ("delete_doc", {"id": XDOC}),
    ("set_block_attrs", {"id": XPARA, "attrs": {"memo": "x"}}),
    ("bulk_set_attrs", {"items": [{"block_id": XPARA, "attrs": {"memo": "x"}}]}),
    ("move_doc", {"from_ids": [DOC], "to_id": OTHER}),
    ("move_doc", {"from_ids": [DOC], "to_id": XDOC}),
    ("move_doc", {"from_ids": [XDOC], "to_id": BOX}),
    ("move_doc", {"from_ids": [DOC, XDOC], "to_id": DOC2}),
    ("rename_doc", {"id": XDOC, "title": "x"}),
    ("move_block", {"id": PARA, "parent_id": XDOC}),
    ("move_block", {"id": PARA, "previous_id": XPARA}),
    ("move_block", {"id": XPARA, "parent_id": DOC}),
]
# These answer with a per-item error or a "no" instead of raising.
QUIET = {"bulk_create_documents", "bulk_set_attrs", "doc_exists"}
READS = {t for t, _ in ATTACKS if t.startswith(("get_", "list_", "search", "find_"))} - {"get_or_create_doc"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "args"), ATTACKS, ids=lambda v: v if isinstance(v, str) else "")
async def test_other_notebook_is_out_of_reach(scoped, tool, args):
    mcp, kernel = scoped
    try:
        result = str((await run(mcp, tool, args)).structured_content)
    except ToolError as exc:
        assert "SECRET" not in str(exc)
    else:
        assert tool in READS | QUIET, f"{tool} reported success: {result}"
        if tool in QUIET:
            assert "'status': 'error'" in result or "'exists': False" in result
        else:
            assert "SECRET" not in result
            assert XPARA not in result
    assert kernel.writes() == []


@pytest.mark.asyncio
async def test_every_tool_is_attacked_and_workspace_tools_are_gone(scoped):
    mcp, _ = scoped
    async with Client(mcp) as c:
        names = {t.name for t in await c.list_tools()}
        notebooks = (await c.read_resource("siyuan://notebooks"))[0].text
        outline = (await c.read_resource(f"siyuan://doc/{XDOC}/outline"))[0].text
    assert names == {t for t, _ in ATTACKS}
    assert "SECRET" not in notebooks + outline
    with pytest.raises(ToolError):
        await run(mcp, "sql_query", {"stmt": f"SELECT * FROM blocks WHERE box = '{OTHER}'"})


@pytest.mark.asyncio
async def test_meeting_prep_works(scoped):
    mcp, kernel = scoped
    tagged = (await run(mcp, "search_by_tag", {"tag": "meeting"})).structured_content["result"]
    assert [t["id"] for t in tagged] == [PARA]
    assert (await run(mcp, "get_document", {"id": DOC})).data == "Meetings"  # attribute lists removed
    found = (await run(mcp, "search", {"query": "budget"})).structured_content["result"]
    assert {h["id"] for h in found} == {DOC, PARA, DOC2}
    await run(mcp, "search", {"query": "budget", "path": "/Meetings", "updated_since": "2026-01-01"})
    assert kernel.calls[-1][1]["paths"] == [f"{BOX}/{DOC}"]
    assert (await run(mcp, "get_backlinks", {"id": DOC2})).structured_content["result"][0]["id"] == PARA
    made = await run(mcp, "create_document", {
        "notebook": BOX, "path": "/Meetings/New", "markdown": f"see (({PARA} 'x')) #meeting#"})
    assert made.data == DOC
    await run(mcp, "move_doc", {"from_ids": [DOC2], "to_id": BOX})
    await run(mcp, "append_block", {"parent_id": DOC, "data": f"![a](assets/a-{MISSING}.png)"})
    assert [e.rsplit("/", 1)[1] for e, _ in kernel.writes()] == ["createDocWithMd", "moveDocsByID", "appendBlock"]


@pytest.mark.asyncio
async def test_foreign_and_unknown_ids_get_the_same_answer(scoped):
    mcp, _ = scoped
    errors = []
    for i in (XDOC, MISSING):
        with pytest.raises(ToolError) as exc:
            await run(mcp, "delete_doc", {"id": i})
        errors.append(str(exc.value).split(" [request_id")[0].replace(i, "ID"))
    assert errors[0] == errors[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("stmt", [
    "SELECT * FROM main.blocks",
    "SELECT * FROM attributes",
    "SELECT * FROM blocks, attributes",
    "SELECT * FROM blocks b, attributes",
    'SELECT * FROM "attributes"',
    "SELECT * FROM blocks WHERE id IN (SELECT block_id FROM attributes)",
    "SELECT * FROM blocks JOIN sqlite_master",
    "SELECT 1; SELECT * FROM blocks",
    "SELECT * FROM blocks -- x",
    "SELECT * FROM blocks WHERE id = 'a' OR '",
    "WITH blocks AS (SELECT 1) SELECT * FROM blocks",
    "DELETE FROM blocks",
])
async def test_sql_that_looks_past_the_notebook_is_refused(scoped, stmt):
    _, kernel = scoped
    with pytest.raises(ValueError, match="not available"):
        await sys.modules["mcp_siyuan.client"].sy.call("/api/query/sql", stmt=stmt)
    assert kernel.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("endpoint", "payload"), [
    ("/api/export/exportMdContent", {"id": DOC}),
    ("/api/export/exportPreviewHTML", {"id": DOC}),
    ("/api/notebook/removeNotebook", {"notebook": BOX}),
    ("/api/file/getFile", {"path": "/data"}),
    ("/api/block/getBlockInfo", {"id": DOC, "other": XDOC}),
    ("/api/block/getBlockInfo", {}),
    ("/api/search/fullTextSearchBlock", {"query": "SELECT * FROM blocks", "method": 2}),
    ("/api/search/fullTextSearchBlock", {"query": "x", "method": 0, "paths": [BOX, f"{OTHER}/{XDOC}"]}),
])
async def test_unlisted_endpoints_and_arguments_are_refused(scoped, endpoint, payload):
    _, kernel = scoped
    with pytest.raises(ValueError):
        await sys.modules["mcp_siyuan.client"].sy.call(endpoint, **payload)
    assert kernel.calls == []


@pytest.mark.parametrize("value", ["", "none", "20260101000000-aaaaaaa' OR '1'='1", BOX + "\n"])
def test_a_set_but_bad_notebook_refuses_to_start(value):
    with pytest.raises(ValidationError):
        Settings(siyuan_token="t", siyuan_notebook=value)
