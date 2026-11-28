# plmail-mcp

MCP server over plMail's JMAP API (`/jmap/session`, `/jmap/api`), one app
password for every mailbox. Python 3.12+, uv, `mcp` SDK **2.x** (`MCPServer`
from `mcp.server.mcpserver`, not v1's `FastMCP`), httpx.

- Errors meant for the agent must be `JmapError` (a `ToolError`): the SDK
  replaces the text of any other exception with "Error executing tool X".
- The JMAP contract lives in the plMail repo, `src/Jmap/README.md` and
  `src/Jmap/Method/**` — read it there rather than guessing argument names.
- Tools can be switched off per name in the config's `[tools]` table, all on
  by default (jo's choice, 2026-11-28). A new tool needs nothing extra to be
  switchable; `apply_tool_switches` refuses unknown names.
- `tests/smoke.py` is the check: it drives every tool over stdio against a
  throwaway plMail stack (see README). Run it after any tool change.
- Two remotes: `origin` = git.trystop.eu (source, default upstream) and
  `github` = github.com/jo2904/plmail-mcp (public mirror, the one plMail users
  see; git.trystop.eu needs a login to view). Push `main` to both.
- Upstream context: karatektus/pl_mail#246 plans a native MCP server and
  rules out a JMAP proxy; this bridge is presented as a stopgap (docs PR
  karatektus/pl_mail#812). The refused-capability retry in `jmap.py` works
  around karatektus/pl_mail#813 (fix PR #814).
- Commits in French, `scope : description` (global rule).
