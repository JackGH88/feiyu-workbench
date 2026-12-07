# Native send verification candidate

The scheduler calls this shared module through the native client. Each deployment is
gated on authorization and a harmless end-to-end verification bound to the installed
binary fingerprint. A new binary does not inherit an old verification result.

Build with `python3 packaging/macos/assistant/build.py --out <new-output-dir> --dmg`.
Install the app normally. Opening it presents an explicit authorization button; it does
not send a prompt. `open -g -n <app> --args --status` runs without a window.
`--probe` sends only the fixed harmless prompt, and only after authorization. Probe receipts
are under `~/Library/Application Support/FeiyuWorkbench/NativeSend/helper/receipts`.
Never equate `key_posted` with model execution: verify the unique probe directory and
exact reply in WorkBuddy before completing phase 1.

The future host transport uses `--submit <request-uuid>` and private owner-only request
files in the fixed NativeSend directory. No arbitrary executable, URL, output filename,
or shell command is accepted. Requests expire after 60 seconds and bind task ID, cwd and
SHA-256 prompt digest. Persistent exclusive task claims prevent a restart from resending.
A claim with no confirmed conversation is uncertain and requires reconciliation, not retry.

The module first launches WorkBuddy and waits for application readiness, then opens the
task deep link and initializes Electron accessibility. It requires the entire prompt and
a unique enabled send button in the same composer to remain matched for five seconds.
One AXPress is allowed, never Return or coordinate fallback. Matching uses all windows of
the pinned WorkBuddy process and requires one exact matching input across them, so another
foreground application does not cancel submission. Startup and control readiness
share a 30-second monotonic budget; accessibility calls are bounded and target/session/deadline
are rechecked immediately before the action. The native receipt alone does not prove receipt
by WorkBuddy: the backend must match the task directory and full instruction to a real session.

Accessibility initialization retries only `kAXErrorCannotComplete` (busy/unresponsive
target), with a bounded 200ms interval inside that same budget. Other errors fail
immediately. Receipts include each initialization stage and the attempt count.
These retries never reopen the deep link, release the persistent task claim, or
repeat AXPress. A timeout before initialization remains `accessibility_init_failed`.

Desktop integration must instantiate this same module in the main desktop application
process, using `deployment: "desktop"`. A helper permission does not validate desktop
permission. No Python Accessibility API calls or osascript key events are used here.

Public release is gated on Developer ID signing, notarization, real package authorization,
upgrade checks and both workflow acceptance tests. Ad-hoc builds are local candidates only.
