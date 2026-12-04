import base64
import unittest
from unittest.mock import patch

import intake
import mcp_server


class IntakeTests(unittest.TestCase):
    def test_document_text_and_digest(self):
        payload = base64.b64encode(b"invoice INV-1\namount 50").decode()
        result = mcp_server.upload_document("invoice.txt", payload)
        self.assertEqual(result["text"], "invoice INV-1\namount 50")
        self.assertEqual(result["status"], "EXTRACTED_UNVERIFIED")
        self.assertEqual(result["contentTrust"], mcp_server.UNTRUSTED)
        self.assertEqual(len(result["sha256"]), 64)

    def test_document_rejects_bad_input(self):
        self.assertFalse(mcp_server.upload_document("../secret.txt", "YQ==")["ok"])
        self.assertFalse(mcp_server.upload_document("file.txt", "not base64")["ok"])
        self.assertFalse(mcp_server.upload_document("file.exe", "YQ==")["ok"])

    def test_pdf_extracts_text(self):
        from pypdf import PdfWriter
        import io
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        output = io.BytesIO()
        writer.write(output)
        result = mcp_server.upload_document("sample.pdf", base64.b64encode(output.getvalue()).decode())
        self.assertEqual(result["status"], "NO_EXTRACTABLE_TEXT")

    def test_mail_requires_configuration_without_exposing_secrets(self):
        with patch.dict("os.environ", {"VERTICE_IMAP_PASSWORD": "canary-secret"}, clear=True):
            result = mcp_server.list_mail_messages()
        self.assertFalse(result["ok"])
        self.assertNotIn("canary-secret", str(result))

    def test_mail_password_file_is_used_without_serializing_secret(self):
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w+", encoding="utf-8") as credential:
            credential.write("canary-secret")
            credential.flush()
            with patch.dict("os.environ", {"VERTICE_IMAP_HOST": "mail.example.com", "VERTICE_IMAP_USER": "user", "VERTICE_IMAP_PASSWORD_FILE": credential.name}, clear=True):
                host, user, password = intake._mail_config()
        self.assertEqual((host, user, password), ("mail.example.com", "user", "canary-secret"))

    def test_mail_uses_peek_and_read_only_inbox(self):
        class FakeConnection:
            def __init__(self):
                self.calls = []
            def select(self, mailbox, readonly):
                self.calls.append((mailbox, readonly))
                return "OK", [b"1"]
            def uid(self, command, *args):
                self.calls.append((command, *args))
                if command == "search":
                    return "OK", [b"42"]
                return "OK", [(b"42", b"From: supplier@example.com\r\nSubject: Invoice\r\n\r\nHello")]
            def login(self, *_):
                return "OK", []
            def logout(self):
                pass
        fake = FakeConnection()
        with patch.dict("os.environ", {"VERTICE_IMAP_HOST": "mail.example.com", "VERTICE_IMAP_USER": "user", "VERTICE_IMAP_PASSWORD": "secret"}), patch.object(intake.imaplib, "IMAP4_SSL", return_value=fake):
            result = mcp_server.read_mail_message("42")
        self.assertTrue(result["ok"])
        self.assertEqual(result["messages"][0]["text"], "Hello")
        self.assertIn(("INBOX", True), fake.calls)
        self.assertIn(("fetch", "42", f"(BODY.PEEK[]<0.{intake.MAX_DOCUMENT_BYTES + 1}>)"), fake.calls)

    def test_missing_uid_is_not_reported_as_success(self):
        class MissingConnection:
            def uid(self, *_):
                return "OK", [None]
            def logout(self):
                pass
        with patch.object(intake, "_connect", return_value=MissingConnection()):
            result = mcp_server.read_mail_message("42")
        self.assertFalse(result["ok"])

    def test_imap_authentication_error_is_bounded(self):
        import imaplib
        with patch.object(intake, "_connect", side_effect=imaplib.IMAP4.error("canary-secret")):
            result = mcp_server.list_mail_messages()
        self.assertFalse(result["ok"])
        self.assertNotIn("canary-secret", str(result))

    def test_large_mail_is_not_parsed(self):
        class LargeConnection:
            def uid(self, *_):
                return "OK", [(b"42", b"x" * (intake.MAX_DOCUMENT_BYTES + 1))]
            def logout(self):
                pass
        with patch.object(intake, "_connect", return_value=LargeConnection()):
            result = mcp_server.read_mail_message("42")
        self.assertEqual(result["messages"], [{"uid": "42", "status": "TOO_LARGE"}])

    def test_pdf_extraction_stops_once_text_limit_is_exceeded(self):
        from pypdf import PdfWriter
        import io
        writer = PdfWriter()
        for _ in range(10):
            writer.add_blank_page(width=72, height=72)
        output = io.BytesIO()
        writer.write(output)
        calls = []

        def fake_extract(_page, *args, **kwargs):
            calls.append(1)
            return "x" * (intake.MAX_TEXT_CHARS // 2)

        with patch("pypdf.PageObject.extract_text", fake_extract):
            result = mcp_server.upload_document("big.pdf", base64.b64encode(output.getvalue()).decode())
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["text"]), intake.MAX_TEXT_CHARS)
        self.assertEqual(len(calls), 2)

    def test_pdf_text_exactly_at_limit_keeps_reading_and_reports_truncation(self):
        from pypdf import PdfWriter
        import io
        writer = PdfWriter()
        for _ in range(3):
            writer.add_blank_page(width=72, height=72)
        output = io.BytesIO()
        writer.write(output)
        # Two pages joined by one newline are exactly MAX_TEXT_CHARS long; the
        # third page still has text, so the result must say it was truncated.
        half = (intake.MAX_TEXT_CHARS - 1) // 2
        sizes = iter([half, intake.MAX_TEXT_CHARS - 1 - half, 5])

        def fake_extract(_page, *args, **kwargs):
            return "x" * next(sizes)

        with patch("pypdf.PageObject.extract_text", fake_extract):
            result = mcp_server.upload_document("edge.pdf", base64.b64encode(output.getvalue()).decode())
        self.assertTrue(result["truncated"])


BOGUS_CHARSET_MAIL = (
    # The subject is double-encoded: the email package decodes the outer
    # UTF-8 word and _decode_header then meets the inner x-bogus word.
    b"From: a@example.com\r\nSubject: =?utf-8?q?=3D=3Fx-bogus=3Fq=3Fabc=3F=3D?=\r\n"
    b"Content-Type: text/plain; charset=x-bogus\r\n\r\nhola"
)


class CharsetTests(unittest.TestCase):
    """Round 3 red team (2026-12-04): an unknown charset raised LookupError,
    which no handler caught."""

    def test_eml_with_unknown_charset_is_extracted_with_flag(self):
        result = mcp_server.upload_document("a.eml", base64.b64encode(BOGUS_CHARSET_MAIL).decode())
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "hola")
        self.assertTrue(result["charsetFallback"])

    def test_mail_with_unknown_charset_does_not_break_reading(self):
        class Connection:
            def uid(self, *_):
                return "OK", [(b"1", BOGUS_CHARSET_MAIL)]
            def logout(self):
                pass
        with patch.object(intake, "_connect", return_value=Connection()):
            result = mcp_server.read_mail_message("1")
        self.assertTrue(result["ok"])
        message = result["messages"][0]
        self.assertEqual(message["text"], "hola")
        self.assertTrue(message["charsetFallback"])
        self.assertEqual(message["subject"], "=?x-bogus?q?abc?=")


if __name__ == "__main__":
    unittest.main()
