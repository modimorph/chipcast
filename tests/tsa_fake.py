"""A throwaway RFC 3161 time-stamp authority for tests (never used outside tests/).

It makes its own key and certificate chain, builds a real DER `TimeStampResp` and signs
it, so `rfc3161-client` verifies it exactly like a sigstore answer. The clock is
settable, so tests can place a stamp at any time.
"""

from __future__ import annotations

import datetime as dt
import hashlib

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from rfc3161_client import _rust

from chipcast.witness import TsaTrust, cert_fingerprint


def _len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _len(len(content)) + content


def seq(*parts: bytes) -> bytes:
    return tlv(0x30, b"".join(parts))


def set_(*parts: bytes) -> bytes:
    return tlv(0x31, b"".join(parts))


def integer(n: int) -> bytes:
    b = n.to_bytes(max(1, (n.bit_length() + 8) // 8), "big", signed=True)
    return tlv(0x02, b)


def octets(b: bytes) -> bytes:
    return tlv(0x04, b)


def oid(dotted: str) -> bytes:
    p = [int(x) for x in dotted.split(".")]
    out = bytes([40 * p[0] + p[1]])
    for n in p[2:]:
        chunk = [n & 0x7F]
        n >>= 7
        while n:
            chunk.append(0x80 | (n & 0x7F))
            n >>= 7
        out += bytes(reversed(chunk))
    return tlv(0x06, out)


OID_SHA256 = "2.16.840.1.101.3.4.2.1"
OID_SIGNED_DATA = "1.2.840.113549.1.7.2"
OID_TSTINFO = "1.2.840.113549.1.9.16.1.4"
OID_CONTENT_TYPE = "1.2.840.113549.1.9.3"
OID_MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
OID_SIGNING_CERT_V2 = "1.2.840.113549.1.9.16.2.47"
OID_ECDSA_SHA256 = "1.2.840.10045.4.3.2"
TEST_POLICY = "1.3.6.1.4.1.99999.1"


class FakeTSA:
    def __init__(self, now: dt.datetime | None = None, cn: str = "test-tsa") -> None:
        self.now = (now or dt.datetime.now(dt.UTC)).replace(microsecond=0)
        self._serial = 0
        self._root_key = ec.generate_private_key(ec.SECP256R1())
        self._leaf_key = ec.generate_private_key(ec.SECP256R1())
        valid_from = self.now - dt.timedelta(days=30)
        valid_to = self.now + dt.timedelta(days=3650)
        root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{cn}-root")])
        leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
        self.root = (
            x509.CertificateBuilder()
            .subject_name(root_name)
            .issuer_name(root_name)
            .public_key(self._root_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(valid_from)
            .not_valid_after(valid_to)
            .add_extension(
                x509.BasicConstraints(ca=True, path_length=None), critical=True
            )
            .add_extension(
                x509.KeyUsage(
                    False, False, False, False, False, True, True, False, False
                ),
                critical=True,
            )
            .sign(self._root_key, hashes.SHA256())
        )
        self.leaf = (
            x509.CertificateBuilder()
            .subject_name(leaf_name)
            .issuer_name(root_name)
            .public_key(self._leaf_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(valid_from)
            .not_valid_after(valid_to)
            .add_extension(
                x509.BasicConstraints(ca=False, path_length=None), critical=True
            )
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.TIME_STAMPING]),
                critical=True,
            )
            .sign(self._root_key, hashes.SHA256())
        )

    # -- trust: the test-only pin for this throwaway root (never put it in the ledger folder)
    def trust(self) -> TsaTrust:
        return trust_of(self)

    # -- clock
    def set_time(self, when: dt.datetime) -> None:
        self.now = when.replace(microsecond=0)

    def advance(self, seconds: float) -> None:
        self.now += dt.timedelta(seconds=int(seconds))

    # -- chain served at the "certchain" URL (leaf first, root last, like sigstore)
    def chain_pem(self) -> bytes:
        return self.leaf.public_bytes(
            serialization.Encoding.PEM
        ) + self.root.public_bytes(serialization.Encoding.PEM)

    # -- the TSA
    def respond(self, request_der: bytes, *, include_certs: bool = True) -> bytes:
        req = _rust.parse_timestamp_request(request_der)
        imprint = req.message_imprint
        self._serial += 1
        gen = self.now.strftime("%Y%m%d%H%M%SZ").encode()
        tst = seq(
            integer(1),
            oid(TEST_POLICY),
            seq(_algid(), octets(imprint.message)),
            integer(self._serial),
            tlv(0x18, gen),
            *([integer(req.nonce)] if req.nonce is not None else []),
        )
        cert_hash = hashlib.sha256(
            self.leaf.public_bytes(serialization.Encoding.DER)
        ).digest()
        attrs = [
            seq(oid(OID_CONTENT_TYPE), set_(oid(OID_TSTINFO))),
            seq(oid(OID_MESSAGE_DIGEST), set_(octets(hashlib.sha256(tst).digest()))),
            seq(
                oid(OID_SIGNING_CERT_V2),
                set_(seq(seq(seq(octets(cert_hash))))),
            ),
        ]
        attrs.sort()  # DER: SET OF is sorted by encoding
        attrs_der = set_(*attrs)  # signed over with the SET tag
        signature = self._leaf_key.sign(attrs_der, ec.ECDSA(hashes.SHA256()))
        signer = seq(
            integer(1),
            seq(self.leaf.issuer.public_bytes(), integer(self.leaf.serial_number)),
            _algid(),
            b"\xa0" + _len(len(b"".join(attrs))) + b"".join(attrs),
            seq(oid(OID_ECDSA_SHA256)),
            octets(signature),
        )
        certs = b""
        if include_certs:
            ders = [
                c.public_bytes(serialization.Encoding.DER)
                for c in (self.leaf, self.root)
            ]
            body = b"".join(sorted(ders))  # DER: SET OF is sorted by encoding
            certs = b"\xa0" + _len(len(body)) + body
        signed_data = seq(
            integer(3),
            set_(_algid()),
            seq(oid(OID_TSTINFO), b"\xa0" + _len(len(octets(tst))) + octets(tst)),
            certs,
            set_(signer),
        )
        token = seq(
            oid(OID_SIGNED_DATA), b"\xa0" + _len(len(signed_data)) + signed_data
        )
        return seq(seq(integer(0)), token)


def _algid() -> bytes:
    return seq(oid(OID_SHA256), b"\x05\x00")


def trust_of(*tsas: FakeTSA) -> TsaTrust:
    """A `TsaTrust` that pins the roots of the given throwaway TSAs (test-only)."""
    return TsaTrust(
        root_fingerprints=frozenset(cert_fingerprint(t.root) for t in tsas),
        leaf_subjects=frozenset(t.leaf.subject.rfc4514_string() for t in tsas),
    )
