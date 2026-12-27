#include "types.h"

#define MAJOR_VERSION 2
#define MINOR_VERSION 4
#define PATCH_VERSION 0

// "-rc.N" in a release candidate, which tools/release.py builds with -D PRERELEASE_RC=N, and empty
// otherwise. For the screen only: what DUMP_SCHEMA reports stays MAJOR.MINOR.PATCH, which is all
// the published consoles can compare.
#ifdef PRERELEASE_RC
#define PRERELEASE_STRINGIFY_(x) #x
#define PRERELEASE_STRINGIFY(x) PRERELEASE_STRINGIFY_(x)
#define PRERELEASE_SUFFIX "-rc." PRERELEASE_STRINGIFY(PRERELEASE_RC)
#else
#define PRERELEASE_SUFFIX ""
#endif

extern BootReason bootReason;       // Reason for booting
extern BootReason rebootReason;     // Reason for rebooting (can be set right before an intentional
                                    // reboot, WATCHDOG otherwise)
extern u8 rebootPassthroughExit;    // Which switch ends the ESC passthrough session being rebooted
                                    // into, as a bootButton_t, or kNoBootButton for none
extern u64 powerOnResetMagicNumber; // Magic number to detect power-on reset (0xdeadbeefdeadbeef)

void flushUsageRecords();
