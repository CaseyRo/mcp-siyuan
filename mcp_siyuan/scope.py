"""Single-notebook client: every kernel call is checked against one notebook, deny by default.

All tools reach SiYuan through ``sy.call``, so the limit lives here and not in each tool.
An endpoint or argument that is not listed below is refused, which also covers tools added
later. The kernel token itself can read the whole workspace; this class is the boundary.

Export endpoints stay out on purpose: the kernel renders embedded SQL blocks and the text of
referenced blocks while exporting, so a document in this notebook could pull in another one.
"""

from __future__ import annotations

import re
from typing import Any

from mcp_siyuan.client import SiYuanClient, SiYuanError

ID_RE = re.compile(r"^\d{14}-[a-z0-9]{7}$")
# An id on its own, as in ((id 'text')) or data-id="id"; asset names (image-<id>.png) are not refs.
_ID_IN_TEXT_RE = re.compile(r"(?<![\w-])\d{14}-[a-z0-9]{7}(?![\w-])")

# endpoint -> (arguments holding block ids, other arguments a tool may pass)
_BY_ID: dict[str, tuple[set[str], set[str]]] = {
    "/api/attr/getBlockAttrs": ({"id"}, set()),
    "/api/attr/setBlockAttrs": ({"id"}, {"attrs"}),
    "/api/block/appendBlock": ({"parentID"}, {"data", "dataType"}),
    "/api/block/deleteBlock": ({"id"}, set()),
    "/api/block/getBlockDOM": ({"id"}, set()),
    "/api/block/getBlockInfo": ({"id"}, set()),
    "/api/block/getBlockKramdown": ({"id"}, set()),
    "/api/block/getChildBlocks": ({"id"}, set()),
    "/api/block/insertBlock": ({"parentID", "previousID", "nextID"}, {"data", "dataType"}),
    "/api/block/moveBlock": ({"id", "parentID", "previousID"}, set()),
    "/api/block/updateBlock": ({"id"}, {"data", "dataType"}),
    "/api/filetree/moveDocsByID": ({"fromIDs", "toID"}, set()),
    "/api/filetree/removeDocByID": ({"id"}, set()),
    "/api/filetree/renameDocByID": ({"id"}, {"title"}),
}
_IN_NOTEBOOK: dict[str, set[str]] = {
    "/api/filetree/createDailyNote": {"notebook"},
    "/api/filetree/createDocWithMd": {"notebook", "path", "markdown"},
}

_TABLES = ("blocks", "spans", "refs")
_FROM_RE = re.compile(r"\b(?:from|join)\s+([\w.]+)", re.IGNORECASE)
_SQL_REFUSED_RE = re.compile(
    r"""["'`\[;]|--|/\*|\b(?:main|temp)\s*\.|\bfrom\s+\w+(?:\s+(?:as\s+)?\w+)?\s*,""", re.IGNORECASE
)


class NotebookScopeError(ValueError):
    """The call reaches outside the notebook this server is limited to.

    Not a SiYuanError: the delete tools read that as "already gone" and report success.
    """


