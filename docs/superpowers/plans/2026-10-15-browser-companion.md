# Browser companion implementation plan

**Retired by the user's later MCP-only decision on 2026-10-15. Do not resume this plan. Use docs/mcp-chat.md.**

> **For agentic workers:** Use superpowers:executing-plans to implement inline.

**Goal:** Verify that an explicitly selected Claude project's browser responses can reach the existing immutable archive and daily notes.
**Architecture:** A Chromium extension observes conversation responses already fetched by the page. A native messaging host validates the locally configured project and response before storing decoded response bytes. Desktop remains the user's main interface.
**Tech Stack:** MV3 JavaScript, Python stdlib, existing RecordStore.
**Spec:** User's project preservation requirements and explicit browser companion authorization in this conversation; docs/desktop-chat.md describes the existing capture contract.

## Constraints and review focus

- No private API requests, cookies, credentials, DOM text masquerading as originals, or Desktop debugging bypass.
- Browser data must identify its own source; never mark independent backup, complete history or attachments verified.
- Reject wrong project/chat, malformed base64, oversized/truncated framing and disabled registration before writes.
- Only extension-owned, explicitly started, inactive chat tab may refresh; no background polling until opted in.
- Real response schema remains unverified; installation and live validation precede claims of compatibility.

## Task 1: Local bridge

- [ ] Write tests in tests/test_browser_companion.py for exact bytes/daily notes, revisions, scope, origin and native framing.
- [ ] Run tests red, implement obsidian_agent/browser_companion.py with BrowserHost.handle(message) and serve(config, origin, stdin, stdout).
- [ ] Share DesktopChat ingestion through class source attributes; retain existing behavior and binding isolation.
- [ ] Run bridge and existing Desktop tests green.

## Task 2: Extension and installation artifacts

- [ ] Create browser-companion/{manifest.json,capture.js,relay.js,worker.js,popup.html,popup.js}.
- [ ] Add node:test cases for capture/filter/byte preservation and worker refresh boundaries.
- [ ] Create a setup generator producing a native host launcher/config/manifest for an explicit extension ID. No installation as a generation side effect.
- [ ] Document exact permissions, trial scope, activation and remaining new-chat discovery/restore work.

## Task 3: Verification

- [ ] Run full Python and JS suites and review changes with fresh reviewer.
- [ ] Prepare synthetic isolated probe configuration, update work status and request extension installation confirmation with artifact links.

## Execution ledger

Ruling: Continue in the current user-approved dirty workspace; moving to a fresh checkout would omit the uncommitted archive system this feature depends on. No staging or commits of unrelated changes.
Ruling: Do not add speculative new-chat crawling before a real response validates the strict project schema. This first installed trial supports observed conversations and optional inactive-tab refresh only.

Task 1 complete: 8 native bridge/setup tests pass, existing Desktop behavior preserved. Wrong scope/origin/frame and exact raw/daily-note contracts covered.
Task 2 complete: extension and isolated trial installation files prepared; no registry changes or extension installation performed. Real Windows launcher status framing passed.
Task 3 verification complete: Python 170, JavaScript 7, diff check pass. Fresh reviewer found pause ordering and asynchronous scope initialization races; both reproduced in failing tests and fixed, final focused review clear. Session-only collector prevents stale tab IDs across browser restarts. Installation confirmation pending; actual service compatibility not claimed.

Installation update: User explicitly approved install/trial. Native host registered and exact current-user registry value verified. Browser URL policy denied chrome://extensions; did not attempt alternate surfaces or indirect installation. Asked user to load the prepared unpacked extension. Awaiting that setup action before live trial.
