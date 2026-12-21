"""
tests/test_conversation_manager.py — unit tests for the persistent
conversation store. Run:  python -m pytest tests/test_conversation_manager.py -q
(or python tests/test_conversation_manager.py)
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from memory import conversation_manager as cm


def _fresh_store():
    tmp = Path(tempfile.mkdtemp(prefix="jarvis_conv_test_"))
    cm.set_storage_dir(tmp)
    return tmp


def test_new_conversation_is_lazy():
    """Clicking 'New Conversation' repeatedly must not create files."""
    _fresh_store()
    a = cm.new_conversation()
    b = cm.new_conversation()
    assert a == b, "pending empty conversation should be reused"
    assert list(cm.list_conversations()) == []
    assert not list(cm.CONV_DIR.glob("conv_*.json"))


def test_first_message_materialises_and_titles():
    _fresh_store()
    cid = cm.new_conversation()
    cm.record_turn("user", "Why is my Flask app giving a Werkzeug error?")
    metas = cm.list_conversations()
    assert len(metas) == 1
    m = metas[0]
    assert m["id"] == cid
    assert m["count"] == 1
    assert "Flask" in m["title"]
    conv = cm.load_conversation(cid)
    assert conv["messages"][0]["role"] == "user"
    assert conv["messages"][0]["content"].startswith("Why is my Flask")


def test_autosave_before_reply_and_role_normalisation():
    _fresh_store()
    cm.new_conversation()
    cm.record_turn("user", "hello jarvis")           # saved immediately
    cm.record_turn("ai",    "Hello, sir.")           # legacy 'ai' → 'assistant'
    conv = cm.load_conversation(cm.get_active())
    roles = [m["role"] for m in conv["messages"]]
    assert roles == ["user", "assistant"]
    # both turns already on disk (no flush needed) — crash-safe


def test_title_generated_once_and_rename_persists():
    _fresh_store()
    cm.new_conversation()
    cm.record_turn("user", "Help me build a screen-aware AI agent")
    cm.record_turn("user", "second message should not change the title")
    cid = cm.get_active()
    t1 = cm.load_conversation(cid)["title"]
    assert "Screen" in t1 or "Screen-Aware" in t1
    assert cm.rename_conversation(cid, "Mission Control")
    assert cm.load_conversation(cid)["title"] == "Mission Control"
    assert cm.list_conversations()[0]["title"] == "Mission Control"


def test_rename_invalid_targets_are_safe():
    _fresh_store()
    cm.new_conversation()
    cm.record_turn("user", "hi")
    assert not cm.rename_conversation("conv_doesnotexist", "x")
    assert not cm.rename_conversation(cm.get_active(), "   ")


def test_multiple_conversations_and_switching():
    _fresh_store()
    # distinct fake timestamps so 'most recently updated first' is deterministic
    counter = [0]
    from datetime import datetime, timedelta
    def fake_now():
        counter[0] += 1
        return (datetime(2026, 9, 8, 12, 0, 0)
                + timedelta(seconds=counter[0])).isoformat(timespec="seconds")
    real_now = cm._now_iso
    cm._now_iso = fake_now
    try:
        c1 = cm.new_conversation()
        cm.record_turn("user", "leetcode arrays question")
        c2 = cm.new_conversation()
        cm.record_turn("user", "flask server crashing")
        assert c1 != c2
        assert cm.set_active(c1)
        cm.record_turn("assistant", "continuing chat one")
        assert cm.load_conversation(c1)["messages"][-1]["content"] == "continuing chat one"
        assert cm.load_conversation(c2)["messages"][-1]["role"] == "user"
        metas = cm.list_conversations()
        assert metas[0]["id"] == c1, "most recently updated first"
    finally:
        cm._now_iso = real_now


def test_search_matches_title_and_messages():
    _fresh_store()
    cm.new_conversation()
    cm.record_turn("user", "why is my flask server crashing")
    cm.new_conversation()
    cm.record_turn("user", "give me leetcode questions for arrays")
    by_title = cm.search_conversations("flask")
    assert len(by_title) == 1 and "Flask" in by_title[0]["title"]
    by_msg = cm.search_conversations("arrays")
    assert len(by_msg) == 1 and "Array" in by_msg[0]["title"]
    assert cm.search_conversations("") == []
    assert cm.search_conversations("quantum-teleportation") == []


def test_delete_switches_active_and_never_touches_others():
    _fresh_store()
    c1 = cm.new_conversation()
    cm.record_turn("user", "conversation one")
    c2 = cm.new_conversation()
    cm.record_turn("user", "conversation two")
    assert cm.get_active() == c2
    new_active = cm.delete_conversation(c2)
    assert new_active == c1
    assert cm.get_active() == c1
    assert cm.load_conversation(c1) is not None
    assert cm.load_conversation(c2) is None
    # deleting the last one leaves a fresh pending conversation
    cm.delete_conversation(c1)
    assert cm.list_conversations() == []
    assert cm.get_active()  # pending id survives


def test_context_block_follows_active_conversation():
    _fresh_store()
    c1 = cm.new_conversation()
    cm.record_turn("user", "I am building a desktop AI agent")
    cm.record_turn("assistant", "Great. Let's start with screen awareness.")
    c2 = cm.new_conversation()
    cm.record_turn("user", "totally unrelated topic about pasta")
    ctx2 = cm.build_context_block(c2)
    assert "pasta" in ctx2 and "screen awareness" not in ctx2
    ctx1 = cm.build_context_block(c1)
    assert "screen awareness" in ctx1
    assert "[END CONVERSATION CONTEXT]" in ctx1
    cm.set_active(c1)
    assert "desktop AI agent" in cm.build_context_block()
    # empty conversation → no context
    cm.new_conversation()
    assert cm.build_context_block() is None


def test_context_block_caps_history_length():
    _fresh_store()
    cid = cm.new_conversation()
    for i in range(40):
        cm.record_turn("user", f"turn number {i}")
    ctx = cm.build_context_block(cid, max_turns=6)
    assert "turn number 39" in ctx
    assert "turn number 32" not in ctx


def test_corrupt_file_is_quarantined_not_fatal():
    _fresh_store()
    cid = cm.new_conversation()
    cm.record_turn("user", "survivor conversation")
    bad = cm.new_conversation()
    cm.record_turn("user", "doomed conversation")
    # corrupt the doomed file on disk
    p = cm.CONV_DIR / f"{bad}.json"
    p.write_text("{ this is not json", encoding="utf-8")
    metas = cm.list_conversations()
    assert len(metas) == 1 and metas[0]["id"] == cid, "corrupt file skipped"
    assert cm.load_conversation(bad) is None
    assert not p.exists() and (cm.CONV_DIR / f"{bad}.json.corrupt").exists()


def test_invalid_ids_are_rejected_safely():
    _fresh_store()
    assert cm.load_conversation("../escape") is None
    assert cm.set_active("../escape") is False
    assert cm.delete_conversation("../escape") == cm.get_active()
    assert cm.load_conversation(None) is None


def test_legacy_chat_history_migration():
    tmp = _fresh_store()
    legacy = tmp / "memory" / "chat_history"
    legacy.mkdir(parents=True, exist_ok=True)
    f = legacy / "session_20260907_101500.jsonl"
    f.write_text(
        '{"t": "2026-09-07T10:15:00", "role": "user", "text": "debugging flask app"}\n'
        '{"t": "2026-09-07T10:15:05", "role": "ai",   "text": "checking the traceback"}\n',
        encoding="utf-8")
    cm.set_storage_dir(tmp)                  # force reload → triggers migration
    metas = cm.list_conversations()
    assert len(metas) == 1
    assert "Flask" in metas[0]["title"]
    conv = cm.load_conversation(metas[0]["id"])
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    assert conv["messages"][0]["content"] == "debugging flask app"
    assert (cm.CONV_DIR / "_migrated.flag").exists()


def test_active_id_survives_restart():
    tmp = _fresh_store()
    cm.new_conversation()
    cm.record_turn("user", "persist me")
    saved_active = cm.get_active()
    # simulate a fresh process on the same storage dir
    cm.set_storage_dir(tmp)
    assert cm.get_active() == saved_active
    assert cm.load_conversation(saved_active)["messages"][0]["content"] == "persist me"


def test_ui_state_roundtrip():
    tmp = _fresh_store()
    cm.save_ui_state({"sidebar_expanded": False})
    cm.set_storage_dir(tmp)
    assert cm.load_ui_state().get("sidebar_expanded") is False


if __name__ == "__main__":
    import traceback
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS  {name}")
            except Exception:
                fails += 1
                print(f"FAIL  {name}")
                traceback.print_exc()
    print("— all passed —" if not fails else f"— {fails} FAILED —")
    sys.exit(1 if fails else 0)