class ScopedSiYuanClient(SiYuanClient):
    def __init__(self, notebook: str, **kwargs: Any) -> None:
        if not ID_RE.match(notebook):
            raise ValueError("notebook must be a SiYuan notebook id")
        super().__init__(**kwargs)
        self.notebook = notebook

    async def call(self, endpoint: str, **payload: Any) -> Any:
        if endpoint in _BY_ID:
            ids, other = _BY_ID[endpoint]
            self._known_args(endpoint, payload, ids | other)
            await self._check_ids(endpoint, {k: payload[k] for k in ids & payload.keys()})
            await self._check_content(payload)
            return await super().call(endpoint, **payload)
        if endpoint in _IN_NOTEBOOK:
            self._known_args(endpoint, payload, _IN_NOTEBOOK[endpoint])
            if payload.get("notebook") != self.notebook:
                raise NotebookScopeError("This server can only write to its own notebook.")
            await self._check_content(payload)
            return await super().call(endpoint, **payload)
        if endpoint == "/api/query/sql":
            self._known_args(endpoint, payload, {"stmt"})
            return await super().call(endpoint, stmt=self._scoped_sql(payload["stmt"]))
        if endpoint == "/api/search/fullTextSearchBlock":
            self._known_args(
                endpoint, payload, {"query", "method", "types", "page", "pageSize", "orderBy", "paths"}
            )
            if payload.get("method") != 0:  # 2 is raw SQL
                raise NotebookScopeError("Only keyword search is available on this server.")
            paths = payload.pop("paths", None) or [self.notebook]
            if any(p.split("/")[0] != self.notebook for p in paths):
                raise NotebookScopeError("This server can only search its own notebook.")
            data = await super().call(endpoint, **payload, paths=paths) or {}
            return {"blocks": [b for b in data.get("blocks") or [] if b.get("box") == self.notebook]}
        if endpoint == "/api/notebook/lsNotebooks":
            data = await super().call(endpoint) or {}
            return {"notebooks": [n for n in data.get("notebooks") or [] if n.get("id") == self.notebook]}
        if endpoint == "/api/system/bootProgress":
            return await super().call(endpoint)
        raise NotebookScopeError(f"{endpoint} is not available on this single-notebook server.")

    @staticmethod
    def _known_args(endpoint: str, payload: dict[str, Any], allowed: set[str]) -> None:
        if unknown := payload.keys() - allowed:
            raise NotebookScopeError(f"{endpoint}: {sorted(unknown)} not allowed on this server.")

    async def _check_ids(self, endpoint: str, given: dict[str, Any]) -> None:
        ids = [i for v in given.values() for i in (v if isinstance(v, list) else [v]) if i != ""]
        if not ids:
            raise NotebookScopeError(f"{endpoint} needs a block id.")
        for i in ids:
            if i == self.notebook and given.get("toID") == i and i not in given.get("fromIDs", []):
                continue  # moving to the top level of this notebook
            await self._check_id(i)

    async def _check_id(self, block_id: Any) -> None:
        """Same answer for a foreign and an unknown id, so ids cannot be probed."""
        box = None
        if isinstance(block_id, str) and ID_RE.fullmatch(block_id):
            try:
                info = await super().call("/api/block/getBlockInfo", id=block_id)
                box = info.get("box") if isinstance(info, dict) else None
            except SiYuanError as exc:
                if exc.retryable:
                    raise
        if box != self.notebook:
            raise NotebookScopeError(f"Block {block_id} not found in this server's notebook.")

    async def _check_content(self, payload: dict[str, Any]) -> None:
        """The kernel copies the text of a referenced block into the index: refuse foreign refs."""
        if payload.get("dataType", "markdown") != "markdown":
            raise NotebookScopeError("Only markdown content is accepted on this server.")
        text = f"{payload.get('data', '')}\n{payload.get('markdown', '')}"
        for i in sorted(set(_ID_IN_TEXT_RE.findall(text)) - {self.notebook}):
            await self._check_id(i)

    def _scoped_sql(self, stmt: str) -> str:
        """Shadow the tables with this notebook's rows; refuse what could look past the shadow."""
        bare = re.sub(r"'[^']*'", " ? ", stmt)
        tables = {t.lower() for t in _FROM_RE.findall(bare)}
        if (
            not re.match(r"\s*select\b", bare, re.IGNORECASE)
            or _SQL_REFUSED_RE.search(bare)
            or not tables <= set(_TABLES)
        ):
            raise NotebookScopeError("This query is not available on this single-notebook server.")
        views = ", ".join(
            f"{t} AS (SELECT * FROM main.{t} WHERE box = '{self.notebook}')" for t in _TABLES
        )
        return f"WITH {views} {stmt}"
