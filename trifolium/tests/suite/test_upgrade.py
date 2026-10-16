"""Updating the firmware keeps the settings: what each past release saved, on this build's flash.

A release's settings are the console fixtures at its tag, so a new release is covered once it is
tagged. Each is booted as its fixtures hold it, with everything but the wiring changed, and with every
number at the least and the most that release allowed. A dropped key, a renamed enum id or a narrower
range fails.

If a change is meant to lose an old setting, leave it out here by name, and say so in the release's
notes."""

import json
import os
import re
import subprocess
from functools import lru_cache

import pytest
from helpers import flatten, keyed_nodes, same, schema
from test_stores import FRAMING, WIRING, load_device, perturb
from trifolium_sim import PROJECT

# What each index of 2.2.0's "bootAction" was for. The cycle switch's action never fired.
BOOT_SWITCHES = ["menu", "trigger", "rev", None, "idle", "select0", "select1", "select2"]


def git(*args):
    return subprocess.run(["git", *args], cwd=PROJECT, capture_output=True, check=True).stdout.decode()


def releases():
    """Every full release's tag, oldest first. None without git or its tags."""
    try:
        tags = git("tag", "--list", "v*").split()
    except (OSError, subprocess.CalledProcessError):
        return []
    return sorted((t for t in tags if re.fullmatch(r"v\d+\.\d+\.\d+", t)),
                  key=lambda t: [int(n) for n in t[1:].split(".")])


RELEASES = releases()


@lru_cache(maxsize=None)
def saved(tag, name):
    return git("show", f"{tag}:./tools/console/src/fixtures/{name}.json")


def at_bound(doc, nodes, store, bound, skip):
    """`doc` with every number the release's menu bounds at its "lo" or "hi"."""
    def visit(value, path):
        if isinstance(value, dict):
            return {k: visit(v, f"{path}.{k}" if path else k) for k, v in value.items()}
        if isinstance(value, list):
            return [visit(v, f"{path}[{i}]") for i, v in enumerate(value)]
        node = nodes.get(f"{store}:{path}", {})
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or bound not in node
                or node.get("display") == "pin" or re.split(r"[.\[]", path)[0] in skip):
            return value
        return node[bound] / 10 ** node["decimals"] if node.get("decimals") else node[bound]

    return visit(doc, "")


def settings_of(tag, values):
    """(device, profiles) as the release would have stored them."""
    nodes = keyed_nodes(json.loads(saved(tag, "schema"))["tree"])
    device = json.loads(saved(tag, "device"))
    profiles = [json.loads(saved(tag, f"profile{slot}")) for slot in range(3)]
    # Fewer modes would drop the last one's fields, which is the count doing its job.
    skip = {"activeModeCount"}
    if values == "changed":
        device, count = perturb(device, nodes, "device", skip=WIRING)
        assert count > 40
        profiles = [perturb(p, nodes, "profile", skip=skip)[0] for p in profiles]
    elif values in ("lo", "hi"):
        device = at_bound(device, nodes, "device", values, WIRING)
        profiles = [at_bound(p, nodes, "profile", values, skip) for p in profiles]
    for doc in (device, *profiles):
        doc.pop("cmd", None)
        doc.pop("index", None)
    return device, profiles


def lost(before, after):
    """The settings in `before` that `after` does not hold the same."""
    now = flatten(after)
    return [f"{path}: {value!r} became {now.get(path)!r}" for path, value in flatten(before).items()
            if path not in FRAMING and not same(value, now.get(path))]


def rules_from(device):
    """The boot rules a "bootAction" array stands for, as (action, [switch])."""
    return [(action, [switch]) for action, switch in zip(device["bootAction"], BOOT_SWITCHES)
            if switch and action != "none" and not (switch == "rev" and device["dualStageTrigger"])]


def live_rules(device):
    return [(r["action"], [k for k, v in r.items() if v is True])
            for r in device["bootRules"] if r["action"] != "none"]


def test_the_past_releases_are_here_to_test():
    if not RELEASES and not os.environ.get("CI"):
        pytest.skip("no release tags in this checkout: git fetch --tags")
    assert RELEASES


@pytest.mark.parametrize("values", ["saved", "changed", "lo", "hi"])
@pytest.mark.parametrize("tag", RELEASES)
def test_an_update_keeps_every_setting_the_release_saved(make_blaster, tag, values):
    device, profiles = settings_of(tag, values)
    fresh = make_blaster()
    assert fresh.boot(100)
    defaults = flatten(fresh.command("DUMP_DEVICE"))

    b = make_blaster()
    b.flash_device(device)
    for slot, profile in enumerate(profiles):
        b.flash_profile(slot, profile)
    assert b.boot(500)
    now = b.command("DUMP_DEVICE")

    expected = dict(device)
    expected.pop("voltageAveragingWindow", None)
    if "bootAction" in device:  # 2.2.0 and earlier: converted to rules, so not there by name
        assert live_rules(now) == rules_from(device)
        del expected["bootAction"]
        expected["bootRules"] = now["bootRules"]
    assert not lost(expected, now), "\n".join(lost(expected, now))
    for slot, profile in enumerate(profiles):
        missing = lost(profile, b.command(f"DUMP_PROFILE {slot}"))
        assert not missing, f"profile {slot}:\n" + "\n".join(missing)

    # A setting newer than the release starts at its factory value.
    new = {path: value for path, value in flatten(now).items()
           if path not in flatten(expected) and path not in FRAMING}
    wrong = [f"{path}: {value!r}, not {defaults[path]!r}" for path, value in new.items()
             if not same(value, defaults[path])]
    assert not wrong, "\n".join(wrong)

    # Saved by this build and read back by its next boot.
    load_device(b, {"schemaVersion": schema(b)["deviceSchemaVersion"], "blasterName": "UPDATED"})
    after = lost({**now, "blasterName": "UPDATED"}, b.command("DUMP_DEVICE"))
    assert not after, "\n".join(after)
