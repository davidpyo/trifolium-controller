#include "profileStore.h"
#include "enumIds.h"
#include <LittleFS.h>
#include "global.h" // extern BootReason rebootReason - set before the profile-switch reboot
#include "CONFIGURATION.h"
#include "logging.h"
#include "bootStatus.h"

namespace
{
String profilePath(uint8_t index)
{
    return "/profile" + String(index) + ".cfg";
}

const char* ACTIVE_INDEX_PATH = "/active.cfg";

String firingModePath(uint8_t index)
{
    return "/mode" + String(index) + ".cfg";
}

template <typename T> void readArray(JsonDocument& doc, const char* key, T* out, size_t count)
{
    JsonArrayConst arr = doc[key];
    if (arr.isNull())
        return;
    for (size_t i = 0; i < count && i < arr.size(); i++)
    {
        out[i] = arr[i] | out[i];
    }
}

template <typename T>
void writeArray(JsonDocument& doc, const char* key, const T* values, size_t count)
{
    JsonArray arr = doc[key].to<JsonArray>();
    for (size_t i = 0; i < count; i++)
    {
        arr.add(values[i]);
    }
}
} // namespace

namespace ProfileStore
{
bool begin()
{
    if (LittleFS.begin())
        return true;
    // Not formatted yet, or corrupt - format once and retry.
    LittleFS.format();
    return LittleFS.begin();
}

ShotProfile defaultProfile(uint8_t index)
{
    ShotProfile profile = kDefaultProfile; // see CONFIGURATION.h
    profile.name = index < 3 ? kDefaultProfileNames[index] : "";
    return profile;
}

uint8_t loadActiveProfileIndex()
{
    File f = LittleFS.open(ACTIVE_INDEX_PATH, "r");
    if (!f)
        return 0;
    f.setTimeout(0); // Stream's 1 s default waits out the end of the file for another digit
    int index = f.parseInt();
    f.close();
    if (index < 0 || index >= MAX_PROFILE_COUNT)
        return 0;
    return (uint8_t)index;
}

bool saveActiveProfileIndex(uint8_t index)
{
    if (index >= MAX_PROFILE_COUNT)
        return false;
    File f = LittleFS.open(ACTIVE_INDEX_PATH, "w");
    if (!f)
        return false;
    f.print(index);
    f.close();
    return true;
}

int8_t loadLastFiringMode(uint8_t index)
{
    if (index >= MAX_PROFILE_COUNT)
        return -1;
    File f = LittleFS.open(firingModePath(index), "r");
    if (!f)
        return -1; // never stored one for this profile
    f.setTimeout(0);
    int mode = f.parseInt();
    f.close();
    if (mode < 0 || mode >= MAX_FIRE_MODES)
        return -1;
    return (int8_t)mode;
}

bool saveLastFiringMode(uint8_t index, int8_t mode)
{
    if (index >= MAX_PROFILE_COUNT || mode < 0 || mode >= MAX_FIRE_MODES)
        return false;
    File f = LittleFS.open(firingModePath(index), "w");
    if (!f)
        return false;
    f.print(mode);
    f.close();
    return true;
}

void toJson(const ShotProfile& settings, JsonDocument& doc)
{
    doc["schemaVersion"] = CURRENT_SCHEMA_VERSION;

    doc["name"] = settings.name;

    writeArray(doc, "revRPM", settings.revRPM, 4);
    doc["dwellTime_ms"] = settings.dwellTime_ms;
    doc["idleTime_ms"] = settings.idleTime_ms;
    writeArray(doc, "idleRPM", settings.idleRPM, 4);
    doc["spindownSpeed"] = settings.spindownSpeed;
    doc["revSafetyTimeout_ms"] = settings.revSafetyTimeout_ms;
    doc["rpmMode"] = enumIdOf(settings.rpmMode, kRpmModeIds, kRpmModeIdCount);
    doc["speedPotStage2Ratio"] = settings.speedPotStage2Ratio;

    doc["activeModeCount"] = settings.activeModeCount;
    JsonArray fireModes = doc["fireModes"].to<JsonArray>();
    for (int i = 0; i < settings.activeModeCount; i++)
    {
        JsonObject mode = fireModes.add<JsonObject>();
        mode["name"] = settings.fireModes[i].name;
        mode["burstLength"] = settings.fireModes[i].burstLength;
        mode["burstMode"] =
            enumIdOf(settings.fireModes[i].burstMode, kBurstModeIds, kBurstModeIdCount);
        mode["targetDPS"] = settings.fireModes[i].targetDPS;
        mode["reversible"] = settings.fireModes[i].reversible;
        mode["binaryTriggerTimeout_ms"] = settings.fireModes[i].binaryTriggerTimeout_ms;
        mode["includeInCycle"] = settings.fireModes[i].includeInCycle;
        mode["revStageMode"] = settings.fireModes[i].revStageMode;
    }
    doc["defaultFiringMode"] = settings.defaultFiringMode;
    writeArray(doc, "switchPositionAssignment", settings.switchPositionAssignment,
               SELECTOR_POSITIONS);
}

void fromJson(JsonDocument& doc, ShotProfile& out, Source source, uint8_t slot)
{
    uint16_t loadedVersion = doc["schemaVersion"] | (uint16_t)0; // 0 = predates versioning
    if (loadedVersion != CURRENT_SCHEMA_VERSION &&
        (loadedVersion < OLDEST_MIGRATABLE_VERSION || loadedVersion > CURRENT_SCHEMA_VERSION))
    {
        logger.error("Profile schema version ", loadedVersion, " != ", CURRENT_SCHEMA_VERSION,
                     " and not migratable - ignoring saved data, keeping defaults");
        if (source == Source::Flash)
            BootStatus::recordConfigFault(BootStatus::ConfigFault::ProfileVersionRefused,
                                          (String("slot ") + slot).c_str());
        return;
    }

    // Anything from OLDEST_MIGRATABLE_VERSION up is applied as-is, and the `|` overlay below leaves
    // a key it never wrote at whatever `out` holds. Discarding would reset every saved profile.

    out.name = doc["name"] | out.name;

    readArray(doc, "revRPM", out.revRPM, 4);
    out.dwellTime_ms = doc["dwellTime_ms"] | out.dwellTime_ms;
    out.idleTime_ms = doc["idleTime_ms"] | out.idleTime_ms;
    readArray(doc, "idleRPM", out.idleRPM, 4);
    out.spindownSpeed = doc["spindownSpeed"] | out.spindownSpeed;
    out.revSafetyTimeout_ms = doc["revSafetyTimeout_ms"] | out.revSafetyTimeout_ms;
    out.rpmMode = enumFromJson(doc["rpmMode"], kRpmModeIds, kRpmModeIdCount, out.rpmMode);
    out.speedPotStage2Ratio = doc["speedPotStage2Ratio"] | out.speedPotStage2Ratio;

    uint8_t loadedModeCount = doc["activeModeCount"] | out.activeModeCount;
    if (loadedModeCount < 1)
        loadedModeCount = 1;
    if (loadedModeCount > MAX_FIRE_MODES)
        loadedModeCount = MAX_FIRE_MODES;
    out.activeModeCount = loadedModeCount;

    JsonArrayConst fireModes = doc["fireModes"];
    if (!fireModes.isNull())
    {
        for (int i = 0; i < (int)out.activeModeCount && i < (int)fireModes.size(); i++)
        {
            JsonObjectConst mode = fireModes[i];
            if (mode.isNull())
                continue;
            out.fireModes[i].name = mode["name"] | out.fireModes[i].name;
            out.fireModes[i].burstLength = mode["burstLength"] | out.fireModes[i].burstLength;
            out.fireModes[i].burstMode = enumFromJson(mode["burstMode"], kBurstModeIds,
                                                      kBurstModeIdCount,
                                                      out.fireModes[i].burstMode);
            out.fireModes[i].targetDPS = mode["targetDPS"] | out.fireModes[i].targetDPS;
            out.fireModes[i].reversible = mode["reversible"] | out.fireModes[i].reversible;
            out.fireModes[i].binaryTriggerTimeout_ms =
                mode["binaryTriggerTimeout_ms"] | out.fireModes[i].binaryTriggerTimeout_ms;
            out.fireModes[i].includeInCycle =
                mode["includeInCycle"] | out.fireModes[i].includeInCycle;
            // Not overlaid: slots past the defaults' three are zeroed, and 0 would pair with mode 1.
            out.fireModes[i].revStageMode = mode["revStageMode"] | NO_FIRE_MODE;
        }
    }
    out.defaultFiringMode = doc["defaultFiringMode"] | out.defaultFiringMode;
    readArray(doc, "switchPositionAssignment", out.switchPositionAssignment, SELECTOR_POSITIONS);
}

bool loadProfile(uint8_t index, ShotProfile& out)
{
    if (index >= MAX_PROFILE_COUNT)
        return false;

    out = defaultProfile(index);

    File f = LittleFS.open(profilePath(index), "r");
    if (!f)
        return true; // no file yet - defaults already in `out`, not an error

    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, f);
    f.close();
    if (err)
        return true; // corrupt file - fall back to defaults already in `out`

