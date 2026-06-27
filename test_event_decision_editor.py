import tempfile
from pathlib import Path

from event_decision_editor import (
    ChainDocument,
    ChainNode,
    build_decisions_text,
    build_events_text,
    write_chain_files,
    _event_definition_ids,
)


def test_event_option_emits_chained_actions():
    doc = ChainDocument("CAU", "cau_chain", "CAU Chain")
    event = ChainNode(
        "event_1",
        "event",
        "Start",
        data={
            "receiver": "CAU",
            "event_title": "Start",
            "event_desc": "Start desc",
            "options": ["Go"],
        },
        links=[{"output": "option_1", "target": "action_1"}],
    )
    action_1 = ChainNode(
        "action_1",
        "action",
        "Political Power",
        data={"action_type": "add_political_power", "target": "CAU", "amount": "50"},
        links=[{"output": "next", "target": "action_2"}],
    )
    action_2 = ChainNode(
        "action_2",
        "action",
        "Manpower",
        data={"action_type": "add_manpower", "target": "CAU", "amount": "1000"},
    )
    doc.nodes = [event, action_1, action_2]

    text = build_events_text(doc)

    assert "add_political_power = 50" in text
    assert "add_manpower = 1000" in text
    assert text.index("add_political_power = 50") < text.index("add_manpower = 1000")


def test_decision_visible_available_complete_and_cancel_outputs():
    doc = ChainDocument("CAU", "cau_chain", "CAU Chain")
    decision = ChainNode(
        "decision_1",
        "decision",
        "Secure Maryland",
        data={
            "decision_id": "cau_secure_maryland",
            "title": "Secure Maryland",
            "desc": "Finish the campaign.",
        },
        links=[
            {"output": "visible", "target": "trigger_visible"},
            {"output": "available", "target": "trigger_available"},
            {"output": "complete", "target": "action_complete"},
            {"output": "cancel", "target": "action_cancel"},
        ],
    )
    trigger_visible = ChainNode(
        "trigger_visible",
        "trigger",
        "At War",
        data={"trigger_type": "at_war", "country_a": "CAU", "country_b": "USA"},
    )
    trigger_available = ChainNode(
        "trigger_available",
        "trigger",
        "Controls State",
        data={"trigger_type": "controls_state", "country": "CAU", "state": "361 - Maryland"},
    )
    action_complete = ChainNode(
        "action_complete",
        "action",
        "Transfer",
        data={"action_type": "transfer_state", "to_tag": "CAU", "states": ["361"]},
    )
    action_cancel = ChainNode(
        "action_cancel",
        "action",
        "Cleanup Flag",
        data={"action_type": "set_country_flag", "target": "CAU", "flag": "cau_cancelled"},
    )
    doc.nodes = [decision, trigger_visible, trigger_available, action_complete, action_cancel]

    text = build_decisions_text(doc)

    assert "visible = {" in text
    assert "has_war_with = USA" in text
    assert "available = {" in text
    assert "is_controlled_by = CAU" in text
    assert "complete_effect = {" in text
    assert "transfer_state = 361" in text
    assert "cancel_effect = {" in text
    assert "set_country_flag = cau_cancelled" in text


def _simple_chain(tag="CAU", namespace="cau_chain"):
    doc = ChainDocument(tag, namespace, f"{tag} Chain")
    doc.nodes = [
        ChainNode(
            "event_1", "event", "Start",
            data={"receiver": tag, "event_title": "Start", "event_desc": "Start desc", "options": ["Go"]},
        )
    ]
    return doc


def test_write_chain_files_blocks_duplicate_event_id():
    """A chain must not be saved if its event id already exists in another
    events file -- HOI4 logs duplicate ids as 'This might crash the game' and
    crashes on load (the ProjectFrance pre_franco_prussian.1 / .10 crash)."""
    doc = _simple_chain()
    # Discover the event id this chain will generate.
    chain_ids = _event_definition_ids(build_events_text(doc))
    assert chain_ids, "chain should define at least one event id"
    dup_id = sorted(chain_ids)[0]

    with tempfile.TemporaryDirectory() as d:
        mod_root = Path(d)
        events = mod_root / "events"
        events.mkdir()
        # A *different* file already defines the same id (e.g. a hand-authored
        # or AI-pasted chain), exactly like the crash we are guarding against.
        (events / "preexisting_events.txt").write_text(
            f"add_namespace = {doc.namespace}\n"
            f"country_event = {{\n\tid = {dup_id}\n\tis_triggered_only = yes\n"
            f"\toption = {{ name = {dup_id}.a }}\n}}\n",
            encoding="utf-8",
        )
        raised = False
        try:
            write_chain_files(doc, mod_root)
        except ValueError as exc:
            raised = True
            assert "duplicate event id" in str(exc).lower()
            assert dup_id in str(exc)
        assert raised, "write_chain_files must refuse a colliding event id"
        # The colliding chain file must NOT have been written.
        assert not (events / f"{doc.tag.lower()}_events.txt").exists()


def test_write_chain_files_allows_unique_event_id():
    """The guard must not block a normal save when ids do not collide."""
    doc = _simple_chain()
    with tempfile.TemporaryDirectory() as d:
        mod_root = Path(d)
        (mod_root / "events").mkdir()
        written = write_chain_files(doc, mod_root)
        assert any(p.name == f"{doc.tag.lower()}_events.txt" for p in written)


def test_inline_event_reference_is_not_a_definition():
    """Inline `country_event = { id = x.1 hours = 6 }` references must never be
    treated as definitions, or the guard would raise false positives."""
    text = (
        "country_event = {\n\tid = x.9\n"
        "\timmediate = { country_event = { id = x.1 hours = 6 } }\n"
        "\toption = { name = x.9.a }\n}\n"
    )
    assert _event_definition_ids(text) == {"x.9"}


if __name__ == "__main__":
    test_event_option_emits_chained_actions()
    test_decision_visible_available_complete_and_cancel_outputs()
    test_write_chain_files_blocks_duplicate_event_id()
    test_write_chain_files_allows_unique_event_id()
    test_inline_event_reference_is_not_a_definition()
    print("event_decision_editor generator tests passed")
