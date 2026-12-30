// Web Serial transport for the firmware's line protocol.
//
// Ported from the plumbing in tools/serial-config.html, which is proven against the device: one
// reader for the life of the connection, callers register a predicate rather than reading directly,
// so there is never more than one consumer pulling from the stream.
//
// One deliberate change from the original: reply framing no longer guesses. The old client treated
// "any line starting with {" as the payload, which could not tell a config dump from an error.
// Every reply carries a `cmd` naming the command it answers, and a slot where there is one, so
// replies are matched on that rather than on shape - see repliesTo().

import { serial as usbSerial } from "../vendor/web-serial-polyfill/dist/serial.js";
import { sleep } from "./sleep";
import { isCaptureHeader, isCaptureRow } from "../rpm/parse";

export type LogKind = "out" | "in" | "ok" | "err";

export interface LogLine {
  kind: LogKind;
  text: string;
  at: number;
}

/** Acknowledgement shape shared by LOAD_DEVICE / LOAD_PROFILE. */
export interface CommandAck {
  cmd: string;
  ok: boolean;
  err?: string;
  index?: number;
  /** False for a non-active profile slot: the device defers clamping to the boot that activates it. */
  clamped?: boolean;
  rebooting?: boolean;
  /** Present and false when a schemaVersion mismatch was refused without touching anything. */
  applied?: boolean;
}

const BAUD = 115200;

/**
 * Room for a whole RPM capture, which the firmware sends in one burst as fast as USB goes, so a page
 * slow to read it loses none of it. The largest is 2000 rows of at most 241 bytes (`rpmLogger.h`'s
 * row buffer); Web Serial's default is 255 bytes.
 */
export const OPEN_OPTIONS = { baudRate: BAUD, bufferSize: 512 * 1024 };

/**
 * The polyfill asks for its whole bufferSize in one USB transfer, which a phone can refuse, so it
 * keeps its default. Over WebUSB nothing is read until the page asks, so nothing is lost waiting.
 */
export function openOptionsFor(api: SerialApi | null): SerialOptions {
  return api === usbSerial ? { baudRate: BAUD } : OPEN_OPTIONS;
}

/**
 * The USB identity every Trifolium enumerates with: arduino-pico's for the Raspberry Pi Pico
 * (`board = rpipico`), and one image runs on every board.
 */
const BLASTER_USB = { usbVendorId: 0x2e8a, usbProductId: 0x000a };

/** What the transport uses of a port, which the WebUSB polyfill's ports provide too. */
type Port = Pick<SerialPort, "readable" | "writable" | "open" | "close" | "getInfo">;

export interface SerialApi {
  requestPort(): Promise<Port>;
  getPorts(): Promise<Port[]>;
}

/**
 * Web Serial, or the same API over WebUSB. Android's Web Serial reaches USB on only a few devices,
 * so Android takes WebUSB even beside it; elsewhere native wins, since on Windows the OS serial
 * driver owns the CDC interface and WebUSB cannot claim it.
 */
export function serialApi(): SerialApi | null {
  if (typeof navigator === "undefined") return null;
  const native = "serial" in navigator ? navigator.serial : null;
  if (navigator.usb && (native === null || isAndroid())) return usbSerial;
  return native;
}

/**
 * Chrome's "Desktop site" mode, the default on some larger phones, sends a desktop Linux user
 * agent. The Contact Picker ships in Chrome on Android alone and stays whatever the mode.
 */
function isAndroid(): boolean {
  return /Android/i.test(navigator.userAgent) || "contacts" in navigator;
}

/**
 * The ports that could be a blaster. The browser's allowed list holds whatever was ever picked on
 * this origin - a Bluetooth serial link, a debug probe - and none of those can be one.
 */
export function blasterPorts(ports: Port[]): Port[] {
  return ports.filter((port) => {
    const info = port.getInfo();
    return (
      info.usbVendorId === BLASTER_USB.usbVendorId && info.usbProductId === BLASTER_USB.usbProductId
    );
  });
}

/** Small replies land in well under a second; DUMP_SCHEMA is ~27KB on one line. */
export const TIMEOUT_SHORT_MS = 3000;
export const TIMEOUT_SCHEMA_MS = 15000;

