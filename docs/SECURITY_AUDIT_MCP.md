# Red team del MCP de VÉRTICE

**Fecha:** 2026-11-07  
**Base:** `main` @ `7b7bf5e`  
**Método:** Red-Team Auditing + Abductive Engineering.  
**Alcance:** `mcp_server.py` y la frontera agente → MCP → RPC → verificador.

**Addendum 2026-11-07 (Claude):** el RPC 403 que impidió probar `verify_payment` en vivo
era un bug real, no una limitación del entorno — `urllib` manda el User-Agent
`Python-urllib/3.x` por defecto y Cloudflare lo bloquea con el error 1010; confirmado
reproduciendo el mismo request con `curl` (200 OK) y con un User-Agent de navegador (200
OK). Arreglado agregando un header `User-Agent` explícito en `_rpc`. Con eso resuelto,
MCP-002, MCP-003 y MCP-004 se verificaron en vivo y se corrigieron en el mismo commit:
`verify_payment` ahora llama a `eth_chainId` y rechaza una red distinta a 42161,
calcula `observedConfirmations` vía `eth_blockNumber` y exige `REQUIRED_CONFIRMATIONS`
antes de confiar en un receipt, y selecciona el único par `(PaymentExecuted, Transfer)`
que coincide con `(runId, invoiceRef)` reclamados en vez de quedarse con el último
match del loop — cero o más de un par compatible ahora es `INSUFFICIENT_EVIDENCE`, no un
veredicto. Reverificado contra la transacción real de VÉRTICE
(`0x704fb8b5…cabfc`): `VERIFIED` con 21969+ confirmaciones observadas, y `NOT_VERIFIED`
cuando se afirma un monto incorrecto. MCP-001 (sandbox), MCP-005 (límites de entrada) y
MCP-006 (prompt injection) siguen abiertos — no se tocaron.

## Respuesta corta: ¿el agente tiene sandbox?

No por efecto de este repositorio.

`FastMCP` proporciona transporte stdio y registro de herramientas; no crea un sandbox de
sistema operativo. El proceso Python hereda el usuario, directorio, entorno, red y
permisos de archivos del proceso que lo lanza. El MCP no contiene una clave privada ni
herramientas de firma, deploy, `approve` o `payBatch`; eso limita la autoridad financiera,
pero no equivale a aislamiento.

Si existe sandbox real, debe venir del runtime de Claude, SSH, contenedor o VM y debe
verificarse allí. No está definido por `requirements.txt`, `FastMCP` ni la tabla de
herramientas.

## Threat model

### Atacante considerado

- Controla una factura, fixture JSON o texto que el LLM lee.
- Puede influir en la configuración del proceso o en el RPC usado.
- Puede enviar entradas grandes o ambiguas a las herramientas MCP.
- No tiene una clave privada dentro del MCP actual.
- No puede modificar el bytecode desplegado.

### No asumimos

- Que un RPC público autentique por sí mismo la identidad de la red.
- Que un receipt recién minado tenga finality suficiente.
- Que el contenido de una factura sea una instrucción autorizada.
- Que el host SSH proporcione sandbox, filesystem allowlist o egress controlado.

## Leyenda

- **CODE FACT:** observable directamente en el código.
- **PLAUSIBLE HYPOTHESIS:** mecanismo posible aún no inducido.
- **CONFIRMED BY INDUCTION:** predicción ejecutada y observada.
- **FALSIFIED:** la predicción no ocurrió.

## Resumen

| ID | Severidad | Nivel | Categoría | Hallazgo |
|---|---|---|---|---|
| MCP-001 | Alta fuera de un runtime aislado | CODE FACT | Boundary | El repositorio no implementa sandbox de sistema operativo. |
| MCP-002 | Media | CONFIRMED BY INDUCTION | Integridad de red | `verify_payment` no comprueba `eth_chainId`. |
| MCP-003 | Media | CONFIRMED BY INDUCTION | Finality | `verify_payment` acepta un receipt sin confirmaciones observadas. |
| MCP-004 | Media | CONFIRMED BY INDUCTION | Corrección | En batches múltiples solo conserva el último evento de cada tipo. |
| MCP-005 | Baja/Media | CODE FACT | Disponibilidad | No hay límites de tamaño para fixtures, arrays o campos. |
| MCP-006 | Media condicional | CODE FACT | Prompt injection | El contenido de facturas llega a la capa agente como datos no estructurados. |

