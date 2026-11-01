"""The console as built, tools/console/dist/index.html, in Chromium against a simulated blaster.

webserial_shim.js stands in for navigator.serial and bridges to serve.py's WebSocket, so the page
runs its own transport - reads, writes, reboots and reconnects - unchanged. The blaster runs in wall
clock time, as the console's timeouts assume. What the device ended up holding is read from the
bench port, since the console is the one host its serial allows.

Needs `pip install -r requirements.txt` and `python -m playwright install chromium`. Tests the
console as last built: after a change under tools/console/, `npm run build` there first.
"""

import base64
import contextlib
import json
import re
import socket
import struct
import sys
import time
import zlib

import pytest

pytest.importorskip("playwright")

from helpers import SIM, differences, start_server, stored_shots  # noqa: E402
from playwright.sync_api import expect  # noqa: E402

from trifolium_sim import PROJECT  # noqa: E402

sys.path.insert(0, str(PROJECT / "tools"))
import build_site  # noqa: E402 - the site's own list entries, so the console is held to their format

CONSOLE = PROJECT / "tools" / "console" / "dist" / "index.html"
if not CONSOLE.is_file():
    raise pytest.UsageError(f"{CONSOLE} is not built - run `npm ci && npm run build` in tools/console")
SHIM = (SIM / "trifolium_sim" / "webserial_shim.js").read_text(encoding="utf-8")
USB_SHIM = (SIM / "trifolium_sim" / "webusb_shim.js").read_text(encoding="utf-8")
REBOOT_MS = 15000  # a reboot, the ESC arming after it, and the console's reconnect


class Served:
    """serve.py in its own process: the WebSocket the page talks to, and the bench port."""

    def __init__(self, preset=None, device=None, profiles=None, instant_escs=True):
        args = ["--display"]
        if instant_escs:
            args += ["--instant-escs"]
        if preset:
            args += ["--preset", preset]
        if device:
            args += ["--device", json.dumps(device)]
        for slot, doc in (profiles or {}).items():
            args += ["--profile", f"{slot}={json.dumps(doc)}"]
        self.proc, self.serial, self.control, self.ws, self.http = start_server(*args)

    def bench(self, op, **params):
        with socket.create_connection(("127.0.0.1", self.control), timeout=10) as s:
            s.sendall((json.dumps({"op": op, **params}) + "\n").encode())
            reply = json.loads(s.makefile().readline())
        assert reply.pop("ok"), reply
        return reply

    def settings(self):
        return self.bench("wiring")["settings"]

    def flash(self, path):
        """A file off the blaster's flash, or None."""
        reply = self.bench("flash", path=path)
        return base64.b64decode(reply["b64"]) if reply["exists"] else None

    def flash_json(self, path):
        data = self.flash(path)
        return json.loads(data) if data is not None else None

    def until(self, done, timeout_s=15):
        """Waits for `done()` in wall-clock time, which is what the console's own timeouts run on."""
        deadline = time.monotonic() + timeout_s
        while not done():
            assert time.monotonic() < deadline, "timed out"
            time.sleep(0.1)

    def wait_armed(self, timeout_s=30):
        """Past setup(), then the 2.5 s of ESC arming after it - a rev before that is ignored."""
        deadline = time.monotonic() + timeout_s
        while not self.bench("peek", names=["booted"])["values"]["booted"]:
            assert time.monotonic() < deadline, "the blaster never finished booting"
            time.sleep(0.1)
        self.run_for(2500)

    def run_for(self, ms):
        """Waits out `ms` of the blaster's own time, which a busy machine stretches."""
        until = self.bench("state")["uptime_ms"] + ms
        while self.bench("state")["uptime_ms"] < until:
            time.sleep(0.05)

    def close(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)


@pytest.fixture
def serve():
    started = []

    def start(preset="trifolium_v1_2", device=None, profiles=None, instant_escs=True):
        started.append(Served(preset, device, profiles, instant_escs))
        return started[-1]

    yield start
    for served in started:
        served.close()


def open_console(page, served, shim=SHIM):
    page.add_init_script(f"window.__SIM_SERIAL_URL = 'ws://127.0.0.1:{served.ws}';\n{shim}")
    page.goto(CONSOLE.as_uri())
    # The tests read what the log says, so it is open; it opens by default on a wide screen.
    bar = page.get_by_role("button", name=re.compile(r"^(Show|Hide) the log$"))
    expect(bar).to_be_visible()
    if bar.get_attribute("aria-expanded") == "false":
        bar.click()
    return page


def connect(page):
    page.get_by_role("button", name="Connect", exact=True).click()
    expect(page.get_by_text(re.compile(r"Connected · fw \d"))).to_be_visible(timeout=REBOOT_MS)


def choose(page, menu, item):
    """A menu button, then one of its entries."""
    page.get_by_role("button", name=re.compile(rf"^{re.escape(menu)} ▾")).click()
    page.get_by_role("menuitem", name=re.compile(rf"^{re.escape(item)}")).click()


def go(page, name):
    """A page, from the navigation rail. A page holding unsaved edits says how many after a comma."""
    rail = page.get_by_role("navigation", name="Sections").first
    rail.get_by_role("button", name=re.compile(rf"^{re.escape(name)}(,|$)")).click()


def write(page, store=None):
    """Reviews what is staged and writes one store - "Blaster settings", "Profile Medium" - or all.

    The bar says Review beside its own Write when every edit is in one store, and Review and write
    when they are not; either opens the review."""
    page.get_by_role("region", name="Unsaved changes").get_by_role(
        "button", name=re.compile("^Review")).click()
    sheet = page.get_by_role("dialog", name="Review changes")
    if store:
        sheet.get_by_role("button", name=f"Write only {store}").click()
    else:
        sheet.get_by_role("button", name=re.compile(r"^Write \d+ changes?$")).click()


def nothing_unsaved(page, timeout=REBOOT_MS):
    expect(page.get_by_text("No unsaved changes")).to_be_visible(timeout=timeout)


def header(page):
    return page.get_by_role("banner")


def test_an_unwired_blaster_is_offered_presets_and_one_arms_it_across_the_reboot(page, serve):
    served = serve(preset=None)
    connect(open_console(page, served))
    expect(page.get_by_text("Which board is in this blaster?")).to_be_visible()
    expect(page.get_by_role("button", name="Next")).to_be_disabled()

    page.get_by_role("radiogroup", name="Board").get_by_role("radio", name="Trifolium v1.2",
                                                             exact=True).click()
    page.get_by_role("button", name="Next").click()
    # The firmware defaults, as a device with no wiring has them.
    expect(page.get_by_role("radio", name="None", exact=True)).to_be_checked()
    page.get_by_role("button", name="Next").click()
    expect(page.get_by_text("One write, then the blaster restarts.", exact=False)).to_be_visible()
    page.get_by_role("button", name="Set up blaster").click()

    expect(page.get_by_text("Set up this blaster")).to_be_hidden(timeout=REBOOT_MS)
    expect(page.get_by_text(re.compile(r"Connected · fw \d"))).to_be_visible(timeout=REBOOT_MS)
    settings = served.settings()
    assert settings["wiringConfigured"] is True
    assert settings["boardId"] == "trifolium_v1_2"


def blaster_cases():
    """Each blaster config on the board it was built on, and the Fencer on a later Trifolium."""
    paths = sorted((PROJECT / "blasters").glob("*.json"))
    cases = [(p, json.loads(p.read_text(encoding="utf-8"))["board"]) for p in paths]
    cases.append((PROJECT / "blasters" / "fencer.json", "trifolium_v1_4"))
    return [pytest.param(p, board, id=f"{p.stem}-{board}") for p, board in cases]


def board_file(board):
    return json.loads((PROJECT / "boards" / board / "board.json").read_text(encoding="utf-8"))


def board_name(board):
    return board_file(board)["name"]


def fill_unused(board_value, config_value):
    """The config's pin where the board leaves the slot unused, the board's otherwise."""
    if isinstance(config_value, list):
        ours = board_value if isinstance(board_value, list) else []
        return [fill_unused(ours[i] if i < len(ours) else None, pin)
                for i, pin in enumerate(config_value)]
    return config_value if board_value in (None, 255) else board_value


