import React from "react";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import TextField from "@mui/material/TextField";

// What the text takes on the blaster: its UTF-8 size.
const bytes = (text: string) => new Blob([text]).size;

export interface BlasterNoteProps {
  /** The note on the blaster, or null when there is none to read: offline, or older firmware. */
  note: string | null;
  /** What has been typed and not yet saved, or null when the box shows the blaster's. */
  draft: string | null;
  maxBytes: number;
  onDraft: (draft: string | null) => void;
  /** Writes to the blaster at once - a note is not a setting, so it is not staged. */
  onSave: (text: string) => Promise<boolean>;
}

export function BlasterNote({ note, draft, maxBytes, onDraft, onSave }: BlasterNoteProps) {
  const [saving, setSaving] = React.useState(false);
  const [failed, setFailed] = React.useState(false);
  const off = note === null;
  const text = draft ?? note ?? "";
  const used = bytes(text);
  const over = used > maxBytes;
  const changed = !off && text !== note;

  const save = async () => {
    setSaving(true);
    setFailed(!(await onSave(text)));
    setSaving(false);
  };

  return (
    <Box sx={{ p: 2, display: "grid", gap: 1 }}>
      <TextField
        multiline
        minRows={2}
        maxRows={6}
        size="small"
        label="Note"
        value={text}
        disabled={off || saving}
        error={over}
        onChange={(e) => {
          setFailed(false);
          onDraft(e.target.value);
        }}
        helperText={
          failed
            ? "Not saved - the log says why."
            : `${used} of ${maxBytes} characters${over ? " - too long to save" : ""}`
        }
      />
      <Box sx={{ display: "flex", gap: 1, justifyContent: "flex-end" }}>
        <Button
          size="small"
          color="inherit"
          disabled={!changed || saving}
          onClick={() => onDraft(null)}
        >
          Discard
        </Button>
        <Button
          size="small"
          variant="contained"
          disabled={!changed || over || saving}
          onClick={() => void save()}
        >
          Save note
        </Button>
      </Box>
    </Box>
  );
}
