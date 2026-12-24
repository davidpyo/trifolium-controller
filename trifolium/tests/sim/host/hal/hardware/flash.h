#pragma once
// The pico SDK's raw flash calls, over hal::flash(): each touched sector is kept beside LittleFS's
// files, so it lasts across boots as they do, and each change is one flash write.
#include <stddef.h>
#include <stdint.h>

#define PICO_FLASH_SIZE_BYTES (2u * 1024 * 1024)
#define FLASH_PAGE_SIZE 256u
#define FLASH_SECTOR_SIZE 4096u

// What XIP reads see: the flash as it stands, rebuilt on each use.
uintptr_t sim_xip_base();
#define XIP_BASE sim_xip_base()

void flash_range_erase(uint32_t offset, size_t count);
void flash_range_program(uint32_t offset, const uint8_t* data, size_t count);