def pin_keys():
    """The device settings the schema shows as pins, by their name in the device config."""
    schema = json.loads((CONSOLE.parent.parent / "src" / "fixtures" / "schema.json").read_text(
        encoding="utf-8"))
    keys = set()

    def walk(nodes):
        for node in nodes:
            key = node.get("key") or ""
            if node.get("display") == "pin" and key.startswith("device:"):
                keys.add(re.sub(r"\[\d+\]$", "", key[len("device:"):]))
            walk(node.get("children") or [])

    walk(schema["tree"])
    return keys


@pytest.mark.parametrize("path,board", blaster_cases())
def test_an_unwired_blaster_set_up_with_a_blaster_config_stores_the_whole_config(
        page, serve, path, board):
    # Every pin as the board has it - and, on the board the file was saved on, as the file has
    # those the board leaves unused - and every other value as the file has it: a setting the
    # firmware clamps on arrival is a blaster that runs differently from the file its builders
    # published.
    blaster = json.loads(path.read_text(encoding="utf-8"))
    name = blaster["device"]["blasterName"]
    served = serve(preset=None)
    connect(open_console(page, served))

    page.get_by_role("radiogroup", name="Board").get_by_role("radio", name=board_name(board),
                                                             exact=True).click()
    page.get_by_role("button", name="Next").click()
    page.get_by_role("radiogroup", name="Blaster config").get_by_role("radio", name=name,
                                                                      exact=True).click()
    for note in blaster.get("notes", []):
        expect(page.get_by_text(note, exact=True)).to_be_visible()
    page.get_by_role("button", name="Next").click()
    writes = 1 + len(blaster["profiles"])
    expect(page.get_by_text(f"{writes} writes, and the blaster restarts after each.",
                            exact=False)).to_be_visible()
    page.get_by_role("button", name="Set up blaster").click()

    expect(page.get_by_text(f"Set up as {name} on {board_name(board)}.")).to_be_visible(
        timeout=3 * REBOOT_MS)
    expect(page.get_by_text("Set up this blaster")).to_be_hidden()
    stored = [served.flash_json("/device.cfg")]
    stored += [served.flash_json(f"/profile{slot}.cfg") for slot in range(len(blaster["profiles"]))]
    pins = pin_keys()
    device = {k: v for k, v in blaster["device"].items() if k not in pins}
    wiring = {k: v for k, v in board_file(board).items() if k in pins}
    device.update(wiring)
    if blaster["board"] == board:
        device.update({k: fill_unused(wiring.get(k), v) for k, v in blaster["device"].items()
                       if k in pins})
    device.update(boardId=board, wiringConfigured=True)
    profiles = blaster["profiles"]
    if device.get("speedPotPin", 255) != 255:
        # A speed pot sets rev RPM and stores it once it holds still, so the file's value never runs.
        profiles = [{k: v for k, v in p.items() if k != "revRPM"} for p in profiles]
    wanted = [device, *profiles]
    names = ["device", *(f"profile{slot}" for slot in range(len(blaster["profiles"])))]
    assert [d for s, w, n in zip(stored, wanted, names) for d in differences(s, w, n)] == []


def test_a_pin_conflict_the_device_resolved_at_boot_is_named_in_a_banner(page, serve):
    served = serve(device={"triggerSwitchPin": 1})
    connect(open_console(page, served))
    banner = page.get_by_text(re.compile(r"Trigger.* is GPIO 1, which .* already claims"))
    expect(banner).to_be_visible()
    expect(banner).to_contain_text("detached for this boot")


def test_the_overview_shows_the_lifetime_usage_stats(page, serve):
    served = serve()
    served.wait_armed()
    connect(open_console(page, served))
    expect(page.get_by_text("Peak ESC temp", exact=True).locator("..")).to_have_text(
        re.compile(r"^Peak ESC temp—Highest"))


def test_a_renamed_blaster_is_written_rebooted_into_and_read_back(page, serve):
    served = serve()
    connect(open_console(page, served))
    page.get_by_role("button", name="Rename this blaster").click()
    name = page.get_by_role("textbox").first
    name.fill("bench")
    name.press("Enter")

    write(page, "Blaster settings")
    nothing_unsaved(page)
    expect(page.get_by_text(re.compile(r"Reconnected"))).to_be_visible(timeout=REBOOT_MS)
    assert served.settings()["blasterName"] == "bench"
    expect(header(page).get_by_text("bench", exact=True)).to_be_visible()


def test_a_device_reset_asks_for_the_word_that_names_what_is_lost_and_keeps_the_wiring(page, serve):
    served = serve(device={"blasterName": "marked"})
    connect(open_console(page, served))
    go(page, "Maintenance")
    resets = page.get_by_role("group", name="Danger zone").get_by_role("button")
    expect(resets).to_have_text(["Reset profile Medium…", "Reset blaster settings…",
                                 "Clear wiring…", "Reset everything…"])
    page.get_by_role("button", name="Reset blaster settings…").click()

    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Your wiring and board survive")
    confirm = dialog.get_by_role("button").last
    word = dialog.get_by_label("Type DEVICE to confirm")
    expect(confirm).to_be_disabled()
    word.fill("wiring")
    expect(confirm).to_be_disabled()
    word.fill("device")
    expect(confirm).to_be_enabled()
    confirm.click()

    expect(page.get_by_text(re.compile(r"Reconnected"))).to_be_visible(timeout=REBOOT_MS)
    settings = served.settings()
    assert settings["blasterName"] == "example"
    assert settings["wiringConfigured"] is True and settings["boardId"] == "trifolium_v1_2"


def test_a_dismissed_port_picker_leaves_the_console_disconnected_and_says_why(page, serve):
    served = serve()
    open_console(page, served)
    page.evaluate("window.__simSerial.pickerCancels = true")
    page.get_by_role("button", name="Connect", exact=True).click()
    expect(page.get_by_text(re.compile("Connect failed: No port selected"))).to_be_visible()
    expect(page.get_by_role("button", name="Connect", exact=True)).to_be_enabled()


def test_a_blaster_the_browser_already_allowed_connects_without_the_picker(page, serve):
    served = serve()
    open_console(page, served)
    # A picker would be dismissed, so connecting at all proves it never opened.
    page.evaluate("window.__simSerial.granted = true; window.__simSerial.pickerCancels = true")
    connect(page)
    expect(page.get_by_text("Connected to the blaster this browser already allowed.")).to_be_visible()


def test_without_web_serial_the_console_goes_over_webusb_and_follows_the_device_through_a_reboot(
        page, serve):
    served = serve()
    connect(open_console(page, served, USB_SHIM))
    page.get_by_role("button", name="Rename this blaster").click()
    name = page.get_by_role("textbox").first
    name.fill("phone")
    name.press("Enter")

    write(page, "Blaster settings")
    expect(page.get_by_text("Reconnected (device re-enumerated).")).to_be_visible(timeout=REBOOT_MS)
    assert served.settings()["blasterName"] == "phone"
    expect(header(page).get_by_text("phone", exact=True)).to_be_visible()


def test_over_webusb_disconnect_releases_the_device_and_the_allowed_one_reopens_without_a_picker(
        page, serve):
    served = serve()
    connect(open_console(page, served, USB_SHIM))
    page.get_by_role("button", name="Disconnect", exact=True).click()
    page.wait_for_function("!window.__simUsb.device.opened", timeout=5000)

    page.evaluate("window.__simUsb.pickerCancels = true")
    connect(page)
    expect(page.get_by_text("Connected to the blaster this browser already allowed.")).to_be_visible()


def test_choose_device_asks_even_when_a_blaster_is_already_allowed(page, serve):
    served = serve()
    open_console(page, served)
    page.evaluate("window.__simSerial.granted = true; window.__simSerial.pickerCancels = true")
    page.get_by_role("button", name="Choose Device", exact=True).click()
    expect(page.get_by_text(re.compile("Connect failed: No port selected"))).to_be_visible()


