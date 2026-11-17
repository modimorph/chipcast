"""External witnesses for the freeze and settle steps (v3 sections 4.1, 4.3, 4.5 S4).

All network and subprocess traffic goes through ONE interface, `NetIO`. Production uses
`RealNet`. Tests pass a fake that serves a local throwaway TSA and a fake provider.

What a stamp proves (R13): only that the stamped bytes existed by the token's time.
Only a hash leaves the machine.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from rfc3161_client import (
    HashAlgorithm,
    PKIStatus,
    TimestampRequestBuilder,
    VerificationError,
    VerifierBuilder,
    decode_timestamp_response,
)

SIGSTORE_TSA_URL = "https://timestamp.sigstore.dev/api/v1/timestamp"
SIGSTORE_CHAIN_URL = "https://timestamp.sigstore.dev/api/v1/timestamp/certchain"
TSA_CHAIN_DIR = "ledger/witness/tsa-chain"
# Archived chains are named `*.crt`: the pre-commit hook `forbid-secret-files` refuses `*.pem`.
TSA_CHAIN_GLOB = "*.crt"


class WitnessError(Exception):
    """A witness could not be obtained or did not verify."""


@dataclass(frozen=True)
class TsaTrust:
    """The trust anchor for RFC 3161 tokens: pinned in code, never read from the ledger.

    `root_fingerprints`: SHA-256 (lowercase hex) of the DER of each accepted root cert.
    `leaf_subjects`: the accepted RFC 4514 subjects of the signing (leaf) certificate.
    The set is append-only (review N3): when the TSA rotates its leaf to a new subject,
    add the new subject and keep every old one, so tokens stamped earlier keep verifying.
    A bare string is accepted and means a one-element set.
    A chain is accepted only if one of its self-signed certs is pinned. The ledger branch
    is written by the author of the prediction, so nothing in it can add a root.
    """

    root_fingerprints: frozenset[str]
    leaf_subjects: frozenset[str]

    def __post_init__(self) -> None:
        subjects = self.leaf_subjects
        if isinstance(subjects, str):
            object.__setattr__(self, "leaf_subjects", frozenset({subjects}))
        elif not isinstance(subjects, frozenset):
            object.__setattr__(self, "leaf_subjects", frozenset(subjects))
        if not self.leaf_subjects:
            raise ValueError("TsaTrust needs at least one leaf subject")


# The sigstore public-good TSA (https://timestamp.sigstore.dev). Read live on 17 Nov 2026
# from the `certchain` endpoint: leaf `CN=sigstore-tsa,O=sigstore.dev`, root
# `CN=sigstore-tsa-selfsigned,O=sigstore.dev`, both valid 2025-04-08 to 2035-04-06.
# Changing a pin is a code change on `main`, so it goes through a reviewed PR.
SIGSTORE_TRUST = TsaTrust(
    root_fingerprints=frozenset(
        {"2aca8fea5d3ce48b01cc77076293c280e6c23ffe44034757ee7833ca9f45d633"}
    ),
    # Append-only: never remove a subject (tokens stamped under it must keep verifying).
    leaf_subjects=frozenset({"CN=sigstore-tsa,O=sigstore.dev"}),
)


def cert_fingerprint(cert: x509.Certificate) -> str:
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


@dataclass(frozen=True)
class CmdResult:
    returncode: int
    stdout: str
    stderr: str


class NetIO(Protocol):
    """The single network interface. Nothing else in chipcast opens a socket."""

    def http_post(self, url: str, data: bytes, content_type: str) -> bytes: ...

    def http_get(self, url: str) -> bytes: ...

    def run(self, argv: list[str], cwd: Path | None = None) -> CmdResult:
        """Run an external program that may use the network (`ots`, `modal`)."""
        ...


class RealNet:
    def __init__(self, timeout_s: float = 30.0) -> None:
        self.timeout_s = timeout_s

    def http_post(self, url: str, data: bytes, content_type: str) -> bytes:
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Content-Type": content_type, "User-Agent": "chipcast"},
        )
        return self._open(req)

    def http_get(self, url: str) -> bytes:
        return self._open(
            urllib.request.Request(url, headers={"User-Agent": "chipcast"})
        )

    def _open(self, req: urllib.request.Request) -> bytes:
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise WitnessError(f"network error for {req.full_url}: {e}") from e

    def run(self, argv: list[str], cwd: Path | None = None) -> CmdResult:
        try:
            p = subprocess.run(
                argv, check=False, capture_output=True, text=True, cwd=cwd, timeout=300
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise WitnessError(f"could not run {argv[0]}: {e}") from e
        return CmdResult(p.returncode, p.stdout, p.stderr)


# ---------------------------------------------------------------- RFC 3161


def tsa_stamp(
    net: NetIO,
    path: Path,
    out: Path | None = None,
    url: str = SIGSTORE_TSA_URL,
) -> Path:
    """Send sha256(file) to the TSA (certReq=true) and save the token as `<path>.tsr`.

    The default output name replaces the last suffix (`x.json` -> `x.tsr`).
    The answer is checked for status, message imprint and nonce here. Chain
    verification needs the archived chain and happens in `tsa_verify`.
    """
    data = path.read_bytes()
    if not data:
        raise WitnessError(f"{path} is empty")
    req = (
        TimestampRequestBuilder()
        .data(data)
        .hash_algorithm(HashAlgorithm.SHA256)
        .nonce(nonce=True)
        .cert_request(cert_request=True)
        .build()
    )
    raw = net.http_post(url, req.as_bytes(), "application/timestamp-query")
    try:
        resp = decode_timestamp_response(raw)
    except Exception as e:  # the rust parser raises plain ValueError
        raise WitnessError(
            f"TSA answer for {path.name} is not a TimeStampResp: {e}"
        ) from e
    if PKIStatus(resp.status) != PKIStatus.GRANTED:
        raise WitnessError(f"TSA status is {PKIStatus(resp.status).name}, not GRANTED")
    if resp.tst_info.message_imprint.message != hashlib.sha256(data).digest():
        raise WitnessError("TSA token covers a different hash")
    if resp.tst_info.nonce != req.nonce:
        raise WitnessError("TSA token nonce does not match the request")
    target = out or path.with_suffix(".tsr")
    target.write_bytes(raw)
    return target


def _split_chain(
    chain_pem: bytes,
) -> tuple[list[x509.Certificate], list[x509.Certificate], x509.Certificate | None]:
    certs = x509.load_pem_x509_certificates(chain_pem)
    roots, inters, leaf = [], [], None
    for c in certs:
        if c.issuer == c.subject:
            roots.append(c)
            continue
        try:
            is_ca = c.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
        except x509.ExtensionNotFound:
            is_ca = False
        if is_ca:
            inters.append(c)
        elif leaf is None:
            leaf = c
        else:
            raise WitnessError("chain has more than one leaf certificate")
    return roots, inters, leaf


def tsa_verify(
    path: Path,
    tsr: Path,
    chain_pem: bytes,
    *,
    trust: TsaTrust = SIGSTORE_TRUST,
) -> dt.datetime:
    """Verify the token over the file against a CA chain. Returns genTime (UTC) or raises.

    The chain must contain a self-signed root whose fingerprint is pinned in `trust`.
    Only pinned roots become trust anchors; any other self-signed cert in the chain is
    ignored. The leaf subject must be one of `trust.leaf_subjects`. `trust` is a test-only
    parameter: production code never passes it.
    """
    try:
        roots, inters, leaf = _split_chain(chain_pem)
        pinned = [r for r in roots if cert_fingerprint(r) in trust.root_fingerprints]
        if not pinned:
            raise WitnessError(
                "chain has no pinned root (fingerprints seen: "
                + ", ".join(cert_fingerprint(r)[:16] for r in roots)
                + ")"
            )
        resp = decode_timestamp_response(tsr.read_bytes())
        message = path.read_bytes()
        last: VerificationError | None = None
        for subject in sorted(trust.leaf_subjects):
            builder = VerifierBuilder().common_name(subject)
            for r in pinned:
                builder = builder.add_root_certificate(r)
            for i in inters:
                builder = builder.add_intermediate_certificate(i)
            if leaf is not None:
                builder = builder.tsa_certificate(leaf)
            try:
                builder.build().verify_message(resp, message)
                break
            except VerificationError as e:  # wrong subject: try the next pinned one
                last = e
        else:
            raise last or WitnessError("no leaf subject is pinned")
    except WitnessError:
        raise
    except Exception as e:  # VerificationError, ValueError from the rust parser
        raise WitnessError(
            f"TSA token {tsr.name} does not verify for {path.name}: {e}"
        ) from e
    gen = resp.tst_info.gen_time
    return gen if gen.tzinfo else gen.replace(tzinfo=dt.UTC)


def verify_with_archive(
    path: Path,
    tsr: Path,
    chain_dir: Path,
    *,
    trust: TsaTrust = SIGSTORE_TRUST,
) -> dt.datetime:
    """Try every archived chain (chains change over time). First one that verifies wins.

    The archive is only a source of intermediate and leaf certs. A chain whose root is
    not pinned in `trust` never verifies, whatever the archive holds.
    """
    pems = sorted(chain_dir.glob(TSA_CHAIN_GLOB)) if chain_dir.is_dir() else []
    if not pems:
        raise WitnessError(f"no archived TSA chain in {chain_dir}")
    last: WitnessError | None = None
    for pem in pems:
        try:
            return tsa_verify(path, tsr, pem.read_bytes(), trust=trust)
        except WitnessError as e:
            last = e
    raise WitnessError(f"no archived chain verifies {tsr.name}: {last}")


def archive_chain(
    net: NetIO,
    chain_dir: Path,
    today: dt.date | None = None,
    *,
    trust: TsaTrust = SIGSTORE_TRUST,
) -> tuple[Path, bool, bytes]:
    """Fetch the TSA chain and archive it once per chain change.

    Refuses a chain whose root is not pinned in `trust` (trust on first use is not enough).
    Returns (file, newly_written, chain_bytes).
    """
    pem = net.http_get(SIGSTORE_CHAIN_URL)
    if not pem.strip():
        raise WitnessError("TSA chain answer is empty")
    try:
        certs = x509.load_pem_x509_certificates(pem)
    except ValueError as e:
        raise WitnessError(f"TSA chain is not PEM: {e}") from e
    if not any(
        c.issuer == c.subject and cert_fingerprint(c) in trust.root_fingerprints
        for c in certs
    ):
        raise WitnessError("fetched TSA chain has no pinned root; not archived")
    chain_dir.mkdir(parents=True, exist_ok=True)
    for existing in sorted(chain_dir.glob(TSA_CHAIN_GLOB)):
        if existing.read_bytes() == pem:
            return existing, False, pem
    day = (today or dt.datetime.now(dt.UTC).date()).strftime("%Y%m%d")
    target = chain_dir / f"sigstore-{day}.crt"
    if target.exists():
        target = chain_dir / f"sigstore-{day}-{hashlib.sha256(pem).hexdigest()[:8]}.crt"
    target.write_bytes(pem)
    return target, True, pem


# ---------------------------------------------------------------- OpenTimestamps (external CLI)


def ots_stamp(net: NetIO, path: Path, out: Path | None = None) -> Path:
    """`ots stamp <path>` writes `<path>.ots`; it is renamed to `out` when given."""
    r = net.run(["ots", "stamp", str(path)])
    produced = path.with_name(path.name + ".ots")
    if r.returncode != 0 or not produced.exists():
        raise WitnessError(
            f"ots stamp failed (rc={r.returncode}): {r.stderr.strip()[:300]}"
        )
    if out is not None and out != produced:
        produced.replace(out)
        return out
    return produced


def ots_upgrade(net: NetIO, ots_path: Path) -> bool:
    """`ots upgrade`. True when the proof is complete, False while it is still pending."""
    r = net.run(["ots", "upgrade", str(ots_path)])
    bak = ots_path.with_name(ots_path.name + ".bak")
    if bak.exists():
        bak.unlink()
    text = (r.stdout + r.stderr).lower()
    if r.returncode != 0 and "pending" not in text:
        raise WitnessError(
            f"ots upgrade failed (rc={r.returncode}): {r.stderr.strip()[:300]}"
        )
    return r.returncode == 0 and "pending" not in text


# ---------------------------------------------------------------- provider job time


@dataclass(frozen=True)
class ProviderRecord:
    start: dt.datetime  # UTC
    raw: str  # the provider's answer, stored unchanged under witness/provider/


class ProviderTimeUnavailable(WitnessError):
    """No provider-side time exists (R16). The caller must use order_witness=self."""


# Modal field names, read on 17 Nov 2026 from the source of `modal` client 1.6.2
# (`modal/cli/app.py` `list_`, `modal/cli/utils.py` `_col_name_to_json_key`): with `--json` the
# keys are `app_id`, `description`, `state`, `tasks`, `created_at`, `stopped_at` (snake_case of
# the table headers). `created_at` is the server's `AppStats.created_at` rendered as
# `YYYY-MM-DD HH:MM:SS+HH:MM` (seconds, with the zone offset of the machine that ran the CLI).
# `description` is the name given to `modal.App(name)`. `modal app list` shows apps that are
# "running, deployed or recently stopped"; how long a stopped app stays listed is not
# documented (R16), so `settle` fetches and stamps the record right after the run.
# The older spellings stay accepted. No real app existed on 17 Nov 2026, so the JSON of a
# real answer was not seen (`modal app list --json` printed `[]`).
_MODAL_ID_KEYS = ("App ID", "app_id", "id")
_MODAL_TIME_KEYS = ("Created at", "created_at", "createdAt")
_MODAL_NAME_KEYS = ("Description", "description", "name")
APP_NAME_PREFIX = "chipcast-"
MODAL_LIST_ARGV = ["modal", "app", "list", "--json"]


def parse_provider_start(provider: str, job_id: str, raw: str) -> dt.datetime:
    """Read the creation time of `job_id` from a stored raw provider answer."""
    if provider == "modal":
        try:
            apps = json.loads(raw)
        except ValueError as e:
            raise ProviderTimeUnavailable(f"modal answer is not JSON: {e}") from e
        for app in apps if isinstance(apps, list) else []:
            if not isinstance(app, dict):
                continue
            if any(app.get(k) == job_id for k in _MODAL_ID_KEYS):
                for k in _MODAL_TIME_KEYS:
                    if app.get(k):
                        return _parse_aware_utc(str(app[k]))
                raise ProviderTimeUnavailable(
                    f"modal app {job_id} has no creation time field"
                )
        raise ProviderTimeUnavailable(f"modal app {job_id} not in the answer")
    raise ProviderTimeUnavailable(f"no provider-time reader for {provider!r}")


def app_name_for_manifest(manifest_sha256: str) -> str:
    """The Modal app name a runner must use: `chipcast-<first 16 hex of the manifest sha256>`."""
    return f"{APP_NAME_PREFIX}{manifest_sha256[:16]}"


def parse_provider_app_name(provider: str, job_id: str, raw: str) -> str | None:
    """The app name (Modal `description`) of `job_id` in a stored raw answer, or None."""
    if provider != "modal":
        return None
    try:
        apps = json.loads(raw)
    except ValueError:
        return None
    for app in apps if isinstance(apps, list) else []:
        if isinstance(app, dict) and any(app.get(k) == job_id for k in _MODAL_ID_KEYS):
            for k in _MODAL_NAME_KEYS:
                if app.get(k):
                    return str(app[k])
    return None


def _parse_aware_utc(text: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(text.strip())
    if t.tzinfo is None:
        # A time with no zone cannot be placed against a UTC stamp. Never guess.
        raise ProviderTimeUnavailable(f"provider time {text!r} has no time zone")
    return t.astimezone(dt.UTC)


def provider_start(net: NetIO, provider: str, job_id: str) -> ProviderRecord:
    if provider != "modal":
        raise ProviderTimeUnavailable(f"no provider-time reader for {provider!r}")
    r = net.run(MODAL_LIST_ARGV)
    if r.returncode != 0:
        raise ProviderTimeUnavailable(f"modal app list failed (rc={r.returncode})")
    return ProviderRecord(parse_provider_start(provider, job_id, r.stdout), r.stdout)
