"""A small JMAP client for plMail: the Session, and method calls against it.

plMail names one JMAP account per connected mailbox (IMAP, Gmail, Outlook…),
all reachable with the one app password. Calendars and contacts are served
from the session's primary account for their capability, not per mailbox.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from .config import Config

MAIL = "urn:ietf:params:jmap:mail"


class JmapError(ToolError):
    """A method-level or request-level JMAP error, worded for the agent.

    A ToolError, because the MCP SDK hides the text of any other exception
    from the client: the agent would only see "Error executing tool".
    """


class JmapClient:
    def __init__(self, config: Config) -> None:
        self._config = config
        self._http = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {config.token}", "Accept": "application/json"},
            timeout=config.timeout,
            verify=config.verify_tls,
            follow_redirects=True,
        )
        self._session: dict[str, Any] | None = None
        self._lock = asyncio.Lock()
        # The Session advertises capabilities the API then refuses in `using`
        # (urn:plmail:params:jmap:push answers HTTP 400 "not supported"), so
        # whatever the API turns down once is left out from then on.
        self._refused: set[str] = set()

    @property
    def config(self) -> Config:
        return self._config

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- session ---------------------------------------------------------

    async def session(self, refresh: bool = False) -> dict[str, Any]:
        async with self._lock:
            if self._session is None or refresh:
                response = await self._send("GET", f"{self._config.url}/jmap/session")
                self._raise_for(response)
                self._session = response.json()
            return self._session

    async def accounts(self) -> dict[str, dict[str, Any]]:
        return (await self.session())["accounts"]

    async def mail_account_ids(self) -> list[str]:
        return [aid for aid, acc in (await self.accounts()).items() if MAIL in acc.get("accountCapabilities", {})]

    async def primary(self, capability: str) -> str:
        session = await self.session()
        aid = session.get("primaryAccounts", {}).get(capability)
        if aid is None:
            raise JmapError(f"this plMail server has no account for {capability}")
        return aid

    async def resolve_account(self, account: str | None, *, required: bool) -> list[str]:
        """Turn the agent's account argument into JMAP account ids.

        Accepts an account id, the account's name (its address) or a unique
        substring of it. None means every mail account, unless the caller
        needs exactly one and there is more than one to choose from.
        """
        accounts = await self.accounts()
        mail_ids = await self.mail_account_ids()
        if account is None or account == "":
            if required and len(mail_ids) != 1:
                names = ", ".join(f"{accounts[i]['name']} (id {i})" for i in mail_ids)
                raise JmapError(f"several mail accounts; say which one: {names}")
            return mail_ids
        if account in accounts:
            return [account]
        needle = account.lower()
        exact = [i for i in mail_ids if accounts[i]["name"].lower() == needle]
        if exact:
            return exact[:1]
        partial = [i for i in mail_ids if needle in accounts[i]["name"].lower()]
        if len(partial) == 1:
            return partial
        names = ", ".join(f"{accounts[i]['name']} (id {i})" for i in mail_ids)
        if not partial:
            raise JmapError(f"no mail account matches {account!r}; accounts: {names}")
        raise JmapError(f"{account!r} matches several accounts; accounts: {names}")

    # -- calls -----------------------------------------------------------

    async def request(self, method_calls: list[list[Any]], using: list[str] | None = None) -> list[list[Any]]:
        """Send method calls as-is and return the raw methodResponses."""
        session = await self.session()
        explicit = using is not None
        url = session.get("apiUrl") or f"{self._config.url}/jmap/api"
        while True:
            if not explicit:
                using = sorted(set(session["capabilities"]) - self._refused)
            response = await self._send("POST", url, json={"using": using, "methodCalls": method_calls})
            refused = self._refused_capability(response)
            if refused and not explicit and refused not in self._refused:
                self._refused.add(refused)
                continue
            break
        self._raise_for(response)
        body = response.json()
        if body.get("sessionState") and body["sessionState"] != session.get("state"):
            # Accounts were added or removed since we read the Session.
            self._session = None
        return body["methodResponses"]

    async def call(self, *calls: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """Run calls in one request; return each result, raising on an error.

        Call i is tagged "c<i>", so later calls can back-reference earlier
        ones with {"resultOf": "c0", ...}.
        """
        method_calls = [[name, args, f"c{i}"] for i, (name, args) in enumerate(calls)]
        results: list[dict[str, Any]] = []
        for name, args, _tag in await self.request(method_calls):
            if name == "error":
                detail = args.get("description") or args.get("detail") or ""
                raise JmapError(f"{args.get('type', 'error')}: {detail}".rstrip(": "))
            results.append(args)
        return results

    # -- blobs -----------------------------------------------------------

    async def download(self, account_id: str, blob_id: str, limit: int) -> bytes:
        template = (await self.session())["downloadUrl"]
        url = template
        for key, value in (("accountId", account_id), ("blobId", blob_id), ("name", "file"),
                           ("type", "application/octet-stream")):
            url = url.replace("{" + key + "}", quote(value, safe=""))
        response = await self._send("GET", url)
        self._raise_for(response)
        if len(response.content) > limit:
            raise JmapError(f"the file is over {limit // 1_000_000} MB")
        return response.content

    async def upload(self, account_id: str, data: bytes, content_type: str) -> str:
        """Stage a file on plMail; returns the blobId a draft attaches."""
        url = (await self.session())["uploadUrl"].replace("{accountId}", quote(account_id, safe=""))
        response = await self._send("POST", url, content=data, headers={"Content-Type": content_type})
        self._raise_for(response)
        return response.json()["blobId"]

    async def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise JmapError(f"cannot reach plMail at {self._config.url}: {exc.__class__.__name__}: {exc}") from exc

    @staticmethod
    def _refused_capability(response: httpx.Response) -> str | None:
        if response.status_code != 400:
            return None
        try:
            detail = str(response.json().get("detail", ""))
        except ValueError:
            return None
        m = re.match(r'Capability "([^"]+)" is not supported', detail)
        return m.group(1) if m else None

    @staticmethod
    def _raise_for(response: httpx.Response) -> None:
        if response.status_code == 401:
            raise JmapError("plMail refused the app password (revoked, or for another server)")
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text[:300]
            raise JmapError(f"HTTP {response.status_code}: {detail}")


def set_failures(result: dict[str, Any]) -> dict[str, Any]:
    """The notCreated / notUpdated / notDestroyed part of a /set answer."""
    return {k: v for k in ("notCreated", "notUpdated", "notDestroyed") if (v := result.get(k))}


def ordered(items: list[dict[str, Any]], ids: list[str]) -> list[dict[str, Any]]:
    """/get answers in its own order; put it back in the /query order."""
    by_id = {item["id"]: item for item in items}
    return [by_id[i] for i in ids if i in by_id]
