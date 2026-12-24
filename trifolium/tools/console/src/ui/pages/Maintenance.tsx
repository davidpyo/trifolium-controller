import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import type { ShotCount } from "../../schema/types";
import type { ResetKind } from "../ResetDialog";
import { Page, PageHead, Panel } from "../shell/Shell";

// The resets. Restarts, a re-read, the verbose log and the flasher are in the top bar, one reach
// from any page; these are not, because each one loses something and none is needed for tuning.

export interface MaintenanceProps {
  live: boolean;
  busy: boolean;
  profileName: string;
  shots: ShotCount | null;
  onReset: (kind: ResetKind) => void;
}

export function Maintenance({ live, busy, profileName, shots, onReset }: MaintenanceProps) {
  const off = !live || busy;
  // Least destructive first, so the pointer travels further the more it costs.
  const resets: { kind: ResetKind; title: string; about: string }[] = [
    {
      kind: "profile",
      title: `Reset profile ${profileName}`,
      about: "Just this slot, back to defaults. The other two are untouched.",
    },
    {
      kind: "device",
      title: "Reset blaster settings",
      about:
        "Factory defaults for everything the OLED menu can set. Wiring and all three profiles are kept.",
    },
    {
      kind: "wiring",
      title: "Clear wiring",
      about:
        "Every pin back to unused, and the blaster drives none until a board preset is loaded again.",
    },
    {
      kind: "everything",
      title: "Reset everything",
      about: "All three profiles and all blaster settings.",
    },
  ];

  return (
    <Page>
      <PageHead
        title="Maintenance"
        lede="Putting things back to defaults. Restarts, Read from Device, verbose logging and the flasher are in the top bar."
      />
      <Panel
        title="Danger zone"
        lede="Least destructive first. Each asks you to type a word first. None of these clears the lifetime shot count or the blaster note."
        tone="danger"
      >
        {resets.map((r, i) => (
          <Box
            key={r.kind}
            sx={{
              display: "grid",
              gridTemplateColumns: "minmax(0, 1fr) auto",
              gap: "8px 16px",
              alignItems: "center",
              px: 2,
              py: 1.35,
              borderTop: i ? 1 : 0,
              borderColor: "divider",
            }}
          >
            <Box>
              <Box sx={{ fontWeight: 600 }}>{r.title}</Box>
              <Box sx={{ color: "text.secondary", fontSize: 12.5 }}>{r.about}</Box>
            </Box>
            <Button
              size="small"
              variant="outlined"
              color="error"
              disabled={off}
              onClick={() => onReset(r.kind)}
            >
              {r.title}…
            </Button>
          </Box>
        ))}
      </Panel>
      <Panel
        title="Shot counter"
        lede="The lifetime count survives every reset above, config restores and firmware updates. Only this button or a full flash erase clears it."
      >
        <Box
          sx={{
            display: "grid",
            gridTemplateColumns: "minmax(0, 1fr) auto",
            gap: "8px 16px",
            alignItems: "center",
            px: 2,
            py: 1.35,
          }}
        >
          <Box>
            <Box sx={{ fontWeight: 600 }}>
              {shots ? `${shots.total.toLocaleString()} shots` : "Count not read"}
            </Box>
            <Box sx={{ color: "text.secondary", fontSize: 12.5 }}>
              Sets the lifetime count back to 0, for a rebuilt blaster. Over serial,
              SET_SHOTS followed by a number sets it to any value.
            </Box>
          </Box>
          <Button
            size="small"
            variant="outlined"
            color="error"
            disabled={off || !shots}
            onClick={() => onReset("shots")}
          >
            Reset shot counter…
          </Button>
        </Box>
      </Panel>
    </Page>
  );
}