interface Listener {
  predicate: (line: string) => boolean;
  resolve: (line: string | null) => void;
}

/**
 * A line that answers a command, as opposed to one the device volunteered.
 *
 * `evt` marks the volunteered kind - the display probe's failures and the unconfigured
 * announcement. They are worth showing in the log, but they are never somebody's reply.
 */
export const isReply = (line: string): boolean =>
  line.startsWith("{") && !line.includes('"evt"');

/**
 * A line that answers *this* command, matched on the `cmd` field every reply carries - the config
 * dumps included, which is what lets them be told apart from an ack rather than guessed at by shape.
 *
 * Shape alone is not enough: a timed-out command's reply still arrives, and the next request would
 * take it as its own - a late DUMP_BOOT ack read as the schema reply, reported as "no schema from
 * this firmware" on a healthy board. Whitespace is tolerated because DUMP_SCHEMA emits
 * `"cmd": "..."` while the acks emit `"cmd":"..."`.
 *
 * A command naming a profile slot is matched on the slot too, since every slot answers with the same
 * `cmd`: reading the three slots in a row, a late `DUMP_PROFILE 0` would otherwise be taken for
 * slot 1's and show one slot's settings under another's name. SET_SHOTS takes a count, not a slot.
 */
export const repliesTo = (command: string): ((line: string) => boolean) => {
  const [name, arg] = command.trim().split(/\s+/);
  const pattern = new RegExp(`"cmd"\\s*:\\s*"${name}"`);
  // \b so that slot 1 does not match the 1 leading "index":12 - there is no such slot today, but the
  // matcher should not be the reason for that.
  const slot = name !== "SET_SHOTS" && /^\d+$/.test(arg ?? "") ? new RegExp(`"index"\\s*:\\s*${arg}\\b`) : null;
  return (line) => isReply(line) && pattern.test(line) && (slot === null || slot.test(line));
};

/**
 * What the firmware's fire-ready test made of a capture's rev, printed after its rows: when it first
 * passed in ms from the rev's start, the motor that got there last, and whether the rampup timeout
 * ended the rev first. `readyMs` is null when the rev or the capture ended before the wheels were at
 * speed.
 */
export interface CaptureReport {
  readyMs: number | null;
  slowestMotor: number | null;
  timedOut: boolean;
}

/** An RPM capture as the device dumped it: the CSV, then the report. */
export interface Capture {
  csv: string;
  report: CaptureReport;
}

/** The report closing a capture, or null for any other line. */
export const captureReport = (line: string): CaptureReport | null => {
  if (!line.startsWith('{"evt":"rpmCapture"')) return null;
  try {
    const { readyMs, slowestMotor, timedOut } = JSON.parse(line) as CaptureReport;
    return { readyMs, slowestMotor, timedOut };
  } catch {
    return null;
  }
};

/**
 * Gathers each capture from its header to the report after its rows, and hands it over whole. Any
 * other line in between - the other core's chatter - is left to the log.
 */
export class CaptureAssembler {
  private lines: string[] | null = null;

  constructor(private onCapture: (capture: Capture) => void) {}

  /** Whether the line was a capture's. */
  take(line: string): boolean {
    if (isCaptureHeader(line)) {
      this.lines = [line];
      return true;
    }
    if (!this.lines) return false;
    if (isCaptureRow(line)) {
      this.lines.push(line);
      return true;
    }
    const report = captureReport(line);
    if (!report) return false;
    this.onCapture({ csv: this.lines.join("\n"), report });
    this.lines = null;
    return true;
  }

  reset() {
    this.lines = null;
  }
}

const REV_RENEW_MS = 100;

const WHOLE_ATTEMPTS = 3;

/**
 * Asks until the answer parses, up to three times.
 *
 * A reply can arrive garbled on firmware that lets its other core's log lines land inside one - a
 * verbose boot logs for seconds after the port is back - and asking again does not repeat that.
 * Silence is final: firmware that does not know the command never answers, and asking again would
 * only wait again.
 */
export async function askUntilWhole<T>(
  ask: () => Promise<string | null>,
  onGarbled: (error: Error, last: boolean) => void,
): Promise<T | null> {
  for (let attempt = 1; attempt <= WHOLE_ATTEMPTS; attempt++) {
    const line = await ask();
    if (line === null) return null;
    try {
      return JSON.parse(line) as T;
    } catch (e) {
      onGarbled(e as Error, attempt === WHOLE_ATTEMPTS);
    }
  }
  return null;
}

