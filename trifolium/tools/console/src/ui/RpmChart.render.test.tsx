import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MAX_BRIDGED_SAMPLES, RpmChart } from "./RpmChart";

/** The line's drawing commands: M starts a stretch, h0 dots its first reading, L joins the next. */
function commands(values: number[]): string {
  const html = renderToStaticMarkup(<RpmChart series={[{ name: "M1 rpm", colour: "#4f9dff", values }]} />);
  return / d="([^"]*)"/.exec(html)![1].replace(/[^MLh]/g, "");
}

const missing = (n: number) => Array<number>(n).fill(NaN);

describe("a chart line with missing samples", () => {
  it("bridges the longest gap it may", () => {
    expect(commands([1, 2, ...missing(MAX_BRIDGED_SAMPLES), 3, 4])).toBe("MhLLL");
  });

  it("breaks at one sample more", () => {
    expect(commands([1, 2, ...missing(MAX_BRIDGED_SAMPLES + 1), 3, 4])).toBe("MhLMhL");
  });

  it("starts at the first reading and ends at the last", () => {
    expect(commands([...missing(2), 1, 2, ...missing(2)])).toBe("MhL");
  });
});
