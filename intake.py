"""Bounded, read-only intake for untrusted mailbox and document content."""

from __future__ import annotations

import base64
import binascii
import hashlib
import imaplib
import io
import os
import re
from email import policy
from email.parser import BytesParser
from email.header import decode_header, make_header

MAX_DOCUMENT_BYTES = 2_000_000
MAX_TEXT_CHARS = 20_000
MAX_MESSAGES = 20
MAIL_FETCH_BYTES = MAX_DOCUMENT_BYTES + 1


def _decode_header(value: str | None) -> str:
    try:
        return str(make_header(decode_header(value or "")))[:500]
    except (LookupError, UnicodeError):
        # Unknown or lying charset in an RFC 2047 word: return the raw header
        # instead of failing the whole listing on one attacker-chosen label.
        return str(value or "")[:500]


def _part_text(part) -> tuple[str, bool]:
    """Text of a MIME part and whether its declared charset was unusable.

    An unknown charset (LookupError) used to escape every handler, so one
    crafted message broke list/read for the whole INBOX. The fallback decodes
    the raw bytes as UTF-8 with replacement and reports that it did.
    """
    try:
        return str(part.get_content()), False
    except (LookupError, UnicodeError):
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", errors="replace"), True


def extract_document(filename: str, content_base64: str) -> dict:
    """Extract preview text from a caller-supplied document; never trust its claims."""
    if not isinstance(filename, str) or not 1 <= len(filename) <= 200 or "/" in filename or "\\" in filename:
        raise ValueError("filename must be a short basename")
    if not isinstance(content_base64, str) or len(content_base64) > (MAX_DOCUMENT_BYTES * 4 // 3 + 8):
        raise ValueError("document exceeds the size limit")
    try:
        raw = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("content_base64 must be valid base64") from exc
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise ValueError("document exceeds the size limit")
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    charset_fallback = False
    if suffix in {"txt", "csv", "json", "xml", "eml"}:
        if suffix == "eml":
            message = BytesParser(policy=policy.default).parsebytes(raw)
            pieces = []
            for part in message.walk():
                if part.get_content_type() == "text/plain" and part.get_content_disposition() != "attachment":
                    text, lossy = _part_text(part)
                    pieces.append(text)
                    charset_fallback = charset_fallback or lossy
            extracted = "\n".join(pieces)
        else:
            extracted = raw.decode("utf-8-sig")
    elif suffix == "pdf":
        if not raw.startswith(b"%PDF-"):
            raise ValueError("file is not a PDF")
        try:
            from pypdf import PdfReader
            from pypdf.errors import PdfReadError
        except ImportError as exc:
            raise ValueError("PDF extraction requires pypdf") from exc
        try:
            reader = PdfReader(io.BytesIO(raw), strict=True)
            if len(reader.pages) > 30:
                raise ValueError("PDF exceeds the page limit")
            # Stop once the returned text is already over the limit: later
            # pages would only be decompressed and parsed to be discarded.
            # This bounds text-producing work, not a page whose streams expand
            # without yielding text (pypdf caps each stream at 75 MB).
            pieces = []
            collected = 0
            for page in reader.pages:
                text = page.extract_text() or ""
                # Same length "\n".join() will produce, so stopping here
                # always implies truncated=True below.
                collected += len(text) + (1 if pieces else 0)
                pieces.append(text)
                if collected > MAX_TEXT_CHARS:
                    break
            extracted = "\n".join(pieces)
        except PdfReadError as exc:
            raise ValueError("PDF cannot be read") from exc
    else:
        raise ValueError("unsupported document type; use PDF, TXT, CSV, JSON, XML, or EML")
    result = {
        "ok": True, "filename": filename, "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw), "text": extracted[:MAX_TEXT_CHARS],
        "truncated": len(extracted) > MAX_TEXT_CHARS,
        "status": "EXTRACTED_UNVERIFIED" if extracted else "NO_EXTRACTABLE_TEXT",
    }
    if charset_fallback:
        result["charsetFallback"] = True
    return result


def _mail_config() -> tuple[str, str, str]:
    host = os.environ.get("VERTICE_IMAP_HOST", "")
    username = os.environ.get("VERTICE_IMAP_USER", "")
    password = os.environ.get("VERTICE_IMAP_PASSWORD", "")
    password_file = os.environ.get("VERTICE_IMAP_PASSWORD_FILE", "")
    if password_file:
        with open(password_file, encoding="utf-8") as credential_file:
            password = credential_file.read(4097)
        if len(password) > 4096:
            raise ValueError("IMAP credential exceeds the size limit")
    if not all((host, username, password)):
        raise ValueError("IMAP is not configured")
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
        raise ValueError("invalid IMAP host")
    return host, username, password


def _connect():
    host, username, password = _mail_config()
    connection = imaplib.IMAP4_SSL(host, timeout=15)
    try:
        connection.login(username, password)
        status, _ = connection.select("INBOX", readonly=True)
        if status != "OK":
            raise RuntimeError("could not open INBOX")
        return connection
    except Exception:
        connection.logout()
        raise


def _summary(uid: str, raw: bytes, include_body: bool) -> dict:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    result = {"uid": uid, "from": _decode_header(message.get("From")),
              "subject": _decode_header(message.get("Subject")), "date": message.get("Date", "")[:100],
              "messageId": message.get("Message-ID", "")[:200], "attachments": []}
    if include_body:
        bodies = []
        for part in message.walk():
            if part.get_content_disposition() == "attachment":
                result["attachments"].append({"filename": _decode_header(part.get_filename()),
                                                "contentType": part.get_content_type(),
                                                "bytes": len(part.get_payload(decode=True) or b"")})
            elif part.get_content_type() == "text/plain":
                text, lossy = _part_text(part)
                bodies.append(text)
                if lossy:
                    result["charsetFallback"] = True
        body = "\n".join(bodies)
        result["text"] = body[:MAX_TEXT_CHARS]
        result["truncated"] = len(body) > MAX_TEXT_CHARS
    return result


def _fetch_bounded(connection, uid: str) -> bytes | None:
    status, data = connection.uid("fetch", uid, f"(BODY.PEEK[]<0.{MAIL_FETCH_BYTES}>)")
    if status != "OK" or not data or not isinstance(data[0], tuple):
        return None
    raw = data[0][1]
    if not isinstance(raw, bytes):
        raise RuntimeError("IMAP returned a malformed message")
    return raw


def read_mail(uid: str | None = None, limit: int = 10) -> dict:
    """List recent INBOX messages or read one UID, without marking it seen."""
    if uid is not None and (not isinstance(uid, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", uid)):
        raise ValueError("uid must be a positive IMAP UID")
    if not isinstance(limit, int) or not 1 <= limit <= MAX_MESSAGES:
        raise ValueError("limit must be between 1 and 20")
    connection = _connect()
    try:
        if uid is None:
            status, data = connection.uid("search", None, "ALL")
            if status != "OK":
                raise RuntimeError("IMAP search failed")
            uids = [item.decode("ascii") for item in data[0].split()[-limit:]]
        else:
            uids = [uid]
        messages = []
        for item in reversed(uids):
            raw = _fetch_bounded(connection, item)
            if raw is None:
                if uid is not None:
                    raise ValueError("message not found")
                continue
            if len(raw) > MAX_DOCUMENT_BYTES:
                messages.append({"uid": item, "status": "TOO_LARGE"})
                continue
            messages.append(_summary(item, raw, uid is not None))
        return {"ok": True, "messages": messages, "source": "IMAP_INBOX_UNVERIFIED"}
    finally:
        connection.logout()


def read_mail_attachment(uid: str, filename: str) -> dict:
    """Extract one named attachment from a message without persisting it."""
    if not isinstance(uid, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", uid):
        raise ValueError("uid must be a positive IMAP UID")
    connection = _connect()
    try:
        raw = _fetch_bounded(connection, uid)
        if raw is None:
            raise ValueError("message not found")
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise ValueError("message exceeds the size limit")
        message = BytesParser(policy=policy.default).parsebytes(raw)
        matches = [part for part in message.walk() if part.get_content_disposition() == "attachment"
                   and _decode_header(part.get_filename()) == filename]
        if len(matches) != 1:
            raise ValueError("attachment filename must match exactly one part")
        payload = matches[0].get_payload(decode=True) or b""
        return extract_document(filename, base64.b64encode(payload).decode("ascii"))
    finally:
        connection.logout()