## MCP-001 — No hay sandbox del proceso

**Observación:** `mcp_server.py` usa `FastMCP`, `urllib`, `Path` y `os`, pero no configura
seccomp, namespaces, chroot, contenedor, usuario dedicado, filesystem allowlist ni egress
policy.

**Deducción:** si el proceso se lanza con acceso a secretos u otros repositorios, una
dependencia comprometida o una futura herramienta con un bug operaría con esos permisos.

**Inducción:** no se ejecutó un escape porque el repositorio no declara un sandbox que pueda
probarse. Esto es CODE FACT sobre el repositorio, no una afirmación sobre el runtime de
Claude.

**Recomendación:** usuario dedicado, entorno mínimo, filesystem read-only salvo un
directorio explícito, sin secretos de firma y egress limitado al RPC.

## MCP-002 — La verificación no ata el resultado a la red consultada

**Observación:** `verify_payment` devuelve `chainId: 42161`, pero solo llama a
`eth_getTransactionReceipt`; no llama a `eth_chainId` ni compara la respuesta con
`CHAIN_ID`.

**Predicción:** un RPC que devuelva un receipt con logs compatibles producirá `VERIFIED`
sin demostrar que el endpoint sea Arbitrum.

**Inducción:** se reemplazó `_rpc` en memoria por un stub que devolvió un receipt compatible
y una respuesta de chain no usada. Resultado: `verdict: VERIFIED`.

**Recomendación:** llamar a `eth_chainId` dentro de `verify_payment` y devolver
`INSUFFICIENT_EVIDENCE` si no es exactamente `42161`.

## MCP-003 — Finality documentada pero no implementada

**Observación:** el MCP no consulta `eth_blockNumber`, no calcula confirmaciones y no tiene
una política mínima. Acepta cualquier receipt con `status == 1`.

**Predicción:** un receipt en el bloque `1`, sin confirmaciones, será `VERIFIED` si sus
logs coinciden.

**Inducción:** se usó el mismo stub con `blockNumber: 0x1` y sin confirmaciones.
Resultado: `verdict: VERIFIED`.

**Recomendación:** calcular `observedConfirmations`, exigir una política explícita y
devolver `INSUFFICIENT_EVIDENCE` antes del umbral.

## MCP-004 — Selección incorrecta en batches múltiples

**Observación:** el bucle sobrescribe `transfer` y `payment` cada vez que encuentra un
evento compatible.

**Predicción:** si el claim corresponde al primer pago de un batch y el segundo tiene otro
destinatario, importe o `invoiceRef`, el MCP devolverá `NOT_VERIFIED` aunque el primer par
sea correcto.

**Inducción:** un receipt sintético con dos pares produjo `NOT_VERIFIED` y devolvió los
datos del segundo par.

**Recomendación:** indexar por `(runId, invoiceRef)` y rechazar cero o múltiples pares
compatibles como `INSUFFICIENT_EVIDENCE`.

## MCP-005 — Entradas sin límites

**Observación:** `list_invoices` lee el JSON completo y `create_payment_proposal` procesa
un array sin límite de elementos ni longitud de strings.

**Nivel:** CODE FACT; no se ejecutó una prueba de agotamiento.

**Recomendación:** limitar tamaño de archivo, número de facturas y longitud de cada campo
antes de parsear o devolver datos al LLM.

## MCP-006 — Prompt injection desde facturas

**Observación:** `list_invoices` devuelve objetos JSON arbitrarios. El servidor los trata
como datos, pero la capa agente podría interpretar campos textuales como instrucciones.