/** The reply framing, which every dump carries and no store holds. */
const FRAMING_KEYS = ["cmd", "index"] as const;

/**
 * A config dump with the reply framing peeled off.
 *
 * What comes back on the wire is framing plus config; what the console edits, bundles and sends back
 * is config alone. Dropping the framing here, where a reply becomes state, is what keeps `cmd` out
 * of a saved backup and out of the payload a profile copy pushes to the device.
 */
export const configFrom = (reply: unknown): unknown => {
  if (reply === null || typeof reply !== "object" || Array.isArray(reply)) return reply;
  const rest = { ...(reply as Record<string, unknown>) };
  for (const key of FRAMING_KEYS) delete rest[key];
  return rest;
};

/** Splits the decoded byte stream into lines, holding the partial tail between chunks. */
class LineBreakTransformer implements Transformer<string, string> {
  private chunk = "";

  transform(chunk: string, controller: TransformStreamDefaultController<string>) {
    this.chunk += chunk;
    const lines = this.chunk.split("\n");
    this.chunk = lines.pop() ?? "";
    for (const line of lines) controller.enqueue(line);
  }

  flush(controller: TransformStreamDefaultController<string>) {
    if (this.chunk) controller.enqueue(this.chunk);
  }
}

export interface TransportEvents {
  onLog?: (line: LogLine) => void;
  onDisconnect?: (reason: string) => void;
  /** Each RPM capture, once its report has arrived. */
  onCapture?: (capture: Capture) => void;
}

export class SerialTransport {
  private port: Port | null = null;
  private writer: WritableStreamDefaultWriter<Uint8Array> | null = null;
  private reader: ReadableStreamDefaultReader<string> | null = null;
  /** Resolves once the pipe to the text decoder tears down and releases port.readable. */
  private readableClosed: Promise<void> | null = null;
  private listeners: Listener[] = [];
  private disconnecting = false;
  /** Kept across a reboot the device performed itself, so reopenAfterReboot() has a port to retry. */
  private rebootedPort: Port | null = null;
  /** A reopen that only the user's Connect can finish: Android's permission ends with the reboot. */
  private reconnectWaiter: ((ok: boolean) => void) | null = null;
  private captures = new CaptureAssembler((capture) => this.events.onCapture?.(capture));

  constructor(private events: TransportEvents = {}) {}

  static get supported(): boolean {
    return serialApi() !== null;
  }

  /** Android keeps no WebUSB permission from one connection to the next, so it asks every time. */
  static get asksEveryTime(): boolean {
    return serialApi() === usbSerial && isAndroid();
  }

  get connected(): boolean {
    return this.port !== null;
  }

  /** A rebooted device is waiting for Connect, which carries on whatever the reboot interrupted. */
  get awaitingReconnect(): boolean {
    return this.reconnectWaiter !== null;
  }

  private log(kind: LogKind, text: string) {
    this.events.onLog?.({ kind, text, at: Date.now() });
  }

  /**
   * Opens a blaster, asking the browser's picker only when it has to.
   *
   * The browser keeps the permission a picker grants, per device, and getPorts() hands those
   * devices back. So when exactly one allowed device is plugged in, that is the one to open and the
   * picker would only be a click to confirm it. With none there is nothing to open without asking,
   * and with several getInfo() cannot tell blasters apart - they share a USB vendor and product - so
   * both go to the picker. `choose` goes there regardless, for a blaster this browser has not seen.
   */
  async connect(choose = false): Promise<boolean> {
    const api = serialApi();
    if (!api) {
      this.log(
        "err",
        "This browser has neither Web Serial nor WebUSB. Use Chrome or Edge on a computer, or Chrome"
          + " on Android.",
      );
      return false;
    }
    // On Android a known device may be the one a reboot just disconnected, and only the picker can
    // be granted the one that came back.
    const allowed = choose || SerialTransport.asksEveryTime ? null : await this.onlyAllowedPort(api);
    try {
      this.port = allowed ?? (await api.requestPort());
      await this.port.open(openOptionsFor(api));

      this.attach(this.port);

      this.log("ok", allowed ? "Connected to the blaster this browser already allowed." : "Connected.");
      void this.readLoop(); // runs until the reader errors or is cancelled
      const waiter = this.reconnectWaiter;
      this.reconnectWaiter = null;
      waiter?.(true);
      return true;
    } catch (e) {
      // Without the picker, a port held by another tab or program is the likely failure, and
      // nothing on screen says which device was tried.
      const hint = allowed
        ? " If another tab or program has the port open, close it. For a different blaster, use"
          + " Choose Device."
        : "";
      this.log("err", `Connect failed: ${(e as Error).message}${hint}`);
      this.port = null;
      return false;
    }
  }

