#pragma once
#include <Arduino.h>

// The lifetime shot total, in two flash sectors of its own just below LittleFS, so that no factory
// reset or config load touches it. Records are appended into erased space: a save programs one page,
// about 3 ms at worst, and an erase (tens of ms, up to 400) is left for boot wherever it can be.
namespace ShotStore
{
// The newest total on flash, or 0 when there is none. Erases the sector not holding it, so call it
// once, at boot, before the first save().
uint32_t load();

// True once the new record reads back. Erases a sector first only when both have filled since boot.
bool save(uint32_t total);
} // namespace ShotStore
