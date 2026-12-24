"""The OLED as the user sees it, rebuilt from the I2C bytes, and the menu driven the way a person
drives it - the menu button, the trigger and rev - reading the screen to find the way.

Golden images live in suite/golden/ as PBM. After an intended change to a screen, run with
TRIFOLIUM_UPDATE_GOLDEN=1 set and review the new image before keeping it.
"""

import pytest
from helpers import armed_v12, check_golden, close_menu, enter, open_menu, select


def test_the_home_screen_shows_the_name_profile_battery_mode_and_rev_speed(blaster):
    b = armed_v12(blaster, settle_ms=3000)
    panel = b.panel()
    assert panel.on
    for text in ("example|Medium", "16.4V", "BINARY", "30K"):
        assert panel.shows(text), panel.text


def test_the_home_screen_matches_its_golden_image(blaster):
    b = armed_v12(blaster, settle_ms=3000)
    check_golden("home_v1_2", b.panel(pixels=True))


def logo(b):
    """The pixels left of the shot counter, where the home screen draws the logo."""
    return [row[:44] for row in b.panel(pixels=True).pixels[17:53]]


def drawn(pixels):
    return any("1" in row for row in pixels)


def test_the_home_screen_logo_turns_with_the_wheels_and_holds_still_without_them(blaster):
    b = armed_v12(blaster, settle_ms=3000)
    still = logo(b)
    assert drawn(still)
    b.run_ms(500)
    assert logo(b) == still

    b.press("rev")
    b.run_ms(1000)
    turning = []
    for _ in range(6):
        b.run_ms(150)
        turning.append(tuple(logo(b)))
    assert len(set(turning)) > 2

    b.release("rev")
    assert b.run_until(lambda: max(w["rpm"] for w in b.wheels()) < 100, 20000)
    b.run_ms(300)
    stopped = logo(b)
    assert drawn(stopped)
    b.run_ms(500)
    assert logo(b) == stopped


@pytest.mark.parametrize("readout", ["showCurrentRpmOnHomeScreen", "showDpsOnHomeScreen"])
def test_the_home_screen_logo_gives_way_to_a_readout(blaster, readout):
    b = armed_v12(blaster, {readout: True}, settle_ms=3000)
    # Below the lowest readout row, where only the logo would reach.
    assert not drawn(row[:44] for row in b.panel(pixels=True).pixels[50:53])


def test_the_about_screen_has_room_for_the_longest_name_beside_the_logo(blaster):
    b = armed_v12(blaster, {"blasterName": "WWWWWWWWWWWWWW"}, settle_ms=3000)
    open_menu(b)
    enter(b, "Advanced", "Device", "About")
    b.run_ms(100)
    panel = b.panel(pixels=True)
    for text in ("WWWWWWWWWWWWWW", "Medium", "trifolium_v1_2", "0 shots", "any press = back"):
        assert panel.shows(text), panel.text
    check_golden("about", panel)

    b.tap("menu")
    assert b.panel().highlighted.startswith("About")


def test_the_menu_opens_on_a_hold_of_menu_button_hold_time_and_not_a_moment_before(blaster):
    b = armed_v12(blaster, settle_ms=3000)
    hold_ms = b.wiring()["menuButtonHoldTime_ms"]
    b.hold("menu", hold_ms - 200)
    assert not b.peek("menuOpen")

    b.hold("menu", hold_ms + 100)
    assert b.peek("menuOpen")
    panel = b.panel()
    assert panel.shows("MENU")
    assert panel.highlighted.startswith("Firing Mode")


def test_the_trigger_cannot_fire_while_the_menu_is_open(blaster):
    b = armed_v12(blaster, settle_ms=3000)
    b.press("select0")  # AUTO
    b.run_ms(100)
    open_menu(b)
    b.press("trigger")
    b.run_ms(1000)
    b.release("trigger")
    b.run_ms(200)
    assert b.extends() == []
    assert b.wheels()[1]["rpm"] < 100


def test_a_setting_edited_on_the_oled_is_saved_to_flash_and_live_when_the_menu_closes(blaster):
    b = armed_v12(blaster, settle_ms=3000)
    mode = b.peek("firingMode")
    slot = b.peek("activeProfileIndex")
    before = b.command("DUMP_PROFILE")["fireModes"][mode]["targetDPS"]

    open_menu(b)
    select(b, "Target DPS")
    b.tap("menu")  # edit
    assert b.panel().lines[-1].text == "short=set long=cancel"
    b.tap("trigger")
    b.tap("trigger")
    b.tap("menu")  # keep
    assert b.panel().highlighted.startswith("Target DPS")
    close_menu(b)
    assert not b.peek("menuOpen")

    assert b.command("DUMP_PROFILE")["fireModes"][mode]["targetDPS"] == pytest.approx(before + 2)
    saved = b.flash_json(f"/profile{slot}.cfg")
    assert saved["fireModes"][mode]["targetDPS"] == pytest.approx(before + 2)


def test_a_long_press_in_an_edit_puts_the_value_back(blaster):
    b = armed_v12(blaster, settle_ms=3000)
    mode = b.peek("firingMode")
    before = b.command("DUMP_PROFILE")["fireModes"][mode]["targetDPS"]

    open_menu(b)
    select(b, "Target DPS")
    b.tap("menu")
    b.tap("trigger")
    b.tap("trigger")
    b.hold("menu", b.wiring()["menuButtonHoldTime_ms"] + 100)  # cancel
    assert b.command("DUMP_PROFILE")["fireModes"][mode]["targetDPS"] == pytest.approx(before)


def test_the_stored_display_brightness_reaches_the_panel_at_boot(blaster):
    b = armed_v12(blaster, {"displayBrightness": 40}, settle_ms=3000)
    assert b.panel().contrast == 40


def test_with_no_panel_on_the_bus_the_blaster_runs_headless_and_still_fires(blaster):
    b = armed_v12(blaster, display=False)
    boot = b.command("DUMP_BOOT")
    assert boot["display"]["probed"] is True
    assert boot["display"]["ok"] is False

    b.press("select2")
    b.run_ms(100)
    b.tap("trigger")
    b.run_ms(1000)
    assert len(b.extends()) == 1