**Nivel:** CODE FACT sobre el flujo de datos; PLAUSIBLE HYPOTHESIS sobre explotación,
porque depende de las herramientas conectadas al agente.

**Recomendación:** marcar campos como `UNTRUSTED_DATA`, separar estructura de narrativa y
hacer que el motor determinístico reciba solo datos normalizados. El texto nunca puede
autorizar una wallet o cambiar una allowlist.

## Vectores descartados

| Vector | Resultado | Evidencia |
|---|---|---|
| El MCP firma por sí mismo | FALSIFIED | No hay signer, wallet, clave ni herramienta de escritura. |
| Receipt ausente convertido en éxito | FALSIFIED | `None` produce `INSUFFICIENT_EVIDENCE`. |
| Receipt revertido convertido en éxito | FALSIFIED | `status != 1` produce `NOT_VERIFIED`. |
| Escape de sandbox | NO EJECUTADO | El repositorio no declara sandbox; depende del runtime externo. |

## Prioridad

1. Comprobar `eth_chainId` dentro de cada verificación.
2. Implementar finality explícita.
3. Indexar eventos por identidad y rechazar ambigüedad.
4. Añadir límites de entrada.
5. Aislar el proceso MCP en el host real.
6. Formalizar el contrato anti-prompt-injection de facturas.

## Estado honesto

- Contratos Foundry: 41 tests exitosos en la ejecución previa.
- MCP: importación y herramientas locales verificadas.
- RPC real: el endpoint público probado devolvió HTTP 403; no se afirma verificación live
  contra Arbitrum desde esa prueba.
- No se enviaron transacciones durante este red-team.

## Remediación posterior al audit

En el commit posterior al audit se implementaron:

- comprobación de `eth_chainId` en lectura de receipts y verificación;
- confirmaciones mínimas configurables mediante `VERTICE_MIN_CONFIRMATIONS`;
- selección por `(runId, invoiceRef, recipient, amount)` y rechazo de ambigüedad;
- límites de respuesta RPC, política, fixture, cantidad de facturas y longitud de campos;
- tests adversariales para chain incorrecta, finality, batches múltiples y tamaño de entrada.

Permanece fuera del código del repositorio el sandbox del sistema operativo: debe
proporcionarlo y verificarse en el host que ejecute Claude/MCP.

## Red team round 2 — sandbox launcher

### Findings and induction

| ID | Level | Result |
|---|---|---|
| SB-001 | CONFIRMED BY INDUCTION | `BWRAP_PATH=/bin/true` originally bypassed the sandbox launcher. The launcher now ignores that override and trusts only `/usr/bin/bwrap`. |
| SB-002 | CODE FACT + CONFIRMED BY INDUCTION | The original launcher mounted the entire repository. The sandbox now exposes only `mcp_server.py` and `.venv`; `.git` and `.env` were absent in the probe. |
| SB-003 | CONFIRMED BY INDUCTION | The original `/app` directory was writable inside the namespace. The launcher now applies mode `0555`; the probe reports `app_writable: false`. |
| SB-004 | CODE FACT | Nested user namespaces are now disabled/asserted disabled, and CPU/file/descriptor/core-dump limits are applied. |
| SB-005 | NOT REMEDIATED | `--share-net` remains necessary for RPC access; it is not destination-level egress restriction. |

### Reproduction evidence

The following checks were executed against the live launcher:

```text
BWRAP_PATH=/bin/true ./scripts/run_mcp_sandboxed.sh
result after fix: timeout while the real MCP remained running; /bin/true was not used

symlinked invoice outside VERTICE_INPUT_DIR
result: exit 78, refused

probe inside bwrap
uid=65534, /home empty, .git absent, .env absent, /app writable=false
```

The remaining network limitation is intentional and documented. A host firewall or RPC
proxy is required if the deployment needs destination-level egress control.

## Red team round 3 — tool input and output boundaries

**Date:** 2026-12-04. **Base:** `main` at `d86299d`. **Method:** abductive hypothesis,
in-memory induction against the live code, then a regression test per finding. Each
new test was run against the unpatched code: 14 of 15 failed there, the remaining one
(`test_integer_amount_and_id_are_still_accepted`) is a compatibility guard by design.

