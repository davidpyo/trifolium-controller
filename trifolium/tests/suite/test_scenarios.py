"""Behaviour that lives in main.cpp's loops rather than any one module: the second control algorithm,
boot actions, the battery cutoff, pin conflicts at boot, the RPM log, a charged mode, the timeouts
and the solenoid's timing."""

import json

import pytest
from helpers import armed_v12, close_menu, open_menu, schema
from test_dart_sensing import pulses
from test_firing_modes import one_mode
from test_idle_hold import power_on_holding_rev

from trifolium_sim import ACCELERATING, FULLSPEED, IDLE, MENU, POWER_ON_MAGIC


def rev_once(b, wheel=1):
    """Rev from a standstill for a second, then let the wheels stop. (ms to full speed, peak RPM)"""
    b.reset_peak(wheel)
    start = b.now_ms
    b.press("rev")
    reached = b.run_until_peek("flywheelState", FULLSPEED, limit_ms=1000)
    to_full = b.now_ms - start if reached else None
    b.run_ms(max(0, 1000 - (b.now_ms - start)))
    peak = b.wheels()[wheel]["peak"]
    b.release("rev")
    b.run_ms(4000)
    assert b.wheels()[wheel]["rpm"] < 500
    return to_full, peak


def test_tbh_brings_the_wheels_to_speed_on_the_first_rev_and_every_rev_after(blaster):
    b = armed_v12(blaster, {"flywheelControl": "tbh"})
    revs = [rev_once(b) for _ in range(3)]
    print("TBH ms to full speed and peak:", revs)
    for to_full, peak in revs:
        assert to_full is not None and to_full < 500  # rampupTimeout_ms
        assert peak < 30000 * 1.10


def test_tbh_restarts_its_startup_control_on_every_rev(blaster):
    b = armed_v12(blaster, {"flywheelControl": "tbh"})
    (first, first_peak), (second, second_peak) = rev_once(b), rev_once(b)
    assert second == pytest.approx(first, abs=2)
    assert second_peak == pytest.approx(first_peak, rel=0.001)


def test_the_menu_button_held_at_power_on_reboots_into_the_bootloader(blaster):
    b = blaster
    b.flash_preset("trifolium_v1_2")
    b.press("menu")
    b.power_on()
    assert b.run_until_stopped(2000)
    assert b.last_stop == "bootloader"
    assert b.state == "bootloader"


def test_a_boot_action_never_fires_on_a_reboot_only_from_power_on(blaster):
    b = blaster
    b.flash_preset("trifolium_v1_2")
    b.set_noinit(MENU, magic=POWER_ON_MAGIC)  # what a menu reboot leaves behind
    b.press("menu")
    assert b.boot(500)
    assert b.state == "running"


def test_the_status_led_blinks_under_the_cutoff_and_only_a_flat_pack_keeps_it_blinking(blaster):
    b = blaster
    b.flash_preset("trifolium_v1_2", {"ledDataPin": 22})
    assert b.boot(3000)
    assert b.pin(22)["outputLevel"] is True
    assert len(b.edges(22)) == 1  # on at boot, nothing since

    b.set_pack(12400)  # 3.1 V per cell, under the 3.3 V cutoff
    b.run_ms(600)  # not yet the second at rest that makes it flat
    assert len(b.edges(22)) > 1
    b.set_pack(16400)
    b.run_ms(100)
    assert b.peek("batteryFlat") is False
    assert b.pin(22)["outputLevel"] is True
    steady = len(b.edges(22))
    b.run_ms(1000)
    assert len(b.edges(22)) == steady

    b.set_pack(12400)
    b.run_ms(3000)
    assert b.peek("batteryFlat") is True
    toggles = len(b.edges(22)) - steady
    assert 5 <= toggles <= 7
    b.set_pack(16400)  # back over the line with the load off, still flat
    b.run_ms(1000)
    assert len(b.edges(22)) - steady > toggles


