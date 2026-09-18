from __future__ import annotations

import hashlib
from collections import OrderedDict
from dataclasses import dataclass
from urllib.parse import urlparse, urljoin

import requests


ATTACHMENT_FETCHER_VERSION = "nse-attachment-fetcher-v1.3.1"

TRUSTED_NSE_HOSTS = {
    "nsearchives.nseindia.com",
}

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
DEFAULT_CACHE_SIZE = 64
MAX_REDIRECTS = 3

ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/octet-stream",
}


class AttachmentFetchError(RuntimeError):
    pass


@dataclass(frozen=True)
class AttachmentDocument:
    url: str
    content: bytes
    sha256: str
    content_type: str
    size_bytes: int


def _validate_url(url: str) -> None:
    parsed = urlparse(url)

    if parsed.scheme.lower() != "https":
        raise AttachmentFetchError(
            "Attachment must use HTTPS."
        )

    host = (parsed.hostname or "").lower()

    if host not in TRUSTED_NSE_HOSTS:
        raise AttachmentFetchError(
            f"Untrusted attachment host: {host}"
        )


class NSEAttachmentFetcher:

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_bytes: int = MAX_ATTACHMENT_BYTES,
        cache_size: int = DEFAULT_CACHE_SIZE,
        session: requests.Session | None = None,
    ) -> None:

        if timeout <= 0:
            raise ValueError("timeout must be positive")

        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")

        if cache_size < 0:
            raise ValueError(
                "cache_size cannot be negative"
            )

        self.timeout = timeout
        self.max_bytes = max_bytes
        self.cache_size = cache_size

        self.session = (
            session
            if session is not None
            else requests.Session()
        )

        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 "
                    "(Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 "
                    "(KHTML, like Gecko) "
                    "Chrome/153 Safari/537.36"
                ),
                "Accept": (
                    "application/pdf,"
                    "application/octet-stream;q=0.9"
                ),
            }
        )

        self._cache: OrderedDict[
            str,
            AttachmentDocument,
        ] = OrderedDict()

    def _get_cached(
        self,
        url: str,
    ) -> AttachmentDocument | None:

        document = self._cache.get(url)

        if document is None:
            return None

        self._cache.move_to_end(url)

        return document

    def _store_cache(
        self,
        url: str,
        document: AttachmentDocument,
    ) -> None:

        if self.cache_size == 0:
            return

        self._cache[url] = document
        self._cache.move_to_end(url)

        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)

    def fetch(
        self,
        url: str,
    ) -> AttachmentDocument:

        _validate_url(url)

        cached = self._get_cached(url)

        if cached is not None:
            return cached

        try:
            target = url
            visited = set()
            for hop in range(MAX_REDIRECTS + 1):
                _validate_url(target)
                if target in visited:
                    raise AttachmentFetchError("Attachment redirect loop.")
                visited.add(target)
                response = self.session.get(
                    target, timeout=self.timeout, stream=True, allow_redirects=False)
                if response.status_code not in {301, 302, 303, 307, 308}:
                    break
                location = response.headers.get("Location")
                response.close()
                if not location:
                    raise AttachmentFetchError("Attachment redirect has no Location.")
                if hop == MAX_REDIRECTS:
                    raise AttachmentFetchError("Attachment redirect limit exceeded.")
                target = urljoin(target, location)
        except requests.RequestException as exc:
            raise AttachmentFetchError(
                f"Attachment request failed: {exc}"
            ) from exc

        try:
            try:
                response.raise_for_status()
            except requests.RequestException as exc:
                raise AttachmentFetchError(
                    f"Attachment HTTP failure: {exc}"
                ) from exc

            # Redirect destination must remain trusted.
            _validate_url(response.url)

            content_type = (
                response.headers
                .get("Content-Type", "")
                .split(";")[0]
                .strip()
                .lower()
            )

            if (
                content_type
                and content_type
                not in ALLOWED_CONTENT_TYPES
            ):
                raise AttachmentFetchError(
                    "Unsupported attachment "
                    f"content type: {content_type}"
                )

            declared_length = response.headers.get(
                "Content-Length"
            )

            if declared_length:
                try:
                    if (
                        int(declared_length)
                        > self.max_bytes
                    ):
                        raise AttachmentFetchError(
                            "Attachment exceeds "
                            "size limit."
                        )
                except ValueError:
                    pass

            chunks: list[bytes] = []
            total = 0

            try:
                for chunk in response.iter_content(
                    chunk_size=64 * 1024
                ):
                    if not chunk:
                        continue

                    total += len(chunk)

                    if total > self.max_bytes:
                        raise AttachmentFetchError(
                            "Attachment exceeds "
                            "size limit."
                        )

                    chunks.append(chunk)

            except requests.RequestException as exc:
                raise AttachmentFetchError(
                    "Attachment download failed: "
                    f"{exc}"
                ) from exc

            content = b"".join(chunks)

            if not content:
                raise AttachmentFetchError(
                    "Attachment is empty."
                )

            if not content.startswith(b"%PDF-"):
                raise AttachmentFetchError(
                    "Attachment is not a valid "
                    "PDF payload."
                )

            document = AttachmentDocument(
                url=response.url,
                content=content,
                sha256=hashlib.sha256(
                    content
                ).hexdigest(),
                content_type=content_type,
                size_bytes=len(content),
            )

            self._store_cache(
                url,
                document,
            )

            return document

        finally:
            response.close()