  /**
   * The one plugged-in blaster this page may open without asking, or null for none or several.
   *
   * Says why when it is null, since the picker opening is otherwise indistinguishable from the
   * console never having tried. The permission belongs to the origin, port number included, so a
   * blaster allowed on the published site or on another local port counts for nothing here.
   */
  private async onlyAllowedPort(api: SerialApi): Promise<Port | null> {
    let ports: Port[];
    try {
      ports = blasterPorts(await api.getPorts());
    } catch {
      return null; // getPorts() can reject in odd embedding contexts; the picker still works there
    }
    if (ports.length === 1) return ports[0];
    const where = typeof location !== "undefined" ? location.origin : "this page";
    this.log(
      "out",
      ports.length === 0
        ? `No plugged-in blaster is allowed on ${where} yet, so the browser asks.`
        : `${ports.length} plugged-in blasters are allowed on ${where}, so the browser asks which.`,
    );
    return null;
  }

  /** Wires reader/writer onto an opened port. Shared so the reopen path cannot drift from connect. */
  private attach(port: Port): void {
    this.port = port;
    const decoder = new TextDecoderStream();
    // TextDecoderStream types its writable as WritableStream<BufferSource> while port.readable
    // is ReadableStream<Uint8Array>. The pipe is valid at runtime; the mismatch is variance only.
    this.readableClosed = port
      .readable!.pipeTo(decoder.writable as unknown as WritableStream<Uint8Array>)
      .catch(() => {});
    this.reader = decoder.readable
      .pipeThrough(new TransformStream(new LineBreakTransformer()))
      .getReader();
    this.writer = port.writable!.getWriter();
  }

  /** Same physical device, by USB identity. getInfo() is all Web Serial exposes to match on. */
  private static sameDevice(a: Port, b: Port): boolean {
    const x = a.getInfo();
    const y = b.getInfo();
    return (
      x.usbVendorId !== undefined &&
      x.usbVendorId === y.usbVendorId &&
      x.usbProductId === y.usbProductId
    );
  }

  /**
   * Every port that could be the device we just lost, the remembered handle first.
   *
   * The remembered handle is tried first because it usually is the right one. It is not always: a
   * USB re-enumeration can hand the page a *new* SerialPort object for the same physical device,
   * and the old one then never opens again however long it is retried. Permission is granted per
   * device rather than per handle, so the replacement needs no fresh user gesture - it just has to
   * be found, which is what getPorts() is for.
   */
  private async reconnectCandidates(remembered: Port): Promise<Port[]> {
    const out = [remembered];
    try {
      for (const port of (await serialApi()?.getPorts()) ?? []) {
        if (port !== remembered && SerialTransport.sameDevice(port, remembered)) out.push(port);
      }
    } catch {
      // getPorts() can reject in odd embedding contexts. The remembered handle is still worth a try.
    }
    return out;
  }

