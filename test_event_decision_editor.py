from event_decision_editor import (
    ChainDocument,
    ChainNode,
    build_decisions_text,
    build_events_text,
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


if __name__ == "__main__":
    test_event_option_emits_chained_actions()
    test_decision_visible_available_complete_and_cancel_outputs()
    print("event_decision_editor generator tests passed")
