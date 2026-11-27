"""Build Hippo's local WOFF2s from the official Google Fonts OFL distribution.

    python -m pip install fonttools==4.62.1 Brotli==1.2.0
    python scripts/build_ui_fonts.py

--sources DIR uses an offline copy of the three upstream family directories.
"""

import argparse
import hashlib
import io
import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

REVISION = "5026800714d07231937d92eb4cceabf06e05d74e"
BASE = f"https://raw.githubusercontent.com/google/fonts/{REVISION}/ofl/"
OUTPUT = Path(__file__).resolve().parents[1] / "evolab" / "ui" / "fonts"
SOURCE_HASHES = {
    "bricolagegrotesque/BricolageGrotesque[opsz,wdth,wght].ttf": "413e7357809ddd12fd80a96a8a396de0e401638d4acd3cb3e37532f0472ac682",
    "bricolagegrotesque/OFL.txt": "4b5a7d8f37f5602621c8a8d7358a6a2e71317e6c231c661e15aef0275d3e07ba",
    "figtree/Figtree[wght].ttf": "26ad3db9b31ff7dde67a91ff515d022d2f495cd506590699cf264f0bfe6fb714",
    "figtree/OFL.txt": "140d37233e7f3ce7313798befa9600893bcceaf41a55fa0fa5ad52f7f657a268",
    "dmmono/DMMono-Regular.ttf": "55b4c98f123daebb3ed27947ba47b2af00554fc6284d639a540bcef5e6258ad2",
    "dmmono/DMMono-Medium.ttf": "fd327daf461db87b44a87def475d251bf03b997f7c07d9680592d75dbbfaad0b",
    "dmmono/OFL.txt": "2bada5ea45c3c63b7f1ea1f88ce9672c9e4f0c42b2c3b7378949084fe55a3066",
}

# Preserve available Latin, Latin Extended, combining marks, punctuation,
# currency, arrows and math, including scientific units and true minus.
UNICODES = (
    "U+0000-024F,U+0250-02FF,U+0300-036F,U+0370-03FF,U+1D00-1D7F,"
    "U+1D80-1DBF,U+1DC0-1DFF,U+1E00-1EFF,U+2000-206F,U+2070-209F,"
    "U+20A0-20CF,U+20D0-20FF,U+2100-214F,U+2150-218F,U+2190-21FF,"
    "U+2200-22FF,U+2C60-2C7F,U+A720-A7FF,U+AB30-AB6F,U+FB00-FB06,"
    "U+FEFF,U+FFFD,U+10780-107BF,U+1DF00-1DFFF"
)
BUILDS = {
    "bricolagegrotesque/BricolageGrotesque[opsz,wdth,wght].ttf": (
        "bricolage-grotesque.woff2", {"wdth": 100, "wght": (500, 800)}
    ),
    "figtree/Figtree[wght].ttf": ("figtree.woff2", {"wght": (400, 700)}),
    "dmmono/DMMono-Regular.ttf": ("dm-mono-400.woff2", {}),
    "dmmono/DMMono-Medium.ttf": ("dm-mono-500.woff2", {}),
}


def source_bytes(path, directory):
    if directory:
        data = (directory / path).read_bytes()
    else:
        with urlopen(BASE + quote(path), timeout=60) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != SOURCE_HASHES[path]:
        raise ValueError(f"Upstream SHA-256 mismatch for {path}")
    return data


def build_font(data, axes):
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont

    font = TTFont(io.BytesIO(data), recalcTimestamp=False)
    version = font["name"].getDebugName(5)
    options = subset.Options()
    options.layout_features = ["*"]  # Includes tabular numbers and localized forms.
    options.hinting = False
    subsetter = subset.Subsetter(options=options)
    subsetter.populate(unicodes=subset.parse_unicodes(UNICODES))
    subsetter.subset(font)
    if axes:
        instantiateVariableFont(font, axes, inplace=True)
    cmap = font.getBestCmap()
    for char in "éăŁ−×±·≥≤µ°%":
        if ord(char) not in cmap:
            raise ValueError(f"{char} is missing from the font")
    font.flavor = "woff2"
    output = io.BytesIO()
    font.save(output)
    return version, output.getvalue()


def main():
    from importlib.metadata import version

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    versions = {tool: version(tool) for tool in ("fonttools", "Brotli")}
    if versions != {"fonttools": "4.62.1", "Brotli": "1.2.0"}:
        parser.error("Install fonttools==4.62.1 and Brotli==1.2.0 to reproduce these files.")

    manifest = {"upstream": BASE, "build_tools": versions, "subset": UNICODES, "files": {}}
    outputs = {}
    for path, source_hash in SOURCE_HASHES.items():
        data = source_bytes(path, args.sources)
        info = {"source": path, "source_sha256": source_hash}
        if path in BUILDS:
            filename, axes = BUILDS[path]
            info["version"], data = build_font(data, axes)
        else:
            filename = path.replace("/OFL.txt", "-OFL.txt")
        outputs[filename] = data
        info.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        manifest["files"][filename] = info

    args.output.mkdir(parents=True, exist_ok=True)
    for filename, data in outputs.items():
        (args.output / filename).write_bytes(data)
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
