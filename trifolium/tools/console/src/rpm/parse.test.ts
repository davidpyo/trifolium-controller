import { describe, expect, it } from "vitest";
import {
  blankDamagedRows,
  extractRpmCsv,
  findTrailingFlatStart,
  niceStep,
  parseRpmCsv,
  targetCrossings,
  trailingFlatCut,
} from "./parse";

// A capture as a serial terminal shows it: buried in device chatter.
const noise = [
  "Rev switch pressed",
  "activeProfileIndex: 0",
  "Voltage_mv,Motor 2,TargetRPM 2,Throttle 2,value 2,Motor 4,TargetRPM 4,Throttle 4,value 4,",
  "16210,1000,32000,120,0,1010,32000,118,0",
  "16180,5200,32000,900,3,5300,32000,890,4",
  "16150,31900,32000,640,7,31950,32000,631,8",
  "Battery low, shutting down! 15990mv",
  "Select button pressed, firingMode 1",
].join("\n");

describe("extractRpmCsv", () => {
  it("finds the block inside surrounding chatter", () => {
    const csv = extractRpmCsv(noise);
    expect(csv).not.toBeNull();
    const lines = csv!.split("\n");
    expect(lines[0]).toMatch(/^Voltage_mv,Motor 2,/);
    expect(lines).toHaveLength(4); // header + 3 rows, chatter excluded
  });

  it("accepts a capture with no voltage column, as older firmware emitted", () => {
    const old = ["Motor 1,TargetRPM 1,Throttle 1,value 1,", "100,200,300,1", "110,200,305,2"].join(
      "\n",
    );
    expect(extractRpmCsv(old)).not.toBeNull();
  });

  it("returns null for a header with no rows, which is not a capture", () => {
    expect(extractRpmCsv("Motor 1,TargetRPM 1,Throttle 1,value 1,")).toBeNull();
  });

  it("returns null when there is no header at all", () => {
    expect(extractRpmCsv("Rev switch pressed\n1,2,3,4")).toBeNull();
  });

  it("takes the newest of several captures in one log", () => {
    const header = "Motor 1,TargetRPM 1,Throttle 1,value 1,";
    const log = [header, "100,200,300,1", "(device) rebooting", header, "900,200,300,1"].join("\n");
    expect(extractRpmCsv(log)).toBe(`${header}\n900,200,300,1`);
  });

  it("skips a newest header with no rows under it for the capture before it", () => {
    const header = "Motor 1,TargetRPM 1,Throttle 1,value 1,";
    const log = [header, "100,200,300,1", "(device) rebooting", header].join("\n");
    expect(extractRpmCsv(log)).toBe(`${header}\n100,200,300,1`);
  });
});

describe("parseRpmCsv", () => {
  it("splits columns in strides of four, per motor", () => {
    const log = parseRpmCsv(extractRpmCsv(noise)!);
    expect(log.motors.map((m) => m.index)).toEqual([2, 4]);
    expect(log.motors[0].rpm).toEqual([1000, 5200, 31900]);
    expect(log.motors[0].targetRpm).toEqual([32000, 32000, 32000]);
    expect(log.motors[0].throttle).toEqual([120, 900, 640]);
    expect(log.motors[1].rpm).toEqual([1010, 5300, 31950]);
    expect(log.voltage).toEqual([16210, 16180, 16150]);
  });

  it("leaves voltage empty when the column is absent", () => {
    const log = parseRpmCsv("Motor 1,TargetRPM 1,Throttle 1,value 1,\n100,200,300,1");
    expect(log.voltage).toEqual([]);
    expect(log.current).toEqual([]);
    expect(log.motors[0].rpm).toEqual([100]);
  });

  it("reads the ESC current column and the motors after it", () => {
    const csv = extractRpmCsv(
      "Voltage_mv,Current_mv,Motor 1,TargetRPM 1,Throttle 1,value 1,\n16200,412,100,200,300,1,",
    )!;
    const log = parseRpmCsv(csv);
    expect(log.voltage).toEqual([16200]);
    expect(log.current).toEqual([412]);
    expect(log.motors[0].rpm).toEqual([100]);
    expect(log.motors[0].targetRpm).toEqual([200]);
  });

  it("reads an empty RPM cell as a missing sample", () => {
    const header = "Voltage_mv,Motor 1,TargetRPM 1,Throttle 1,value 1,Motor 3,TargetRPM 3,Throttle 3,value 3,";
    const csv = extractRpmCsv(`${header}\n16200,,300,10,0.0,100,300,20,0.0,\n16200,90,300,10,0.0,,300,20,0.0,`)!;
    expect(blankDamagedRows(csv)).toEqual({ csv, damaged: 0 });
    const log = parseRpmCsv(csv);
    expect(log.motors.map((m) => m.rpm)).toEqual([[NaN, 90], [100, NaN]]);
    expect(log.motors[0].targetRpm).toEqual([300, 300]);
    expect(log.motors[1].throttle).toEqual([20, 20]);
  });

  it("returns nothing for an unrecognisable header", () => {
    expect(parseRpmCsv("a,b,c\n1,2,3").motors).toEqual([]);
  });
});