def test_a_trigger_wired_to_an_esc_pin_is_detached_and_reported_and_the_esc_keeps_it(blaster):
    b = armed_v12(blaster, {"triggerSwitchPin": 1})
    assert b.peek("pins")["trigger"] == 255
    conflicts = b.peek("pinConflicts")
    assert conflicts["losses"] == 1
    assert conflicts["menuButtonLost"] is False
    assert b.pin(1).get("mode") != "input_pullup"  # nothing attached an input over the DShot line
    assert b.wheels()[1]["attached"]

    reported = schema(b)["pinConflicts"]
    assert reported == [{"field": "triggerSwitchPin", "pin": 1, "against": "esc2",
                         "action": "pinCleared"}]


def test_a_menu_button_that_collides_with_a_higher_priority_input_is_lost_and_says_so(blaster):
    b = blaster
    b.flash_preset("trifolium_v1_2", {"menuButtonPin": 21})  # the trigger's pin
    assert b.boot(100)
    assert b.peek("pins")["menuButton"] == 255
    assert b.peek("pinConflicts")["menuButtonLost"] is True
    assert "the on-device menu cannot be opened" in b.transcript


def test_an_rpm_log_captures_the_rev_then_prints_it_and_when_the_wheels_were_ready(blaster):
    b = armed_v12(blaster, {"useRpmLogging": True, "rpmLogLength": 300}, display=False)
    b.analog(26, 310)  # the ESC's current-sense output at 1000 mV
    mark = len(b.transcript)
    boots = len(b.history)
    b.press("rev")
    # The console reading the device all the while keeps the port busy: every tick still gets its
    # row.
    deadline = b.now_us + 1_000_000
    while '"evt":"rpmCapture"' not in b.transcript[mark:]:
        assert b.now_us < deadline
        assert b.command("DUMP_DEVICE")

    log = b.transcript[mark:]
    header = log.find("Voltage_mv,Current_mv,Motor 1,TargetRPM 1,Throttle 1,value 1,Motor 3,")
    assert header >= 0
    columns = log[header:log.find("\n", header)].split(",")
    lines = log[log.find("\n", header) + 1:].splitlines()
    rows = [[int(float(cell)) for cell in line.rstrip(",").split(",")] for line in lines[:300]]
    motor1, motor3 = columns.index("Motor 1"), columns.index("Motor 3")
    assert rows[-1][motor1] > rows[0][motor1] + 10000  # 300 ms of a spin-up
    assert {row[1] for row in rows} == {1000}
    report = json.loads(lines[300])
    assert report == {"evt": "rpmCapture", "readyMs": report["readyMs"], "slowestMotor": 3,
                      "timedOut": False}
    # The firmware's own test, both wheels past target less firingRPMTolerance, reads each sample
    # on the tick after it, and the clock runs a little past one tick a sample.
    ready = next(i for i, row in enumerate(rows) if min(row[motor1], row[motor3]) > 29500)
    assert ready < report["readyMs"] <= ready + 5

    # No reboot after it, and the next rev captures again.
    b.release("rev")
    b.run_ms(3000)
    mark = len(b.transcript)
    b.press("rev")
    assert b.run_until(lambda: '"evt":"rpmCapture"' in b.transcript[mark:], 1000)
    assert len(b.history) == boots


@pytest.mark.parametrize("control", ["pid", "tbh"])
def test_an_rpm_log_leaves_the_rpm_cell_empty_on_a_tick_with_no_usable_reading(blaster, control):
    b = armed_v12(blaster, {"useRpmLogging": True, "rpmLogLength": 150, "currentAdcPin": 255,
                            "flywheelControl": control}, display=False)
    mark = len(b.transcript)
    b.press("rev")
    b.run_ms(50)
    for reply in ({"corrupt": True}, {"edt": "temperature", "value": 40}, {"erpm": 2_000_000}):
        b.esc_reply(1, **reply)
        b.run_ms(20)
    assert b.run_until(lambda: '"evt":"rpmCapture"' in b.transcript[mark:], 1000)
    log = b.transcript[mark:]
    lines = log[log.index("Voltage_mv,Motor 1,"):].splitlines()[1:151]
    rows = [line.split(",") for line in lines]
    assert sum(row[1] == "" for row in rows) == 3
    assert all(row[5] for row in rows)  # motor 3's readings all arrived
    assert all(cell for row in rows for cell in row[2:5])


