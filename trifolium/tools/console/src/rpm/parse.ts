// Parsing the CSV that RpmLogger::sendIfFull() writes (src/rpmLogger.h).
//
// Ported from tools/serial-config.html, which is proven against real captures. The shape is an
// optional leading "Voltage_mv" column, an optional "Current_mv" column after it, then
// "Motor N,TargetRPM N,Throttle N,value N," repeated per enabled motor, then one row per captured
// control-loop tick in the same column order. An RPM cell is empty on a tick with no reading.
//
// A pasted or dropped capture may come with the device chatter around it, so it has to be found
// inside a larger blob of text rather than parsed from a clean file.

/** Every series holds one value per row, NaN where its cell is empty, so an index is a tick. */
export interface MotorSeries {
  index: number;
  rpm: number[];
  targetRpm: number[];
  throttle: number[];
}

export interface RpmLog {
  motors: MotorSeries[];
  /** Empty for captures taken before the voltage column existed. */
  voltage: number[];
  /** The ESC current-sense pin, in mV. Empty when no currentAdcPin was set. */
  current: number[];
}

// The Voltage_mv prefix is optional so older logs still parse.
const HEADER_RE = /^(?:Voltage_mv,(?:Current_mv,)?)?(?:Motor \d+,TargetRPM \d+,Throttle \d+,value \d+,?)+$/;
const DATA_ROW_RE = /^[\d.\-,]+$/;

/** A capture's first line, as the device prints it. */
export const isCaptureHeader = (line: string): boolean => HEADER_RE.test(line);
/** One of its rows. */
export const isCaptureRow = (line: string): boolean => DATA_ROW_RE.test(line);

/**
 * Pulls the newest CSV block out of arbitrary log text.
 *
 * Returns null when there is no header with rows under it - a header alone is not a capture.
 */
export function extractRpmCsv(rawText: string): string | null {
  const lines = rawText.split(/\r?\n/).map((l) => l.trim());

  for (let headerIdx = lines.length - 1; headerIdx >= 0; headerIdx--) {
    if (!isCaptureHeader(lines[headerIdx])) continue;
    const csv = [lines[headerIdx]];
    for (let i = headerIdx + 1; i < lines.length; i++) {
      if (!isCaptureRow(lines[i])) break;
      csv.push(lines[i]);
    }
    if (csv.length > 1) return csv.join("\n");
  }
  return null;
}

/** A line's fields, less the empty one after a trailing comma. */
function fieldsOf(line: string): string[] {
  const cells = line.split(",").map((c) => c.trim());
  return cells[cells.length - 1] === "" ? cells.slice(0, -1) : cells;
}

/**
 * The capture with each row that did not arrive whole emptied, and how many those were. A USB packet
 * lost from the dump takes the start of a row, or joins two; read by position, what is left puts one
 * motor's throttle in another's RPM column, which charts as a drop that never happened. A row already
 * empty counts too: the device never sends one, so it is a damaged row from a saved capture.
 */
export function blankDamagedRows(csv: string): { csv: string; damaged: number } {
  const [header, ...rows] = csv.split("\n");
  const width = fieldsOf(header).length;
  let damaged = 0;
  const blanked = rows.map((row) => {
    if (fieldsOf(row).length === width && /[^,]/.test(row)) return row;
    damaged++;
    return ",".repeat(width);
  });
  return { csv: [header, ...blanked].join("\n"), damaged };
}

/**
 * The "value" column (the PID integral) is read past but not returned - nothing charts it. Every row
 * has to be whole or blank (see blankDamagedRows()).
 */
export function parseRpmCsv(text: string): RpmLog {
  const lines = text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  if (!lines.length) return { motors: [], voltage: [], current: [] };

  const headerCells = lines[0]
    .split(",")
    .map((c) => c.trim())
    .filter(Boolean);
  const hasVoltage = /^Voltage/i.test(headerCells[0] ?? "");
  const hasCurrent = hasVoltage && headerCells[1] === "Current_mv";
  const base = hasVoltage ? (hasCurrent ? 2 : 1) : 0;

  const motors: MotorSeries[] = [];
  for (let i = base; i < headerCells.length; i += 4) {
    const m = /Motor (\d+)/.exec(headerCells[i]);
    if (!m) continue;
    motors.push({ index: Number(m[1]), rpm: [], targetRpm: [], throttle: [] });
  }
  if (!motors.length) return { motors: [], voltage: [], current: [] };

  const voltage: number[] = [];
  const current: number[] = [];
  for (let r = 1; r < lines.length; r++) {
    const cells = lines[r].split(",").map((c) => (c.trim() ? Number(c) : NaN));
    if (hasVoltage) voltage.push(cells[0]);
    if (hasCurrent) current.push(cells[1]);
    motors.forEach((motor, i) => {
      const col = base + i * 4;
      motor.rpm.push(cells[col]);
      motor.targetRpm.push(cells[col + 1]);
      motor.throttle.push(cells[col + 2]);
    });
  }
  return { motors, voltage, current };
}