// Four motors, from a capture whose third row lost its first 64 bytes, one USB packet, on the way.
const damaged = [
  "Voltage_mv,Motor 0,TargetRPM 0,Throttle 0,value 0,Motor 1,TargetRPM 1,Throttle 1,value 1," +
    "Motor 2,TargetRPM 2,Throttle 2,value 2,Motor 3,TargetRPM 3,Throttle 3,value 3,",
  "16187,31968,32000,1224,-3.98,31823,32000,1245,-5.95,31955,32000,1219,-5.77,31903,32000,1234,-4.69,",
  "16203,32094,32000,1197,-4.07,31985,32000,1212,-5.93,31994,32000,1211,-5.77,31866,32000,1241,-4.56,",
  "1201,-5.79,31838,32000,1243,-4.40,",
  "16324,32034,32000,1200,-4.12,32040,32000,1192,-5.99,31955,32000,1210,-5.74,31816,32000,1243,-4.21,",
].join("\n");

describe("a capture with rows that did not arrive whole", () => {
  it("blanks the damaged rows and counts them", () => {
    const { csv, damaged: count } = blankDamagedRows(extractRpmCsv(damaged)!);
    expect(count).toBe(1);
    const lines = damaged.split("\n");
    expect(csv.split("\n")).toEqual([...lines.slice(0, 3), ",".repeat(17), lines[4]]);
    expect(extractRpmCsv(csv)).toBe(csv); // a saved capture opens again with its gap
    expect(blankDamagedRows(csv)).toEqual({ csv, damaged: 1 });
  });

  it("counts two rows run together as one damaged row", () => {
    const [header, a, b] = damaged.split("\n");
    expect(blankDamagedRows([header, a + b].join("\n")).damaged).toBe(1);
  });

  it("leaves a damaged row's samples missing, and the ones after it in place", () => {
    const log = parseRpmCsv(blankDamagedRows(extractRpmCsv(damaged)!).csv);
    expect(log.motors[0].rpm).toEqual([31968, 32094, NaN, 32034]);
    expect(log.motors[3].throttle).toEqual([1234, 1241, NaN, 1243]);
    expect(log.voltage).toEqual([16187, 16203, NaN, 16324]);
  });
});

describe("findTrailingFlatStart", () => {
  it("finds a long flat tail", () => {
    const values = [...Array(50).keys()].map((i) => i * 100).concat(Array(300).fill(5000));
    const cut = findTrailingFlatStart(values, 200, 0.02);
    expect(cut).toBe(50);
  });

  it("leaves a capture alone when the tail is too short to matter", () => {
    const values = [...Array(50).keys()].map((i) => i * 100).concat(Array(30).fill(5000));
    expect(findTrailingFlatStart(values, 200, 0.02)).toBe(values.length);
  });

  // The reason the scan runs backward. A forward scan would stop at the first flat stretch and throw
  // away everything after it, shots included.
  it("does not cut at a flat stretch in the middle of a capture", () => {
    const values = [
      ...Array(50).fill(30000), // a full-speed hold, as flat as any idle tail
      ...[...Array(50).keys()].map((i) => 30000 - i * 100), // then activity
      ...Array(250).fill(1000), // then the real idle tail
    ];
    expect(findTrailingFlatStart(values, 200, 0.02)).toBe(100);
  });

  it("looks past missing samples in the tail", () => {
    const values = [...Array(50).keys()].map((i) => i * 100).concat(Array(300).fill(5000));
    for (let i = 60; i < values.length; i += 20) values[i] = NaN;
    expect(findTrailingFlatStart(values, 200, 0.02)).toBe(50);
  });

  it("keeps a tail where the readings stop", () => {
    const values = [...Array(50).keys()].map((i) => i * 100).concat(Array(300).fill(NaN));
    expect(findTrailingFlatStart(values, 200, 0.02)).toBe(values.length);
  });

  it("is a no-op on a series shorter than the minimum run", () => {
    expect(findTrailingFlatStart([1, 2, 3], 200, 0.02)).toBe(3);
  });
});

