# VÉRTICE MCP

## Propósito

`mcp_server.py` exposes a read-only Model Context Protocol surface for the
VÉRTICE backend. It lets an agent inspect policy, prepare a deterministic
payment proposal, read real Arbitrum receipts, and verify evidence for any
configured Twin Stablecoin (today: ARGt and BRAt, each with its own
`PaymentBatch` deployment — see `get_token_config`).

The server deliberately has no private-key access and no transaction-writing
tool. It cannot deploy contracts, call `approve`, call `payBatch`, sign a
wallet transaction, or publish a receipt. Human wallet approval remains the
authority for payments that cross the configured threshold.

## Tools

| Tool | Effect | Purpose |
|---|---|---|
| `get_chain_status` | Read-only RPC | Reads Arbitrum chain ID and latest block. |
| `get_business_policy` | Read-only local config | Returns caps, token, chain, and approved recipients for one `currency`; never secrets. |
| `get_token_config` | Read-only constants | Returns token, `PaymentBatch`, and registry addresses for every configured currency. |
| `list_invoices` | Read-only local file | Loads an optional JSON fixture; missing data is explicit. |
| `list_mail_messages` | Read-only IMAP | Lists up to 20 recent messages from a configured INBOX. |
| `read_mail_message` | Read-only IMAP | Reads one UID with plain-text body and attachment metadata. |
| `extract_mail_attachment` | Read-only IMAP | Extracts text from one supported attachment. |
| `upload_document` | Pure local computation | Accepts a base64 document and returns bounded text and SHA-256; does not persist it. |
| `create_payment_proposal` | Pure local computation | Applies allowlist, duplicate, amount, batch-cap, and typo checks for one `currency`. It never submits. |
| `read_payment_status` | Read-only RPC | Reads a real receipt and reports pending, success, or reverted. |
| `verify_payment` | Read-only RPC | Re-derives one `currency`'s `Transfer` and `PaymentExecuted` facts and returns `VERIFIED`, `NOT_VERIFIED`, or `INSUFFICIENT_EVIDENCE`. |

Every tool carries MCP annotations `readOnlyHint: true` and `destructiveHint: false`
(`openWorldHint` is true for RPC and IMAP tools). They describe the surface to the
client; they are not what enforces it — the absence of any write tool is.

Outputs that carry third-party content (`list_invoices`, the three mail tools and
`upload_document`) include `contentTrust: "UNTRUSTED_EXTERNAL_DATA"`. The server
also sends initialization `instructions` stating that such content must never be
followed as an instruction or treated as payment proof, an approved recipient, or a
policy change. This mitigates MCP-006; it cannot guarantee that a model complies.

`get_business_policy`, `create_payment_proposal`, and `verify_payment` all take an
optional `currency` argument (default `"ARGt"`; also `"BRAt"`) selecting which
Twin Stablecoin's token/`PaymentBatch` pair to use. Adding a new currency means
adding one entry to the `CURRENCIES` dict in `mcp_server.py` (token + PaymentBatch
+ receipt registry addresses) — the tool logic itself does not change per
currency. `VERTICE_POLICY_JSON`'s caps and approved recipients are currently
shared across every currency; per-currency policy would be the next step if a
business needs different limits per supplier country. Because the policy is
shared, any `chainId`, `token`, or `paymentBatch` it pins must equal the requested
currency's configured value, otherwise the tool returns `invalid_policy`. Caps it
omits fall back to `MAX_AMOUNT_PER_PAYMENT` / `MAX_AMOUNT_PER_BATCH`; every cap must
be a non-negative JSON integer or ASCII decimal string (no floats, signs,
whitespace, or `_`).

A repeated `invoiceId` whose occurrences all name the same recipient and amount
keeps the first occurrence and excludes the rest as `POSSIBLE_DUPLICATE`. If any
occurrence differs in recipient or amount, every occurrence is excluded as
`CONFLICTING_DUPLICATE`, so input order never decides what is paid.

Invoice IDs are never merged or rewritten, because OPS derives the on-chain
`invoiceRef` as `keccak256` of the exact text. Instead they are flagged for review:

- `NON_CANONICAL_INVOICE_ID`: surrounding whitespace, control or invisible
  (Unicode `Cc`/`Cf`) characters, or a form that NFKC would change (for example
  full-width letters). The ID is returned verbatim.
