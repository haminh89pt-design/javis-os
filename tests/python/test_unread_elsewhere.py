"""The bell lists unread chats of the OTHER brains only (owner, 22/11/2026), with the last answer for its preview."""
from _paths import ROOT, SERVER  # noqa: F401
import tempfile
import time
from pathlib import Path

from sessions import SessionStore


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    store = SessionStore(Path(tmp) / "sessions.db")

    def chat(brain, channel="web", answer="Done."):
        sid = store.create_session(brain=brain, channel=channel)
        store.append_message(sid, "user", "Question")
        if answer:
            store.append_message(sid, "assistant", answer)
        return sid

    here = chat("/here")
    there = chat("/there", answer="Which period should it cover?")
    # Auto-saved memory note appended after the real reply must not hide the real answer or its question mark.
    store.append_message(there, "assistant", 'Đã cập nhật: Ghi nhớ\n<!-- JAVIS_NHO: {"items": []} -->')
    # Reminder status cards alone must not spam the bell as an unread chat reply.
    rem_only = chat("/there", answer='<!-- JAVIS_VIEC: {"kind": "reminder", "status": "done"} -->')
    read = chat("/there")
    store.mark_read(read)
    chat("/there", answer="")                      # no answer yet: nothing to tell
    chat("/there", channel="telegram")             # read where it happened
    chat("/there", channel="team:group")           # belongs to the Team page
    partner = chat("/there", channel="agent:writer")
    chat("/there", channel="coding:repo")         # opens on its own page, not from the bell
    archived = chat("/there")
    store.archive(archived)

    rows = store.unread_elsewhere(["/here"], since=0)
    ids = {r["id"] for r in rows}
    assert ids == {there, partner}, ids
    assert rem_only not in ids, "Reminder status cards alone do not ring the bell"
    assert here not in ids, "The brain on screen keeps its red dots only"
    row = next(r for r in rows if r["id"] == there)
    assert row["brain"] == "/there"
    assert row["last_answer"] == "Which period should it cover?"

    assert {r["id"] for r in store.unread_elsewhere(["/here"], since=0, skip=[there])} == {partner}, "Running chats skip"
    assert store.unread_elsewhere(["/here"], since=time.time() + 60) == [], "Old answers no longer ring"

    store.mark_read(there)
    assert {r["id"] for r in store.unread_elsewhere(["/here"], since=0)} == {partner}, "Reading it clears the card"

print("ok")
