#include "shotStore.h"
#include <hardware/flash.h>

namespace
{
// Below the EEPROM sector and the 0.5 MB LittleFS that platformio.ini sets, above the firmware.
// tools/check_flash_room.py fails the build if either stops being true. Moving this loses the count.
constexpr uint32_t kSectors = 2;
constexpr uint32_t kRegionOffset =
    PICO_FLASH_SIZE_BYTES - FLASH_SECTOR_SIZE - 512 * 1024 - kSectors * FLASH_SECTOR_SIZE;

constexpr uint32_t kMagic = 0x544F4853; // "SHOT"

struct Record
{
    uint32_t magic;
    uint32_t sequence; // the highest is the newest
    uint32_t total;
    uint32_t crc; // of the three above
};
constexpr uint32_t kSlots = FLASH_SECTOR_SIZE / sizeof(Record);

// Where the next record goes. Set by load().
uint32_t sector = 0;
uint32_t slot = 0; // kSlots once the sector is full
uint32_t sequence = 0;

uint32_t crc32(const uint8_t* data, size_t size)
{
    uint32_t crc = 0xFFFFFFFF;
    for (size_t i = 0; i < size; i++)
    {
        crc ^= data[i];
        for (int bit = 0; bit < 8; bit++)
            crc = (crc >> 1) ^ (0xEDB88320 & (0 - (crc & 1)));
    }
    return ~crc;
}

const uint8_t* slotData(uint32_t inSector, uint32_t at)
{
    return (const uint8_t*)(XIP_BASE + kRegionOffset + inSector * FLASH_SECTOR_SIZE +
                            at * sizeof(Record));
}

bool blank(uint32_t inSector, uint32_t at)
{
    const uint8_t* data = slotData(inSector, at);
    for (size_t i = 0; i < sizeof(Record); i++)
        if (data[i] != 0xFF)
            return false;
    return true;
}

// The slot after the last one anything was written to, a record cut short included.
uint32_t firstFree(uint32_t inSector)
{
    uint32_t at = kSlots;
    while (at > 0 && blank(inSector, at - 1))
        at--;
    return at;
}

// Flash cannot be read while it is written, so both do what LittleFS does: interrupts off and the
// other core parked.
void eraseSector(uint32_t which)
{
    noInterrupts();
    rp2040.idleOtherCore();
    flash_range_erase(kRegionOffset + which * FLASH_SECTOR_SIZE, FLASH_SECTOR_SIZE);
    rp2040.resumeOtherCore();
    interrupts();
}

void programRecord(uint32_t inSector, uint32_t at, const Record& record)
{
    // A whole page goes out; its 0xFF bytes leave what is already there as it was.
    uint8_t page[FLASH_PAGE_SIZE];
    memset(page, 0xFF, sizeof(page));
    const uint32_t offset = at * sizeof(Record);
    memcpy(page + offset % FLASH_PAGE_SIZE, &record, sizeof(record));
    noInterrupts();
    rp2040.idleOtherCore();
    flash_range_program(kRegionOffset + inSector * FLASH_SECTOR_SIZE +
                            offset / FLASH_PAGE_SIZE * FLASH_PAGE_SIZE,
                        page, sizeof(page));
    rp2040.resumeOtherCore();
    interrupts();
}
} // namespace

namespace ShotStore
{
uint32_t load()
{
    bool found = false;
    uint32_t total = 0;
    sector = 0;
    sequence = 0;
    for (uint32_t s = 0; s < kSectors; s++)
    {
        for (uint32_t at = 0; at < kSlots; at++)
        {
            Record record;
            memcpy(&record, slotData(s, at), sizeof(record));
            if (record.magic != kMagic ||
                record.crc != crc32((const uint8_t*)&record, offsetof(Record, crc)) ||
                (found && record.sequence <= sequence))
                continue;
            found = true;
            sector = s;
            sequence = record.sequence;
            total = record.total;
        }
    }

    // Now, while a pause costs nothing: every sector but the newest record's, or all of them when
    // there is no record.
    for (uint32_t s = 0; s < kSectors; s++)
        if ((!found || s != sector) && firstFree(s) != 0)
            eraseSector(s);
    slot = firstFree(sector);
    return total;
}

bool save(uint32_t total)
{
    if (slot >= kSlots)
    {
        // The newest record is in the full sector, which is left alone.
        const uint32_t next = (sector + 1) % kSectors;
        if (firstFree(next) != 0)
            eraseSector(next);
        sector = next;
        slot = 0;
    }
    Record record{kMagic, sequence + 1, total, 0};
    record.crc = crc32((const uint8_t*)&record, offsetof(Record, crc));
    programRecord(sector, slot, record);
    const bool stored = memcmp(slotData(sector, slot), &record, sizeof(record)) == 0;
    slot++; // used either way
    sequence++;
    return stored;
}
} // namespace ShotStore
