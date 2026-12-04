"""Regenerate the PDF fixtures: python tests/fixtures/make_pdfs.py

Writes tiny one-page text PDFs by hand so the tests need no PDF library to
create them.
"""

from pathlib import Path

HERE = Path(__file__).parent


def make_pdf(lines: list[str], created: str) -> bytes:
    stream = "BT /F1 11 Tf 72 720 Td 14 TL\n"
    for line in lines:
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream += f"({safe}) Tj T*\n"
    stream += "ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Producer (fixture) /CreationDate (D:{created}) >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 6 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


SYLLABUS = [
    "CMPUT 999 Syllabus",
    "Instructor: To be announced",
    "Grading",
    "Assignments 40%",
    "Midterm 20%",
    "Final exam 40%",
    "Last updated: 2026-11-01",
]

if __name__ == "__main__":
    (HERE / "syllabus.pdf").write_bytes(make_pdf(SYLLABUS, "20261101120000"))
    # Same text, rebuilt later: new bytes, new date line (ignored by config).
    rebuilt = SYLLABUS[:-1] + ["Last updated: 2026-12-02"]
    (HERE / "syllabus_rebuilt.pdf").write_bytes(make_pdf(rebuilt, "20261202090000"))
    # A real change to the grading scheme.
    changed = [l.replace("Midterm 20%", "Midterm 25%").replace("Final exam 40%", "Final exam 35%") for l in rebuilt]
    (HERE / "syllabus_changed.pdf").write_bytes(make_pdf(changed, "20261203090000"))