def test_an_rpm_capture_from_a_rev_saves_and_charts_by_itself_at_the_published_length(page, serve):
    """No button to press: the capture is taken from the log as the console reconnects."""
    served = serve(device={"useRpmLogging": True})
    connect(open_console(page, served))
    served.wait_armed()
    with page.expect_download(timeout=REBOOT_MS) as download:
        served.bench("press", role="rev")
        served.run_for(1500)
        served.bench("release", role="rev")
    # Named to the second, so captures a minute apart never collide.
    stamped = re.compile(r"rpm-capture-\d{4}(-\d\d){2}_\d\d(-\d\d){2}\.csv")
    assert stamped.fullmatch(download.value.suggested_filename)
    expect(page.get_by_text("RPM capture finished - device is back.")).to_be_visible(
        timeout=REBOOT_MS)
    expect(page.get_by_text(re.compile(r"Connected · fw \d"))).to_be_visible()

    go(page, "RPM capture")
    length = served.settings()["rpmLogLength"]
    expect(page.get_by_text(re.compile(rf"^2 motors, {length} samples"))).to_be_visible()

    # Turning saving on saves the capture already shown.
    save = page.get_by_label("Save CSV files")
    save.uncheck()
    with page.expect_download() as download:
        save.check()
    assert stamped.fullmatch(download.value.suggested_filename)


def test_holding_rev_in_the_console_takes_a_capture(page, serve):
    served = serve(device={"useRpmLogging": True})
    connect(open_console(page, served))
    served.wait_armed()
    go(page, "RPM capture")
    hold = page.get_by_role("button", name="Hold to rev")
    expect(hold).to_be_enabled()
    hold.hover()
    page.mouse.down()
    served.run_for(1500)
    page.mouse.up()
    expect(page.get_by_text("RPM capture finished - device is back.")).to_be_visible(
        timeout=REBOOT_MS)
    length = served.settings()["rpmLogLength"]
    expect(page.get_by_text(re.compile(rf"^2 motors, {length} samples"))).to_be_visible()


def test_a_capture_with_the_first_motor_left_out_still_charts(page, serve):
    """Its flat trace once decided the trim on its own and cut every series to nothing."""
    served = serve(device={"useRpmLogging": True})
    connect(open_console(page, served))
    served.wait_armed()
    go(page, "RPM capture")
    page.get_by_role("checkbox", name="Motor 2").uncheck()
    hold = page.get_by_role("button", name="Hold to rev")
    hold.hover()
    page.mouse.down()
    served.run_for(1500)
    page.mouse.up()
    expect(page.get_by_text("RPM capture finished - device is back.")).to_be_visible(
        timeout=REBOOT_MS)
    expect(page.get_by_text(re.compile(r"^2 motors, \d+ samples"))).to_be_visible()
    expect(page.get_by_text("(charting 0)")).to_have_count(0)
    longest = page.evaluate(
        "Math.max(...[...document.querySelectorAll('svg path')].map(p => (p.getAttribute('d') || '').length))")
    assert longest > 1000


def test_the_motor_test_button_spins_that_motor(page, serve):
    served = serve()
    connect(open_console(page, served))
    served.wait_armed()
    go(page, "Blaster settings")
    motors = page.get_by_role("group", name="Motors & PID")
    expect(motors.get_by_role("button", name="Test motor 1")).to_have_count(0)  # not enabled
    motors.get_by_role("button", name="Test motor 2").click()
    expect(page.get_by_text("Motor 2 spun.")).to_be_visible()
    expect(motors.get_by_role("button", name="Set motor 4 to Reversed")).to_be_disabled()


def test_a_setting_that_governs_others_shows_and_hides_them_as_it_is_edited(page, serve):
    """The console evaluates the schema's visibleWhen itself, so the rows move before any write."""
    served = serve()
    connect(open_console(page, served))
    go(page, "Blaster settings")
    expect(page.get_by_text("EMA Filter", exact=True)).to_be_visible()
    expect(page.get_by_text("Throttle Cap", exact=True)).to_have_count(0)

    page.get_by_role("button", name="TBH", exact=True).click()
    expect(page.get_by_text("EMA Filter", exact=True)).to_have_count(0)
    expect(page.get_by_text("I Threshold", exact=True)).to_have_count(0)
    expect(page.get_by_text("Throttle Cap", exact=True)).to_be_visible()

    expect(page.get_by_role("region", name="Unsaved changes")).to_contain_text("1 unsaved change")
    assert served.settings()["flywheelControl"] == "pid"


def log_lines(page, text):
    return page.get_by_text(text).count()


@contextlib.contextmanager
def rebooting(page):
    """Around an action the device answers by rebooting: the console reconnects and reads it again."""
    reconnects, reads = log_lines(page, "Reconnected"), log_lines(page, "> DUMP_BOOT")
    yield
    deadline = time.monotonic() + REBOOT_MS / 1000
    while log_lines(page, "Reconnected") <= reconnects or log_lines(page, "> DUMP_BOOT") <= reads:
        assert time.monotonic() < deadline, "the console did not come back from the reboot"
        page.wait_for_timeout(100)
    expect(page.get_by_text(re.compile(r"Connected · fw \d"))).to_be_visible()


# ---- the splash --------------------------------------------------------------------------------


def lit(x, y):
    """An asymmetric test image, so a flipped or mirrored splash cannot pass for the right one."""
    return (8 <= x < 40 and 8 <= y < 24) or x == 120 or (y == 40 and x < 64)


def write_png(path, pixel_lit):
    """A 128x64 greyscale PNG, black wherever the OLED should light."""
    rows = b"".join(b"\x00" + bytes(0 if pixel_lit(x, y) else 255 for x in range(128))
                    for y in range(64))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", 128, 64, 8, 0, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows))
                     + chunk(b"IEND", b""))


def packed(pixel_lit):
    """The 1024 bytes SplashStore keeps: rows of 16 bytes, the most significant bit leftmost."""
    out = bytearray()
    for y in range(64):
        for byte_x in range(16):
            value = 0
            for bit in range(8):
                value = (value << 1) | pixel_lit(byte_x * 8 + bit, y)
            out.append(value)
    return bytes(out)


def test_a_splash_image_is_uploaded_drawn_at_the_next_boot_and_cleared(page, serve, tmp_path):
    served = serve()
    connect(open_console(page, served))
    image = tmp_path / "splash.png"
    write_png(image, lit)
    go(page, "Splash screen")
    expect(page.get_by_text("On the blaster: the built-in splash")).to_be_visible()
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Choose image").click()
    chooser.value.set_files(str(image))
    page.get_by_role("button", name="Upload to device").click()
    served.until(lambda: served.flash("/splash.bin") == packed(lit))
    expect(page.get_by_text("On the blaster: your custom splash")).to_be_visible()

    # What Download saves uploads back to the same bytes.
    with page.expect_download() as download:
        page.get_by_role("button", name="Download").click()
    saved = tmp_path / "downloaded.png"
    download.value.save_as(saved)
    page.get_by_role("button", name="Clear custom splash").click()
    served.until(lambda: served.flash("/splash.bin") is None)
    expect(page.get_by_text("On the blaster: the built-in splash")).to_be_visible()
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Choose image").click()
    chooser.value.set_files(str(saved))
    page.get_by_role("button", name="Upload to device").click()
    served.until(lambda: served.flash("/splash.bin") == packed(lit))

    # The boot draws its version and board over the splash's bottom rows.
    expected = ["".join("1" if lit(x, y) else "0" for x in range(128)) for y in range(48)]
    with rebooting(page):
        header(page).get_by_role("button", name="Restart", exact=True).click()
        served.until(lambda: served.bench("panel", pixels=True)["pixels"][:48] == expected,
                      REBOOT_MS / 1000)

    go(page, "Splash screen")
    page.get_by_role("button", name="Clear custom splash").click()
    served.until(lambda: served.flash("/splash.bin") is None)


# ---- backups -----------------------------------------------------------------------------------


def save_full_backup(page, folder):
    go(page, "Overview")
    with page.expect_download() as download:
        choose(page, "Back up", "Full Backup")
    saved = folder / "backup.json"
    download.value.save_as(saved)
    return saved