| ID | Severity | Level | Finding | Fix |
|---|---|---|---|---|
| R3-001 | Medium | CONFIRMED BY INDUCTION | A policy that pins `token`/`paymentBatch` (shared across currencies) made a `BRAt` proposal and `get_business_policy("BRAt")` report the ARGt token. | Pinned values must equal the requested currency's configuration, else `invalid_policy`. |
| R3-002 | Medium | CONFIRMED BY INDUCTION | `get_chain_status` returned the full `ARBITRUM_RPC_URL` to the model, including any API key in path, query or userinfo. | `rpcUrl` is scheme and host only. |
| R3-003 | Low/Medium | CONFIRMED BY INDUCTION | `invoiceId: null` became the string `"None"` and the invoice was `READY`. | Only strings and non-bool integers are fields; anything else is `MISSING_INVOICE_ID` / `INVALID_AMOUNT`. |
| R3-004 | Low/Medium | CONFIRMED BY INDUCTION | `str.isdigit()` accepted Unicode digits: `"١٠٠"` was `READY` with a non-ASCII amount echoed back; `"²"` made `int()` raise and failed the whole batch. | ASCII `[0-9]+` in proposals and `verify_payment`. |
| R3-005 | Low | CONFIRMED BY INDUCTION | A custom policy without caps failed with `KeyError` instead of using the documented defaults; caps accepted `int()`-coercible forms (`" 1_000 "`, floats). | Defaults applied; caps must be exact base-unit integers. |
| R3-006 | Low | CONFIRMED BY INDUCTION | `policy.chainId` could be any integer and was echoed in the proposal. | Must equal 42161. |
| R3-007 | Low | CONFIRMED BY INDUCTION | `ARBITRUM_RPC_URL=file://…` pointing at a JSON-RPC-shaped file was accepted as the chain. Requires control of the environment. | Only `http`/`https`. |
| R3-008 | Low | CONFIRMED BY INDUCTION | A non-object RPC body or receipt raised `AttributeError`, escaping the structured `{ok: false}` contract. | Shape check in `_rpc`; `AttributeError` handled in receipt tools. |
| R3-009 | Low/Medium | CONFIRMED BY INDUCTION | An attacker-sent mail with an unknown charset (body, or a double-encoded subject) raised `LookupError`, unhandled, so one message broke `read_mail_message` / `list_mail_messages` and `.eml` upload. | UTF-8 with replacement plus `charsetFallback: true`; raw header returned. |
| R3-010 | Low | CODE FACT | The sandbox launcher did not forward `BRAT_*` variables, so BRAt overrides were silently ignored inside the sandbox. | Added to the allowlist. |

### Not changed, recorded

- A duplicated `invoiceId` keeps the first occurrence `READY` and excludes the later
  ones; which recipient wins depends on input order. Excluding every occurrence would
  fail closed, but changes the proposal contract.
- `verify_payment` does not check that the receipt's `transactionHash` equals the
  requested one; a lying RPC is already outside what this verifier can detect alone.
- pypdf decompression inside a 2 MB, 30-page PDF is bounded by pypdf's own limits and
  the launcher's `ulimit`, not by this code. Text is truncated only after extraction.
- MCP-006 (no untrusted-data marker on `list_invoices` output) remains open.

## Round 4 — follow-ups from round 3

**Date:** 2026-12-04. Each change has a regression test; the receipt-identity and PDF
tests fail against the round 3 code.