  /**
   * Reopens the device after it has rebooted itself.
   *
   * A successful LOAD_DEVICE, a LOAD_PROFILE targeting the active slot, or any of the reset and
   * reboot commands reboots immediately - so the USB device disappears and re-enumerates a moment
   * later. open() fails until
   * the endpoint is back, hence the retries; and the handle that comes back may not be the handle
   * that went away, hence reconnectCandidates().
   */
  async reopenAfterReboot(attempts = 20, delayMs = 400): Promise<boolean> {
    const remembered = this.rebootedPort;
    this.rebootedPort = null;
    if (!remembered) return false;

    if (SerialTransport.asksEveryTime) {
      this.log(
        "out",
        "The blaster restarted. Android asks permission again after a restart: press Connect to carry on.",
      );
      return new Promise((resolve) => {
        this.reconnectWaiter = resolve;
      });
    }

    this.log("out", "Waiting for the device to come back...");
    let lastError = "";
    let listedAgain = false;
    for (let i = 0; i < attempts; i++) {
      await new Promise((r) => setTimeout(r, delayMs));
      const candidates = await this.reconnectCandidates(remembered);
      listedAgain ||= candidates.length > 1;
      for (const port of candidates) {
        try {
          await port.open(openOptionsFor(serialApi()));
        } catch (e) {
          lastError = (e as Error).message; // not enumerated yet, still claimed by the OS, or already open
          continue;
        }
        this.attach(port);
        this.log("ok", port === remembered ? "Reconnected." : "Reconnected (device re-enumerated).");
        void this.readLoop();
        return true;
      }
    }
    const listed = listedAgain ? "" : " The browser never listed it again.";
    const said = lastError ? ` Opening it last failed with: ${lastError}.` : "";
    this.log(
      "err",
      `Device did not come back within ${Math.round((attempts * delayMs) / 1000)}s.${listed}${said}` +
        " Reconnect manually.",
    );
    return false;
  }

  async disconnect(reason = "Disconnected.", expectReboot = false): Promise<void> {
    // readLoop()'s own teardown and a manual disconnect can race.
    if (this.disconnecting) return;
    this.disconnecting = true;
    if (expectReboot) this.rebootedPort = this.port;
    try {
      const waiting = this.listeners;
      this.listeners = [];
      for (const { resolve } of waiting) resolve(null); // never leave a caller hanging

      try {
        await this.reader?.cancel();
      } catch {
        /* already torn down */
      }
      try {
        await this.readableClosed; // wait for the pipe to unlock port.readable
      } catch {
        /* ignore */
      }
      try {
        await this.writer?.close();
      } catch {
        /* errored by the device going away */
      }
      // Released on success too: the polyfill's close() aborts its writable, which fails while locked.
      try {
        this.writer?.releaseLock();
      } catch {
        /* ignore */
      }
      try {
        await this.port?.close();
      } catch {
        /* ignore */
      }

      this.reader = null;
      this.writer = null;
      this.port = null;
      this.captures.reset();
      this.readableClosed = null;
      this.log("err", reason);
      this.events.onDisconnect?.(reason);
    } finally {
      this.disconnecting = false;
    }
  }

  private async readLoop(): Promise<void> {
    try {
      for (;;) {
        const { value, done } = await this.reader!.read();
        if (done) break;
        const line = (value ?? "").trim();
        if (!line) continue;
        // A capture goes to onCapture whole rather than into the log line by line.
        if (this.captures.take(line)) continue;

        // Anything not claimed by a waiting caller is device chatter worth showing - except the acks
        // of a command sent quietly, which say only that it was taken again.
        const claimed = this.listeners.some((l) => l.predicate(line));
        if (!claimed && !this.isQuietAck(line)) this.log("in", line);

        this.listeners = this.listeners.filter(({ predicate, resolve }) => {
          if (!predicate(line)) return true;
          resolve(line);
          return false;
        });
      }
    } catch {
      // Expected on disconnect() cancelling the reader, or the device rebooting mid-session.
    }
    if (this.port) {
      await this.disconnect("Connection lost (device rebooted or port closed).");
    }
  }

  /** Resolves with the next matching line, or null on timeout. */
  private waitForLine(predicate: (line: string) => boolean, timeoutMs: number) {
    return new Promise<string | null>((resolve) => {
      const entry: Listener = { predicate, resolve: () => {} };
      const timer = setTimeout(() => {
        this.listeners = this.listeners.filter((e) => e !== entry);
        resolve(null);
      }, timeoutMs);
      entry.resolve = (line) => {
        clearTimeout(timer);
        resolve(line);
      };
      this.listeners.push(entry);
    });
  }

  private async write(text: string): Promise<void> {
    if (!this.writer) throw new Error("not connected");
    await this.writer.write(new TextEncoder().encode(text));
  }

  async sendLine(text: string): Promise<void> {
    this.log("out", `> ${text}`);
    await this.write(`${text}\n`);
  }

  /** Commands sendQuiet() has sent, whose successful acks are kept out of the log too. */
  private quiet = new Set<string>();