def test_a_full_backup_holds_every_store_and_loading_it_puts_a_changed_setting_back(
        page, serve, tmp_path):
    served = serve()
    connect(open_console(page, served))
    saved = save_full_backup(page, tmp_path)
    bundle = json.loads(saved.read_text(encoding="utf-8"))
    assert bundle["device"]["blasterName"] == "example"
    assert [p["name"] for p in bundle["profiles"]] == ["Low", "Medium", "High"]

    page.get_by_role("button", name="Rename this blaster").click()
    name = page.get_by_role("textbox").first
    name.fill("changed")
    name.press("Enter")
    with rebooting(page):
        write(page, "Blaster settings")
    assert served.settings()["blasterName"] == "changed"

    with page.expect_file_chooser() as chooser:
        choose(page, "Restore", "Full Backup")
    chooser.value.set_files(str(saved))
    expect(page.get_by_text("Loaded backup.json — 1 value(s) differ from the device.")).to_be_visible()
    with rebooting(page):
        write(page, "Blaster settings")
    assert served.settings()["blasterName"] == "example"


def test_a_full_backup_puts_back_every_profile_not_only_the_one_on_screen(page, serve, tmp_path):
    served = serve()
    connect(open_console(page, served))
    saved = save_full_backup(page, tmp_path)
    bundle = json.loads(saved.read_text(encoding="utf-8"))
    bundle["device"]["blasterName"] = "restored"
    for profile in bundle["profiles"]:
        profile["name"] += " B"
    saved.write_text(json.dumps(bundle), encoding="utf-8")

    with page.expect_file_chooser() as chooser:
        choose(page, "Restore", "Full Backup")
    chooser.value.set_files(str(saved))
    pending = page.get_by_role("region", name="Unsaved changes")
    expect(pending).to_contain_text("4 unsaved changes")
    with rebooting(page):
        write(page, "Blaster settings")
    assert served.settings()["blasterName"] == "restored"

    # The write re-read the device, and the three profiles from the backup are still waiting.
    expect(pending).to_contain_text("3 unsaved changes")
    with rebooting(page):
        write(page)
    names = [served.flash_json(f"/profile{slot}.cfg")["name"] for slot in range(3)]
    assert names == ["Low B", "Medium B", "High B"]
    nothing_unsaved(page)


def as_saved_by_2_2(device, boot_action):
    """A device config as firmware 2.2.0 and earlier saved it: one action per switch, no rules."""
    old = {k: v for k, v in device.items() if k != "bootRules"}
    return {**old, "bootAction": boot_action}


@pytest.mark.parametrize("kind", ["Full Backup", "Device Config"])
def test_a_backup_from_before_boot_rules_puts_its_boot_actions_back(page, serve, tmp_path, kind):
    served = serve()
    connect(open_console(page, served))
    saved = save_full_backup(page, tmp_path)
    bundle = json.loads(saved.read_text(encoding="utf-8"))
    bundle["device"] = as_saved_by_2_2(
        bundle["device"], ["none", "profile_1", "none", "none", "bootloader", "none", "none", "none"])
    saved.write_text(json.dumps(bundle if kind == "Full Backup" else bundle["device"]),
                     encoding="utf-8")

    with page.expect_file_chooser() as chooser:
        choose(page, "Restore", kind)
    chooser.value.set_files(str(saved))
    with rebooting(page):
        write(page, "Blaster settings")
    rules = [(r["action"], [k for k, v in r.items() if v is True])
             for r in served.settings()["bootRules"]]
    assert rules == [("profile_1", ["trigger"]), ("bootloader", ["idle"])] + [("none", [])] * 6
    nothing_unsaved(page)


def test_a_backup_offered_as_the_wrong_kind_is_refused_and_stages_nothing(page, serve, tmp_path):
    served = serve()
    connect(open_console(page, served))
    bundle = save_full_backup(page, tmp_path)
    with page.expect_download() as download:
        choose(page, "Back up", "Device Config")
    device = tmp_path / "device.json"
    download.value.save_as(device)

    with page.expect_file_chooser() as chooser:
        choose(page, "Restore", "Device Config")
    chooser.value.set_files(str(bundle))
    expect(page.get_by_text(re.compile(r"backup\.json is a full backup, not a device config"))).to_be_visible()

    with page.expect_file_chooser() as chooser:
        choose(page, "Restore", "Profile into")
    chooser.value.set_files(str(device))
    expect(page.get_by_text(re.compile(r"device\.json does not look like a profile"))).to_be_visible()
    nothing_unsaved(page, timeout=5000)


# ---- profiles ----------------------------------------------------------------------------------


def test_copy_to_puts_the_shown_profile_onto_another_slot_and_keeps_that_slots_name(page, serve):
    served = serve(profiles={1: {"schemaVersion": 2, "name": "Medium", "dwellTime_ms": 2500}})
    connect(open_console(page, served))
    go(page, "Profiles")
    page.get_by_role("button", name="Copy to...").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("combobox", name="Copy to").click()
    page.get_by_role("option", name="Low").click()
    dialog.get_by_role("button", name="Copy", exact=True).click()
    expect(page.get_by_text("Copied Medium onto Low.")).to_be_visible()

    copied = served.flash_json("/profile0.cfg")
    assert copied["name"] == "Low"
    assert copied["dwellTime_ms"] == 2500


def mode_rows(page):
    return page.get_by_role("group", name="Fire Modes").get_by_role("row")


def test_fire_modes_added_changed_and_deleted_in_the_editor_reach_the_running_profile(page, serve):
    served = serve()
    connect(open_console(page, served))
    go(page, "Profiles")

    page.get_by_role("group", name="Fire Modes").get_by_role("button", name="+").click()
    added = mode_rows(page).nth(4)  # the header row, modes 1-3, then the new one
    added.get_by_role("combobox").click()
    page.get_by_role("option", name="BURST", exact=True).click()
    burst_length = added.get_by_role("spinbutton").first
    burst_length.fill("3")
    burst_length.press("Tab")
    mode_rows(page).nth(1).get_by_role("button", name="✕").click()  # AUTO

    with rebooting(page):
        write(page, "Profile Medium")
    stored = served.flash_json("/profile1.cfg")
    modes = stored["fireModes"][:stored["activeModeCount"]]
    assert [m["burstMode"] for m in modes] == ["binary", "semi", "burst"]
    assert modes[2]["burstLength"] == 3
    assert modes[stored["defaultFiringMode"]]["burstMode"] == "binary"  # the default moved with it


def test_an_edit_to_one_fire_mode_marks_that_mode_alone(page, serve):
    connect(open_console(page, serve()))
    go(page, "Profiles")
    first, second = mode_rows(page).nth(1).get_by_role("combobox"), mode_rows(page).nth(2).get_by_role("combobox")
    first.click()
    page.get_by_role("option", name="SEMI", exact=True).click()

    # The edit mark is a thicker border on the field's notched outline.
    outline = "el => getComputedStyle(el.parentElement.querySelector('.MuiOutlinedInput-notchedOutline')).borderTopWidth"
    assert first.evaluate(outline) == "2px"
    assert second.evaluate(outline) == "1px"


# ---- wiring ------------------------------------------------------------------------------------


def wiring_row(page, control):
    return page.get_by_role("group", name="Wiring").get_by_role("row", name=re.compile(rf"^{control} "))


def test_changing_the_board_shows_what_moves_before_it_loads(page, serve):
    served = serve(preset="trifolium_v1_2")
    connect(open_console(page, served))
    header(page).get_by_role("button", name=re.compile(r"^Board: ")).click()
    board = page.get_by_role("radiogroup", name="Board")
    expect(board.get_by_role("radio", name="Trifolium v1.2", exact=True)).to_be_checked()
    board.get_by_role("radio", name="Trifolium v1.1", exact=True).click()
    page.get_by_role("button", name="Next").click()
    expect(page.get_by_text("in place of Trifolium v1.2", exact=False)).to_be_visible()
    assert served.settings()["boardId"] == "trifolium_v1_2"  # nothing written until confirmed
    page.get_by_role("button", name="Load wiring").click()

    expect(page.get_by_text("Loaded the Trifolium v1.1 wiring.")).to_be_visible(timeout=REBOOT_MS)
    assert served.settings()["boardId"] == "trifolium_v1_1"
    expect(page.get_by_role("radiogroup", name="Board")).to_be_hidden()

