# Intake Invariant Audit

**Base:** `main` at `0386b76` plus uncommitted intake changes. **Scope:** `intake.py`, MCP wrappers, sandbox launcher, and the proposal boundary. **Method:** abductive engineering, red-team auditing, invariant hunting, agent trust boundaries, audit-before-patch, surgical patching, boundary validation, honest degradation, secret lifecycle discipline, and git discipline.

## Threat model

An attacker can send an email or attachment to the configured INBOX, or submit document bytes and a filename through the MCP tool. They cannot edit server code, change process environment or business policy, or sign with the human wallet. The model may read attacker-authored text. The relevant boundary is untrusted content entering model context and the deterministic proposal tool.

## Invariants and outcomes

| Invariant | Established at | Consumed at | Outcome |
|---|---|---|---|
| An email cannot force unbounded fetch memory | IMAP fetch command | Parser | **Confirmed defect, fixed.** The initial code fetched the full message and checked length afterward. Fetch now requests at most 2,000,001 bytes; a response over 2,000,000 bytes is not parsed. `test_large_mail_is_not_parsed` verifies the boundary. A server that ignores the IMAP partial fetch contract remains a residual resource risk. |
| A missing UID cannot look like a successful read | IMAP fetch response | MCP response | **Confirmed defect, fixed.** The initial code returned `ok: true, messages: []`; it now returns `mail_unavailable`. `test_missing_uid_is_not_reported_as_success` covers this. |
| A mailbox credential is absent from process arguments and tool output | Launcher and MCP error wrapper | OS process list and model context | **Confirmed defect, fixed.** The initial launcher used `--setenv VERTICE_IMAP_PASSWORD <secret>` in `bwrap` arguments. It now passes a file descriptor, mounts a read-only credential file inside the sandbox, and unsets the inherited variable before invoking `bwrap`. IMAP errors are returned by type, without server-provided detail. The launcher started under a timed smoke test; no real mailbox was used. |
| Email and document claims cannot authorize a payment | Intake outputs | `create_payment_proposal` / wallet | **Code fact.** Intake returns unverified text and metadata. `create_payment_proposal` still checks policy and returns `NO_TRANSACTION_SUBMITTED`; there is no signing or submission tool in this MCP. A model with other connected write or egress tools is outside this MCP's authority boundary. |
| Invalid document bytes cannot be treated as extracted evidence | Base64, filename and format validation | Extraction output | **Tested.** Traversal-style names, invalid base64 and unsupported formats return `invalid_document`. PDF pages and input bytes are bounded. A scanned PDF yields `NO_EXTRACTABLE_TEXT`, not a successful text claim. |

## Discarded vectors

| Vector | Result |
|---|---|
| Encrypted PDF produces an unhandled parser exception | Falsified with a generated encrypted PDF; the tool returned `invalid_document`. |
| Missing IMAP configuration reveals the supplied password in tool output | Falsified with a canary password; the error response did not contain the canary. |
| IMAP read marks a message seen | The code opens INBOX with `readonly=True` and uses `BODY.PEEK[]`; the mocked connection test asserts both. A live provider has not been exercised. |

## Verification and limits

`python -m unittest test_intake.py test_mcp_server.py`: 15 tests passed. `py_compile`, `bash -n`, and `git diff --check` passed. The sandbox launcher started with a canary credential and was stopped by `timeout` after two seconds. No real IMAP server or model harness was tested. The sandbox shares the host network; destination-level egress policy remains a deployment responsibility. Uploaded documents are extracted in memory and are not persisted or shown in OPS.
