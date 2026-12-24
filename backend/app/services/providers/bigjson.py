"""Reads registry records without ever holding them in memory as a whole.

The record of a package lists every version it ever had, each with its full manifest: 39 MB for ``vite``, 79 MB for
``renovate``. As Python objects that takes several times as much. So a record stays compressed, as it was sent (a
tenth of the size), and is unpacked, decoded and cut down to what the app reads one member at a time."""
from __future__ import annotations

import codecs
import json
import zlib
from typing import Any, Callable, Dict, Iterable, Iterator, Optional, Union

from .base import ProviderError, ResponseTooLarge

_PIECE = 1 << 18
_PACKED_PIECE = 1 << 16

Raw = Union[bytes, bytearray]


def unpack(body: Raw, encoding: Optional[str], max_bytes: int) -> Iterator[bytes]:
    """The body as it was before compression, piece by piece. ``max_bytes`` limits the unpacked size."""
    encoding = (encoding or "identity").strip().lower()
    if encoding == "identity":
        for i in range(0, len(body), _PIECE):
            yield bytes(body[i:i + _PIECE])
        return
    if encoding not in ("gzip", "x-gzip", "deflate"):
        raise ProviderError(f"unexpected content encoding: {encoding[:20]}")
    unzip, size = zlib.decompressobj(zlib.MAX_WBITS | 32), 0  # 32: recognises both kinds of header
    try:
        for i in range(0, len(body), _PACKED_PIECE):
            packed = bytes(body[i:i + _PACKED_PIECE])
            while packed:
                piece = unzip.decompress(packed, _PIECE)
                packed = unzip.unconsumed_tail
                size += len(piece)
                if size > max_bytes:
                    raise ResponseTooLarge(f"response larger than {max_bytes} bytes")
                if piece:
                    yield piece
    except zlib.error as exc:
        raise ValueError("damaged compressed data") from exc


class _Reader:
    def __init__(self, pieces: Iterable[bytes]):
        self._pieces, self._done = iter(pieces), False
        self._decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        self._json = json.JSONDecoder()
        self._text, self._pos = "", 0  # the part in memory, and how far it has been used

    def _more(self) -> None:
        if self._done:
            raise ValueError("unexpected end of JSON")
        # Asking for as much again as is still unused keeps the work linear when one value spans many pieces.
        parts, size, wanted = [self._text[self._pos:]], 0, max(1, len(self._text) - self._pos)
        while size < wanted and not self._done:
            piece = next(self._pieces, None)
            self._done = piece is None
            parts.append(self._decode(piece or b"", self._done))
            size += len(parts[-1])
        self._text, self._pos = "".join(parts), 0

    def peek(self) -> str:
        """The next character that is not white space."""
        while True:
            while self._pos < len(self._text):
                c = self._text[self._pos]
                if c not in " \t\r\n":
                    return c
                self._pos += 1
            self._more()

    def take(self, expected: str) -> str:
        c = self.peek()
        if c not in expected:
            raise ValueError(f"expected {expected} in JSON")
        self._pos += 1
        return c

    def value(self) -> Any:
        self.peek()
        while True:
            try:
                out, end = self._json.raw_decode(self._text, self._pos)
            except ValueError:
                pass  # broken, or it goes on in the next piece
            else:
                if end < len(self._text) or self._done:  # else a number may go on
                    self._pos = end
                    return out
            self._more()

    def members(self) -> Iterator[str]:
        """Keys of the object that starts here. The caller reads each value before it asks for the next key."""
        self.take("{")
        if self.peek() == "}":
            self.take("}")
            return
        while True:
            key = self.value()
            if not isinstance(key, str):
                raise ValueError("expected a key in JSON")
            self.take(":")
            yield key
            if self.take(",}") == "}":
                return


def _slim(pieces: Iterable[bytes], keep: frozenset, nested: str, cut: Callable[[Any], Any]) -> Dict[str, Any]:
    """Top-level members named in ``keep``, plus the object ``nested`` with ``cut`` applied to each of its values."""
    r, out = _Reader(pieces), {}  # type: ignore[var-annotated]
    for key in r.members():
        if key == nested and r.peek() == "{":
            out[key] = {k: cut(r.value()) for k in r.members()}
        else:
            value = r.value()
            if key in keep or key == nested:
                out[key] = value
    return out


_NPM_DOC = frozenset({"name", "description", "keywords", "license", "licenses", "repository", "homepage", "dist-tags", "time"})
_NPM_VERSION = ("version", "description", "keywords", "license", "repository", "homepage", "deprecated", "dependencies")
_PYPI_FILE = ("upload_time_iso_8601", "upload_time", "yanked")


def slim_npm(pieces: Iterable[bytes]) -> Dict[str, Any]:
    """An npm record with only the fields ``npm_extract`` and ``dependencies_of`` read."""
    texts: Dict[str, str] = {}

    def once(x: Any) -> Any:  # thousands of versions repeat the same names, ranges and descriptions
        return texts.setdefault(x, x) if isinstance(x, str) else x

    def cut(v: Any) -> Any:
        if not isinstance(v, dict):
            return v
        kept = {k: once(v[k]) for k in _NPM_VERSION if k in v}
        if isinstance(kept.get("dependencies"), dict):
            kept["dependencies"] = {once(k): once(x) for k, x in kept["dependencies"].items()}
        return kept
    return _slim(pieces, _NPM_DOC, "versions", cut)


def slim_pypi(pieces: Iterable[bytes]) -> Dict[str, Any]:
    """A PyPI record with only the fields ``pypi_extract`` reads."""
    return _slim(pieces, frozenset({"info"}), "releases",
                 lambda files: [{k: f[k] for k in _PYPI_FILE if k in f} for f in files if isinstance(f, dict)]
                 if isinstance(files, list) else files)