def test_a_pin_edited_in_the_wiring_table_is_marked_modified_and_written(page, serve):
    served = serve()
    connect(open_console(page, served))
    go(page, "Wiring")
    trigger = wiring_row(page, "Trigger").get_by_role("spinbutton")
    trigger.fill("20")
    trigger.press("Tab")
    expect(header(page).get_by_text("Trifolium v1.2 (modified)")).to_be_visible()

    with rebooting(page):
        write(page, "Blaster settings")
    assert served.settings()["triggerSwitchPin"] == 20
    expect(header(page).get_by_text("Trifolium v1.2 (modified)")).to_be_visible()


def test_unused_is_a_choice_in_the_wiring_table_and_writes_255(page, serve):
    served = serve()
    connect(open_console(page, served))
    go(page, "Wiring")
    wiring_row(page, "Rev").get_by_role("button", name="unused").click()
    expect(wiring_row(page, "Rev").get_by_role("spinbutton")).to_be_disabled()

    with rebooting(page):
        write(page, "Blaster settings")
    assert served.settings()["revSwitchPin"] == 255


def test_each_pin_field_in_the_wiring_table_is_named_for_its_pin(page, serve):
    served = serve()
    connect(open_console(page, served))
    go(page, "Wiring")
    table = page.get_by_role("group", name="Wiring")
    expect(wiring_row(page, "Trigger").get_by_role("spinbutton", name="Trigger Pin")).to_be_visible()
    expect(table.get_by_role("spinbutton", name="ESC 1 Pin", exact=True)).to_be_visible()
    expect(table.get_by_role("spinbutton", name="unused", exact=True)).to_have_count(0)


# Every diagram label on the page, and the pairs of them drawn over each other.
LABEL_OVERLAPS = """() => {
  const labels = [...document.querySelectorAll('.MuiTypography-caption')]
    .filter(e => getComputedStyle(e).position === 'absolute' && e.textContent.trim())
    .map(e => ({text: e.textContent.trim(), r: e.getBoundingClientRect()}));
  const hits = [];
  for (let i = 0; i < labels.length; i++)
    for (let j = i + 1; j < labels.length; j++) {
      const a = labels[i].r, b = labels[j].r;
      const x = Math.min(a.right, b.right) - Math.max(a.left, b.left);
      const y = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (x > 1 && y > 1) hits.push(labels[i].text + ' / ' + labels[j].text);
    }
  return {wrapped: labels.filter(l => l.r.height > 20).length, hits};
}"""


def test_a_diagram_label_too_long_for_one_line_is_given_its_room_rather_than_drawn_over(page, serve):
    """The menu button on select 0's pin names that pad for both, which wraps - right under
    Select 2's label."""
    served = serve(device={"menuButtonPin": 9})
    connect(open_console(page, served))
    go(page, "Wiring")
    page.get_by_role("button", name="Board pins").click()
    expect(page.get_by_text(re.compile("^Menu Button / Select 0")).first).to_be_visible()

    deadline = time.monotonic() + 3
    while True:
        found = page.evaluate(LABEL_OVERLAPS)
        if not found["hits"] or time.monotonic() > deadline:
            break
        page.wait_for_timeout(100)
    assert found["wrapped"] >= 1
    assert found["hits"] == []


def test_the_wiring_page_draws_the_parts_wired_up_and_remembers_the_drawing_picked(page, serve):
    served = serve()
    connect(open_console(page, served))
    go(page, "Wiring")
    hookup = page.get_by_role("img", name=re.compile("^Hookup diagram"))
    expect(hookup).to_be_visible()
    for part in ("trigger", "rev", "battery"):
        expect(hookup.locator(f'[data-part="{part}"]')).to_have_count(1)

    page.get_by_role("button", name="Board pins").click()
    expect(hookup).to_have_count(0)
    page.reload()
    connect(page)
    go(page, "Wiring")
    expect(page.get_by_role("button", name="Board pins")).to_have_attribute("aria-pressed", "true")


def boot_rule(page, n):
    return page.get_by_role("group", name="Boot Actions").get_by_role("row", name=f"Rule {n}")


def test_a_boot_rule_that_loads_a_slot_names_the_profile_there_even_before_a_rename_is_written(
        page, serve):
    served = serve()
    connect(open_console(page, served))
    go(page, "Profiles")
    name = page.get_by_role("textbox", name="Name", exact=True)
    names = ["Low", "Medium", "High"]
    names[names.index(name.input_value())] = "Indoor"
    name.fill("Indoor")

    go(page, "Blaster settings")
    boot_rule(page, 3).get_by_role("combobox").click()
    slots = page.get_by_role("option").filter(has_text=re.compile("^Slot"))
    expect(slots).to_have_text([f"Slot {i + 1} · {n}" for i, n in enumerate(names)])


def test_dragging_a_boot_rule_to_the_top_shifts_the_rest_down_one(page, serve):
    served = serve()
    connect(open_console(page, served))
    go(page, "Blaster settings")
    before = served.settings()["bootRules"]
    boot_rule(page, 3).get_by_role("button", name="Drag rule 3").drag_to(boot_rule(page, 1))

    with rebooting(page):
        write(page, "Blaster settings")
    after = served.settings()["bootRules"]
    assert after[:4] == [before[2], before[0], before[1], before[3]]


def test_a_boot_rule_moves_with_the_arrow_keys_on_its_handle(page, serve):
    served = serve()
    connect(open_console(page, served))
    go(page, "Blaster settings")
    before = served.settings()["bootRules"]
    handle = boot_rule(page, 1).get_by_role("button", name="Drag rule 1")
    handle.focus()
    page.keyboard.press("ArrowDown")
    expect(boot_rule(page, 2).get_by_role("button", name="Drag rule 2")).to_be_focused()

    with rebooting(page):
        write(page, "Blaster settings")
    after = served.settings()["bootRules"]
    assert after[:3] == [before[1], before[0], before[2]]


# ---- released firmware and the console's own build ---------------------------------------------

SITE = "https://davidpyo.github.io/trifolium-controller/"  # where a local build points


def uf2_image(fill=0, address=0x10000000, number=0, count=1):
    """A one-block RP2040 .uf2, at the start of flash unless told otherwise - all the dialog's parser
    asks of one."""
    header = struct.pack("<8I", 0x0A324655, 0x9E5D5157, 0x2000, address, 256, number, count, 0xE48BFF56)
    return header + bytes([fill]) * 256 + bytes(476 - 256) + struct.pack("<I", 0x0AB16F30)


def answer(body):
    """A route handler serving `body`. Playwright hands a handler the request as a second argument,
    so the body cannot ride in as a default."""
    return lambda route: route.fulfill(body=body)


def serve_releases(page, files):
    """Stands in for the site's firmware folder: `files` maps each tag to the .uf2 it lists."""
    releases = []
    for tag, data in files.items():
        release = {"tag_name": tag, "published_at": "2026-09-25T00:00:00Z",
                   "assets": [{"name": f"trifolium-{tag[1:]}-universal.uf2", "url": ""}]}
        releases.append(build_site.entry(release, build_site.listable(release), data))
    page.route(SITE + "firmware/releases.json",
               lambda route: route.fulfill(json={"releases": releases}))
    for release, data in zip(releases, files.values()):
        page.route(SITE + "firmware/" + release["file"], answer(data))
    return releases


def open_flash_dialog(page):
    go(page, "Firmware")
    page.get_by_role("button", name="Flash Firmware").click()
    return page.get_by_role("dialog")


def test_flash_firmware_offers_the_sites_releases_newest_first_and_loads_one_after_checking_it(
        page, serve):
    serve_releases(page, {"v2.1.0": uf2_image(), "v2.2.0": uf2_image(1)})
    open_console(page, serve())
    dialog = open_flash_dialog(page)
    dialog.get_by_role("combobox", name="Released firmware").click()
    expect(page.get_by_role("option")).to_have_text(["v2.2.0 (latest)", "v2.1.0"])
    page.get_by_role("option", name="v2.2.0 (latest)").click()
    expect(dialog.get_by_text(
        re.compile(r"^v2\.2\.0 \(trifolium-2\.2\.0-universal\.uf2\) — .*, 1 blocks$"))).to_be_visible()


