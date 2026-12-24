"""Post-build check for [env:pico]: the shot count's two flash sectors (src/shotStore.cpp) sit just
below LittleFS, so the filesystem must be where that file expects it and the firmware must end short
of them."""

import os

Import("env")  # noqa: F821 - PlatformIO's

XIP_BASE = 0x10000000
FS_START = 0x1017F000
COUNT_START = FS_START - 2 * 4096


def check(source, target, env):
    if env["FS_START"] != FS_START:
        print("Error: LittleFS starts at 0x%08X, not 0x%08X where src/shotStore.cpp expects it"
              % (env["FS_START"], FS_START))
        env.Exit(1)
    end = XIP_BASE + os.path.getsize(target[0].get_abspath())
    if end > COUNT_START:
        print("Error: the firmware ends at 0x%08X, inside the shot count's sectors at 0x%08X"
              % (end, COUNT_START))
        env.Exit(1)


env.AddPostAction("$BUILD_DIR/${PROGNAME}.bin", check)  # noqa: F821