    fromJson(doc, out, Source::Flash, index);
    return true;
}

bool saveProfile(uint8_t index, const ShotProfile& settings)
{
    if (index >= MAX_PROFILE_COUNT)
        return false;

    JsonDocument doc;
    toJson(settings, doc);

    String tmpPath = profilePath(index) + ".tmp";
    File f = LittleFS.open(tmpPath, "w");
    if (!f)
        return false;
    serializeJson(doc, f);
    f.close();

    // Temp-file-then-rename: this is flash storage on a device with no clean shutdown
    // path (batteries, motors) - a power loss mid-write must not corrupt the real file. The rename
    // replaces it in one step, so the old file stays whole until the new one takes its place.
    return LittleFS.rename(tmpPath, profilePath(index));
}

bool copyProfile(uint8_t from, uint8_t to)
{
    ShotProfile source;
    if (!loadProfile(from, source))
        return false;

    ShotProfile destination;
    if (!loadProfile(to, destination))
        return false;

    String keepName = destination.name;
    destination = source;
    destination.name = keepName;
    return saveProfile(to, destination);
}

bool resetProfile(uint8_t index)
{
    if (index >= MAX_PROFILE_COUNT)
        return false;
    LittleFS.remove(firingModePath(index)); // factory defaults means booting at mode 0 again
    return saveProfile(index, defaultProfile(index));
}

void switchActiveProfile(uint8_t newIndex)
{
    if (newIndex >= MAX_PROFILE_COUNT)
        return;
    saveActiveProfileIndex(newIndex);
    rebootReason = BootReason::MENU;
    delay(100);
    flushUsageRecords();
    rp2040.reboot();
}
} // namespace ProfileStore