def test_a_release_that_does_not_match_the_list_is_refused(page, serve):
    listed = serve_releases(page, {"v2.2.0": uf2_image()})
    page.route(SITE + "firmware/" + listed[0]["file"],
               lambda route: route.fulfill(body=uf2_image(fill=7)))  # the last route wins
    open_console(page, serve())
    dialog = open_flash_dialog(page)
    dialog.get_by_role("combobox", name="Released firmware").click()
    page.get_by_role("option", name="v2.2.0 (latest)").click()
    expect(dialog.get_by_text("v2.2.0 failed its checksum")).to_be_visible()
    expect(dialog.get_by_text(re.compile(r"1 blocks$"))).to_have_count(0)


def test_without_the_site_the_dialog_says_so_and_still_takes_a_file(page, serve, tmp_path):
    page.route(SITE + "firmware/**", lambda route: route.abort())
    open_console(page, serve())
    dialog = open_flash_dialog(page)
    expect(dialog.get_by_text(re.compile("^Releases unavailable: Could not reach"))).to_be_visible()
    expect(dialog.get_by_role("combobox", name="Released firmware")).to_be_disabled()

    image = tmp_path / "local.uf2"
    image.write_bytes(uf2_image())
    with page.expect_file_chooser() as chooser:
        dialog.get_by_role("button", name="Or choose a .uf2 file").click()
    chooser.value.set_files(str(image))
    expect(dialog.get_by_text(re.compile(r"^local\.uf2 — .*, 1 blocks$"))).to_be_visible()


def test_a_factory_image_is_said_to_replace_the_blasters_config_before_it_is_flashed(
        page, serve, tmp_path):
    page.route(SITE + "firmware/**", lambda route: route.abort())
    open_console(page, serve())
    dialog = open_flash_dialog(page)
    kept = dialog.get_by_text(re.compile(r"^This replaces the firmware\. Wiring, tuning and profiles are kept"))
    expect(kept).to_be_visible()

    # The program, and a page of the settings area (uf2.ts's SETTINGS_AREA_START), as release.py's
    # --board/--blaster image carries it.
    image = tmp_path / "factory.uf2"
    image.write_bytes(uf2_image(count=2) + uf2_image(address=0x1017F000, number=1, count=2))
    with page.expect_file_chooser() as chooser:
        dialog.get_by_role("button", name="Or choose a .uf2 file").click()
    chooser.value.set_files(str(image))
    expect(dialog.get_by_text(re.compile(r"^This image carries its own config: flashing it replaces"))).to_be_visible()
    expect(kept).to_be_hidden()


def test_the_footer_names_the_build_and_offers_the_offline_copy(page, serve):
    open_console(page, serve())
    expect(page.get_by_text(
        re.compile(r"^Trifolium Console · built from [0-9a-f]{7}-local on \d{4}-\d\d-\d\d$"))).to_be_visible()
    offline = page.get_by_role("link", name="Download for offline use")
    expect(offline).to_have_attribute("href", SITE + "trifolium-console.html")
    expect(offline).to_have_attribute("download", "trifolium-console.html")


def test_a_setting_says_what_it_does_and_the_mode_list_what_each_mode_does(page, serve):
    connect(open_console(page, serve()))
    go(page, "Profiles")
    label = page.locator("#root").get_by_text("Spindown Speed", exact=True)  # not the tooltip's
    label.hover()
    expect(page.get_by_role("tooltip")).to_contain_text("How quickly the flywheels may slow down")
    expect(label).to_have_accessible_description(re.compile(r"How quickly the flywheels"))

    page.get_by_role("group", name="Fire Modes").get_by_role("combobox").first.click()
    plasma = page.get_by_role("option", name="PLASMA", exact=True)
    expect(plasma).to_have_accessible_description(re.compile(r"^A charge-up shot"))


# ---- staging and search ------------------------------------------------------------------------


def ema_row(page):
    return page.locator('[data-key="device:EMAFilter"]')


def test_an_edit_says_what_the_device_holds_and_reverting_it_in_the_review_puts_it_back(page, serve):
    connect(open_console(page, serve()))
    go(page, "Blaster settings")
    field = ema_row(page).get_by_role("spinbutton")
    before = field.input_value()
    field.fill("3" if before != "3" else "2")
    field.press("Tab")
    expect(ema_row(page)).to_contain_text(f"was {before}")

    page.get_by_role("region", name="Unsaved changes").get_by_role("button", name="Review").click()
    sheet = page.get_by_role("dialog", name="Review changes")
    expect(sheet).to_contain_text("EMA Filter")
    sheet.get_by_role("button", name="Revert EMA Filter").click()
    expect(sheet).to_contain_text("Nothing to write")
    sheet.get_by_role("button", name="Close").last.click()
    expect(field).to_have_value(before)
    nothing_unsaved(page, timeout=5000)


def test_an_edit_put_back_by_hand_is_no_longer_unsaved(page, serve):
    connect(open_console(page, serve()))
    go(page, "Blaster settings")
    field = ema_row(page).get_by_role("spinbutton")
    before = field.input_value()
    field.fill("3" if before != "3" else "2")
    field.press("Tab")
    expect(page.get_by_role("region", name="Unsaved changes")).to_contain_text("1 unsaved change")
    field.fill(before)
    field.press("Tab")
    nothing_unsaved(page, timeout=5000)


def test_search_finds_a_setting_by_what_it_does_and_opens_it(page, serve):
    connect(open_console(page, serve()))
    page.keyboard.press("Control+K")
    page.get_by_role("combobox", name="Search settings and commands").fill("slow down")
    page.get_by_role("option", name=re.compile("^Spindown Speed")).click()
    rail = page.get_by_role("navigation", name="Sections").first
    expect(rail.get_by_role("button", name="Profiles")).to_have_attribute("aria-current", "page")
    row = page.locator('[data-key="profile:spindownSpeed"]')
    expect(row.get_by_role("spinbutton")).to_be_focused()


def test_an_edit_to_one_store_is_written_from_the_bar_in_one_click(page, serve):
    served = serve()
    connect(open_console(page, served))
    page.get_by_role("button", name="Rename this blaster").click()
    name = page.get_by_role("textbox").first
    name.fill("direct")
    name.press("Enter")
    with rebooting(page):
        page.get_by_role("region", name="Unsaved changes").get_by_role(
            "button", name="Write to blaster").click()
    assert served.settings()["blasterName"] == "direct"
    nothing_unsaved(page)


def test_read_from_device_in_the_top_bar_puts_back_what_the_blaster_holds(page, serve):
    connect(open_console(page, serve()))
    go(page, "Blaster settings")
    field = ema_row(page).get_by_role("spinbutton")
    before = field.input_value()
    field.fill("3" if before != "3" else "2")
    field.press("Tab")
    header(page).get_by_role("button", name="Read", exact=True).click()
    nothing_unsaved(page)
    expect(field).to_have_value(before)


def test_the_console_reopens_on_the_page_it_was_left_on(page, serve):
    served = serve()
    connect(open_console(page, served))
    go(page, "Wiring")
    page.reload()
    connect(page)
    rail = page.get_by_role("navigation", name="Sections").first
    expect(rail.get_by_role("button", name="Wiring")).to_have_attribute("aria-current", "page")


def test_a_boot_that_dropped_a_pin_opens_on_overview_whatever_page_was_left_open(page, serve):
    served = serve(device={"triggerSwitchPin": 1})
    open_console(page, served)
    go(page, "Wiring")
    page.reload()
    connect(page)
    rail = page.get_by_role("navigation", name="Sections").first
    expect(rail.get_by_role("button", name="Overview")).to_have_attribute("aria-current", "page")


def log_height(page):
    return page.get_by_role("log").bounding_box()["height"]


def test_verbose_logging_is_switched_from_the_log_bar(page, serve):
    served = serve()
    connect(open_console(page, served))
    verbose = page.get_by_role("switch", name="Verbose logging")
    expect(verbose).not_to_be_checked()
    verbose.click()
    expect(verbose).to_be_checked(timeout=REBOOT_MS)
    expect(page.get_by_text(re.compile(r"Connected · fw \d"))).to_be_visible(timeout=REBOOT_MS)
    assert served.settings()["printTelemetry"] is True
    # Moved, not copied: the top bar's menu no longer carries it.
    header(page).get_by_role("button", name=re.compile("^More")).click()
    expect(page.get_by_role("menuitem", name=re.compile("verbose", re.I))).to_have_count(0)

