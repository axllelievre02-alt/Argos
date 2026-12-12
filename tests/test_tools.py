import base64
from io import BytesIO
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter

from argos.tools import (
    ToolAccessError,
    ToolConflictError,
    ToolDefinition,
    ToolError,
    ToolFileTooLargeError,
    ToolPermission,
    ToolRegistry,
    WorkspaceTools,
)


def make_text_pdf(text: str) -> bytes:
    escaped_text = (
        text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    )
    stream = f"BT /F1 12 Tf 72 220 Td ({escaped_text}) Tj ET\n".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(stream)).encode("ascii")
        + b" >>\nstream\n"
        + stream
        + b"endstream",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, content in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode("ascii"))
        output.extend(content)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(output)


class WorkspaceToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_dir.name)
        self.root = self.base / "workspace"
        self.root.mkdir()
        (self.root / "notes.txt").write_text(
            "ARGOS uses read-only tools.\nSecond line.\n", encoding="utf-8"
        )
        (self.root / ".hidden").mkdir()
        (self.root / ".hidden" / "notes.txt").write_text("private", encoding="utf-8")
        (self.root / "credentials").mkdir()
        (self.root / "credentials" / "account.txt").write_text(
            "private", encoding="utf-8"
        )
        (self.root / "api-token.txt").write_text("private", encoding="utf-8")
        (self.root / ".env").write_text("TOKEN=private", encoding="utf-8")
        (self.root / "data.sqlite3").write_bytes(b"database")
        nested = self.root / "docs"
        nested.mkdir()
        (nested / "guide.md").write_text("Needle in this guide.", encoding="utf-8")
        self.tools = WorkspaceTools(self.root)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_lists_and_reads_only_supported_visible_text_files(self):
        listed = self.tools.list_files()
        self.assertEqual(
            [item["path"] for item in listed],
            ["docs/guide.md", "notes.txt"],
        )
        self.assertEqual(
            self.tools.read_file("notes.txt")["content"],
            "ARGOS uses read-only tools.\nSecond line.\n",
        )
        self.assertEqual(
            self.tools.read_file("notes.txt")["size"],
            len((self.root / "notes.txt").read_bytes()),
        )

    def test_lists_and_reads_supported_local_images(self):
        png = self.root / "sample.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"sample")
        jpeg = self.root / "photo.jpeg"
        jpeg.write_bytes(b"\xff\xd8\xffsample")
        (self.root / "fake.png").write_bytes(b"not an image")

        listed = self.tools.list_images()
        self.assertEqual(
            [item["path"] for item in listed],
            ["photo.jpeg", "sample.png"],
        )
        image = self.tools.read_image("sample.png")
        self.assertEqual(image["mime"], "image/png")
        self.assertTrue(image["base64"])
        with self.assertRaises(ToolError):
            self.tools.read_image("fake.png")

    def test_validates_encoded_images_for_one_shot_capture(self):
        image_bytes = b"\x89PNG\r\n\x1a\n" + b"test"
        encoded = base64.b64encode(image_bytes).decode("ascii")
        image = self.tools.validate_image_data(encoded, "image/png")
        self.assertEqual(image["mime"], "image/png")
        self.assertEqual(image["size"], len(image_bytes))

        with self.assertRaises(ToolError):
            self.tools.validate_image_data(encoded, "image/jpeg")
        with self.assertRaises(ToolError):
            self.tools.validate_image_data("not-base64", "image/png")

    def test_rejects_traversal_absolute_hidden_and_unsupported_paths(self):
        outside = self.base / "outside.txt"
        outside.write_text("outside", encoding="utf-8")
        for path in ("../outside.txt", str(outside), ".env", ".hidden/notes.txt"):
            with self.subTest(path=path):
                with self.assertRaises(ToolError):
                    self.tools.read_file(path)
        with self.assertRaises(ToolAccessError):
            self.tools.read_file("data.sqlite3")

    def test_rejects_symlinks_that_escape_the_workspace(self):
        outside = self.base / "outside.txt"
        outside.write_text("outside", encoding="utf-8")
        link = self.root / "outside-link.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("La création de liens symboliques n'est pas autorisée.")
        with self.assertRaises(ToolAccessError):
            self.tools.read_file("outside-link.txt")
        with self.assertRaises(ToolAccessError):
            self.tools.preview_write("outside-link.txt", "must not change")

    def test_rejects_oversized_files_and_bounds_search(self):
        large_file = self.root / "large.txt"
        large_file.write_bytes(b"x" * (self.tools.MAX_FILE_BYTES + 1))
        with self.assertRaises(ToolFileTooLargeError):
            self.tools.read_file("large.txt")
        with self.assertRaises(ToolError):
            self.tools.search_files("needle", limit=0)

    def test_search_returns_matching_lines_with_relative_paths(self):
        self.assertEqual(
            self.tools.search_files("NEEDLE"),
            [{"path": "docs/guide.md", "line": 1, "text": "Needle in this guide."}],
        )

    def test_lists_reads_and_searches_text_extractable_pdfs(self):
        pdf_path = self.root / "guide.pdf"
        pdf_path.write_bytes(make_text_pdf("Argos document marker"))

        listed = self.tools.list_files()
        self.assertIn({"path": "guide.pdf", "size": pdf_path.stat().st_size}, listed)
        result = self.tools.read_file("guide.pdf")
        self.assertIn("[Page 1]\nArgos document marker", result["content"])
        self.assertEqual(
            self.tools.search_files("document marker"),
            [{
                "path": "guide.pdf",
                "line": 2,
                "text": "Argos document marker",
            }],
        )
        with self.assertRaises(ToolAccessError):
            self.tools.preview_write("guide.pdf", "not writable")
        self.assertNotIn("guide.pdf", self.tools.available_write_files())

    def test_rejects_encrypted_oversized_and_non_extractable_pdfs(self):
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt("secret")
        encrypted = self.root / "encrypted.pdf"
        with encrypted.open("wb") as stream:
            writer.write(stream)
        with self.assertRaises(ToolAccessError):
            self.tools.read_file("encrypted.pdf")

        oversized = self.root / "oversized.pdf"
        oversized.write_bytes(b"%PDF-" + b"x" * self.tools.MAX_PDF_BYTES)
        with self.assertRaises(ToolFileTooLargeError):
            self.tools.read_file("oversized.pdf")

        source_page = PdfReader(BytesIO(make_text_pdf("page"))).pages[0]
        many_pages = PdfWriter()
        for _ in range(self.tools.MAX_PDF_PAGES + 1):
            many_pages.add_page(source_page)
        too_many_pages = self.root / "too-many-pages.pdf"
        with too_many_pages.open("wb") as stream:
            many_pages.write(stream)
        with self.assertRaisesRegex(ToolFileTooLargeError, "pages"):
            self.tools.read_file("too-many-pages.pdf")

        too_much_text = self.root / "too-much-text.pdf"
        too_much_text.write_bytes(
            make_text_pdf("x" * (self.tools.MAX_PDF_TEXT_CHARS + 1))
        )
        with self.assertRaisesRegex(ToolFileTooLargeError, "texte extrait"):
            self.tools.read_file("too-much-text.pdf")

        scanned = self.root / "scanned.pdf"
        scanned.write_bytes(make_text_pdf(""))
        with self.assertRaisesRegex(ToolError, "OCR"):
            self.tools.read_file("scanned.pdf")

    def test_explicit_ocr_extracts_scanned_pages_and_preserves_native_text(self):
        scanned = self.root / "scanned.pdf"
        scanned.write_bytes(make_text_pdf(""))
        with (
            patch.object(
                self.tools,
                "_tesseract_ocr_config",
                return_value=("tesseract", "fra+eng", None),
            ),
            patch.object(
                self.tools,
                "_run_tesseract_ocr",
                return_value="Texte reconnu",
            ) as run_ocr,
        ):
            result = self.tools.read_pdf_with_ocr("scanned.pdf")
        self.assertEqual(result["content"], "[Page 1]\nTexte reconnu")
        self.assertEqual(result["ocr_pages"], 1)
        run_ocr.assert_called_once()

        native = self.root / "native.pdf"
        native.write_bytes(make_text_pdf("Texte integre"))
        with patch.object(self.tools, "_tesseract_ocr_config") as ocr_config:
            result = self.tools.read_pdf_with_ocr("native.pdf")
        self.assertEqual(result["content"], "[Page 1]\nTexte integre")
        self.assertEqual(result["ocr_pages"], 0)
        ocr_config.assert_not_called()

    def test_explicit_ocr_reports_a_missing_local_engine(self):
        scanned = self.root / "scanned.pdf"
        scanned.write_bytes(make_text_pdf(""))
        with (
            patch("argos.tools.shutil.which", return_value=None),
            patch.dict(
                "argos.tools.os.environ",
                {"ProgramFiles": str(self.base / "missing-program-files")},
            ),
        ):
            with self.assertRaisesRegex(ToolError, "Tesseract OCR n'est pas installé"):
                self.tools.read_pdf_with_ocr("scanned.pdf")

    def test_write_preview_enforces_workspace_paths_and_size_limit(self):
        outside = self.base / "outside.txt"
        for path in (
            "../outside.txt",
            str(outside),
            ".env",
            "credentials/account.txt",
            "data.sqlite3",
            "unsupported.bin",
            "missing/new.txt",
        ):
            with self.subTest(path=path), self.assertRaises(ToolError):
                self.tools.preview_write(path, "content")
        with self.assertRaises(ToolFileTooLargeError):
            self.tools.preview_write(
                "large.txt",
                "x" * (self.tools.MAX_WRITE_BYTES + 1),
            )

        preview = self.tools.preview_write("notes.txt", "updated")
        self.assertTrue(preview["exists"])
        self.assertIn("-ARGOS uses read-only tools.", preview["preview"])

    def test_delete_preview_is_single_file_and_restoration_never_overwrites(self):
        preview = self.tools.preview_delete("notes.txt")
        deleted = self.tools.delete_file("notes.txt", preview["sha256"])
        self.assertTrue(deleted["verified"])
        self.assertFalse((self.root / "notes.txt").exists())

        restored = self.tools.restore_file(
            preview["path"],
            preview["content"],
            preview["sha256"],
        )
        self.assertTrue(restored["verified"])
        self.assertEqual(
            (self.root / "notes.txt").read_bytes(),
            preview["content"],
        )
        with self.assertRaises(ToolConflictError):
            self.tools.restore_file(
                preview["path"],
                b"different content",
                preview["sha256"],
            )
        with self.assertRaises(ToolError):
            self.tools.preview_delete("docs")

    def test_dependency_install_preview_accepts_only_pinned_manifest_entries(self):
        manifest = self.root / "requirements.txt"
        manifest.write_text("# comment\nsample-package==1.2.3\n", encoding="utf-8")
        preview = self.tools.preview_install_requirements()
        self.assertEqual(preview["requirements"], ["sample-package==1.2.3"])
        self.assertIn("-m pip install", preview["command"])

        manifest.write_text("--index-url https://example.invalid\n", encoding="utf-8")
        with self.assertRaises(ToolAccessError):
            self.tools.preview_install_requirements()

    def test_dependency_install_is_rejected_if_manifest_changes_after_preview(self):
        manifest = self.root / "requirements.txt"
        manifest.write_text("sample-package==1.2.3\n", encoding="utf-8")
        preview = self.tools.preview_install_requirements()
        manifest.write_text("other-package==4.5.6\n", encoding="utf-8")

        with self.assertRaises(ToolConflictError):
            self.tools.install_requirements(preview["sha256"])

    def test_registry_requires_approval_for_writes_and_execution(self):
        registry = ToolRegistry()
        self.tools.register(registry)
        self.assertEqual(
            {item["permission"] for item in registry.definitions()},
            {
                ToolPermission.READ_ONLY.value,
                ToolPermission.WRITE.value,
                ToolPermission.EXECUTE.value,
            },
        )
        self.assertEqual(
            registry.execute("workspace.read_file", path="notes.txt")["size"],
            len((self.root / "notes.txt").read_bytes()),
        )
        with self.assertRaises(ToolAccessError):
            registry.execute(
                "workspace.write_file",
                path="new.txt",
                content="new",
                expected_hash=None,
            )
        preview = self.tools.preview_write("new.txt", "new")
        result = registry.execute(
            "workspace.write_file",
            approved=True,
            path="new.txt",
            content="new",
            expected_hash=preview["expected_hash"],
        )
        self.assertTrue(result["verified"])
        self.assertEqual((self.root / "new.txt").read_text(encoding="utf-8"), "new")
        registry.register(
            ToolDefinition("future.write", "Not enabled yet.", ToolPermission.WRITE),
            lambda: "must not run",
        )
        with self.assertRaises(ToolAccessError):
            registry.execute("future.write")
