"""End-to-end smoke test: start the server over stdio and drive every tool.

Run against a throwaway plMail (it creates drafts, contacts and events):

    PLMAIL_URL=http://127.0.0.1:8001 PLMAIL_TOKEN_FILE=… uv run python tests/smoke.py
"""

import asyncio
import json
import os
import sys

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def main() -> int:
    params = StdioServerParameters(command="uv", args=["run", "plmail-mcp", "serve"], env=dict(os.environ))
    failures = 0
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        tools = {t.name for t in (await s.list_tools()).tools}
        print(f"{len(tools)} tools:", ", ".join(sorted(tools)))

        async def call(tool, /, **args):
            nonlocal failures
            r = await s.call_tool(tool, args)
            text = "".join(c.text for c in r.content if getattr(c, "type", "") == "text")
            data = r.structured_content
            if r.is_error:
                failures += 1
            print(f"\n## {tool} {json.dumps(args, ensure_ascii=False)[:120]}  {'ERROR' if r.is_error else 'ok'}")
            print(text[:600])
            if isinstance(data, dict) and set(data) == {"result"}:
                data = data["result"]
            return data if data is not None else text

        acc = await call("list_accounts")
        account = acc["mailAccounts"][0]["id"]
        await call("list_mailboxes")
        found = await call("search_emails", limit=3)
        await call("search_emails", text="hotel", unread_only=False)
        await call("search_emails", mailbox="Travel", after="2020-01-01")
        tabs = await call("list_tabs")
        await call("search_emails", tab=tabs[-1]["name"], limit=3)
        await call("search_emails", tab="primary", unread_only=True, limit=3)
        second = await call("search_emails", limit=2, offset=1)
        if [m["id"] for m in second["emails"]] != [m["id"] for m in found["emails"][1:3]] or second["total"] != found["total"]:
            failures += 1
            print("FAIL: offset does not page")
        first = found["emails"][0]
        await call("move_to_tab", account=first["account"], thread_id=first["threadId"], tab=tabs[-1]["name"])
        moved = await call("read_email", account=first["account"], email_id=first["id"], max_chars=10)
        if moved["tab"] != tabs[-1]["name"]:
            failures += 1
            print("FAIL: conversation not moved to the tab")
        await call("move_to_tab", account=first["account"], thread_id=first["threadId"], tab="primary")
        await call("read_email", account=first["account"], email_id=first["id"], max_chars=300)
        await call("read_thread", account=first["account"], thread_id=first["threadId"], max_chars_per_email=200)
        await call("update_emails", account=account, email_ids=[first["id"]], seen=True, flagged=True)
        await call("update_emails", account=account, email_ids=[first["id"]], flagged=False, add_labels=["Receipts"])
        await call("update_emails", account=account, email_ids=[first["id"]], remove_labels=["Receipts"])
        await call("update_emails", account=account, email_ids=[first["id"]], pinned=True)
        pinned = await call("search_emails", pinned_only=True, flagged_only=False)
        if first["id"] not in [m["id"] for m in pinned["emails"]]:
            failures += 1
            print("FAIL: pinned mail not found")
        await call("update_emails", account=account, email_ids=[first["id"]], pinned=False)
        root = os.environ["PLMAIL_ATTACHMENTS_DIR"]
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, "smoke.txt"), "w") as fh:
            fh.write("smoke attachment")
        att = await call("create_draft", account=account, to="test@example.org", subject="att", body="x",
                         attachments=["smoke.txt"])
        opened = await call("get_attachment", account=account, email_id=att["id"], attachment="smoke.txt")
        if "smoke attachment" not in str(opened):
            failures += 1
            print("FAIL: attachment did not come back")
        for outside in ("/etc/hostname", "../x"):
            await call("create_draft", account=account, to="test@example.org", subject="att", body="x",
                       attachments=[outside])  # expected error
            failures -= 1
        await call("trash_emails", account=account, email_ids=[att["id"]])
        await call("create_mailbox", account=account, name="SmokeBox")
        await call("create_mailbox", account=account, name="SmokeChild", parent="SmokeBox")
        await call("rename_mailbox", account=account, mailbox="SmokeChild", new_name="SmokeKid")
        await call("delete_mailbox", account=account, mailbox="SmokeBox")  # has a sub-folder
        for box in ("SmokeKid", "SmokeBox"):
            gone = await call("delete_mailbox", account=account, mailbox=box)
            if not gone["deleted"]:
                failures += 1
                print("FAIL: folder not deleted")
        await call("list_identities")
        draft = await call("create_draft", account=account, body="Merci, à bientôt.", reply_to_email_id=first["id"])
        await call("send_draft", account=account, email_id=draft["id"], delay_seconds=3600)
        await call("cancel_send", account=account, email_id=draft["id"])
        sent = await call("send_email", account=account, to="Test <test@example.org>", subject="smoke", body="hello", delay_seconds=3600)
        await call("cancel_send", account=account, email_id=sent["id"])
        await call("snooze_thread", account=account, thread_id=first["threadId"], until="2030-01-01T09:00:00")
        await call("snooze_thread", account=account, thread_id=first["threadId"], until=None)
        await call("move_thread", account=account, thread_id=first["threadId"], mailbox="inbox")
        await call("trash_emails", account=account, email_ids=[draft["id"]])
        await call("find_contacts", query="Fischer")
        await call("suggest_recipients", query="ma")
        c = await call("save_contact", contact={"givenName": "Smoke", "familyName": "Test",
                                                "emails": [{"email": "smoke@example.org", "label": "work", "isPrimary": True}]})
        cid = c["created"]["id"]
        await call("save_contact", contact_id=cid, contact={"jobTitle": "Tester"})
        await call("delete_contact", contact_id=cid)
        await call("list_calendars")
        await call("list_events", after="2026-11-01", before="2027-01-01", limit=3)
        e = await call("save_event", event={"title": "Smoke event", "start": "2026-12-03T09:30:00",
                                            "duration": "PT45M", "timeZone": "Europe/Paris"})
        eid = e["created"]["id"]
        await call("save_event", event_id=eid, event={"title": "Smoke event (moved)"})
        await call("delete_event", event_id=eid)
        tpl = await call("list_templates")
        if tpl:
            await call("render_template", template_id=tpl[0]["id"], account=account,
                       recipient_email="ann@example.org", recipient_name="Ann Lee")
        await call("jmap", method_calls=[["Core/echo", {"hello": True}, "e"]])
        await call("read_email", account=account, email_id="999999")  # expected error
        failures -= 1
    print(f"\nfailures: {failures}")
    return 1 if failures else 0


sys.exit(asyncio.run(main()))