def test_the_log_is_resized_from_its_top_edge_and_keeps_its_height(page, serve):
    open_console(page, serve())
    handle = page.get_by_role("separator", name="Resize the log")
    before = log_height(page)
    box = handle.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, y - 90, steps=5)
    page.mouse.up()
    taller = log_height(page)
    assert taller == pytest.approx(before + 90, abs=4)

    handle.focus()
    page.keyboard.press("ArrowDown")
    assert log_height(page) == pytest.approx(taller - 18, abs=2)

    page.reload()
    assert log_height(page) == pytest.approx(taller - 18, abs=2)
    page.get_by_role("separator", name="Resize the log").dblclick()
    assert log_height(page) == pytest.approx(before, abs=2)


def test_every_page_has_the_same_width(page, serve):
    open_console(page, serve())
    widths = set()
    for name in ("Overview", "Profiles", "Blaster settings", "Wiring", "Maintenance", "Firmware"):
        go(page, name)
        heading = page.locator("#main h2").first
        widths.add(round(heading.evaluate("el => el.closest('#main > div').getBoundingClientRect().width")))
    assert len(widths) == 1, widths


# ---- the simulator panel -----------------------------------------------------------------------


def open_panel(page, served):
    # Not the default wait for "load", which includes the 1 MB console in the iframe beside it.
    page.goto(f"http://127.0.0.1:{served.http}/", wait_until="domcontentloaded")
    expect(page.get_by_text(re.compile(r"^Running · up"))).to_be_visible(timeout=REBOOT_MS)
    return page


def switch(page, label):
    return page.locator("#switches").get_by_role("button", name=re.compile(rf"^{label} ?GPIO"))


def test_the_panel_offers_a_button_for_each_wired_switch_and_a_held_trigger_fires(page, serve):
    served = serve()
    open_panel(page, served)
    for label, pin in (("Trigger", 21), ("Rev", 18), ("Menu", 19)):
        expect(switch(page, label)).to_have_text(f"{label}GPIO {pin}", timeout=REBOOT_MS)
    for unwired in ("Cycle", "Idle", "Safety", "Select 1", "Select 2", "Select 3"):
        expect(switch(page, unwired)).to_have_count(0)
    expect(page.locator("#led-label")).to_have_text(re.compile(r"^LED · not wired"))

    served.wait_armed()
    trigger = switch(page, "Trigger").bounding_box()
    page.mouse.move(trigger["x"] + trigger["width"] / 2, trigger["y"] + trigger["height"] / 2)
    page.mouse.down()
    expect(page.get_by_text(re.compile(r"^[1-9]\d* shots? this boot$"))).to_be_visible(timeout=5000)
    page.mouse.up()
    assert served.bench("extends")["at_us"]
    expect(page.get_by_text(re.compile(r"^Motor 2"))).to_be_visible()
    expect(page.locator("#wheels small").filter(has_text=re.compile(r"^last dart at [\d,]+$"))
           .first).to_be_visible()
    # Each pulse is the extend time for the pack: 25 ms at 16.8 V to 40 ms at 11.8 V by default, so
    # about 26 ms at the simulator's 16.4 V.
    expect(page.locator("#solenoid-label")).to_have_text(
        re.compile(r"^Solenoid · GPIO 24 · (powered|off) · last pulse 2[5-7]\.\d ms$"))


def test_an_esc_driven_pusher_lights_and_counts_on_the_panel_as_a_fet_driven_one_does(page, serve):
    served = serve(preset="trifolium_v1_4", device={"pusherDrive": "esc"})
    open_panel(page, served)
    label = page.locator("#solenoid-label")
    expect(label).to_have_text("Pusher · ESC channel 3 · off", timeout=REBOOT_MS)

    served.wait_armed()
    trigger = switch(page, "Trigger").bounding_box()
    page.mouse.move(trigger["x"] + trigger["width"] / 2, trigger["y"] + trigger["height"] / 2)
    page.mouse.down()
    expect(page.get_by_text(re.compile(r"^[1-9]\d* shots? this boot$"))).to_be_visible(timeout=5000)
    page.mouse.up()
    expect(label).to_have_text(
        re.compile(r"^Pusher · ESC channel 3 · (powered|off) · last pulse 2[5-7]\.\d ms$"))


def test_a_wired_led_on_the_panel_is_lit_once_armed_and_blinks_below_the_cutoff(page, serve):
    served = serve(preset="diana_v1_2")  # the boards that wire the LED, on GPIO 27
    open_panel(page, served)
    label = page.locator("#led-label")
    expect(label).to_have_text("LED · GPIO 27 · on", timeout=REBOOT_MS)
    served.wait_armed()
    served.bench("pack", mv=12000)  # below a 4S pack's 13.2 V cutoff, which LED Warning's default names
    expect(label).to_have_text("LED · GPIO 27 · off", timeout=10000)
    expect(label).to_have_text("LED · GPIO 27 · on", timeout=5000)


def test_the_panel_names_the_mode_the_firmware_is_in(page, serve):
    served = serve()
    open_panel(page, served)
    status = page.locator("#status")
    expect(status).to_contain_text("Mode BINARY", timeout=REBOOT_MS)  # the v1.2's, grounding none
    page.locator("#selector").get_by_role("radio").nth(0).click()
    expect(status).to_contain_text("Mode AUTO")


def test_a_switch_select_fire_is_one_switch_with_a_position_per_pin_and_one_grounding_none(page, serve):
    served = serve()
    open_panel(page, served)
    positions = page.locator("#selector").get_by_role("radio")
    expect(positions).to_have_text([re.compile(r"^Select 1\s*GPIO 9$"), re.compile(r"^None"),
                                    re.compile(r"^Select 3\s*GPIO 10$")], timeout=REBOOT_MS)
    first, none, third = positions.nth(0), positions.nth(1), positions.nth(2)
    expect(none).to_have_attribute("aria-checked", "true")

    def mode():
        return served.bench("peek", names=["firingMode"])["values"]["firingMode"]

    at_none = mode()
    first.click()
    expect(first).to_have_attribute("aria-checked", "true")
    expect(none).to_have_attribute("aria-checked", "false")
    served.until(lambda: mode() != at_none)
    at_first = mode()
    third.click()
    expect(third).to_have_attribute("aria-checked", "true")
    expect(first).to_have_attribute("aria-checked", "false")
    served.until(lambda: mode() not in (at_none, at_first))
    none.click()
    expect(none).to_have_attribute("aria-checked", "true")
    served.until(lambda: mode() == at_none)


def test_an_encoder_select_fire_is_a_knob_with_a_detent_per_combination_of_its_lines(page, serve):
    served = serve(device={"selectFireType": "encoder"})
    open_panel(page, served)
    detents = page.get_by_role("radiogroup", name="Encoder").get_by_role("radio")
    expect(detents).to_have_text(["0", "1", "2", "3"], timeout=REBOOT_MS)
    expect(page.locator("#selector")).to_be_hidden()

    def mode():
        return served.bench("peek", names=["firingMode"])["values"]["firingMode"]

    # The default profile: positions 1-3 are AUTO, BINARY and SEMI, and none is BINARY.
    detents.nth(3).click()
    expect(detents.nth(3)).to_have_attribute("aria-checked", "true")
    expect(page.locator("#encoder-lines")).to_have_text("Position 3: GPIO 9 + GPIO 10 grounded")
    served.until(lambda: mode() == 2)
    page.keyboard.press("[")
    expect(detents.nth(2)).to_have_attribute("aria-checked", "true")
    served.until(lambda: mode() == 1)
    detents.nth(1).click()
    served.until(lambda: mode() == 0)


def test_the_panel_loads_a_magazine_whose_breech_the_dart_switch_reads(page, serve):
    served = serve(device={"dartSwitchPin": 20})
    open_panel(page, served)
    label = page.locator("#magazine-label")
    expect(label).to_have_text("No magazine in: every push launches a dart.", timeout=REBOOT_MS)
    expect(switch(page, "Dart")).to_have_count(0)  # the magazine is what fills the breech

    def present():
        return served.bench("peek", names=["dart"])["values"]["dart"]["present"]

    size = page.locator("#mag-size")
    size.fill("6")
    size.press("Enter")
    page.get_by_role("button", name="Reload magazine").click()
    expect(label).to_have_text(re.compile(r"^6 of 6 left · a dart in the breech · 0 fired, 0 dry$"))
    expect(page.locator("#breech-lamp")).to_have_class(re.compile(r"\bon\b"))
    served.until(present)


