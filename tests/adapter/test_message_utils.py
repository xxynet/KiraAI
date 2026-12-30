import warnings
from dataclasses import asdict, fields, replace

import pytest

from core.chat.message_elements import Sticker, Text
from core.chat.message_utils import (
    KiraIMMessage,
    KiraMessageBatchEvent,
    KiraMessageEvent,
    MessageChain,
)
from core.chat.session import Group, Session, User

# ── MessageChain basics ─────────────────────────────────────────────

def test_chain_init_empty():
    c = MessageChain()
    assert c.is_empty()
    assert len(c) == 0
    assert bool(c) is False


def test_chain_init_with_elements():
    t1 = Text("a")
    t2 = Text("b")
    c = MessageChain([t1, t2])
    assert len(c) == 2
    assert bool(c) is True


def test_chain_getitem():
    t = Text("x")
    c = MessageChain([t])
    assert c[0] is t


def test_chain_setitem():
    t1 = Text("a")
    t2 = Text("b")
    c = MessageChain([t1])
    c[0] = t2
    assert c[0] is t2


def test_chain_delitem():
    c = MessageChain([Text("a"), Text("b")])
    del c[0]
    assert len(c) == 1
    assert c[0].text == "b"


def test_chain_contains():
    t = Text("hi")
    c = MessageChain([t])
    assert t in c
    assert Text("no") not in c


def test_chain_iter():
    elems = [Text("a"), Text("b")]
    c = MessageChain(elems)
    assert list(c) == elems


def test_chain_copy():
    t = Text("orig")
    c1 = MessageChain([t])
    c2 = c1.__copy__()
    assert c1 is not c2
    assert c1[0] is c2[0]
    assert len(c2) == 1


# ── MessageChain + operator ─────────────────────────────────────────

def test_chain_add_chain():
    c1 = MessageChain([Text("a")])
    c2 = MessageChain([Text("b")])
    c3 = c1 + c2
    assert len(c3) == 2
    assert c3[0].text == "a"
    assert c3[1].text == "b"


def test_chain_add_element():
    c1 = MessageChain([Text("a")])
    c2 = c1 + Text("b")
    assert len(c2) == 2
    assert c2[1].text == "b"


def test_chain_add_list():
    c1 = MessageChain([Text("a")])
    c2 = c1 + [Text("b"), Text("c")]
    assert len(c2) == 3


def test_chain_add_unsupported():
    c = MessageChain()
    with pytest.raises(TypeError):
        c + "string"


# ── MessageChain += operator ────────────────────────────────────────

def test_chain_iadd_chain():
    c = MessageChain([Text("a")])
    c += MessageChain([Text("b")])
    assert len(c) == 2


def test_chain_iadd_element():
    c = MessageChain([Text("a")])
    c += Text("b")
    assert len(c) == 2
    assert c[1].text == "b"


def test_chain_iadd_list():
    c = MessageChain()
    c += [Text("x")]
    assert len(c) == 1


def test_chain_iadd_unsupported():
    c = MessageChain()
    result = c.__iadd__("bad")
    assert result is NotImplemented


# ── MessageChain helper methods ─────────────────────────────────────

def test_chain_append():
    c = MessageChain()
    c.append(Text("x"))
    assert len(c) == 1


def test_chain_extend():
    c = MessageChain()
    c.extend([Text("a"), Text("b")])
    assert len(c) == 2


def test_chain_builder_text():
    c = MessageChain()
    c.text("hello")
    assert c[0].text == "hello"


def test_chain_builder_at():
    c = MessageChain()
    c.at("123", "Alice")
    assert c[0].pid == "123"


def test_chain_builder_emoji():
    c = MessageChain()
    c.emoji("e1")
    assert c[0].emoji_id == "e1"


def test_chain_builder_notice():
    c = MessageChain()
    c.notice("test notice")
    assert c[0].text == "test notice"


def test_chain_builder_poke():
    c = MessageChain()
    c.poke("user1")
    assert c[0].pid == "user1"


def test_chain_builder_sticker():
    c = MessageChain()
    c.message_list.append(Sticker(sticker_id="s1", sticker="https://example.com/sticker.png"))
    assert c[0].sticker_id == "s1"


def test_chain_builder_record():
    c = MessageChain()
    c.record("https://example.com/audio.mp3")
    assert c[0].file == "https://example.com/audio.mp3"


