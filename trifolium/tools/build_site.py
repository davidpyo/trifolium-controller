"""Assembles the published site: the console, its offline copy, and the released firmware.

    python tools/build_site.py --console tools/console/dist/index.html --out _site
    python tools/build_site.py --prerelease --console rc/index.html --out _site/prerelease
    python tools/build_site.py --prerelease --out _site/prerelease
    python tools/build_site.py --print-tags
    python tools/build_site.py --self-test

What lands in the output:

    index.html               the console, as the site serves it
    trifolium-console.html   the same page, as the offline download
    console.json             the commit and date the console was built from, so a saved copy can
                             tell the site has a newer one
    firmware/releases.json   every published release's firmware: version, file, size, SHA-256
    firmware/<tag>/<file>    each release's .uf2

GitHub does not let a web page download a release's files, so the console cannot fetch firmware
from a release directly. This copies each .uf2 onto the site, where it can. The copies are fetched
through the API, which needs GITHUB_REPOSITORY (owner/name) and GH_TOKEN - both set in Actions.
Drafts, pre-releases, tags that are not a MAJOR.MINOR.PATCH version, and releases without a .uf2 are
left out.

--prerelease assembles the testers' copy of the site the same way, for a folder of its own. Its list
adds the release candidates (vMAJOR.MINOR.PATCH-rc.N, marked as pre-releases) newer than the newest
full release. With no candidate there is no console to give it, and its page is a notice saying so.

--print-tags prints which tags the two consoles are built from, as `release=v2.3.0` and
`prerelease=v2.4.0-rc.1`, either empty when there is none.
"""

import argparse
import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.request

API = "https://api.github.com"
OFFLINE_FILE = "trifolium-console.html"
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logo", "trifolium.svg")
VERSION_TAG = re.compile(r"^v?(\d+\.\d+\.\d+)$")
CANDIDATE_TAG = re.compile(r"^v?(\d+\.\d+\.\d+-rc\.\d+)$")

NO_PRERELEASE_PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="color-scheme" content="light dark" />
    <title>Trifolium Console - no prerelease</title>
    <link rel="icon" type="image/svg+xml" href="{logo}" />
    <style>
      body { font: 16px/1.5 system-ui, sans-serif; max-width: 34rem; margin: 20vh auto 0; padding: 0 1.5rem; }
      h1 { font-size: 1.4rem; }
    </style>
  </head>
  <body>
    <img src="{logo}" alt="Trifolium" width="96" height="96" />
    <h1>There is no prerelease to test right now</h1>
    <p>The latest firmware and console are released. <a href="../">Open the released console</a>.</p>
  </body>