def test_an_rpm_log_leaves_out_the_current_column_when_no_pin_reads_it(blaster):
    b = armed_v12(blaster, {"useRpmLogging": True, "rpmLogLength": 150, "currentAdcPin": 255},
                  display=False)
    mark = len(b.transcript)
    b.press("rev")
    assert b.run_until(lambda: '"evt":"rpmCapture"' in b.transcript[mark:], 1000)
    assert "Voltage_mv,Motor 1,TargetRPM 1," in b.transcript[mark:]


def test_a_rev_whose_capture_will_not_fit_goes_uncaptured_and_the_next_one_is(blaster):
    """A rev again before the last capture filled starts a fresh one in its place, which may not
    fit."""
    b = armed_v12(blaster, {"useRpmLogging": True, "rpmLogLength": 2000}, display=False)
    b.press("rev")
    b.run_ms(300)
    b.release("rev")
    b.run_ms(100)
    b.set_heap_limit(b.heap()["live"] - 1000)
    mark = len(b.transcript)
    b.press("rev")
    b.run_ms(2500)
    b.release("rev")
    assert "RPM logging: the capture buffers would not fit in memory" in b.transcript[mark:]
    assert '"evt":"rpmCapture"' not in b.transcript[mark:]

    b.set_heap_limit(0)
    b.run_ms(3000)
    mark = len(b.transcript)
    b.press("rev")
    assert b.run_until(lambda: '"evt":"rpmCapture"' in b.transcript[mark:], 3000)


def test_the_drive_keeps_getting_frames_while_a_capture_goes_out(blaster):
    """A full-length capture is over 100 KB of CSV, a tenth of a second or more on the port. Rev is
    still held when it goes out, so the wheels are under drive throughout, and an ESC that missed
    its frames for that long would take it as signal loss."""
    b = armed_v12(blaster, {"useRpmLogging": True, "rpmLogLength": 2000}, display=False)
    mark = len(b.transcript)
    b.press("rev")
    b.run_ms(1900)
    frames = lambda: [b.escs()[pin]["frames"] for pin in (1, 3)]
    last = frames()
    for _ in range(100):
        b.run_ms(5)
        now = frames()
        assert all(n > l for n, l in zip(now, last))
        last = now
    assert '"evt":"rpmCapture"' in b.transcript[mark:]


def test_plasma_through_the_real_loop_the_wheels_follow_the_charge_and_release_fires_the_slots(blaster):
    b = blaster
    b.flash_preset("trifolium_v1_2")
    b.flash_profile(1, {"schemaVersion": 2, "activeModeCount": 1, "defaultFiringMode": 0,
                        "switchPositionAssignment": [0, 0, 0],
                        "fireModes": [{"burstMode": "plasma", "burstLength": 1, "targetDPS": 15}]})
    b.attach_display()
    assert b.boot(2500)

    b.press("trigger")
    b.run_ms(600)
    charging = b.wheels()[1]["rpm"]
    b.run_ms(1400)  # READY at 1646 ms
    ready = b.wheels()[1]["rpm"]
    b.run_ms(400)  # the second slot arms at 2346 ms
    b.release("trigger")
    b.run_ms(1500)

    assert 30000 * 0.2 < charging < 30000 * 0.9
    assert ready == pytest.approx(30000, rel=0.03)
    assert len(b.extends()) == 2


def test_a_wheel_that_cannot_reach_firing_speed_aborts_the_rev_inside_rampup_timeout(blaster):
    b = blaster
    b.wheel(3, loaded=0.5)  # tops out near 26k RPM on this pack: short of 29.5k
    armed_v12(b)
    b.press("select2")
    b.run_ms(100)
    b.tap("trigger")

    seen = set()

    def aborted():
        state = b.peek("flywheelState")
        seen.add(state)
        return ACCELERATING in seen and state == IDLE

    assert b.run_until(aborted, 700)
    b.run_ms(1000)
    assert b.extends() == []  # no dart fired into wheels that are not at speed
    motors = b.peek("motors")
    assert motors[1]["targetRPM"] == 0 and motors[3]["targetRPM"] == 0


