# PostgreSQL V3 Run recovery

This host command recovers a previously started, enrolled standalone PostgreSQL
V3 Run. The first-start command and the fixed recover-postgres procedure keep
their existing scope. The recovery journal is separate from the Run Manifest.
The fixed procedure's Run stays outside this entry point so the two recovery
journals cannot authorize parallel procedures on that Run.

Use a dedicated Windows host CPython 3.10–3.12 environment with
host-requirements.txt. Use that same interpreter for lifecycle.py check-state-root
and the approved recovery invocation. The CLI checks Win32 imports before
entering the state-root ACL check. A missing or unloadable Win32 module returns
WS01_HOST_PYWIN32_UNAVAILABLE. The application virtual environment is separate.

After operational authorization, the clean-exit invocation is:

    <host-python> -B infra/test-safety/lifecycle.py recover-postgres-run --context desktop-linux --run <run-id> --container <full-container-id> --manifest-sha256 <lowercase-sha256> --recovery-id <approved-batch-id> --baseline-case <historical-case-id> --authorize-clean-recovery

The baseline must be an existing, protected READY or CLEANED V3 Case receipt
for the same Run and container, with the historical PostgreSQL identity. An
abnormal exit cannot use the clean authorization flag. The abnormal approval
lookup follows the existing fixed-scope recovery precedent, with a reviewed
binding to Run, recovery ID, Engine, container, Manifest hash, exit code and
stop timestamp. The production lookup currently has no entries. In particular,
there is no grant for exit code 255 on the WS-03 Run. A general credential Broker
grant does not authorize Run recovery.

An independent PostgreSQL Run in the local Case scope must first undergo
enroll-postgres-recovery with the same binding arguments (without the clean
authorization flag). Enrollment requires a fixed reviewed release approval,
the stopped container, the historical receipt and verified PGDATA. An absent
journal never enrolls a Run automatically. Existing, unbound files require
review. Enrollment is not itself a verified boot or permission to admit a Case.
The fixed legacy recovery and parent Run paths retain their existing scope.

The reviewed per-Run coordination binding pins a separate NTFS directory
and lock file by volume/file identity. It is independent of the original
Manifest and the recovery index. That directory holds a versioned chain of
create-only anchors. Each publication commits the control index SHA-256 to a
new numbered anchor and binds the previous anchor hash. The index binds the
journal, intent and review receipts. Missing files, holes, a bad version,
index/journal rollback against the current chain, and mixed publication
generations close admission. A file is published atomically. Between file
publications the mismatch remains closed. Do not recreate missing data to
make a Run pass. Historical private-root records require explicit review and
cannot be replaced by a new enrollment. This is file consistency protection
within the trusted Host ACL boundary. A synchronized rollback of the entire
approved storage, including every anchor, requires an external rollback
witness to detect.

The Run lock serializes recovery, Case operations and credential delivery. The
protected journal writes INTENT before DISPATCHING. INTENT can be resumed after
reverifying the same stopped container and initialized data directory.
DISPATCHING is persisted in a separate immutable intent before invoking Docker.
A process failure during dispatch leaves the batch pending even if the container
is later observed running. review-postgres-recovery takes the same binding
arguments and looks up an exact reviewed release decision. It accepts no
decision, evidence or reviewer strings supplied by the operator CLI.

- CLOSED_NOT_DISPATCHED retains the original intent and requires matching
  stopped state. Only the explicitly approved replacement Recovery ID may
  start a new batch, subject to its own dispatch authorization.
- DISPATCH_CONFIRMED binds the observed boot to reviewed evidence. The old batch
  can continue verification without another start.
- QUARANTINED_UNRESOLVED leaves dispatch and credential admission blocked.

The reviewer, approval reference, evidence SHA-256, basis and time come from
the reviewed binding for the exact Run, Engine, container, Manifest, Recovery
ID and immutable intent digest. The implementation ships with no enrollment,
review or abnormal exit approvals. No approval was issued during this change.

The stopped-container probe streams only PG_VERSION and global/pg_control
from the validated mounted PostgreSQL 16 data directory. It does not extract
files or create a helper container. It compares the on-disk system identifier
to the history before dispatch. The VERIFIED receipt additionally requires
healthy PostgreSQL and the historical system identifier and control database
OID from the authenticated control connection. The published receipt binds the
verified boot time. A blocked or failed batch keeps Case operations and
credential handoff closed. An unrecognized later boot requires review.

The Windows Broker uses its existing authenticated grant or Runtime certificate
binding before reading recovery state. For recovery-enrolled Runs it holds the
same Run lock through the response write for reserve, verifier, activate, issue,
password and grant addition. Revocation remains available. It neither revokes
existing identities automatically nor retracts already delivered passwords.
Before approving an operational recovery, account for credentials already in
use using the existing expiry or authorized revocation and drain procedures.

Host and Broker use an exclusive one-byte Windows LockFileEx lock per enrolled
Run. The Host owns the isolated directory; its protected DACL allows that
exact Host SID full control and that exact Broker SID read/traverse on the
directory and read on individual files. The private state-root ACL is
unchanged. Lock opens use an existing empty file, disallow delete sharing and
check both the path and opened handle against the reviewed identity. Closing
the process releases the physical lock. Unknown identity, malformed ACL and
lock contention refuse the operation. Broker additionally rechecks the live
Engine, container, health and verified boot time. The Broker identity needs
independently approved access to those read-only observations.

For managed handoff the Host attests under the lock and records a durable
reservation for that Case, credential and Runtime container. It drops the
physical lock to invoke the Broker and Runtime. The reservation blocks
recovery, ordinary Case work and other credential requests; only the bound
issue/password pair is admitted, plus revocation. Each Broker reply holds the
physical lock through send. The Host reacquires it after confirmed revocation
to close the reservation. A crashed Host releases its physical handle but
leaves the durable reservation closed to other work. No automatic expiry or
credential reset is used.

Both releases must have the same reviewed enrollment and coordination
bindings. The shipped coordination table is empty. Provisioning the per-Run
directory and proving effective ACL/read-only Docker access with the real
installed service token need separate approval. This change does not modify
the service, registry, grant configuration or existing ACLs.

Phase one uses only unit tests with Docker and PostgreSQL substitutes. The
Docker Desktop archive behavior on the mounted volume, actual boot and
authenticated cluster verification require disposable-Run acceptance before
operational use.
