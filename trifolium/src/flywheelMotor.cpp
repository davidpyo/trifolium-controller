#include "flywheelMotor.h"
#include "usageStats.h"
#include <PIO_DShot.h>

FlywheelMotor::FlywheelMotor(Motor* config) : m_config(config) {}

void FlywheelMotor::attachEsc(BidirDShotX1* escPtr)
{
    esc = escPtr;
}

void FlywheelMotor::sendThrottle(int32_t value)
{
    esc->sendThrottle(value);
}

// Spin-down and idle read RPM straight, past motorRPMFilter, so it still holds the last rev's
// speed. Each mode's filter starts from the current reading instead, or the first ticks of the next
// rev see a wheel that has long since slowed.
void FlywheelMotor::resetControl(flywheelControlType_t mode, uint8_t EMAFilter)
{
    firstCrossing = false;
    PIDErrorPrior = 1;
    switch (mode)
    {
    case PID_CONTROL:
        PIDOutput = 0;
        PIDIntegral = 0; // stop reset PID
        motorRPMFilter = motorRPM * ((uint32_t{1} << EMAFilter) - 1); // the EMA's steady state
        break;
    case TBH_CONTROL:
        PIDIntegral = 0;          // reset TBH to target RPM value
        motorRPMFilter = motorRPM; // TBH's last valid reading
        break;
    }
}

bool FlywheelMotor::readTelemetry(uint32_t& erpmOut)
{
    pollsSinceErpm++;
    rpmFresh = false;
    uint32_t value;
    switch (esc->getTelemetryPacket(&value))
    {
    case BidirDshotTelemetryType::ERPM:
        erpmOut = value;
        telemetryErpmSeen = true;
        pollsSinceErpm = 0;
        rpmFresh = true;
        return true;
    case BidirDshotTelemetryType::VOLTAGE:
        telemetryVoltageRaw = value;
        telemetryVoltageSeen = true;
        break;
    case BidirDshotTelemetryType::CURRENT:
        telemetryCurrentRaw = value;
        telemetryCurrentSeen = true;
        break;
    case BidirDshotTelemetryType::TEMPERATURE:
        telemetryTempRaw = value;
        telemetryTempSeen = true;
        UsageStats::recordEscTemp(value);
        break;
    case BidirDshotTelemetryType::STRESS:
        telemetryStressRaw = value;
        telemetryStressSeen = true;
        break;
    default:
        break; // NO_PACKET/CHECKSUM_ERROR/STATUS/DEBUG_FRAME_*
    }
    return false;
}

bool FlywheelMotor::pumpTelemetry()
{
    uint32_t erpm;
    readTelemetry(erpm); // one call drains the queue - getTelemetryRaw() keeps only the newest frame
    return telemetryErpmSeen;
}

void FlywheelMotor::refreshFilteredRpm(uint8_t EMAFilter, uint32_t half, int batteryType)
{
    uint32_t erpm;
    if (!readTelemetry(erpm))
    {
        // EDT frame or dropped packet - no new reading this tick, so hold the last filtered value
        // rather than re-scaling one that has already been converted.
        return;
    }
    motorRPMRaw = erpm / m_config->m_motorPolesDiv2; // convert eRPM to RPM

    // reject impossible rpm readings - high-pass plus cell-count-scaled tolerance
    if (motorRPMRaw * 1000 > m_config->m_motorKv * batteryVoltageMax_mv[batteryType] +
                                 (cellCount((batteryType_t)batteryType) * 500))
    {
        // assign to last valid filtered rpm reading
        motorRPMRaw = motorRPM;
        rpmFresh = false;
    }
    // do some filtering
    motorRPMFilter += motorRPMRaw;
    motorRPM = (motorRPMFilter + half) >> EMAFilter; // 1st-order exponential moving average
    motorRPMFilter -= motorRPM;
}

void FlywheelMotor::updatePID(int32_t batteryVoltage_mv, int32_t loopTime_us, int32_t maxThrottle,
                              uint8_t EMAFilter, uint32_t half, uint8_t iThreshold, int batteryType)
{
    refreshFilteredRpm(EMAFilter, half, batteryType);

    PIDError = targetRPM - motorRPM;
    // An error identical to last tick's means no new eRPM frame arrived, which trivially satisfies
    // the iThreshold test - without the inequality the integral winds up mid-ramp on stale telemetry.
    if ((signbit(PIDError) ||
         ((abs(PIDErrorPrior - PIDError) < iThreshold) && motorRPM > (targetRPM / 2) &&
          PIDErrorPrior != PIDError)) &&
        !firstCrossing)
    {
        firstCrossing = true;
    }
    int16_t openLoopThrottle = max(
        min(maxThrottle, maxThrottle * targetRPM / batteryVoltage_mv * 1000 / m_config->m_motorKv),
        0);
    if (!firstCrossing)
    {
        PIDIntegral = 0;
        iTerm = 0;
    }
    else
    {
        PIDIntegral += PIDError * loopTime_us / 1000000.0;

        // use iTerm to save some memory for the next
        iTerm = (openLoopThrottle) / (m_config->m_iGain * 2);
        PIDIntegral = constrain(PIDIntegral, -iTerm, iTerm);

        // overwrite iTerm with real value
        iTerm = PIDIntegral * m_config->m_iGain;
    }

    if (targetRPM == 0)
    {
        PIDOutput = 0;
    }
    else
    {
        PIDOutput = (openLoopThrottle) + m_config->m_pGain * PIDError + iTerm;
    }

    PIDErrorPrior = PIDError;
    PIDOutput = limitThrottle(PIDOutput, maxThrottle, batteryVoltage_mv);
    esc->sendThrottle(PIDOutput);
}

