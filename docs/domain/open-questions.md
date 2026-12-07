# Open questions

Questions that cannot be decided yet. Each has a default proposal, approved by the owner, that applies until the question is revisited. Answered questions become rules and are listed at the end.

## Open

### OQ-004 · Non-browser clients that write

BR-SEC-003 rejects writes without an allowed `Origin`, so local scripts (for example, `curl`) cannot write.

- **Default:** keep it that way until there is a real use case. If one appears, use a local token stored in the macOS keychain, accepted only from loopback and only on the endpoints that need it.

### OQ-005 · How Atalaya is published on Tailscale

Remote access from the owner's phone is the last, optional step.

- **Default:** decide when it is implemented: `tailscale serve` or publishing the port on the Tailscale IP. Either way, the Tailscale network and host are added to `allowed_networks` and `allowed_hosts` (BR-SEC-001, BR-SEC-002).

### OQ-006 · `complex_edit` details (later phase)

- **Default:** only the target note is sent to Claude, never other notes and never finance data. The maximum note size and the model are defined when it is implemented.

### OQ-007 · Where the inbox capture convention lives

The vault has no inbox convention yet, so BR-VAULT-017 defines it in Atalaya.

- **Default:** when the owner next works on the vault, add the convention to the vault's conventions file so the owner's own note workflows know it too. From then on, Atalaya reads it from there (BR-VAULT-014).

## Answered

| Question | Answer | Rule |
|---|---|---|
| OQ-001 · `create_note` when the note exists | Radar captures are unique by `source` URL (the existing one is shown); chat captures are always created; a name collision gets ` (2)`, ` (3)`…; any other note fails with `note_exists` | BR-VAULT-006, BR-VAULT-017 |
| OQ-002 · Rescan interval | On open and on refresh only; no periodic background rescan | BR-VAULT-011 |
| OQ-003 · Write log retention | Rows forever; payload removed 30 days after a final state | BR-VAULT-018 |
