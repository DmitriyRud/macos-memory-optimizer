# Security policy

## Reporting a vulnerability

Please report vulnerabilities **privately** through GitHub private vulnerability reporting:
open the **Security** tab of this repository and choose **Report a vulnerability**. Do not
open a public issue or pull request for a suspected vulnerability.

Include what you observed, how to reproduce it (macOS version and build, the `mmo` command and
its output with identifiers redacted) and the impact you expect. This is a volunteer project:
reports are handled on a best-effort basis, and you will get an acknowledgement and an update
once the report has been assessed.

## Supported versions

| Version | Supported |
|---|---|
| 0.2.0 (unreleased, `main`) | Yes |
| 0.1.x (read-only MVP) | Yes |
| anything older | No |

Only the latest release line receives fixes.

## Safety stance

`mmo` reads by default and changes one thing only, on request:

- The only change is `launchctl disable` or `launchctl enable` for a third-party background job of
  the current user session. It needs a preview, `--yes`, the token of that preview and a journal for
  every run; anything else is refused with exit code 4. 0.1.x has no apply path at all.
  `--sudo-read` is always refused.
- It does not use `sudo` and never asks for, reads or stores passwords.
- External programs start only through two closed allowlists, `mmo.runner.check_argv` for reading
  and `mmo.runner.check_change_argv` for the change above, without a shell. Process arguments are
  never collected.
- Output is redacted: home directories become `<HOME>` and the user name `[REDACTED]`. No
  report files are written by default.
- Data from the system (labels, paths, plists, tool output) is treated as untrusted input and
  is never executed as a command.

## What counts as a vulnerability

Examples of reportable issues:

- any way to make `mmo` modify system state without the confirmation described above, touch a job
  that was not in the confirmed preview, run a command outside the allowlist, or escalate
  privileges;
- command or argument injection through service labels, paths or tool output;
- output that leaks a user name, home path or other identifier that the redactor is meant to
  remove;
- a crash or hang on crafted input that makes a safety decision (`ALLOW`) unreliable;
- a bypass of the preview, token, protection or journal of `plan` and `rollback`.

Not vulnerabilities: the documented limitations in the README (for example,
M1 tolerance: 100–700 pages for 25G342, 25G429 and 25G450 (owner decision); one or two out-of-range
points are a warning; three or more reject the window) and conclusions drawn from measurements taken on
a single machine.

## Disclosure

After a fix is available the issue is described in the changelog. Reporters are credited if
they wish.
