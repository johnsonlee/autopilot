# Independent acceptance

Before dispatch, the supervisor proposes a minimum, how to compare the result, and the
user instructions, accepted examples or industry benchmarks that support it. An operator
or independent review system checks those sources against their originals and registers
one contract per task instance and round. A new user requirement takes a new round.
The worker receives the exact registered contract in its prompt.

At closure the reviewer independently examines the current delivery in the registered
scenario, retains the original evidence and publishes its observations. The requester
can submit a quality review but cannot publish or amend the authoritative contract or
receipt. Run the authority under a separate principal. Its registration and signing
credentials must be inaccessible to the worker and supervisor. Give those processes
only the read/verify interface. An adapter running as the requesting user must never
hold the reviewer's credentials.

## Adapter interface

The CLI invokes the operator-installed executable at
`/etc/autopilot/acceptance-verifier`, with cwd `/` and a system PATH. The executable
and its parent directories must be root-owned and protected from agent writes, including
through ACLs. Its stdin is a JSON object with operation (`freeze` or `verify`), canonical
workspace state root, task ID, creation timestamp and round. The response echoes this
object in `request`. Refuse unknown identities. Freeze is idempotent and returns an
already authorized, immutable `contract`. Reuse it on retry. Verify returns the same
contract, the independently resolved `current_revision`, and the independently published
`receipt`. Fail closed on missing authority or evidence. A changed delivery requires
re-verification even between achieved round and achieved task closure.

The contract contains `minimum`, `comparison` (the observable use scenario and what
would clear the floor), `deliverable` (the authoritative subject) and `sources`. Each
source records its `kind` (user or benchmark), `reference` and `observation`. Benchmarks
also record `adoption` evidence and `comparable_because`. A professional convention
derived from benchmarking remains an inference. Capture explicit preferences as user
sources. Keep conflicting or unsubstantiated subjective expectations open.

A receipt contains the SHA-256 of the canonical contract JSON (sorted keys, UTF-8,
literal Unicode, compact separators), the `deliverable_sha256` of the reviewed delivery,
the SHA-256 `evidence_sha256` of the UTF-8 evidence text as read by the CLI, the reviewer's
`verdict`, `observed` and `exceeds_because`. Store the contract digest in `contract_sha256`.
Only return a receipt scoped to the exact request. Compare the independently acquired
current revision with the revision recorded at inspection. For PRs the subject must be
the delivered repository and merged revision. Include its canonical URL in `pr` and the merge commit OID in `merge_commit` in the receipt; the CLI compares both with GitHub. Design reviews can use independent human
judgment against the recorded benchmark. A signature or CI run on its own establishes
neither usability nor aesthetic quality.

## File deliverables

The bundled `assets/acceptance/acceptance-verifier` is a read-only adapter for a regular
file. An administrator can install it at the path above after choosing the independent
review principal. An independently operated publisher creates protected records in
`/etc/autopilot/decisions/<address>/`. Provision the records and executable as root-owned
and readable by the supervisor; deny all agent write access. The address is SHA-256 of
the UTF-8 encoding of Python's `json.dumps(identity, sort_keys=True)`, with identity
containing workspace, task, created and round. The contract file is `contract.json`
with `identity` and `contract`; set the deliverable to its absolute file path.
Publish that contract once before dispatch. Only after actual independent inspection
publish `receipt.json`. The adapter hashes the delivered file again on every verification.
For hosted systems, deployments or PRs use an adapter that resolves the live delivery from
the authoritative provider. Do not substitute the hash of a supervisor-written pointer.

The installed CLI and local SQLite/JSON files are writable by the local account in a
default installation. Treat the protected authority records as the source of verified
claims. Consumers needing resistance to a compromised local installation must verify
against the authority themselves. A local status label alone cannot supply that guarantee.