def test_with_no_speed_pot_wired_the_panel_has_no_pot_slider(page, serve):
    open_panel(page, serve())
    expect(page.locator("#switches button").first).to_be_visible(timeout=REBOOT_MS)
    expect(page.locator("#pot")).to_be_hidden()


def test_a_wired_speed_pot_is_a_slider_that_moves_the_rev_target(page, serve):
    served = serve(device={"speedPotPin": 27})
    open_panel(page, served)
    pot = page.locator("#pot")
    expect(pot).to_be_visible(timeout=REBOOT_MS)

    def rev_rpm():
        return served.bench("peek", names=["motors"])["values"]["motors"][1]["revRPM"]

    served.until(lambda: rev_rpm() == 30000)  # the slider starts at full travel: Pot Max RPM
    pot.fill("0")
    served.until(lambda: rev_rpm() == 15000)  # Pot Min RPM
    expect(page.locator("#pot-value")).to_have_text("0%")


def test_an_encoder_select_fire_shows_each_combination_of_its_lines_in_place_of_the_switch(page, serve):
    connect(open_console(page, serve(device={"selectFireType": "encoder"})))
    go(page, "Profiles")
    encoder = page.get_by_role("group", name="Selector Encoder")
    expect(encoder).to_be_visible()
    expect(page.get_by_role("group", name="Selector Switch")).to_be_hidden()
    rows = encoder.locator("tbody tr")
    expect(rows.locator("td:nth-child(1)")).to_have_text(["0", "1", "2", "3"])
    expect(rows.locator("td:nth-child(2)")).to_have_text(["none", "GP9", "GP10", "GP9 + GP10"])
    # A mode and a profile picker per position, position 0's being the Default Mode and Profile.
    expect(rows.locator("td:nth-child(3)").get_by_role("combobox")).to_have_count(4)
    expect(rows.locator("td:nth-child(4)").get_by_role("combobox")).to_have_count(4)


def test_a_profile_picked_for_an_encoder_position_is_written_to_the_device(page, serve):
    served = serve(device={"selectFireType": "encoder"})
    connect(open_console(page, served))
    go(page, "Profiles")
    position3 = page.get_by_role("group", name="Selector Encoder").locator("tbody tr").nth(3)
    position3.locator("td:nth-child(4)").get_by_role("combobox").click()
    page.get_by_role("option", name="Low", exact=True).click()

    with rebooting(page):
        write(page, "Blaster settings")
    assert served.settings()["switchPositionProfile"][:3] == [0, 1, 0]


def test_a_button_select_fire_makes_select_1_a_push_button_that_steps_the_mode(page, serve):
    served = serve(device={"selectFireType": "button"})

    def mode():
        return served.bench("peek", names=["firingMode"])["values"]["firingMode"]

    open_panel(page, served)
    button = switch(page, "Select 1")
    expect(button).to_be_visible(timeout=REBOOT_MS)
    expect(button).not_to_have_attribute("aria-pressed", re.compile("."))
    expect(page.locator("#selector")).to_be_hidden()
    before = mode()
    box = button.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    served.run_for(150)
    page.mouse.up()
    served.until(lambda: mode() != before)
    expect(button).not_to_have_class(re.compile("held"))


def test_a_latching_switch_on_the_panel_stays_on_and_the_firmware_follows_it(page, serve):
    served = serve(device={"safetySwitchPin": 11})

    def engaged():
        return served.bench("peek", names=["safetyEngaged"])["values"]["safetyEngaged"]

    open_panel(page, served)
    safety = switch(page, "Safety")
    expect(safety).to_have_attribute("aria-pressed", "false", timeout=REBOOT_MS)
    before = engaged()
    safety.click()
    expect(safety).to_have_attribute("aria-pressed", "true")
    served.until(lambda: engaged() != before)
    safety.click()
    expect(safety).to_have_attribute("aria-pressed", "false")
    served.until(lambda: engaged() == before)


def test_the_pack_slider_sets_what_the_battery_monitor_reads(page, serve):
    served = serve()
    open_panel(page, served)
    page.locator("#pack").evaluate(
        "el => { el.value = 12000; el.dispatchEvent(new Event('input')); el.dispatchEvent(new Event('change')); }")
    expect(page.locator("#pack-value")).to_have_text("12.0 V")
    served.until(lambda: served.bench("peek", names=["battery"])["values"]["battery"]["mv"] < 12500)


def plug_in_pack(page, mv):
    page.locator("#pack").evaluate(
        f"el => {{ el.value = {mv}; el.dispatchEvent(new Event('input')); el.dispatchEvent(new Event('change')); }}")


def test_power_on_from_battery_shows_each_esc_starting_until_it_answers(page, serve):
    served = serve(instant_escs=False)
    open_panel(page, served)
    page.get_by_role("button", name="Power on from battery").click()
    expect(page.get_by_text("ESC starting").first).to_be_visible(timeout=REBOOT_MS)
    expect(page.locator("#wheels small")).to_have_count(0, timeout=REBOOT_MS)
    expect(page.locator("#pack-value")).to_have_text("16.4 V")


def test_power_on_from_usb_leaves_the_escs_unpowered_until_the_slider_plugs_the_pack_in(page, serve):
    served = serve(instant_escs=False)
    open_panel(page, served)
    page.get_by_role("button", name="Power on from USB").click()
    expect(page.locator("#pack-value")).to_have_text("unplugged", timeout=REBOOT_MS)
    expect(page.get_by_text("ESC unpowered")).to_have_count(2, timeout=REBOOT_MS)
    plug_in_pack(page, 16400)
    expect(page.get_by_text("ESC starting").first).to_be_visible()
    expect(page.locator("#wheels small")).to_have_count(0, timeout=REBOOT_MS)
    expect(page.locator("#pack-value")).to_have_text("16.4 V")


def test_the_console_beside_the_panel_talks_to_the_same_blaster(page, serve):
    served = serve()
    open_panel(page, served)
    console = page.frame_locator("#console")
    console.get_by_role("button", name="Connect", exact=True).click()
    expect(console.get_by_text(re.compile(r"Connected · fw \d"))).to_be_visible(timeout=REBOOT_MS)


def test_the_note_is_saved_from_the_overview_and_read_back_on_the_next_connect(page, serve):
    served = serve()
    connect(open_console(page, served))
    box = page.get_by_role("textbox", name="Note")
    save = page.get_by_role("button", name="Save note")
    expect(box).to_have_value("")
    expect(save).to_be_disabled()

    box.fill("x" * 201)
    expect(page.get_by_text("too long to save", exact=False)).to_be_visible()
    expect(save).to_be_disabled()

    text = 'Loaner "B"\nnew wheels, 4S only'
    box.fill(text)
    save.click()
    served.until(lambda: served.flash("/note.txt") == text.encode())
    expect(save).to_be_disabled()

    page.reload()
    connect(page)
    expect(box).to_have_value(text)


def test_the_shot_count_shows_and_only_its_own_button_resets_it(page, serve):
    served = serve(device={"useRpmBaseShotCounter": False})  # a shot per push
    served.wait_armed()
    served.bench("tap", role="trigger", holdMs=100)
    served.until(lambda: served.bench("extends")["at_us"])
    served.run_for(1000)
    fired = len(served.bench("extends")["at_us"])

    connect(open_console(page, served))
    expect(page.get_by_text(f"{fired} since power-on")).to_be_visible()

    go(page, "Maintenance")
    expect(page.get_by_text(f"{fired} shots", exact=True)).to_be_visible()
    page.get_by_role("button", name="Reset shot counter…").click()
    dialog = page.get_by_role("dialog", name="Reset the shot counter?")
    dialog.get_by_label("Type SHOTS to confirm").fill("shots")
    dialog.get_by_role("button", name="Reset shot counter").click()
    served.until(lambda: stored_shots(served.flash) == 0)
    expect(page.get_by_text("0 shots", exact=True)).to_be_visible()