</html>
"""


def api(path, token, accept="application/vnd.github+json"):
    headers = {"Accept": accept, "User-Agent": "trifolium-build-site"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(path, headers=headers), timeout=60) as r:
        return r.read()


def published_releases(repo, token):
    releases, page = [], 1
    while True:
        batch = json.loads(api(f"{API}/repos/{repo}/releases?per_page=100&page={page}", token))
        releases += batch
        if len(batch) < 100:
            return releases
        page += 1


def firmware_asset(release):
    """The release's .uf2, or None. A release carries one; if it ever carries several, the name
    sorts first."""
    uf2s = sorted((a for a in release.get("assets", []) if a["name"].endswith(".uf2")),
                  key=lambda a: a["name"])
    return uf2s[0] if uf2s else None


def listable(release):
    """The version a release publishes, or None if it is not one the console should offer."""
    if release.get("draft") or release.get("prerelease"):
        return None
    m = VERSION_TAG.match(release.get("tag_name", ""))
    if not m or not firmware_asset(release):
        return None
    return m.group(1)


def candidate(release):
    """The version of a release candidate, or None if the release is not one."""
    if release.get("draft") or not release.get("prerelease"):
        return None
    m = CANDIDATE_TAG.match(release.get("tag_name", ""))
    if not m or not firmware_asset(release):
        return None
    return m.group(1)


def version_key(version):
    """Orders versions, a full release after its own candidates."""
    base, _, rc = version.partition("-rc.")
    return tuple(int(n) for n in base.split(".")), int(rc) if rc else float("inf")


def newest_first(releases, read):
    """[(version, release)] for the releases `read` finds a version in."""
    found = [(read(r), r) for r in releases]
    return sorted((f for f in found if f[0]), key=lambda f: version_key(f[0]), reverse=True)


def active_candidates(releases):
    """The candidates still being tested: those newer than the newest full release."""
    full = newest_first(releases, listable)
    return [(v, r) for v, r in newest_first(releases, candidate)
            if not full or version_key(v) > version_key(full[0][0])]


def site_tags(releases):
    """The tags the released and the prerelease consoles are built from, "" for none."""
    return tuple(found[0][1]["tag_name"] if found else ""
                 for found in (newest_first(releases, listable), active_candidates(releases)))


def entry(release, version, data):
    asset = firmware_asset(release)
    return {
        "version": version,
        "tag": release["tag_name"],
        "file": f"{release['tag_name']}/{asset['name']}",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "published": release.get("published_at") or "",
    }


def write_firmware(out, listed, token):
    """Copies in each of `listed`, [(version, release)], and writes the list of them."""
    firmware = os.path.join(out, "firmware")
    os.makedirs(firmware, exist_ok=True)
    entries = []
    for version, release in listed:
        asset = firmware_asset(release)
        data = api(asset["url"], token, accept="application/octet-stream")
        item = entry(release, version, data)
        path = os.path.join(firmware, *item["file"].split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        entries.append(item)
        print(f"  firmware {item['file']} ({item['size']} bytes)")
    with open(os.path.join(firmware, "releases.json"), "w", encoding="utf-8") as f:
        json.dump({"releases": entries}, f, indent=1)
    return entries


def write_console(out, console, commit, date):
    os.makedirs(out, exist_ok=True)
    shutil.copyfile(console, os.path.join(out, "index.html"))
    shutil.copyfile(console, os.path.join(out, OFFLINE_FILE))
    with open(os.path.join(out, "console.json"), "w", encoding="utf-8") as f:
        json.dump({"commit": commit, "date": date}, f)
    print(f"  console built from {commit[:7]} on {date}")


def prerelease_notice():
    """The notice page, with the logo inlined."""
    with open(LOGO, "rb") as f:
        logo = "data:image/svg+xml;base64," + base64.b64encode(f.read()).decode("ascii")
    return NO_PRERELEASE_PAGE.replace("{logo}", logo)


def write_notice(out):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(prerelease_notice())
    print("  no release candidate: the page says so")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--console", help="the built console page")
    parser.add_argument("--out", help="the directory to assemble the site in")
    parser.add_argument("--prerelease", action="store_true",
                        help="assemble the prerelease site: candidates listed too, and a notice "
                             "in place of the console when --console is not given")
    parser.add_argument("--print-tags", action="store_true",
                        help="print the tags the consoles are built from, and stop")
    parser.add_argument("--self-test", action="store_true",
                        help="check this script's own logic; fetches nothing")
    opts = parser.parse_args()

    if opts.self_test:
        self_test()
    if not opts.print_tags and (not opts.out or not (opts.console or opts.prerelease)):
        parser.error("--console and --out are required")

    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        sys.exit("GITHUB_REPOSITORY (owner/name) is not set")
    token = os.environ.get("GH_TOKEN")
    releases = published_releases(repo, token)
    if opts.print_tags:
        print("release={}\nprerelease={}".format(*site_tags(releases)))
        return
    commit = os.environ.get("TRIFOLIUM_BUILD_COMMIT") or os.environ.get("GITHUB_SHA") or "unknown"
    date = os.environ.get("TRIFOLIUM_BUILD_DATE") or datetime.date.today().isoformat()

    if opts.console:
        write_console(opts.out, opts.console, commit, date)
    else:
        write_notice(opts.out)
    listed = newest_first(releases, listable)
    if opts.prerelease:
        listed = active_candidates(releases) + listed
    entries = write_firmware(opts.out, listed, token)
    print(f"site assembled in {opts.out}: {len(entries)} firmware release(s)")


# -------------------------------------------------------------------------------------------


def self_test():
    ok = True

    def expect(label, condition, detail=""):
        nonlocal ok
        if not condition:
            ok = False
        print(f"  [{'PASS' if condition else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))

    def release(tag, assets=("firmware.uf2",), **flags):
        return {"tag_name": tag, "published_at": "2026-09-25T01:08:46Z",
                "assets": [{"name": n, "url": f"https://api/{n}"} for n in assets], **flags}

    expect("a version tag is offered", listable(release("v2.1.0")) == "2.1.0")
    expect("a tag without its v is read the same", listable(release("2.1.0")) == "2.1.0")
    expect("a draft is left out", listable(release("v2.2.0", draft=True)) is None)
    expect("a pre-release is left out", listable(release("v2.2.0", prerelease=True)) is None)
    expect("a tag that is not a version is left out", listable(release("nightly")) is None)
    expect("a release without a .uf2 is left out",
           listable(release("v2.2.0", assets=("notes.txt",))) is None)
    expect("the .uf2 is picked from among other files",
           firmware_asset(release("v2.2.0", assets=("MANIFEST.txt", "trifolium-2.2.0-universal.uf2",
                                                    "SHA256SUMS.txt")))["name"]
           == "trifolium-2.2.0-universal.uf2")

    def rc(tag, **flags):
        return release(tag, prerelease=True, **flags)

    expect("a candidate is read with its number", candidate(rc("v2.4.0-rc.1")) == "2.4.0-rc.1")
    expect("a candidate is never offered as a release",
           listable(rc("v2.4.0-rc.1")) is None and listable(release("v2.4.0-rc.1")) is None)
    expect("a candidate not marked as a pre-release is left out", candidate(release("v2.4.0-rc.1")) is None)
    expect("a draft candidate is left out", candidate(rc("v2.4.0-rc.1", draft=True)) is None)
    expect("a candidate without a .uf2 is left out", candidate(rc("v2.4.0-rc.1", assets=())) is None)
    expect("versions are ordered by number, a release after its candidates",
           sorted(["2.4.0", "2.4.0-rc.10", "2.10.0", "2.4.0-rc.2", "2.3.9"], key=version_key)
           == ["2.3.9", "2.4.0-rc.2", "2.4.0-rc.10", "2.4.0", "2.10.0"])
    testing = [release("v2.3.0"), rc("v2.4.0-rc.2"), rc("v2.4.0-rc.10"), rc("v2.3.0-rc.1"), release("v2.2.0")]
    expect("the consoles are built from the newest release and the newest candidate",
           site_tags(testing) == ("v2.3.0", "v2.4.0-rc.10"), str(site_tags(testing)))
    expect("candidates of a version already released are not active",
           [v for v, _ in active_candidates(testing)] == ["2.4.0-rc.10", "2.4.0-rc.2"])
    expect("a full release ends its candidates",
           site_tags(testing + [release("v2.4.0")]) == ("v2.4.0", ""))
    expect("a patch to the last release leaves the next one's candidates active",
           site_tags(testing + [release("v2.3.1")]) == ("v2.3.1", "v2.4.0-rc.10"))
    expect("nothing released yet gives no tags", site_tags([]) == ("", ""))

    notice = prerelease_notice()
    expect("the no-prerelease page carries the logo",
           notice.count("data:image/svg+xml;base64,") == 2 and "{logo}" not in notice)

    data = b"\x00\x01uf2"
    item = entry(release("v2.1.0"), "2.1.0", data)
    expect("an entry is filed under its tag", item["file"] == "v2.1.0/firmware.uf2", item["file"])
    expect("an entry carries the file's size and SHA-256",
           item["size"] == len(data) and item["sha256"] == hashlib.sha256(data).hexdigest())
    expect("an entry has every field the console checks",
           set(item) == {"version", "tag", "file", "size", "sha256", "published"}, str(sorted(item)))

    print("\nself-test " + ("passed" if ok else "FAILED"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
