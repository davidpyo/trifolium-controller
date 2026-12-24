"""The lifetime shot count: the shots since the last save are added to the total on flash after ten
seconds with no shot, trigger or rev, and only SET_SHOTS ever replaces it."""

import pytest

from helpers import armed_v12
from test_idle_hold import power_on_holding_rev

PATH = "/lifetime.cnt"
# Counted per push, so the count is exactly what the pusher did.
PER_PUSH = {"useRpmBaseShotCounter": False}


def armed(b, stored=None):
    if stored is not None:
        b.flash_put(PATH, stored)
    return armed_v12(b, PER_PUSH, display=False)


def shots(b):
    return b.command("DUMP_SHOTS")


def fire(b, pulls=1):
    """Pulls and releases the trigger, and returns how many pushes that made."""
    before = len(b.extends())
    for _ in range(pulls):
        b.tap("trigger", hold_ms=100, gap_ms=400)
    pushed = len(b.extends()) - before
    assert pushed >= pulls
    return pushed


def settle(b):
    """Past the dwell and the ten seconds of quiet a save waits for."""
    b.run_ms(12000)


def reboot_by_power(b):
    b.power_cycle()
    assert b.boot(2500)


def test_the_total_is_every_shot_across_saves_and_power_cycles(blaster):
    b = armed(blaster)
    total = 0
    for _ in range(2):
        session = 0
        for pulls in (1, 3):
            session += fire(b, pulls)
            settle(b)
            assert b.flash_get(PATH) == str(total + session).encode()
        total += session
        assert shots(b) == {"cmd": "DUMP_SHOTS", "ok": True, "total": total, "session": session}
        reboot_by_power(b)
        assert shots(b) == {"cmd": "DUMP_SHOTS", "ok": True, "total": total, "session": 0}


def test_nothing_is_written_until_ten_seconds_after_the_last_use(blaster):
    b = armed(blaster)
    writes = b.flash_writes()
    fired = fire(b, 2)
    b.run_ms(7000)
    assert b.flash_writes() == writes
    assert shots(b)["total"] == fired

    b.tap("rev")  # no shot, but it starts the ten seconds again
    b.run_ms(7000)
    assert b.flash_writes() == writes
    b.run_ms(5000)
    assert b.flash_writes() == writes + 1
    assert b.flash_get(PATH) == str(fired).encode()

    b.run_ms(15000)  # nothing new to add
    assert b.flash_writes() == writes + 1


def test_a_held_rev_holds_off_the_save(blaster):
    b = armed(blaster)
    b.press("rev")
    b.run_ms(500)
    fired = fire(b)
    b.run_ms(15000)
    assert b.flash_get(PATH) is None
    b.release("rev")
    settle(b)
    assert b.flash_get(PATH) == str(fired).encode()


def test_idle_hold_saves_while_the_wheels_keep_turning(blaster):
    b = power_on_holding_rev(blaster, PER_PUSH)
    fired = fire(b)
    settle(b)
    assert b.peek("idleHoldActive") is True
    assert any(w["rpm"] > 500 for w in b.wheels())
    assert b.flash_get(PATH) == str(fired).encode()


def test_a_reboot_from_the_console_saves_first(blaster):
    b = armed(blaster)
    fired = fire(b)
    b.run_ms(1000)
    b.command("REBOOT")
    assert b.run_until_reboot(2000) and b.wait_booted()
    assert shots(b)["total"] == fired


def test_power_lost_during_a_save_keeps_the_old_total(blaster):
    b = armed(blaster, "100")
    b.cut_power_before_write(1)
    fire(b)
    settle(b)
    assert b.state == "off"
    reboot_by_power(b)
    assert shots(b)["total"] == 100


@pytest.mark.parametrize("stored", ["", "junk", "-5"])
def test_a_file_that_is_not_a_count_reads_as_zero(blaster, stored):
    assert shots(armed(blaster, stored))["total"] == 0


def test_set_shots_replaces_the_total_and_later_shots_add_to_it(blaster):
    b = armed(blaster)
    fire(b)
    settle(b)
    assert b.command("SET_SHOTS 4000000000")["ok"]
    assert b.flash_get(PATH) == b"4000000000"
    fired = fire(b, 2)
    settle(b)
    reboot_by_power(b)
    assert shots(b)["total"] == 4000000000 + fired


@pytest.mark.parametrize("line", ["SET_SHOTS", "SET_SHOTS -1", "SET_SHOTS 1.5", "SET_SHOTS x",
                                  "SET_SHOTS 4294967296", "SET_SHOTS 99999999999"])
def test_set_shots_refuses_what_is_not_a_count(blaster, line):
    b = armed(blaster, "7")
    assert b.command(line)["ok"] is False
    assert shots(b)["total"] == 7


def test_set_shots_is_refused_while_the_wheels_turn(blaster):
    b = armed(blaster, "7")
    b.press("rev")
    b.run_ms(500)
    assert b.command("SET_SHOTS 0")["err"] == "blaster busy"
    assert shots(b)["total"] == 7


def test_a_factory_reset_keeps_the_total(blaster):
    b = armed(blaster, "1234")
    b.command("FACTORY_RESET_ALL")
    assert b.run_until_reboot(2000) and b.wait_booted()
    assert shots(b)["total"] == 1234
