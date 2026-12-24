#include "shotStore.h"
#include <LittleFS.h>

namespace
{
const char* SHOTS_PATH = "/lifetime.cnt";
} // namespace

namespace ShotStore
{
uint32_t load()
{
    File f = LittleFS.open(SHOTS_PATH, "r");
    if (!f)
        return 0;
    f.setTimeout(0); // Stream's 1 s default waits out the end of the file for more
    const String text = f.readString();
    f.close();
    if (!isDigit(text[0])) // strtoul would take a minus sign and wrap it
        return 0;
    return strtoul(text.c_str(), nullptr, 10);
}

bool save(uint32_t total)
{
    // Written in place: LittleFS commits on close, so a power cut leaves the old total.
    File f = LittleFS.open(SHOTS_PATH, "w");
    if (!f)
        return false;
    f.print(total);
    f.close();
    return load() == total;
}
} // namespace ShotStore
