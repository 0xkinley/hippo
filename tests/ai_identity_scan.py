"""Inspect the contents of researcher-facing download fixtures."""
import io
import re
import zlib
from zipfile import ZipFile


NAMES = re.compile(rb"gpt-|claude-|gemini|llama|openai|azure|bedrock|ollama|private-deployment", re.I)


def scan(test, name, content):
    test.assertIsNone(NAMES.search(name.encode()), name)
    if name.endswith((".zip", ".docx", ".xlsx")):
        with ZipFile(io.BytesIO(content)) as archive:
            for member in archive.namelist():
                scan(test, member, archive.read(member))
    else:
        test.assertIsNone(NAMES.search(content), name)
        if name.endswith(".pdf"):
            # The project's PDF writer compresses text drawing commands inside streams.
            for match in re.finditer(rb"\bstream\r?\n(.*?)\r?\nendstream", content, re.S):
                try:
                    stream = zlib.decompress(match[1])
                except zlib.error:
                    continue
                for text_run in re.findall(rb"\[(.*?)\]\s*TJ", stream, re.S):
                    words = b"".join(re.findall(rb"\(([^()]*)\)", text_run))
                    test.assertIsNone(NAMES.search(words.replace(b"\x00", b"")), name)
                test.assertIsNone(NAMES.search(stream.replace(b"\x00", b"")), name)
