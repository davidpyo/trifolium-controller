#pragma once
#include <Arduino.h>

// A short free-text note about this blaster, written from the console. In a file of its own, like
// the shot total, so that no factory reset or config load touches it.
namespace NoteStore
{
constexpr size_t MAX_BYTES = 200; // of UTF-8

// Empty when nothing has been stored.
String load();

// True once the file reads back as `note`.
bool save(const char* note);
} // namespace NoteStore
