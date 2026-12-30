"""The lifetime shot count: the shots since the last save are added to the total on flash after ten
seconds with no shot, trigger or rev, and only SET_SHOTS ever replaces it."""

import pytest

from helpers import (SHOT_SECTORS, SHOT_SLOTS, armed_v12, shot_record, shot_records, shot_sector,
                     stored_shots)
from test_idle_hold import power_on_holding_rev

# Counted per push, so the count is exactly what the pusher did.
PER_PUSH = {"useRpmBaseShotCounter": False}


def stored(b):
    return stored_shots(b.flash_get)


def armed(b, total=None):
    if total is not None:
        b.flash_put(SHOT_SECTORS[0], shot_sector(shot_record(1, total)))
    armed_v12(b, PER_PUSH, display=False)
    b.analog(26, 0)  # a current-sense reading would save a peak, one more flash write
    return b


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
            assert stored(b) == total + session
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
    assert stored(b) == fired

    b.run_ms(15000)  # nothing new to add
    assert b.flash_writes() == writes + 1


def test_a_held_rev_holds_off_the_save(blaster):
    b = armed(blaster)
    b.press("rev")
    b.run_ms(500)
    fired = fire(b)
    b.run_ms(15000)
    assert stored(b) is None
    b.release("rev")
    settle(b)
    assert stored(b) == fired


def test_idle_hold_saves_while_the_wheels_keep_turning(blaster):
    b = power_on_holding_rev(blaster, PER_PUSH)
    fired = fire(b)
    settle(b)
    assert b.peek("idleHoldActive") is True
    assert any(w["rpm"] > 500 for w in b.wheels())
    assert stored(b) == fired


def test_a_reboot_from_the_console_saves_first(blaster):
    b = armed(blaster)
    fired = fire(b)
    b.run_ms(1000)
    b.command("REBOOT")
    assert b.run_until_reboot(2000) and b.wait_booted()
    assert shots(b)["total"] == fired


def test_power_lost_during_a_save_keeps_the_old_total(blaster):
    b = armed(blaster, 100)
    b.cut_power_before_write(1)
    fire(b)
    settle(b)
    assert b.state == "off"
    reboot_by_power(b)
    assert shots(b)["total"] == 100


def full_sector(first, last_total):
    """A sector with no room left, its records numbered from `first`."""
    return shot_sector(*(shot_record(first + i, last_total - SHOT_SLOTS + 1 + i)
                         for i in range(SHOT_SLOTS)))


@pytest.mark.parametrize("junk", [b"", b"\x00" * 4096, b"junk" * 1024])
def test_sectors_holding_no_record_read_as_zero_and_are_erased(blaster, junk):
    for name in SHOT_SECTORS:
        blaster.flash_put(name, junk)
    b = armed(blaster)
    assert shots(b)["total"] == 0
    fired = fire(b)
    settle(b)
    assert stored(b) == fired


def test_a_record_cut_short_is_passed_over_and_not_written_on(blaster):
    torn = shot_record(2, 999)[:10].ljust(16, b"\xff")
    blaster.flash_put(SHOT_SECTORS[0], shot_sector(shot_record(1, 50), torn))
    b = armed(blaster)
    assert shots(b)["total"] == 50
    fired = fire(b)
    settle(b)
    assert shot_records(b.flash_get(SHOT_SECTORS[0])) == [(1, 50), (2, 50 + fired)]
    assert b.flash_get(SHOT_SECTORS[0])[32:48] != b"\xff" * 16  # in the third slot


def test_a_full_sector_rolls_over_to_the_other_and_is_erased_at_the_next_boot(blaster):
    blaster.flash_put(SHOT_SECTORS[0], full_sector(1, 1000))
    b = armed(blaster)
    writes = b.flash_writes()
    fired = fire(b)
    settle(b)
    assert b.flash_writes() == writes + 1  # a program, no erase
    assert shot_records(b.flash_get(SHOT_SECTORS[1])) == [(SHOT_SLOTS + 1, 1000 + fired)]
    assert len(shot_records(b.flash_get(SHOT_SECTORS[0]))) == SHOT_SLOTS

    reboot_by_power(b)
    assert b.flash_get(SHOT_SECTORS[0]) == b"\xff" * 4096
    assert shots(b)["total"] == 1000 + fired


def test_with_both_sectors_full_in_one_boot_the_older_is_erased_then_and_there(blaster):
    blaster.flash_put(SHOT_SECTORS[0], full_sector(1, 1000))
    b = armed(blaster)
    # The other fills: one record from a shot-less write, the rest the same way.
    for n in range(SHOT_SLOTS):
        assert b.command(f"SET_SHOTS {2000 + n}")["ok"]
    assert len(shot_records(b.flash_get(SHOT_SECTORS[0]))) == SHOT_SLOTS
    writes = b.flash_writes()
    assert b.command("SET_SHOTS 5000")["ok"]
    assert b.flash_writes() == writes + 2  # the erase, then the program
    assert shot_records(b.flash_get(SHOT_SECTORS[0])) == [(2 * SHOT_SLOTS + 1, 5000)]
    assert stored(b) == 5000


def test_set_shots_replaces_the_total_and_later_shots_add_to_it(blaster):
    b = armed(blaster)
    fire(b)
    settle(b)
    assert b.command("SET_SHOTS 4000000000")["ok"]
    assert stored(b) == 4000000000
    fired = fire(b, 2)
    settle(b)
    reboot_by_power(b)
    assert shots(b)["total"] == 4000000000 + fired


@pytest.mark.parametrize("line", ["SET_SHOTS", "SET_SHOTS -1", "SET_SHOTS 1.5", "SET_SHOTS x",
                                  "SET_SHOTS 4294967296", "SET_SHOTS 99999999999"])
def test_set_shots_refuses_what_is_not_a_count(blaster, line):
    b = armed(blaster, 7)
    assert b.command(line)["ok"] is False
    assert shots(b)["total"] == 7


def test_set_shots_is_refused_while_the_wheels_turn(blaster):
    b = armed(blaster, 7)
    b.press("rev")
    b.run_ms(500)
    assert b.command("SET_SHOTS 0")["err"] == "blaster busy"
    assert shots(b)["total"] == 7


def test_a_factory_reset_keeps_the_total(blaster):
    b = armed(blaster, 1234)
    b.command("FACTORY_RESET_ALL")
    assert b.run_until_reboot(2000) and b.wait_booted()
    assert shots(b)["total"] == 1234