  /**
   * sendLine() for a command repeated several times a second - a held rev's renewals - which would
   * otherwise bury everything else in the log. A refusal still shows: only `"ok":true` acks are
   * dropped.
   */
  async sendQuiet(text: string): Promise<void> {
    this.quiet.add(text.split(" ")[0]);
    await this.write(`${text}\n`);
  }

  private isQuietAck(line: string): boolean {
    if (!this.quiet.size || !line.startsWith("{")) return false;
    try {
      const reply = JSON.parse(line) as { cmd?: string; ok?: boolean };
      return reply.ok === true && reply.cmd !== undefined && this.quiet.has(reply.cmd);
    } catch {
      return false;
    }
  }

  /**
   * Sends a command followed by raw bytes - the splash upload, which is the one binary path.
   *
   * The firmware blocks on a fixed-size read (`Serial.readBytes(buf, SPLASH_BYTES)`) and rejects any
   * other length, so the size is the caller's responsibility. There is no acknowledgement: the reply
   * goes through the printTelemetry-gated logger, so on a stock device nothing comes back at all.
   */
  async sendBinary(command: string, bytes: Uint8Array): Promise<boolean> {
    if (!this.writer) {
      this.log("err", "Not connected.");
      return false;
    }
    this.log("out", `> ${command}  (${bytes.length} bytes)`);
    try {
      await this.write(`${command}\n`);
      await this.writer.write(bytes);
      this.log("ok", "Sent. Takes effect on the next boot.");
      return true;
    } catch (e) {
      await this.disconnect(`Binary send failed: ${(e as Error).message}`);
      return false;
    }
  }

  /**
   * Sends a command and returns the parsed JSON object it replies with.
   *
   * The reply is picked out by repliesTo(). Anything carrying a `cmd` is checked by the caller.
   *
   * Unsolicited `evt` lines are stepped over. An unconfigured device announces itself every three
   * seconds until it sees a command, so on the first connection to a freshly flashed board that
   * line can arrive before the reply and would otherwise be parsed as one - reading as firmware too
   * old to answer, on exactly the devices the board picker exists for.
   */
  async request<T>(
    command: string,
    timeoutMs = TIMEOUT_SHORT_MS,
    { quiet = false }: { quiet?: boolean } = {},
  ): Promise<T | null> {
    // A poll asked every second leaves no trace either way: its reply is claimed, so not logged.
    if (quiet) await this.write(`${command}\n`);
    else await this.sendLine(command);
    const line = await this.waitForLine(repliesTo(command), timeoutMs);
    if (line === null) {
      this.log("err", `No reply to ${command} within ${timeoutMs} ms.`);
      return null;
    }
    try {
      return JSON.parse(line) as T;
    } catch (e) {
      this.log("err", `Reply to ${command} is not valid JSON: ${(e as Error).message}`);
      return null;
    }
  }

  /**
   * Revs the motors in `mask` until the returned function lets go: REV_HOLD, REV_RENEW every
   * REV_RENEW_MS, then REV_RELEASE. The device lets go by itself when the renewals stop, so a closed
   * tab or a dropped link lets go too, and it refuses a renewal once it has - so whether a rev is
   * still up is the blaster's word, never a guess from the console's own clock, which a busy browser
   * can hold up for longer than the lease. A refusal ends the hold and `onLost` hears why, and
   * whether the blaster had revved at all.
   */
  holdRev(mask: number, onLost: (why: string, revved: boolean) => void): () => void {
    let held = true;
    const release = () => {
      if (!held) return;
      held = false;
      if (this.writer) void this.sendQuiet("REV_RELEASE");
    };
    const lose = (why: string, revved: boolean) => {
      if (!held) return;
      release();
      onLost(why, revved);
    };
    void (async () => {
      let command = `REV_HOLD ${mask}`;
      while (held) {
        // Not awaited: the device lets go if a renewal is late, so the next one goes out on time
        // whatever became of the last one's reply.
        if (this.writer) {
          const renewal = command === "REV_RENEW";
          const reply = this.waitForLine(repliesTo(renewal ? command : "REV_HOLD"), TIMEOUT_SHORT_MS);
          void this.sendQuiet(command);
          void reply.then((line) => {
            if (line === null) return;
            let ack: CommandAck;
            try {
              ack = JSON.parse(line) as CommandAck;
            } catch {
              return; // garbled, so it says nothing either way; the next renewal's ack will
            }
            if (!ack.ok) lose(ack.err ?? "no reason given", renewal);
          });
        }
        command = "REV_RENEW";
        await sleep(REV_RENEW_MS);
      }
    })();
    return release;
  }

