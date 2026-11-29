"""Download and verify the approved NCBI MedCPT Cross-Encoder assets."""

import argparse
from hashlib import sha1
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from scripts.eval_hsre_dense import MIB, digest, read_json, utc_now, write_json


MODEL = "ncbi/MedCPT-Cross-Encoder"
REVISION = "71caf65d4927987813984f54c284405a13fcca49"
WEIGHTS = "pytorch_model.bin"
WEIGHTS_SHA256 = "61d5ccd48869e03500544525fc231641d7daa9ba267b202c82724750038dc1e0"
SMALL_FILES = ("config.json", "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json",
               "added_tokens.json", "vocab.txt")
HOSTS = frozenset({"huggingface.co", "cdn-lfs.huggingface.co", "cdn-lfs.hf.co", "cdn-lfs-us-1.hf.co",
                   "us.aws.cdn.hf.co", "cas-bridge.xethub.hf.co"})


def _approved_url(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in HOSTS or parts.username is not None
            or parts.password is not None or parts.port not in (None, 443)):
        raise ValueError("Cross-Encoder asset request is outside the fixed official endpoints.")


class _PinnedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _approved_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_limited(opener, url, target, limit):
    _approved_url(url)
    count = 0
    with opener.open(url, timeout=120) as response, target.open("xb") as file:
        length = response.headers.get("Content-Length")
        if length and int(length) > limit:
            raise ValueError(f"Official asset exceeds its expected size: {target.name}.")
        while block := response.read(MIB):
            count += len(block)
            if count > limit:
                raise ValueError(f"Official asset exceeds its expected size: {target.name}.")
            file.write(block)
    return count


def _git_blob_hash(path):
    payload = path.read_bytes()
    return sha1(f"blob {len(payload)}\x00".encode() + payload, usedforsecurity=False).hexdigest()


def prepare(args):
    """Download only the demonstrated tokenizer, config, and hash-pinned weights."""
    assets = args.assets.resolve()
    if Path("/private/tmp") not in assets.parents or assets.exists():
        raise ValueError("Choose a new asset directory below /private/tmp.")
    opener = build_opener(ProxyHandler({}), _PinnedRedirect())
    with TemporaryDirectory(prefix="hsre-cross-download-", dir=assets.parent) as scratch:
        staged = Path(scratch)
        repo = staged / "revision.json"
        print("Verifying the pinned NCBI Cross-Encoder revision", flush=True)
        _read_limited(opener, f"https://huggingface.co/api/models/{MODEL}/revision/{REVISION}?blobs=true", repo, MIB)
        index = read_json(repo)
        if index.get("id") != MODEL or index.get("sha") != REVISION:
            raise ValueError("The official model metadata did not match the pinned model and revision.")
        files = {row["rfilename"]: row for row in index["siblings"]}
        if files.get(WEIGHTS, {}).get("lfs", {}).get("sha256") != WEIGHTS_SHA256:
            raise ValueError("The official weights API did not confirm the independently pinned SHA-256.")

        transferred = 0
        hashes = {}
        for name in (*SMALL_FILES, WEIGHTS):
            size = files[name]["size"]
            limit = 450 * MIB if name == WEIGHTS else MIB
            if type(size) is not int or not 0 < size <= limit:
                raise ValueError(f"Unexpected asset size: {name}.")
            target = staged / name
            print(f"Downloading official {name} ({size:,} bytes)", flush=True)
            if _read_limited(opener, f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}", target, size) != size:
                raise ValueError(f"Unexpected downloaded file size: {name}.")
            hashes[name] = digest(target)
            if name == WEIGHTS:
                if hashes[name] != WEIGHTS_SHA256:
                    raise ValueError("Downloaded Cross-Encoder weights do not match the pinned SHA-256.")
            elif _git_blob_hash(target) != files[name].get("blobId"):
                raise ValueError(f"Tokenizer or config does not match the approved revision: {name}.")
            transferred += size

        assets.mkdir(mode=0o700)
        for name in hashes:
            (staged / name).replace(assets / name)
        write_json(assets / "prepared.json", {"finished_at_utc": utc_now(), "model": MODEL, "revision": REVISION,
                                             "assets_sha256": hashes, "download_bytes": transferred})
    print(f"Verified {len(hashes)} official assets, {transferred:,} bytes", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(required=True)
    fetch = subs.add_parser("prepare")
    fetch.add_argument("--assets", type=Path, required=True)
    fetch.set_defaults(action=prepare)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
