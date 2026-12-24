#pragma once
#include <Arduino.h>

// The lifetime shot total, in a file of its own so that no factory reset or config load touches it.
namespace ShotStore
{
// 0 when nothing has been stored, or what was stored is not a number.
uint32_t load();

// True once the file reads back as `total`.
bool save(uint32_t total);
} // namespace ShotStore