def test_a_rev_held_through_a_rampup_timeout_stays_down_until_it_is_released(blaster):
    b = blaster
    b.wheel(3, loaded=0.5)
    armed_v12(b)
    b.press("rev")
    assert b.run_until_peek("revSafetyLatched", True, limit_ms=700)
    b.run_ms(1500)
    assert b.peek("flywheelState") == IDLE
    assert b.peek("motors")[3]["targetRPM"] == 0

    b.release("rev")
    b.run_ms(100)
    assert b.peek("revSafetyLatched") is False
    b.press("rev")
    assert b.run_until_peek("flywheelState", ACCELERATING, limit_ms=100)


def test_a_rampup_timeout_cuts_the_throttle_to_zero_with_no_ramp_down(blaster):
    b = blaster
    b.wheel(3, loaded=0.5)
    armed_v12(b)
    b.press("rev")
    assert b.run_until_peek("revSafetyLatched", True, limit_ms=700)
    b.run_ms(2)
    motors = b.peek("motors")
    for i in (1, 3):
        assert motors[i]["targetRPM"] == 0
        assert motors[i]["PIDOutput"] == 0


def test_an_esc_that_goes_silent_at_full_speed_stops_the_firing_until_rev_is_let_go(blaster):
    """motorRPM holds its last reading without new eRPM, so a browned-out ESC would otherwise read
    as at speed for good."""
    b = armed_v12(blaster)
    b.press("rev")
    assert b.run_until_peek("flywheelState", FULLSPEED, limit_ms=600)
    b.wheel(3, replies=False)
    b.run_ms(150)
    assert b.peek("flywheelState") == IDLE
    b.tap("trigger")
    b.run_ms(500)
    assert b.extends() == []
    assert b.peek("motors")[3]["targetRPM"] == 0

    b.wheel(3, replies=True)
    b.release("rev")
    b.run_ms(100)
    b.press("rev")
    assert b.run_until_peek("flywheelState", FULLSPEED, limit_ms=600)
    b.tap("trigger")
    b.run_ms(200)
    assert b.extends()


def test_an_esc_going_silent_on_a_shot_awaiting_its_rpm_drop_still_spins_down_at_once(blaster):
    b = blaster
    b.darts(loaded=False)  # a dry fire: the drop the shot counter waits on never comes
    armed_v12(b, {"useRpmBaseShotCounter": True})
    b.press("rev")
    assert b.run_until_peek("flywheelState", FULLSPEED, limit_ms=600)
    b.press("trigger")
    assert b.run_until(lambda: b.extends(), 100)
    b.wheel(3, replies=False)
    b.run_ms(600)  # without the abort clearing it, the wait holds full speed past the ramp
    assert b.peek("motors")[1]["targetRPM"] == 0


def test_an_esc_going_silent_mid_push_lets_that_push_finish_and_starts_no_other(blaster):
    b = one_mode(blaster, "auto", burstLength=100)
    b.press("trigger")
    assert b.run_until(lambda: len(b.extends()) >= 2, 1000)
    b.run_ms(40)  # so the reading goes stale with a push under way
    b.wheel(3, replies=False)
    assert b.run_until_peek("flywheelState", IDLE, limit_ms=200)
    pushes = pulses(b)
    assert pushes[-1] == pytest.approx(pushes[-2], abs=1)  # not cut short
    retracted_us = b.edges(b.wiring()["pusherFetPin"])[-1][0]
    assert b.uptime_us - retracted_us <= 2000  # the abort waited for it
    fired = len(b.extends())
    b.run_ms(500)
    assert len(b.extends()) == fired
    assert b.peek("motors")[3]["targetRPM"] == 0


def test_after_an_abort_idle_hold_waits_for_a_rev_to_reach_full_speed(blaster):
    """A restarted ESC arms only on zero throttle."""
    b = power_on_holding_rev(blaster)
    idle = b.peek("motors")[1]["targetRPM"]
    assert idle > 0
    b.press("rev")
    assert b.run_until_peek("flywheelState", FULLSPEED, limit_ms=600)
    b.wheel(3, replies=False)
    assert b.run_until_peek("flywheelState", IDLE, limit_ms=200)
    b.release("rev")
    b.wheel(3, replies=True)
    b.run_ms(1500)
    assert b.peek("motors")[1]["targetRPM"] == 0

    b.press("rev")
    assert b.run_until_peek("flywheelState", FULLSPEED, limit_ms=600)
    b.release("rev")
    b.run_ms(1500)
    assert b.peek("motors")[1]["targetRPM"] == idle


