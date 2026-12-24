"""The blaster's note: free text the console writes, kept apart from the settings."""

import json

import pytest

from helpers import armed_v12


def armed(b):
    return armed_v12(b, display=False)


def note(b):
    return b.command("DUMP_NOTE")["note"]


def set_note(b, text):
    return b.command("SET_NOTE " + json.dumps(text))


def test_a_note_is_empty_until_set_and_survives_a_power_cycle(blaster):
    b = armed(blaster)
    assert note(b) == ""
    text = 'Loaner "B"\nnew flywheels 3/12 \\ 4S only, caf\u00e9'
    assert set_note(b, text)["ok"]
    b.power_cycle()
    assert b.boot(2500)
    assert note(b) == text


def test_a_note_can_be_cleared(blaster):
    b = armed(blaster)
    set_note(b, "old")
    assert set_note(b, "")["ok"]
    assert note(b) == ""


def test_the_limit_is_200_bytes(blaster):
    b = armed(blaster)
    assert set_note(b, "x" * 200)["ok"]
    assert set_note(b, "x" * 201)["err"] == "too long"
    assert set_note(b, "\u00e9" * 101)["err"] == "too long"
    assert note(b) == "x" * 200


@pytest.mark.parametrize("line", ["SET_NOTE", "SET_NOTE plain", "SET_NOTE 5", 'SET_NOTE "open'])
def test_set_note_refuses_what_is_not_a_quoted_string(blaster, line):
    b = armed(blaster)
    set_note(b, "kept")
    assert b.command(line)["ok"] is False
    assert note(b) == "kept"


def test_a_factory_reset_keeps_the_note(blaster):
    b = armed(blaster)
    set_note(b, "kept")
    b.command("FACTORY_RESET_ALL")
    assert b.run_until_reboot(2000) and b.wait_booted()
    assert note(b) == "kept"