| ID | Level | Change |
|---|---|---|
| R4-001 | CODE FACT + test | `read_payment_status` and `verify_payment` require the receipt's `transactionHash` to equal the requested hash (case-insensitive). Missing or different → `invalid_receipt` / `INSUFFICIENT_EVIDENCE`. Test fixtures now carry the field, as real receipts do. |
| R4-002 | Mitigation, MCP-006 still open | `contentTrust: UNTRUSTED_EXTERNAL_DATA` on every output carrying third-party content, plus server `instructions` stating the trust contract. A marker cannot force a model to comply; it makes the contract explicit to the client. |
| R4-003 | CODE FACT + test | All 11 tools carry `readOnlyHint: true`, `destructiveHint: false`. Hints, not enforcement. |
| R4-004 | CONFIRMED BY INDUCTION | PDF extraction read all pages before truncating. It now stops at the first page that exceeds `MAX_TEXT_CHARS`. While writing it, an off-by-one in the separator count could stop at exactly the limit and report `truncated: false` with unread text; caught and pinned by `test_pdf_text_exactly_at_limit_keeps_reading_and_reports_truncation`. Non-text stream expansion is still bounded only by pypdf (75 MB per stream) and `ulimit`. |
| R4-005 | Measured | `mcp` 2.x renamed `FastMCP` to `MCPServer`. The server imports either; `requirements.txt` is now `mcp>=1.30,<3`. The suite (38 tests) and a real stdio round trip pass on 1.30.0 and 2.3.0. The bubblewrap launcher was not exercised in that environment (`bwrap` absent); it was verified separately on 2026-12-04 at merge time, see below. |

### Duplicate invoice IDs (decided 2026-12-04)

Before: the first occurrence of a repeated `invoiceId` was `READY`, so input order
chose the recipient and amount. Now (option B): if occurrences differ in recipient or
amount, all are excluded as `CONFLICTING_DUPLICATE`; identical occurrences keep the
previous behavior (first evaluated, rest `POSSIBLE_DUPLICATE`). Three of the four
`DuplicateInvoiceTests` fail on the previous code; the identical-duplicate test passes
there by design.

### Invoice ID variants (decided 2026-12-04, option 4)

IDs are flagged, never merged: `NON_CANONICAL_INVOICE_ID` (surrounding whitespace,
`Cc`/`Cf` characters, non-NFKC form) and `POSSIBLE_DUPLICATE_VARIANT` (distinct IDs
that fold to the same case/width/whitespace/invisible-free key; every occurrence
excluded). Three of the six `InvoiceIdVariantTests` fail on the previous code; the
other three pin what must not change: real invoice formats stay canonical, leading
zeros are not folded, and homoglyphs are a documented limitation.

**Open tension (deferred):** on-chain identity is the exact-text hash, and the MCP has
no cross-batch memory, so a variant can still be paid again in a later batch. See
`docs/MCP.md`, "Known tension: invoice identity".

## Merge-time verification (2026-12-04)

Run on the merge commit, not on the branch, in the maintainer's environment
(`mcp` 1.30.0, `pypdf` 6.21.4). `bwrap` is present here at `/usr/bin/bwrap`.

| Check | Result |
|---|---|
| `test_mcp_server` + `test_intake` | 48 tests, OK |
| `scripts/run_mcp_sandboxed.sh` stdio round trip | `initialize` returns `instructions`; `tools/list` returns 11 tools, `readOnlyHint: true` on all 11; exit 0 |
| `create_payment_proposal` with a conflicting repeated `invoiceId`, through the sandbox | both occurrences `EXCLUDED` with `CONFLICTING_DUPLICATE`, `accepted: []`, `execution: NO_TRANSACTION_SUBMITTED` |

**Scope of this run:** it exercises the launcher and the tool surface on `mcp` 1.30.0
only. The `mcp` 2.3.0 measurement in R4-005 stands as recorded there (38 tests, at the
round 4 commit); it was not re-run on the 48-test suite. The `requirements.txt` floor
is also stricter than this code requires: the server imports, delivers `instructions`
and emits annotations on all 11 tools under `mcp` 1.27.1. Which release first provides
`ToolAnnotations` and `@tool(annotations=...)` was not bisected, so the floor was left
at `1.30` rather than lowered on a single data point.

## Round 5 — cross-batch invoice identity (2026-12-05)

**Base:** `main` at `87f3ba8`. **Method:** the feature was designed from the documented
premise, then every premise was checked against the deployed contracts and the live RPC
before being relied on. Three of the four findings below invalidated a premise and
changed the design; each is reproducible with the commands in the entries.