describe("trailingFlatCut", () => {
  const motor = (index: number, rpm: number[]) => ({ index, rpm, targetRpm: rpm, throttle: rpm });
  const spun = [...Array(50).keys()].map((i) => i * 100).concat(Array(300).fill(5000));
  const still = Array(350).fill(0);

  // A held rev from the console can leave the first motor out. Its flat-from-the-start trace once
  // set the cut to 0 and charted nothing at all.
  it("is not decided by a motor that was never driven", () => {
    expect(trailingFlatCut({ motors: [motor(1, still), motor(2, spun)], voltage: [], current: [] }, 200, 0.02))
      .toBe(50);
  });

  it("is not decided by a motor with no readings", () => {
    const silent = Array(350).fill(NaN);
    expect(trailingFlatCut({ motors: [motor(1, silent), motor(2, spun)], voltage: [], current: [] }, 200, 0.02))
      .toBe(50);
  });

  it("cuts at the latest point any motor is still changing", () => {
    const later = [...Array(80).keys()].map((i) => i * 50).concat(Array(270).fill(4800));
    expect(trailingFlatCut({ motors: [motor(1, spun), motor(2, later)], voltage: [], current: [] }, 200, 0.02))
      .toBe(80);
  });

  it("keeps a capture where every motor is flat whole", () => {
    expect(trailingFlatCut({ motors: [motor(1, still), motor(2, still)], voltage: [], current: [] }, 200, 0.02))
      .toBe(350);
  });
});

describe("niceStep", () => {
  it("lands on 1/2/5 times a power of ten", () => {
    expect(niceStep(100, 5)).toBe(20);
    expect(niceStep(47360, 5)).toBe(10000);
    expect(niceStep(9, 5)).toBe(2);
    expect(niceStep(0, 5)).toBe(1);
  });
});

describe("when each motor first reached its target", () => {
  const log = (rpm: number[], targetRpm: number[]) => ({
    motors: [{ index: 0, rpm, targetRpm, throttle: rpm.map(() => 0) }],
    voltage: [],
    current: [],
  });

  it("finds the first sample at or above target", () => {
    const [hit] = targetCrossings(log([0, 100, 200, 300], [300, 300, 300, 300]));
    expect(hit.sample).toBe(3);
    expect(hit.target).toBe(300);
  });

  it("looks past missing samples for the crossing and the peak", () => {
    const [hit] = targetCrossings(log([0, NaN, 310, NaN, 320], [300, 300, 300, NaN, 300]));
    expect(hit.sample).toBe(2);
    expect(hit.peak).toBe(320);
  });

  it("counts reaching it exactly, not only overshooting", () => {
    expect(targetCrossings(log([299, 300], [300, 300]))[0].sample).toBe(1);
  });

  /** A capture starts with the rev, so the opening samples can be asking for nothing yet. */
  it("ignores samples taken before a target was set", () => {
    const [hit] = targetCrossings(log([0, 0, 50, 300], [0, 0, 300, 300]));
    expect(hit.sample).toBe(3);
  });

  it("reports null rather than a number when it never got there", () => {
    const [miss] = targetCrossings(log([0, 100, 200], [300, 300, 300]));
    expect(miss.sample).toBeNull();
    expect(miss.target).toBe(300);
  });

  it("handles a motor that was never asked for anything", () => {
    const [idle] = targetCrossings(log([0, 0], [0, 0]));
    expect(idle.sample).toBeNull();
    expect(idle.target).toBeNull();
    expect(idle.peak).toBeNull();
    expect(idle.overshoot).toBeNull();
  });

  it("keeps looking for the peak past the crossing", () => {
    const [hit] = targetCrossings(log([0, 300, 340, 310], [300, 300, 300, 300]));
    expect(hit.sample).toBe(1);
    expect(hit.peak).toBe(340);
    expect(hit.overshoot).toBe(40);
  });

  /** Samples taken before a target was set are not part of the rev the overshoot describes. */
  it("measures the peak only while the motor was being driven", () => {
    const [hit] = targetCrossings(log([900, 0, 100, 300], [0, 300, 300, 300]));
    expect(hit.peak).toBe(300);
    expect(hit.overshoot).toBe(0);
  });

  it("reports a negative overshoot when it never got up to target", () => {
    const [miss] = targetCrossings(log([0, 100, 200], [300, 300, 300]));
    expect(miss.peak).toBe(200);
    expect(miss.overshoot).toBe(-100);
  });

  it("reports one row per motor, keyed by the motor's own index", () => {
    const parsed = parseRpmCsv(
      ["Voltage_mv,Motor 1,TargetRPM 1,Throttle 1,value 1,Motor 3,TargetRPM 3,Throttle 3,value 3,",
       "7400,100,300,10,0.0,100,300,10,0.0,",
       "7400,300,300,10,0.0,200,300,10,0.0,"].join("\n"),
    );
    const crossings = targetCrossings(parsed);
    expect(crossings.map((c) => c.motor)).toEqual([1, 3]);
    expect(crossings[0].sample).toBe(1);
    expect(crossings[1].sample).toBeNull();
  });
});