void FlywheelMotor::updateTBH(int32_t batteryVoltage_mv, flywheelState_t flywheelState,
                              int32_t maxThrottle, int32_t throttleCap)
{
    /*
    so slightly confusing, but we use PIDIntegral for TBH variable, and KI for gain, and PIDOutput
    for our error accumulator, which we cap at the torque-limited throttle. Just trying to reuse
    variables to save runtime memory
    */
    uint32_t erpm;
    if (readTelemetry(erpm)) // no new reading means hold motorRPM/motorRPMFilter as they are
    {
        motorRPM = erpm / m_config->m_motorPolesDiv2; // convert eRPM to RPM

        // reject impossible rpm readings
        if (motorRPM * 1000 > m_config->m_motorKv * batteryVoltage_mv)
        {
            // assign to last valid filtered rpm reading
            motorRPM = motorRPMFilter;
            rpmFresh = false;
        }
        motorRPMFilter = motorRPM;
    }

    PIDError = targetRPM - motorRPM;

    if (!firstCrossing)
    {
        // Recompute startup drive as the pack sags, the target rises or the torque limit rises with
        // the wheel's speed. A clamped accumulator cannot follow on its own until the first
        // crossing.
        int32_t openLoopThrottle =
            maxThrottle * targetRPM / batteryVoltage_mv * 1000 / m_config->m_motorKv;
        PIDOutput = limitThrottle(openLoopThrottle + throttleCap, maxThrottle, batteryVoltage_mv);
        PIDIntegral = 2 * openLoopThrottle - PIDOutput;
    }

    if (signbit(PIDError) && !firstCrossing)
    {
        firstCrossing = true;
    }
    if (firstCrossing)
    {
        PIDOutput += m_config->m_iGain * PIDError; // reset PID output
    }

    if (signbit(PIDError) != signbit(PIDErrorPrior))
    {
        PIDOutput = PIDIntegral = .5 * (PIDOutput + PIDIntegral);
        PIDErrorPrior = PIDError;
    }

    PIDOutput = limitThrottle(PIDOutput, maxThrottle, batteryVoltage_mv);
    // prevent output from being zero if non zero targetRPM since we don't want to hard brake if we
    // overshoot for heat optimization
    if ((flywheelState == STATE_ACCELERATING || flywheelState == STATE_FULLSPEED) &&
        targetRPM != 0 && PIDOutput < 1)
    {
        PIDOutput = 1;
    }
    esc->sendThrottle(PIDOutput);
}

void FlywheelMotor::updateOpenLoop(int32_t batteryVoltage_mv, int32_t maxThrottle)
{
    uint32_t erpm;
    if (readTelemetry(erpm)) // no new reading means hold the last motorRPM
    {
        motorRPM = erpm / m_config->m_motorPolesDiv2; // convert eRPM to RPM
    }
    int32_t openLoopTarget =
        maxThrottle * targetRPM / batteryVoltage_mv * 1000 / m_config->m_motorKv;
    if (openLoopTarget < PIDOutput)
    {
        PIDOutput = openLoopTarget;
    }
    PIDOutput = constrain(PIDOutput, 0, maxThrottle);
    esc->sendThrottle(PIDOutput);
}

int32_t FlywheelMotor::limitThrottle(int32_t throttle, int32_t maxThrottle,
                                     int32_t batteryVoltage_mv) const
{
    // Winding current follows the motor voltage above what the motor generates at its speed, so
    // holding that margin fixed holds the spin-up current fixed, the fastest spin-up for its heat.
    int32_t limit_mv =
        (int64_t)motorRPM * 1000 / m_config->m_motorKv + m_config->m_spinupTorqueLimit_mv;
    int32_t limit = (int64_t)maxThrottle * limit_mv / batteryVoltage_mv;
    return constrain(throttle, 0, min(maxThrottle, limit));
}