/**
 * Index where a long flat tail begins, or values.length if there is not one worth trimming.
 *
 * RpmLogger captures a fixed number of samples, so a short rev leaves a long idle tail that squashes
 * the interesting transient into the left edge of the chart.
 *
 * Scanning backward is the whole point. A mid-capture hold - a dwell, or a steady full-speed stretch
 * between shots - is exactly as flat as the idle tail, so a forward scan stops at the first one it
 * meets and discards everything after it, shots included.
 *
 * Missing samples do not count toward minRun, so a wheel whose readings stop is not trimmed as flat.
 */
export function findTrailingFlatStart(values: number[], minRun: number, jitterPct: number): number {
  if (values.length <= minRun) return values.length;
  let min = Infinity;
  let max = -Infinity;
  let sum = 0;
  let readings = 0;
  let i = values.length - 1;
  for (; i >= 0; i--) {
    const v = values[i];
    if (!Number.isFinite(v)) continue;
    const nextMin = Math.min(min, v);
    const nextMax = Math.max(max, v);
    const nextSum = sum + v;
    const ref = Math.abs(nextSum / (readings + 1)) || 1;
    if ((nextMax - nextMin) / ref > jitterPct) break;
    min = nextMin;
    max = nextMax;
    sum = nextSum;
    readings++;
  }
  return readings >= minRun ? i + 1 : values.length;
}

/**
 * Where to cut a capture's flat tail: the latest point any motor is still changing, so one that was
 * never driven - flat from its first sample - or sent too few readings to judge does not cut the
 * others away with it. A capture where every motor is flat is kept whole.
 */
export function trailingFlatCut(log: RpmLog, minRun: number, jitterPct: number): number {
  const length = log.motors[0]?.rpm.length ?? 0;
  const read = log.motors.filter((m) => m.rpm.filter(Number.isFinite).length >= minRun);
  const cut = Math.max(0, ...read.map((m) => findTrailingFlatStart(m.rpm, minRun, jitterPct)));
  return cut > 0 ? cut : length;
}

/** Round tick step for a range, so axis labels land on 1/2/5 x 10^n. */
export function niceStep(range: number, targetTicks: number): number {
  if (range <= 0) return 1;
  const raw = range / Math.max(1, targetTicks);
  const mag = 10 ** Math.floor(Math.log10(raw));
  for (const m of [1, 2, 5, 10]) {
    if (raw <= m * mag) return m * mag;
  }
  return 10 * mag;
}

export interface Extent {
  min: number;
  max: number;
}

/** Extent over several series, padded out to round tick boundaries. */
export function extentOf(seriesValues: number[][]): Extent {
  let min = Infinity;
  let max = -Infinity;
  for (const values of seriesValues) {
    for (const v of values) {
      if (!Number.isFinite(v)) continue;
      if (v < min) min = v;
      if (v > max) max = v;
    }
  }
  if (min === Infinity) return { min: 0, max: 1 };
  if (min === max) return { min: min - 1, max: max + 1 };
  return { min, max };
}

/**
 * The control loop's tick, in milliseconds.
 *
 * `targetLoopTime_us` is 1000, and RpmLogger::record() is called once per tick, so one sample is
 * one millisecond. Used only to put a familiar unit next to a sample count - the sample index is
 * the measurement, this is the convenience.
 */
export const MS_PER_SAMPLE = 1;

export interface TargetCrossing {
  motor: number;
  /** First sample at or above target, or null if it never got there within the capture. */
  sample: number | null;
  /** The target it was chasing when it crossed, for the row to quote. */
  target: number | null;
  /** Highest RPM seen while the motor was being driven, or null if it never was. */
  peak: number | null;
  /** peak - target. Negative when the motor never got up to what it was asked for. */
  overshoot: number | null;
}

/**
 * When each motor first reached the RPM it was being asked for.
 *
 * The question a capture is usually taken to answer: how long the rev takes, and whether one motor
 * lags the others. Read off the data rather than eyeballed off the chart, because the interesting
 * differences are tens of milliseconds apart and the lines overlap there.
 *
 * A sample only counts once the motor has actually been given a target - a capture starts at the
 * beginning of the rev, so the first samples can carry a target of 0, and "already at zero" is not
 * reaching it.
 */
export function targetCrossings(log: RpmLog): TargetCrossing[] {
  return log.motors.map((m) => {
    let sample: number | null = null;
    let crossTarget: number | null = null;
    let firstTarget: number | null = null;
    let peak: number | null = null;

    // One pass, and it runs to the end of the capture rather than stopping at the crossing: the
    // peak is usually a little way past it.
    for (let i = 0; i < m.rpm.length; i++) {
      const target = m.targetRpm[i];
      if (!(target > 0)) continue;
      if (firstTarget === null) firstTarget = target;
      const rpm = m.rpm[i];
      if (!Number.isFinite(rpm)) continue;
      if (peak === null || rpm > peak) peak = rpm;
      if (sample === null && rpm >= target) {
        sample = i;
        crossTarget = target;
      }
    }

    const target = crossTarget ?? firstTarget;
    return {
      motor: m.index,
      sample,
      target,
      peak,
      overshoot: peak === null || target === null ? null : peak - target,
    };
  });
}
