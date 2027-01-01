"""Minimal S3 SigV4 presigning: enough to list and read objects."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote
from xml.etree import ElementTree


@dataclass(frozen=True)
class S3Credentials:
    """Temporary credentials issued by GardePro."""

    region: str
    bucket: str
    access_key: str
    secret_key: str
    session_token: str


@dataclass(frozen=True)
class S3Object:
    """An object in a listing."""

    key: str
    last_modified: datetime
    size: int


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def presign_get(
    creds: S3Credentials,
    key: str = "",
    query: dict[str, str] | None = None,
    *,
    now: datetime | None = None,
    expires: int = 300,
) -> str:
    """Return a presigned GET URL for an object, or for the bucket if no key."""
    now = now or datetime.now(UTC)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    day = stamp[:8]
    host = f"s3.{creds.region}.amazonaws.com"
    path = f"/{quote(creds.bucket, safe='')}" + (f"/{quote(key, safe='/~')}" if key else "")
    scope = f"{day}/{creds.region}/s3/aws4_request"
    params = {
        **(query or {}),
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{creds.access_key}/{scope}",
        "X-Amz-Date": stamp,
        "X-Amz-Expires": str(expires),
        "X-Amz-Security-Token": creds.session_token,
        "X-Amz-SignedHeaders": "host",
    }
    canonical_query = "&".join(
        f"{quote(k, safe='~')}={quote(v, safe='~')}" for k, v in sorted(params.items())
    )
    canonical = f"GET\n{path}\n{canonical_query}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD"
    to_sign = (
        f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    )
    signing_key = _hmac(
        _hmac(_hmac(_hmac(f"AWS4{creds.secret_key}".encode(), day), creds.region), "s3"),
        "aws4_request",
    )
    signature = hmac.new(signing_key, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"https://{host}{path}?{canonical_query}&X-Amz-Signature={signature}"


def parse_listing(body: str) -> tuple[list[S3Object], str | None]:
    """Parse a ListObjectsV2 response into objects and the next page token."""
    root = ElementTree.fromstring(body)
    ns = root.tag.partition("}")[0] + "}" if root.tag.startswith("{") else ""
    objects = [
        S3Object(
            key=item.findtext(f"{ns}Key", ""),
            last_modified=datetime.fromisoformat(item.findtext(f"{ns}LastModified", "")),
            size=int(item.findtext(f"{ns}Size", "0")),
        )
        for item in root.iter(f"{ns}Contents")
    ]
    truncated = root.findtext(f"{ns}IsTruncated") == "true"
    return objects, root.findtext(f"{ns}NextContinuationToken") if truncated else None