| ID | Severity | Level | Finding |
|---|---|---|---|
| R5-001 | Medium | CONFIRMED BY INDUCTION | This document and both TECHNICAL_READMEs stated `invoiceRef = keccak256(id)`. Wrong field: `ops/src/domain/invoice.ts` has both the slug `id` (`paulista-482115`) and the supplier `number` (`NF-e 000.482.115`), and only `number` is hashed. Hashing the slug would have produced only false negatives while reporting a clean history. |
| R5-002 | Medium | CODE FACT | `PaymentBatch.executedInvoices` exists in `src/PaymentBatch.sol` but its getter is absent from the deployed bytecode of both PaymentBatch contracts: selector `0x057e0384` not present in `eth_getCode`, and an `eth_call` reverts with `execution reverted`. The repo source is ahead of the deployment. The read path uses the indexed `PaymentExecuted` event instead. |
| R5-003 | Low | Measured | On the public Arbitrum RPC, one value per topic position allows a 10,000,000-block `eth_getLogs` range, but an OR-array in a topic position drops it to 100,000 (`narrow the block range, or send one value per position`). With the deployment ~8.3M blocks back, server-side ref filtering would cost ~83x the queries. Events are read per window and matched locally, so the query count does not grow with the invoice count. |
| R5-004 | Medium outside a working sandbox | CONFIRMED BY INDUCTION | Pre-existing, unrelated to this feature: the launcher binds `/etc` read-only but not `/run`, so on a systemd-resolved host `/etc/resolv.conf` (a symlink into `/run`) dangles inside the sandbox and every DNS lookup fails with `Name or service not known`. `get_chain_status`, `read_payment_status` and `verify_payment` all failed inside the sandbox despite `--share-net`. Fixed by binding the resolved target at its own path; binding over `/etc/resolv.conf` is impossible, since bwrap cannot create a mountpoint inside the read-only `/etc` bind. |

### Verification

- `keccak.py` is stdlib-only because `hashlib.sha3_256` is FIPS-202 (0x06 padding), not
  Keccak (0x01), and returns a different digest. Pinned by the four official vectors and
  by nine values generated with viem's `keccak256(stringToHex(...))` — the call the OPS
  layer uses — covering multibyte UTF-8, a zero-width space, and a multi-block input.
  The derived selector matches viem's `toFunctionSelector`.
- Deployment blocks read from the chain: ARGt `0x21bf98…3965` created in block 522117377
  (tx `0x6d00183d…ea55`, receipt `to` null, `contractAddress` the batch), BRAt
  `0xb66534…47ca` in block 522143920. `VERTICE_PAYMENT_BATCH_FROM_BLOCK` must be the
  earlier of the two.
- Live end-to-end through `scripts/run_mcp_sandboxed.sh` against Arbitrum One: the one
  executed ARGt payment is found (`0x99c5fad1…52b4`), two invoices with an
  `invoiceNumber` come back `CHECKED` and `READY`, one without comes back `UNCHECKED`,
  and the proposal reports `PARTIAL` with the reason. 74 tests pass offline.

### Not resolved, recorded

- **No live positive case.** The only executed ARGt payment's `invoiceRef` is hardcoded
  in the fixtures, so the text that was hashed is not in the repo and that invoice can
  never be history-checked from text. The exclusion paths are covered offline only.
- **Detection, not proof.** The chain stores hashes, so paid numbers cannot be
  enumerated, only tested; case folding is not invertible, so the candidate set is
  heuristic. Homoglyphs still need UTS #39.
- **A 429 was observed** on a 20-call JSON-RPC batch against the public RPC while
  scanning for the deployment block. Normal operation issues one window query, but
  `MAX_RPC_BATCH` is not a rate-limit guarantee.
- **The window grows with the chain.** Past `MAX_LOG_QUERIES` windows, or when a
  response exceeds the size limit, the result is `UNCHECKED` rather than partial.
- MCP-006 remains open, unchanged by this round.
