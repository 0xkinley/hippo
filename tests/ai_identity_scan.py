"""Check researcher-visible filenames, text, and metadata in download fixtures."""
from io import BytesIO
from pathlib import PurePosixPath
import re
from xml.etree import ElementTree
from zipfile import ZipFile
import zlib

NAMES = re.compile(r"gpt-|claude-|gemini|llama|openai|azure|bedrock|ollama|private-deployment|evolab|evoscientist|"
                   r"(?<![a-z0-9])(?:evo|usd|tokens?|budget|costs?|run[ _-]limit)(?![a-z0-9])|\$", re.I)


def _pdf_text(content):
    # Matplotlib writes Type 3 text as PDF strings and Type 42 text as UTF-16BE.
    # Inspect text-showing operators and document metadata, excluding font programs.
    def literal(raw):
        raw = re.sub(rb"\\([0-7]{1,3})", lambda m: bytes([int(m[1], 8) & 255]), raw)
        raw = re.sub(rb"\\([()\\])", rb"\1", raw)
        if raw.startswith(b"\xfe\xff") or b"\x00" in raw:
            return raw.removeprefix(b"\xfe\xff").decode("utf-16-be", errors="replace")
        return raw.decode("latin1")
    string = rb"\(((?:\\.|[^()\\])*)\)"
    for match in re.finditer(rb"/(?:Title|Author|Creator|Producer|Subject|Keywords)\s*" + string, content):
        yield literal(match[1])
    for match in re.finditer(rb"\bstream\r?\n(.*?)\r?\nendstream", content, re.S):
        stream = match[1]
        try:
            stream = zlib.decompress(stream)
        except zlib.error:
            pass
        for block in re.findall(rb"\bBT\b(.*?)\bET\b", stream, re.S):
            for run in re.findall(rb"\[(.*?)\]\s*TJ", block, re.S):
                yield "".join(literal(raw) for raw in re.findall(string, run))
            for raw in re.findall(string + rb"\s*Tj", block):
                yield literal(raw)


def scan(test, name, content):
    def check(text):
        match = NAMES.search(text)
        test.assertIsNone(match, f"{name}: {match[0] if match else ''}")
    check(name)
    suffix = PurePosixPath(name).suffix.lower()
    if suffix in {".zip", ".docx", ".xlsx"}:
        with ZipFile(BytesIO(content)) as archive:
            for member in archive.namelist():
                scan(test, member, archive.read(member))
    elif suffix in {".xml", ".rels", ".svg"}:
        root = ElementTree.fromstring(content)
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag in {"f", "definedName", "path", "style", "image"}:
                continue  # Excel formulas and embedded vector paths/images are not prose.
            if node.text:
                check(node.text)
            for key in ("name", "title", "descr", "alt", "Target"):
                if key in node.attrib:
                    check(node.get(key))
    elif suffix == ".pdf":
        for line in _pdf_text(content):
            check(line)
    elif suffix == ".png":
        from PIL import Image
        with Image.open(BytesIO(content)) as image:
            for key, value in image.text.items():
                check(key)
                check(value)
    elif suffix not in {".py", ".gz", ".npz", ".npy", ".woff", ".woff2", ".ttf", ".otf"}:
        check(content.decode("utf-8"))