def test_rev_safety_timeout_spins_the_wheels_down_under_a_held_rev_until_it_is_released(blaster):
    b = blaster
    b.flash_profile(1, {"schemaVersion": 2, "revSafetyTimeout_ms": 2000})
    armed_v12(b)

    b.press("rev")
    b.run_ms(1500)
    assert b.peek("flywheelState") == FULLSPEED
    b.run_ms(1000)  # past 2 s held without a shot
    assert b.peek("flywheelState") == IDLE
    b.run_ms(3000)
    assert b.wheels()[1]["rpm"] < 1000  # still held, still down: the timeout latches

    b.release("rev")
    b.run_ms(100)
    b.press("rev")
    assert b.run_until_peek("flywheelState", FULLSPEED, limit_ms=600)


def test_an_esc_that_never_answers_is_armed_blind_when_the_arming_timeout_runs_out(blaster):
    b = blaster
    b.wheel(3, replies=False)
    armed_v12(b, settle_ms=7000)
    arming = b.command("DUMP_BOOT")["escArming"]
    assert arming["ran"] is True
    assert arming["timedOut"] is True
    assert arming["answeredAt_ms"][1] >= 0
    assert arming["answeredAt_ms"][3] == -1
    assert arming["duration_ms"] >= 6000


@pytest.mark.parametrize("pack_mv, extend_ms", [(16400, 27), (14000, 35)])
def test_the_solenoid_extends_longer_as_the_pack_sags(blaster, pack_mv, extend_ms):
    """Defaults: 25 ms extend at 16.8 V, 40 ms at 11.8 V, and a straight line between."""
    b = blaster
    b.set_pack(pack_mv)
    armed_v12(b, display=False)
    b.press("select2")
    b.run_ms(100)
    b.tap("trigger")
    b.run_ms(1000)
    gate = b.edges(24)
    assert len(gate) >= 3  # low at boot, then the extend and the retract
    assert (gate[2][0] - gate[1][0]) / 1000 == pytest.approx(extend_ms, rel=0.1)


def test_a_button_selected_firing_mode_survives_a_power_cycle(blaster):
    b = armed_v12(blaster, {"selectFireType": "button"}, display=False)
    before = b.peek("firingMode")
    b.tap("select0", hold_ms=80)
    b.run_ms(3000)  # past the settle time, with the wheels stopped
    assert b.peek("firingMode") == (before + 1) % 3

    b.power_cycle()
    assert b.boot(500)
    assert b.peek("firingMode") == (before + 1) % 3


def test_a_mode_picked_on_the_screen_survives_a_power_cycle(blaster):
    b = armed_v12(blaster, {"selectFireType": "screen"}, settle_ms=3000)
    assert b.peek("firingMode") == 1
    open_menu(b)
    b.tap("menu")  # Firing Mode, highlighted as the menu opens
    b.tap("rev")
    b.tap("menu")
    assert b.panel().highlighted == "Firing Mode: SEMI"
    close_menu(b)
    b.run_ms(3000)
    assert b.peek("firingMode") == 2

    b.power_cycle()
    assert b.boot(500)
    assert b.peek("firingMode") == 2


def test_with_a_selector_switch_the_mode_at_boot_is_the_switchs_not_the_last_one_used(blaster):
    b = armed_v12(blaster, display=False)  # positions [AUTO, BINARY, SEMI], BINARY with none
    b.press("select2")
    b.run_ms(3000)
    assert b.peek("firingMode") == 2

    b.power_cycle()
    b.release("select2")
    assert b.boot(500)
    assert b.peek("firingMode") == 1

    b.power_cycle()
    b.press("select0")
    assert b.boot(500)
    assert b.peek("firingMode") == 0