def test_chain_builder_reply_empty():
    c = MessageChain()
    c.reply("msg_1")
    assert len(c) == 1
    assert c[0].message_id == "msg_1"


def test_chain_builder_reply_non_empty():
    c = MessageChain([Text("hi")])
    c.reply("msg_1")
    assert len(c) == 1


# ── MessageChain repr ───────────────────────────────────────────────

def test_chain_repr():
    c = MessageChain([Text("a")])
    assert "MessageChain" in repr(c)


# ── KiraIMMessage ───────────────────────────────────────────────────

def test_im_message_is_group():
    msg = KiraIMMessage(
        message_id="m1", self_id="bot",
        chain=MessageChain(), timestamp=0,
        group=Group(group_id="g1"),
    )
    assert msg.is_group_message() is True


def test_im_message_is_not_group():
    msg = KiraIMMessage(
        message_id="m1", self_id="bot",
        chain=MessageChain(), timestamp=0,
    )
    assert msg.is_group_message() is False


# ── Session ─────────────────────────────────────────────────────────

def test_session_sid():
    s = Session(adapter_name="tg", session_type="gm", peer_id="g1")
    assert s.sid == "tg:gm:g1"


def test_session_legacy_id_shares_peer_id():
    with pytest.warns(DeprecationWarning, match="session_id.*peer_id"):
        session = Session("tg", "dm", session_id="u1")
    assert session.peer_id == "u1"
    session.peer_id = "u2"
    with pytest.warns(DeprecationWarning, match="session_id.*peer_id"):
        assert session.session_id == "u2"
    with pytest.warns(DeprecationWarning, match="session_id.*peer_id"):
        session.session_id = "user:thread"
    assert session.peer_id == "user:thread"
    assert str(session) == session.sid == "tg:dm:user:thread"
    assert "session_id" not in asdict(session)
    assert asdict(session)["peer_id"] == "user:thread"
    assert replace(session, peer_id="u3").sid == "tg:dm:u3"


def test_session_rejects_duplicate_peer_id():
    with pytest.raises(TypeError, match="Specify only peer_id"):
        Session("tg", "dm", "u1", session_id="u2")
    with pytest.raises(TypeError, match="Specify only peer_id"):
        Session("tg", "dm", peer_id="u1", session_id="u2")


def test_session_str():
    s = Session("tg", "dm", "u1")
    assert str(s) == "tg:dm:u1"


# ── KiraMessageEvent process_strategy ───────────────────────────────

def _make_event():
    user = User(user_id="u1", nickname="Alice")
    group = Group(group_id="g1", group_name="TestGroup")
    msg = KiraIMMessage(
        message_id="m1", self_id="bot",
        chain=MessageChain([Text("hi")]),
        timestamp=1, sender=user, group=group,
    )
    adapter = type("A", (), {"name": "test_adapter"})()
    return KiraMessageEvent(
        supported_elements=[], timestamp=1, message=msg, adapter=adapter
    )


def test_event_default_strategy_is_discard():
    evt = _make_event()
    assert evt.process_strategy == "discard"


def test_event_trigger():
    evt = _make_event()
    assert evt.trigger() is True
    assert evt.process_strategy == "trigger"


def test_event_buffer():
    evt = _make_event()
    assert evt.buffer() is True
    assert evt.process_strategy == "buffer"


def test_event_flush():
    evt = _make_event()
    assert evt.flush() is True
    assert evt.process_strategy == "flush"


def test_event_discard():
    evt = _make_event()
    evt.trigger()
    assert evt.discard() is True
    assert evt.process_strategy == "discard"


def test_event_force_locks_strategy():
    evt = _make_event()
    evt.trigger(force=True)
    assert evt.trigger() is False
    assert evt.buffer() is False
    assert evt.flush() is False
    assert evt.discard() is False
    assert evt.process_strategy == "trigger"


def test_event_stop():
    evt = _make_event()
    assert evt.is_stopped is False
    evt.stop()
    assert evt.is_stopped is True


def test_event_is_group_message():
    evt = _make_event()
    assert evt.is_group_message() is True


def test_event_properties():
    evt = _make_event()
    assert evt.extra is None
    assert evt.raw_message is None
    assert evt.is_mentioned is None
    assert evt.is_notice is False


def test_event_message_repr():
    evt = _make_event()
    assert "hi" in evt.message_repr


