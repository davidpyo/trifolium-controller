// @vitest-environment jsdom

import { expect, it } from "vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { PrereleaseNote } from "./PrereleaseNote";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

it("names the candidate and links to the released console, the folder above", async () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () =>
    root.render(<PrereleaseNote tag="v2.4.0-rc.1" siteUrl="https://example.test/trifolium/prerelease/" />),
  );
  expect(host.textContent).toContain("v2.4.0-rc.1");
  expect(host.querySelector("a")?.href).toBe("https://example.test/trifolium/");
  await act(async () => root.unmount());
});