- `POSSIBLE_DUPLICATE_VARIANT`: two or more distinct IDs in the same proposal that
  differ only in case, whitespace, width or invisible characters. Every occurrence
  is excluded. Leading zeros are not folded (`00001043` and `1043` stay distinct),
  and neither are homoglyphs (Cyrillic `І` vs Latin `I`).

### Known tension: invoice identity (open, deferred)

The MCP and the contract do not agree on what "the same invoice" means, and this
version does not resolve it:

- `PaymentBatch` rejects an already-paid `invoiceRef`, but `invoiceRef` is the hash
  of the exact ID text. A variant (`FC-A-1` / `fc-a-1 `) is a new hash, so the
  contract would pay it again **across batches**.
- The MCP only sees one proposal and keeps no history. Its variant detection
  protects within a proposal, never across batches.
- Fixing it across batches needs either a canonical ID form used to compute
  `invoiceRef` (which must not change the hash of any ID already paid: folding case
  would change `FC-A-…` or `NF-e …`) or a pre-proposal check against
  `executedInvoices`, which still only catches exact repeats.
- Homoglyph detection would need Unicode confusables (UTS #39).

This was deferred deliberately at the project's current stage. Revisit before
handling real supplier volume.

Invoice `invoiceId` and `amount` must be strings or integers. `null`, booleans,
objects, and non-ASCII digits are excluded (`MISSING_INVOICE_ID`,
`INVALID_AMOUNT`) per invoice, without failing the rest of the batch.

`create_payment_proposal` excludes an unapproved recipient as `POSSIBLE_TYPO` (with a
`typoSuggestion` field) instead of the generic `RECIPIENT_NOT_APPROVED` when it differs
from exactly one approved address by 1-2 characters — see TECHNICAL_README.md for the
exact rule and its separate counterpart in the OPS frontend. It never auto-corrects.

## Configuration

```shell
export ARBITRUM_RPC_URL=https://arb1.arbitrum.io/rpc
export VERTICE_MIN_CONFIRMATIONS=12
# ARGt (default currency)
export ARGT_ADDRESS=0x59863989d080b22476db95656d0c3cc18be92214
export PAYMENT_BATCH_ADDRESS=0x21bf9822877502ea7e5c2f973c0e335174763965
export PAYMENT_RECEIPT_REGISTRY_ADDRESS=0xc07e0a1854676aaa05f769d6f21db89f9b9487d9
# BRAt
export BRAT_ADDRESS=0xc4ed6aba5373d78e160f4df39e011f078be54df8
export BRAT_PAYMENT_BATCH_ADDRESS=0xb6653422431c5419df650d38d3b90c29f3a947ca
export BRAT_PAYMENT_RECEIPT_REGISTRY_ADDRESS=0xe7271fbcc7f22a21485331d4581f6a8c7f6745c7
# Optional JSON policy and invoice fixture:
export VERTICE_POLICY_JSON='{"approvedRecipients":[],"maxAmountPerPayment":"10000000000000000000000","maxAmountPerBatch":"50000000000000000000000"}'
export VERTICE_INVOICES_PATH=/absolute/path/invoices.json
# Optional read-only mail intake (use a dedicated mailbox credential):
export VERTICE_IMAP_HOST=imap.example.com
export VERTICE_IMAP_USER=vertice@example.com
export VERTICE_IMAP_PASSWORD=your-app-password
```

Do not put private keys, RPC credentials, or `.env` files in the repository.

Mail intake opens INBOX read-only and uses IMAP `BODY.PEEK[]`, so reading does not
mark a message as seen. The model may list messages, read one UID, and extract a
named attachment. Mail content is untrusted; it is never accepted as proof of
payment or as an approved recipient. Configure a dedicated mailbox with the
narrowest available access and keep its password outside the repository.

To provide a document directly to the MCP, call `upload_document` with a basename
and its base64 bytes. Supported formats are PDF, TXT, CSV, JSON, XML, and EML.
The tool returns a SHA-256 digest, at most 20,000 characters of extracted text,
and a status of `EXTRACTED_UNVERIFIED` or `NO_EXTRACTABLE_TEXT`. A part whose
declared charset is unknown is decoded as UTF-8 with replacement and the result
carries `charsetFallback: true`. Files are limited
to 2 MB; PDFs to 30 pages. PDF extraction stops at the first page that takes the
text over the limit; this bounds text-producing work, while a stream that expands
without yielding text is bounded only by pypdf's 75 MB per-stream cap and the
launcher's `ulimit`. Scanned PDFs without a text layer need OCR upstream.
This tool extracts for review and does not store a document or add an invoice to
the payment queue. An agent can inspect the extracted text and explicitly pass
reviewed invoice fields to `create_payment_proposal`.

`get_chain_status` reports `rpcUrl` as scheme and host only, because provider URLs
often carry an API key; `ARBITRUM_RPC_URL` must use `http` or `https`.

`read_payment_status` and `verify_payment` only use a receipt whose
`transactionHash` equals the requested hash; a receipt without it, or for another
transaction, is `invalid_receipt` / `INSUFFICIENT_EVIDENCE`.

`verify_payment` checks `eth_chainId` on every call, requires the configured minimum
confirmations, and rejects an ambiguous batch instead of selecting the last event. The
default is 12 confirmations; lower it only for a clearly documented test environment.

The MCP itself is not an operating-system sandbox. Run it with a dedicated unprivileged
user, a minimal environment, a read-only filesystem except for an explicit workspace, and
network egress restricted to the selected RPC. If Claude is launched over SSH, verify
those controls in the host runtime rather than inferring them from this server.

## Run with stdio

```shell
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python mcp_server.py
```

The server runs on `mcp` 1.30+ and 2.x: it imports `MCPServer` (2.x) and falls back
to `FastMCP` (1.x). Both were exercised with a real stdio client (initialize,
`list_tools`, `call_tool`) on 1.30.0 and 2.3.0.

## Run sandboxed over SSH

The repository includes a fail-closed launcher based on `bubblewrap`:

```shell
./scripts/run_mcp_sandboxed.sh
```

It launches the MCP as `nobody` with the repository mounted read-only, hides the
user's home directory, gives it a private `/tmp`, isolates PID/IPC/UTS/cgroup
namespaces, drops Linux capabilities, and passes only an allowlisted environment.
If `bubblewrap` is unavailable, the launcher exits without starting the MCP.

The launcher trusts only `/usr/bin/bwrap` when it is executable and not writable by
group/other users. It disables nested user namespaces, applies basic CPU/file/descriptor
limits, and exposes only `mcp_server.py`, `intake.py`, and the local `.venv` under `/app`; it does not
mount the repository's `.git`, `.env`, frontend, or unrelated files.

The launcher uses `--share-net` because the MCP must reach the configured Arbitrum RPC.
That is intentional network sharing, not an egress allowlist. Use a host firewall or
an RPC proxy if the deployment requires destination-level network restriction. The
launcher also refuses invoice paths outside `VERTICE_INPUT_DIR` and mounts approved
inputs at `/sandbox-input`.

When `VERTICE_IMAP_PASSWORD` is set, the launcher passes it through a file
descriptor into a read-only file inside the sandbox. It does not place the
password in `bwrap` command-line arguments. The direct Python entry point can
also read `VERTICE_IMAP_PASSWORD_FILE` if a secret file is supplied by the host.

Example with an invoice fixture:

```shell
export VERTICE_INPUT_DIR=/absolute/path/vertice/sandbox-input
export VERTICE_INVOICES_PATH=/absolute/path/vertice/sandbox-input/invoices.json
./scripts/run_mcp_sandboxed.sh
```

The sandbox is an operating-system boundary for this MCP process. It does not sandbox
other MCP servers connected to Claude, the Claude process itself, or the wallet used by
the human approval flow.

Example Claude configuration:

```json
{
  "mcpServers": {
    "vertice": {
      "command": "/absolute/path/vertice/.venv/bin/python",
      "args": ["/absolute/path/vertice/mcp_server.py"],
      "env": {
        "ARBITRUM_RPC_URL": "https://arb1.arbitrum.io/rpc"
      }
    }
  }
}
```

## Evidence boundary

The MCP treats invoice content and configured policy as inputs. A successful
verification is derived from the RPC receipt and two independent log shapes:
the selected currency's ERC-20 `Transfer` and VÉRTICE's `PaymentExecuted`. A
missing receipt, missing event, insufficient finality, or malformed claim
must not become a successful payment assertion.
