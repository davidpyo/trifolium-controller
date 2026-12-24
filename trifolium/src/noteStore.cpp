#include "noteStore.h"
#include <LittleFS.h>

namespace
{
const char* NOTE_PATH = "/note.txt";
} // namespace

namespace NoteStore
{
String load()
{
    File f = LittleFS.open(NOTE_PATH, "r");
    if (!f)
        return "";
    f.setTimeout(0); // Stream's 1 s default waits out the end of the file for more
    const String note = f.readString();
    f.close();
    return note;
}

bool save(const char* note)
{
    File f = LittleFS.open(NOTE_PATH, "w");
    if (!f)
        return false;
    f.print(note);
    f.close();
    return load() == note;
}
} // namespace NoteStore
