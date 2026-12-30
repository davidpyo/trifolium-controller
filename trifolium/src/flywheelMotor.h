#pragma once
#include <Arduino.h>
#include "motor.h"
#include "types.h"

class BidirDShotX1; // forward decl, avoid pulling in PIO_DShot.h

class FlywheelMotor
{
  public:
    explicit FlywheelMotor(Motor* config);

    uint32_t revRPM = 0;         // target RPM to rev up to for the active firing mode
    uint32_t targetRPM = 0;      // current target RPM (ramps/dwells/idles toward this)
    uint32_t motorRPM = 0;       // filtered/last-known-good RPM reading
    bool rpmFresh = false;       // motorRPM comes from this tick's reading, not one held over
    uint32_t motorRPMRaw = 0;    // raw RPM reading before filtering (PID_CONTROL only)
    uint32_t motorRPMFilter = 0; // PID: the EMA accumulator. TBH: the last valid reading
    int32_t PIDError = 0;
    int32_t PIDErrorPrior = 1;
    int32_t PIDOutput = 0;
    float PIDIntegral = 0;
    float iTerm = 0;
    bool firstCrossing = false;
    uint16_t shotsUnderThreshold = 0;

    // Sticky, set by the first decodable eRPM frame. Means the ESC is powered and listening, which
    // is not the same as armed - a disarmed ESC answers telemetry perfectly well. The boot arm loop
    // waits on it before it starts counting the zero-throttle dwell that does the arming.
    bool telemetryErpmSeen = false;
    uint32_t pollsSinceErpm = 0; // telemetry reads since the last eRPM frame, motorRPM's source

    // Extended DShot Telemetry beyond eRPM - raw values, read by the menu's ESC dashboard. The
    // *Seen flags stay false until a frame of that type actually arrives.
    uint32_t telemetryVoltageRaw = 0;
    uint32_t telemetryCurrentRaw = 0;
    uint32_t telemetryTempRaw = 0;
    uint32_t telemetryStressRaw = 0;
    bool telemetryVoltageSeen = false;
    bool telemetryCurrentSeen = false;
    bool telemetryTempSeen = false;
    bool telemetryStressSeen = false;

    BidirDShotX1* esc = nullptr;
    Motor* m_config; // non-owning, points into CONFIGURATION.h's motorsObj[i]

    void attachEsc(BidirDShotX1* escPtr);
    void updatePID(int32_t batteryVoltage_mv, int32_t loopTime_us, int32_t maxThrottle,
                   uint8_t EMAFilter, uint32_t half, uint8_t iThreshold, int batteryType);
    void updateTBH(int32_t batteryVoltage_mv, flywheelState_t flywheelState, int32_t maxThrottle,
                   int32_t throttleCap);
    void updateOpenLoop(int32_t batteryVoltage_mv, int32_t maxThrottle);
    void resetControl(flywheelControlType_t mode, uint8_t EMAFilter);
    void sendThrottle(int32_t value);

    // Clamps to 0..maxThrottle and to the throttle at which battery voltage x throttle reaches the
    // motor's spin-up torque limit above the voltage its current RPM generates.
    int32_t limitThrottle(int32_t throttle, int32_t maxThrottle, int32_t batteryVoltage_mv) const;

    // Consumes one telemetry frame and reports telemetryErpmSeen, for callers driving throttle
    // directly with no control loop running to drain the FIFO.
    bool pumpTelemetry();

    // EMA-filters current RPM into motorRPM without touching PIDOutput/throttle - extracted from
    // updatePID() so other code can poll live RPM while driving throttle directly.
    void refreshFilteredRpm(uint8_t EMAFilter, uint32_t half, int batteryType);

  private:
    // Consumes one telemetry frame. Returns true and writes a fresh eRPM to erpmOut only for an
    // ERPM frame; any other recognized type updates the cache fields above and returns false,
    // leaving erpmOut untouched. Callers must not scale erpmOut unless this returned true.
    bool readTelemetry(uint32_t& erpmOut);
};
