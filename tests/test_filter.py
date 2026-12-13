import can
import pytest

from core.message_filter import (
    FRAME_EXT,
    FRAME_STD,
    FilterSyntaxError,
    MessageFilter,
    parse_channels,
    parse_id_rules,
)


def msg(arb, ext, ch=0, t=0.0, **kw):
    return can.Message(timestamp=t, arbitration_id=arb, is_extended_id=ext, channel=ch, data=b"\x00", **kw)


def test_parse_ids():
    rules = parse_id_rules("0x123, 18FEF100x; 100-1FF  7s  0x100 - 0x10F")
    assert [r.describe() for r in rules] == ["123", "18FEF100x", "100-1FF", "7s", "100-10F"]


@pytest.mark.parametrize("bad", ["xyz", "200-100", "800s", "20000000", "1-2-3"])
def test_parse_ids_errors(bad):
    with pytest.raises(FilterSyntaxError):
        parse_id_rules(bad)


def test_parse_channels():
    assert parse_channels("1, 3-4 ，2") == [1, 2, 3, 4]
    with pytest.raises(FilterSyntaxError):
        parse_channels("0")


def test_id_rules_distinguish_frame_types():
    f = MessageFilter.from_text(ids="123x")
    assert f.matches(msg(0x123, True))
    assert not f.matches(msg(0x123, False))
    f = MessageFilter.from_text(ids="123s")
    assert f.matches(msg(0x123, False))
    assert not f.matches(msg(0x123, True))
    f = MessageFilter.from_text(ids="123")
    assert f.matches(msg(0x123, False)) and f.matches(msg(0x123, True))


def test_frame_type_and_range():
    f = MessageFilter.from_text(ids="100-1FF", frame_type=FRAME_STD)
    assert f.matches(msg(0x150, False))
    assert not f.matches(msg(0x150, True))
    assert not f.matches(msg(0x200, False))
    f = MessageFilter.from_text(frame_type=FRAME_EXT)
    assert f.matches(msg(0x1, True)) and not f.matches(msg(0x1, False))


def test_channel_uses_file_numbering():
    f = MessageFilter.from_text(channels="2")
    assert f.matches(msg(1, False, ch=1))  # python-can channel 1 == file channel 2
    assert not f.matches(msg(1, False, ch=0))


def test_time_range_inclusive():
    f = MessageFilter.from_text(time_start=1.0, time_end=2.0)
    assert f.matches(msg(1, False, t=1.0))
    assert f.matches(msg(1, False, t=2.0))
    assert not f.matches(msg(1, False, t=2.000001))
    with pytest.raises(FilterSyntaxError):
        MessageFilter.from_text(time_start=3, time_end=2)


def test_error_frames_follow_channel_and_time_only():
    err = can.Message(timestamp=0.5, is_error_frame=True, channel=0)
    assert MessageFilter.from_text(ids="123").matches(err)
    assert not MessageFilter.from_text(ids="123", include_error_frames=False).matches(err)
    assert not MessageFilter.from_text(channels="2").matches(err)


def test_inactive_by_default():
    assert not MessageFilter().active
    assert MessageFilter().describe().startswith("无")