  /** request(), asked again while the reply comes back garbled - see askUntilWhole(). */
  async requestWhole<T>(command: string, timeoutMs = TIMEOUT_SHORT_MS): Promise<T | null> {
    return askUntilWhole<T>(
      async () => {
        await this.sendLine(command);
        const line = await this.waitForLine(repliesTo(command), timeoutMs);
        if (line === null) this.log("err", `No reply to ${command} within ${timeoutMs} ms.`);
        return line;
      },
      (e, last) =>
        this.log(
          "err",
          `Reply to ${command} is not valid JSON: ${e.message}` + (last ? "" : " - asking again."),
        ),
    );
  }

  /**
   * Sends a LOAD_* command followed by its JSON body, and waits for the acknowledgement.
   *
   * The body is written without a trailing newline: the device hands the stream straight to
   * ArduinoJson, which stops at the closing brace.
   *
   * A successful LOAD_DEVICE, or a LOAD_PROFILE targeting the active slot, reboots the device - so
   * the port drops immediately after the ack. That is reported through onDisconnect, not as failure.
   */
  async load(command: string, body: unknown): Promise<CommandAck | null> {
    const text = JSON.stringify(body);
    this.log("out", `> ${command}  (${text.length} bytes)`);
    await this.write(`${command}\n`);
    const pending = this.waitForLine(repliesTo(command), TIMEOUT_SHORT_MS);
    await this.write(text);

    return this.settleAck(command, await pending);
  }

  /**
   * Polls until the firmware is actually servicing commands again.
   *
   * Reopening the port is not the same as the device being ready: USB is up before setup() runs,
   * but nothing answers until loop1() does. A command sent before then waits in the device's buffer
   * and is answered late, possibly after this attempt's timeout. DUMP_BOOT is the cheapest command
   * that proves loop1() is running and it touches nothing, so a late answer to an earlier attempt
   * is only a duplicate.
   */
  async waitReady(attempts = 10, timeoutMs = 1500): Promise<boolean> {
    for (let i = 0; i < attempts; i++) {
      await this.write("DUMP_BOOT\n");
      const line = await this.waitForLine(repliesTo("DUMP_BOOT"), timeoutMs);
      if (line !== null) return true;
    }
    // Not "reconnected": connect() calls this too, and on a USB-only board that is the common
    // case rather than the rare one.
    this.log(
      "err",
      "The port is open but the device is not answering. If it is powered by USB alone, it may "
        + "still be booting - try connecting again.",
    );
    return false;
  }

  /**
   * Sends a bare command that acknowledges and then reboots - REBOOT, RESET_PINS, the resets.
   *
   * request() returns the same JSON but not the deliberate teardown. Each of these drops the port
   * right after its ack, and only disconnect(expectReboot) keeps the port for reopenAfterReboot()
   * to retry; letting readLoop() discover the drop instead loses it.
   */
  async command(text: string): Promise<CommandAck | null> {
    this.log("out", `> ${text}`);
    const pending = this.waitForLine(repliesTo(text), TIMEOUT_SHORT_MS);
    await this.write(`${text}\n`);
    return this.settleAck(text, await pending);
  }

  private async settleAck(command: string, line: string | null): Promise<CommandAck | null> {
    if (line === null) {
      this.log("err", `${command} was not acknowledged. Firmware may predate acknowledgements.`);
      return null;
    }
    try {
      const ack = JSON.parse(line) as CommandAck;
      this.log(ack.ok ? "ok" : "err", line);
      if (ack.rebooting) {
        // The port is about to vanish. Tear down deliberately rather than letting readLoop() report
        // it as a lost connection, and keep the port so it can be reopened.
        await this.disconnect("Device is rebooting to apply the change.", true);
      }
      return ack;
    } catch {
      this.log("err", `Unparseable acknowledgement: ${line}`);
      return null;
    }
  }
}
