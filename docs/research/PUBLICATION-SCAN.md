# Publication scan

Result of the security and privacy scan that was run before the repository was published.
The report lists **counts and dispositions only**; no sensitive value is repeated here.

## Scope and method

- Scope: every file of the working tree at scan time (152 files, about 165 thousand lines),
  excluding generated caches (`__pycache__/`, `.ruff_cache/`) and the local, git-ignored
  `.claude/` directory (a per-machine tool-permissions file that is never staged).
- Method: a purpose-built Python scanner (regular expressions plus exact-match checks against
  the real identifiers of the machine the data was collected on), `grep` cross-checks, and a
  manual review of every hit category. The exact identifiers were held in a private scratch
  file outside the project and were never written into the repository.
- Result: **no secrets found. No real personal identifiers found in the committed files after
  the redaction below.** Publication was not blocked.

## Counts per category

"Hits" are raw regular-expression matches; most are benign (see the disposition column).

| Category | Hits | Files | Disposition |
|---|---:|---:|---|
| **Secrets**: AWS / GitHub / Slack / `sk-` / Google keys, JWT, private-key blocks | 0 | 0 | Nothing found. |
| Secret-like assignment (`secret = value`) | 1 | 1 | Synthetic canary string in a unit test that checks the redactor. Not a credential. |
| Keywords (password, token, keychain, credential, secret) | 78 | 17 | Apple service names (for example `PasswordBreachAgent`, `*keychain*`), spec text and code identifiers. Benign. |
| Long hex strings (40+ chars) | 75 | 9 | Commit SHAs inside third-party URLs and a vendor's static launchd label suffix. Benign. |
| Long base64-like strings (48+ chars) | 99 | 14 | Filesystem paths and URL fragments. Benign. |
| `KEY=value` lines (`.env`-style) | 9 | 1 | Shell variable assignments in `collect_run.sh`. No credentials. |
| Owner user name, real name, name fragments (Latin and Cyrillic) | 0 | 0 | Already absent. |
| Owner e-mail address | 0 | 0 | Absent. The 2 generic e-mail-pattern matches are Homebrew plist file names. |
| Apple ID / iCloud references | 177 | 9 | Names of Apple system services (`*icloud*`, `*findmy*`, `*appleid*`). No account identifier. |
| Real home paths (`/Users/<name>`) | 0 | 0 | The 6 matches are synthetic test users (`testuser`, `alice`, `bob`). 36 `<HOME>` placeholders were already present. |
| Host name | 0 | 0 | No host-name context. 192 matches of a short numeric token fall inside memory-size table columns and are not identifiers. One `<LOCAL_HOST>` placeholder form was normalised (see below). |
| Machine serial number | 0 | 0 | Absent. |
| Hardware UUID | 0 | 0 | Absent. |
| Other UUIDs | 88 | 5 | **Redacted**: 87 replaced by `<UUID>`; 1 kept (an Apple-published constant GUID that is identical on every Mac). |
| IPv4 / IPv6 addresses | 0 | 0 | Absent. |
| MAC addresses | 0 | 0 | Absent. |
| Wi-Fi / network names | 0 | 0 | No SSID. The 12 matches of `wifi` / `airport` are Apple service names. |
| Device-identifier keywords (`hw.model`, serial, platform UUID) | 3 | 2 | `hw.model` appears as a product-model class (shared by many machines), kept as measurement context. |
| Internal references (local agent-dispatch or session thread IDs) | 0 | 0 | None. Matches of `t3` and `dispatch` are an installed application's name in process tables, Apple's `dispatch` library and service names. |
| Paths outside the project (`~/...`, temp directories) | 9 | 5 | Documentation of third-party tools (`~/Library/LaunchAgents`, ...); two generic uses of the word "scratchpad". No private paths. |
| URLs | 153 | 7 | Public references (GitHub, Apple, vendor sites) in research notes. |

## What was redacted

| Item | Count | Where | Replacement |
|---|---:|---|---|
| Per-device UUIDs (account GUIDs and item UUIDs in the Background Task Management dump, launchd per-session instance suffixes, dyld shared-cache identifiers) | 87 | `docs/research/baseline/raw/btm_dump_sudo.txt` (the large majority), `launchctl_print_system.txt`, `launchctl_print_gui.txt`, `footprint_all_sudo.txt`, and the matching fixture `tests/fixtures/research/baseline_print_gui_services.txt` | `<UUID>` |
| Host-name placeholder written as `<LOCAL_HOST>` | 2 | `docs/research/baseline/raw/system_metadata.txt`, `docs/research/baseline/REPORT.md` | `<HOST>` |

Everything else had already been neutralised in earlier work and was left as is: home
directories appear as `<HOME>`, the user name as `<USER>`, and the redactor's own output
convention is `[REDACTED]` (`src/mmo/redact.py`).

## Deliberately kept

- Measured numbers, process names, PIDs, timestamps and boot times: they are the data.
- Names of installed third-party software and their launchd labels and public Team IDs:
  they are part of the service inventory under study and are public in the vendors' signatures.
- Hardware model class, memory sizes, page size and OS build: needed to interpret the numbers.
- UID `501` (the default UID of the first macOS user): not identifying; the domain key
  `gui/501` is part of the data format.
- Synthetic test identities and the `TOPSECRET-...` canary in the unit tests.

## Raw files removed

None. Every raw file could be made safe by in-place redaction, so the research data set is
complete. The data section of the README states how the data was sanitised.

## Re-check

After redaction the scanner was re-run: no secrets, no real personal identifiers, and one
remaining UUID (the public constant above). The full unit-test suite passes on the redacted
tree, which confirms the fixtures still parse.