@pytest.fixture(params=[KiraMessageEvent, KiraMessageBatchEvent])
def format_event_factory(request):
    def build(*args, **kwargs):
        if request.param is KiraMessageEvent:
            source = _make_event()
            kwargs.setdefault("message", source.message)
            kwargs.setdefault("adapter", source.adapter)
        if len(args) < 2:
            kwargs.setdefault("timestamp", 1)
        return request.param(*args, **kwargs)
    return build


def test_supported_elements_constructor_and_access_are_not_deprecated(format_event_factory):
    values = ["text"]
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        event = format_event_factory(supported_elements=values)
        assert event.supported_elements is values
        event.supported_elements.append("emoji")
    assert values == ["text", "emoji"]


def test_legacy_message_types_constructor_is_supported_and_deprecated(format_event_factory):
    values = ["text"]
    with pytest.warns(DeprecationWarning, match="message_types.*supported_elements"):
        event = format_event_factory(message_types=values)
    assert event.supported_elements is values


def test_legacy_message_types_read_write_and_mutation_share_the_new_field(format_event_factory):
    event = format_event_factory(supported_elements=["text"])
    with pytest.warns(DeprecationWarning, match="message_types.*supported_elements"):
        legacy = event.message_types
    assert legacy is event.supported_elements
    legacy.append("emoji")
    assert event.supported_elements == ["text", "emoji"]
    replacement = ["img"]
    with pytest.warns(DeprecationWarning, match="message_types.*supported_elements"):
        event.message_types = replacement
    assert event.supported_elements is replacement
    event.supported_elements = ["file"]
    with pytest.warns(DeprecationWarning, match="message_types.*supported_elements"):
        assert event.message_types is event.supported_elements
    assert "message_types" not in vars(event)


def test_positional_constructor_keeps_its_argument_order(format_event_factory):
    values = ["text"]
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        event = format_event_factory(values, 42)
    assert event.supported_elements is values
    assert event.timestamp == 42


@pytest.mark.parametrize("positional", [False, True])
def test_constructor_rejects_conflicting_new_and_legacy_values(format_event_factory, positional):
    with pytest.raises(TypeError, match="Specify only supported_elements"):
        if positional:
            format_event_factory(["text"], message_types=["emoji"])
        else:
            format_event_factory(supported_elements=["text"], message_types=["emoji"])


def test_dataclass_fields_and_serialization_use_only_the_new_name(format_event_factory):
    event = format_event_factory(supported_elements=["text"])
    field_names = {item.name for item in fields(event)}
    assert "supported_elements" in field_names
    assert "message_types" not in field_names
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        serialized = asdict(event)
        updated = replace(event, supported_elements=["emoji"])
    assert serialized["supported_elements"] == ["text"]
    assert "message_types" not in serialized
    assert updated.supported_elements == ["emoji"]
    assert event.supported_elements == ["text"]

def test_im_message_bot_defaults_to_legacy_id_without_changing_positional_sender():
    sender = User("user", "Alice")
    message = KiraIMMessage("m1", "bot", MessageChain(), 0, sender)
    assert message.bot == User("bot")
    assert message.sender is sender
    assert message.self_id == "bot"


def test_im_message_explicit_bot_is_retained_and_sets_self_id():
    identity = User("bot", "KiraAI", extra={"platform": "test"})
    message = KiraIMMessage("m1", "legacy-id", MessageChain(), 0, bot=identity)
    assert message.bot is identity
    assert message.self_id == identity.user_id


def test_im_message_default_bot_objects_are_independent():
    first = KiraIMMessage("m1", "bot", MessageChain(), 0)
    second = KiraIMMessage("m2", "bot", MessageChain(), 0)
    first.bot.nickname = "KiraAI"
    assert second.bot.nickname is None


def test_event_flush_replaces_filter_and_respects_force():
    evt = _make_event()
    first_filter = lambda event: event is evt
    second_filter = lambda event: False
    assert evt.flush(filter_fn=first_filter) is True
    assert evt.flush_filter_fn is first_filter
    assert evt.flush(filter_fn=second_filter) is True
    assert evt.flush_filter_fn is second_filter
    assert evt.flush() is True
    assert evt.flush_filter_fn is None
    assert evt.flush(True, filter_fn=first_filter) is True
    assert evt.flush(filter_fn=second_filter) is False
    assert evt.trigger() is False
    assert evt.buffer() is False
    assert evt.discard() is False
    assert evt.process_strategy == "flush"
    assert evt.flush_filter_fn is first_filter
