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

### Invoice identity across batches

**Correction (2026-12-05).** Earlier revisions of this document and of both
TECHNICAL_READMEs stated that `invoiceRef = keccak256(id)`. That named the wrong
field. `ops/src/domain/invoice.ts` carries both an internal slug `id`
(`paulista-482115`, used for the URL) and the supplier's invoice `number`
(`NF-e 000.482.115`), and only `number` is hashed into `invoiceRef`. Hashing a slug
would look up a key the chain never recorded, so every answer would be a false
negative while the result looked clean.

`create_payment_proposal` therefore takes an optional `invoiceNumber` per invoice and
searches the deployed PaymentBatch's `PaymentExecuted` logs:

- The exact ref (`ALREADY_EXECUTED_ON_CHAIN`) and a bounded set of variant forms -
  stripped, NFKC, invisible-free, upper, lower - reported as
  `VARIANT_ALREADY_EXECUTED_ON_CHAIN` with `executedVariantForm` naming which form
  matched. IDs and numbers are never merged or rewritten.
- Requires `VERTICE_PAYMENT_BATCH_FROM_BLOCK`, the PaymentBatch deployment block.
  There is deliberately no default: a `fromBlock` later than the deployment would
  miss older payments and report a history that was never searched. One value serves
  both currencies, so it must be the earlier deployment. Measured from the chain:
  ARGt `0x21bf98…3965` was created in block 522117377 (tx `0x6d00183d…ea55`, `to`
  null, `contractAddress` the batch) and BRAt `0xb66534…47ca` in block 522143920, so
  522117377 is the safe value. A wider window is safe; a later one is not.
- Each item carries `onChainHistory` (`CHECKED` / `UNCHECKED`); the proposal carries
  `CHECKED` only when every invoice was checked, else `PARTIAL` or `UNCHECKED` with
  `onChainHistoryDetail`. An `UNCHECKED` item has no cross-batch guarantee and must
  not be read as history-clean.

**Why the logs and not `executedInvoices`.** `src/PaymentBatch.sol` declares
`mapping(bytes32 => bool) public executedInvoices`, but its getter is absent from the
deployed bytecode of both configured PaymentBatch contracts (selector `0x057e0384` not
present in `eth_getCode`; an `eth_call` reverts with `execution reverted`). The repo
source is ahead of what is deployed on Arbitrum. The `PaymentExecuted` event is emitted
by the deployed code and its `invoiceRef` is indexed, so it is readable today.

**Why the events are read instead of filtered server-side.** Measured on the public
Arbitrum RPC: one value per topic position allows a 10,000,000-block range, while an
OR-array in a topic position drops the allowance to 100,000 (`narrow the block range,
or send one value per position`). With the deployment ~8.3M blocks back, filtering by
an `invoiceRef` array would cost roughly 83x more queries than reading every
`PaymentExecuted` event in one window and matching locally. The query count therefore
does not grow with the invoice count.

**Limits, stated rather than hidden.**

- Detection, never proof of non-duplication: the chain stores hashes, not texts, so
  paid numbers cannot be enumerated, only tested against candidates. Case folding is
  not invertible, so the candidate set is heuristic.
- Homoglyphs (Cyrillic `І` vs Latin `I`) are out of reach without Unicode confusables
  (UTS #39).
- An invoice whose `invoiceRef` was recorded without its preimage cannot be checked
  from text at all. The one executed ARGt payment is such a case: its ref is
  hardcoded in the fixtures, so the hashed text is not in the repo.
- The window grows with the chain. Past `MAX_LOG_QUERIES` windows, or when a window's
  response exceeds the response size limit, the result is `UNCHECKED` rather than a
  partial check presented as complete.
- Within a single proposal, `POSSIBLE_DUPLICATE_VARIANT` and
  `NON_CANONICAL_INVOICE_ID` still apply to `invoiceId` independently of any of this.

Invoice `invoiceId` and `amount` must be strings or integers. `null`, booleans,
objects, and non-ASCII digits are excluded (`MISSING_INVOICE_ID`,
`INVALID_AMOUNT`) per invoice, without failing the rest of the batch.

`create_payment_proposal` excludes an unapproved recipient as `POSSIBLE_TYPO` (with a
`typoSuggestion` field) instead of the generic `RECIPIENT_NOT_APPROVED` when it differs
from exactly one approved address by 1-2 characters — see TECHNICAL_README_EN.md for the
exact rule and its separate counterpart in the OPS frontend. It never auto-corrects.

## Configuration

```shell
export ARBITRUM_RPC_URL=https://arb1.arbitrum.io/rpc
export VERTICE_MIN_CONFIRMATIONS=12
# Earliest PaymentBatch deployment block. No default: without it, cross-batch
# invoice history is reported UNCHECKED instead of being guessed. One value
# covers both deployments, so it must be the EARLIER of the two (ARGt
# 522117377, BRAt 522143920); a later block would silently skip history.
export VERTICE_PAYMENT_BATCH_FROM_BLOCK=522117377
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
