"""Offline Chrome/CDP clinical journey. Run with the project's Python and a Chromium binary."""
import argparse
from contextlib import ExitStack, redirect_stderr
import csv
from datetime import date, timedelta, datetime, timezone
import hashlib
from http.server import ThreadingHTTPServer
import io
import json
import math
import os
from pathlib import Path
import random
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from zipfile import ZipFile
from urllib.parse import urlsplit

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from clinical_fixtures import APPROVED
import lab_demo
from journey_analysis_replay import analysis_response
from journey_lock_replay import LockReplay
from test_clinical_analysis import LOCKED
from test_hosting import TEAM, AUDIENCE, signing_keys, access_environment
from evolab import ai_gateway, egress, hosting, lifecycle, server
from evolab.storage import Store

MARKERS = re.compile(rb"CANARY-|61\.23457|2022-02-17|\.\d{3}23457")


def fixtures(folder, n, name, *, protected_outcome=False):
    rng = random.Random(105)
    start = date(2022, 2, 17)
    with (folder / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, ("record_code", "patient_name", "notes", "group", "outcome_event", "age", "severity",
                                         "index_date", "event_date", "followup_date", "measure_before", "measure_after"))
        writer.writeheader()
        for i in range(n):
            severe = rng.random() < .4
            exposed = i % 2 == 0
            event = rng.random() < .23 + .07 * exposed + .13 * severe
            if protected_outcome:
                event = i // 2 < (3 if exposed else 12)
            baseline = 61.23457 if i == 9 else float(f"{rng.randint(10, 45)}.{i % 1000:03d}23457")
            age = rng.randint(30, 84)
            writer.writerow({"record_code": f"CANARY-code-{i}", "patient_name": f"CANARY-name-{i}", "notes": f"CANARY-note-{i}",
                "group": "exposed" if exposed else "comparison", "outcome_event": int(event), "severity": int(severe),
                "age": "invalid" if n == 200 and i == 0 else 92 if i in (2, 4, 6) else age,
                "index_date": start, "event_date": start + timedelta(days=3 if protected_outcome else rng.randint(1, 7)) if event else "",
                "followup_date": start + timedelta(days=7 if protected_outcome else 7 + i % 28),
                "measure_before": baseline, "measure_after": max(0, round(baseline + rng.normalvariate(1, 4), 6))})


def certificates(folder):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=2))
            .not_valid_after(now + timedelta(hours=1)).sign(key, hashes.SHA256()))
    (folder / "test.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (folder / "test.key").write_bytes(key.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "test.crt", folder / "test.key")
    return key, context


def compare(left, right, path="result"):
    if isinstance(left, dict):
        assert left.keys() == right.keys(), path
        for k in left:
            compare(left[k], right[k], path + "/" + k)
    elif isinstance(left, list):
        assert len(left) == len(right), path
        for i, v in enumerate(left):
            compare(v, right[i], f"{path}/{i}")
    elif isinstance(left, float):
        assert math.isclose(left, right, abs_tol=1e-9, rel_tol=0), (path, left, right)
    else:
        assert left == right, (path, left, right)


def check_parity(folder, observations):
    from evolab.clinical_browser import Session
    s = observations["state"]
    session = Session(s["locked"], s["salt"], s["min_cell"], s["literature"])
    review = session.call("file", {"format": "csv", "data_kind": "real", "attested": True}, (folder / "canaries.csv").read_bytes())
    issue = next(i for i in review["issues"] if i["field"] == "age")
    session.call("fix", {"row": issue["row"], "field": "age", "value": "45"})
    native = session.call("run", {"attested": True, "acknowledge_warnings": True})
    web = observations["result"]
    assert native["exact"]["comparison"]["adjusted"]["estimate"] is not None
    assert native["exact"]["flow"]["included"] == 200
    for key in ("flow", "table1", "incidence", "comparison", "paired", "missingness", "survival"):
        compare(native["exact"][key], web["exact"][key], key)
    compare(native["package"], web["package"], "package")


def run(folder, workspace, args):
    store = Store(workspace)
    fixtures(folder, 200, "canaries.csv")
    fixtures(folder, 20_000, "large.csv")
    fixtures(folder, 60, "protected-outcome.csv", protected_outcome=True)
    fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population":"adults", "exposure":"elevated marker",
              "comparison":"normal marker", "outcomes":"transfer", "time_frame":"seven days"}
    (folder / "study.json").write_text(json.dumps({"fields": fields, "protocol": APPROVED, "collection_fields": LOCKED["collection_fields"]}))
    # A second signed researcher exercises export and deletion without wiping
    # the clinical researcher's files before we inspect them for canaries.
    lab_email = "lab-fixture@example.test"
    lab_store = Store(workspace / "users" / hashlib.sha256(lab_email.encode()).hexdigest())
    lab, _ = lab_demo.prepare(lab_store)
    filename, (_, contents) = next(iter(lab_demo.raw_files(data_kind="real").items()))
    (folder / filename).write_bytes(contents)
    (folder / "lab.json").write_text(json.dumps({"id": lab["id"], "filename": filename}))
    key, ssl_context = certificates(folder)
    token = jwt.encode({"email":"clinical-fixture@example.test","aud":[AUDIENCE],"iss":TEAM,
                        "exp":int(time.time()) + 600, "type":"app"}, key, algorithm="RS256", headers={"kid":"fixture"})
    lab_token = jwt.encode({"email": lab_email, "aud": [AUDIENCE], "iss": TEAM, "exp": int(time.time()) + 600,
                            "type": "app"}, key, algorithm="RS256", headers={"kid": "fixture"})
    # Reserve the actual listening socket so selection of a free port cannot race another process.
    http = ThreadingHTTPServer(("127.0.0.1",0), None)
    http.socket = ssl_context.wrap_socket(http.socket, server_side=True)
    port = http.server_port
    env = access_environment(EVOLAB_ALLOWED_HOSTS=f"127.0.0.1:{port}", EVOLAB_REQUESTS_PER_MINUTE="500",
                             EVOLAB_ENCRYPTED_LAB_STORAGE="1")
    bodies, wire, access_logs = [], [], io.StringIO()
    edge_cookie = secrets.token_hex(20)
    (folder/"test.cookie").write_text(edge_cookie)
    lab_cookie = secrets.token_hex(20)
    (folder/"lab.cookie").write_text(lab_cookie)
    started = threading.Event()

    def fixture_server(address, handler):
        class SignedEdge(handler):
            def do_GET(self):
                if self.path == "/cdn-cgi/access/logout":
                    self.send(b"Fixture signed out.", "text/plain")
                else:
                    super().do_GET()

            def parse_request(self):
                if not super().parse_request():
                    return False
                if self.headers.get("Cookie") == "ClinicalFixture=" + edge_cookie:
                    self.headers["Cf-Access-Jwt-Assertion"] = token
                elif self.headers.get("Cookie") == "ClinicalFixture=" + lab_cookie:
                    self.headers["Cf-Access-Jwt-Assertion"] = lab_token
                if self.command == "POST":
                    raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                    bodies.append(raw)
                    self.rfile = io.BytesIO(raw)
                return True
        http.RequestHandlerClass = SignedEdge
        started.set()
        return http

    lock_replay = LockReplay("clinical")

    def public_source(req, **kwargs):
        url = urlsplit(req.full_url)
        wire.append(req.full_url.encode() + (req.data or b""))
        if url.hostname == "api.openai.com":
            body = json.loads(req.data)
            reply = (analysis_response(body) or lock_replay.response(body)) if body.get("tools") else {
                "status":"completed","model":"test-model","output":[{"type":"message","content":[
                {"type":"output_text","text":json.dumps(fields)}]}]}
        elif url.hostname == "clinicaltrials.gov":
            reply = {"studies":[]}
        elif url.hostname == "eutils.ncbi.nlm.nih.gov":
            reply = {"esearchresult":{"count":"0","idlist":[]}}
        else:
            raise AssertionError("Unexpected public data host")
        return io.BytesIO(json.dumps(reply).encode())

    child_env = {key: os.environ[key] for key in ("HOME", "PATH", "TMPDIR", "LANG", "CLINICAL_CDP_DEBUG") if key in os.environ}
    if args.debug:
        child_env["CLINICAL_CDP_DEBUG"] = "1"
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER":"openai", "OPENAI_API_KEY":"fixture-only",
                                                   "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER":"60",
                                                   "MPLCONFIGDIR":str(folder / "mpl")}, clear=True))
        stack.enter_context(patch.object(server, "ThreadingHTTPServer", fixture_server))
        stack.enter_context(patch.object(egress, "open", wraps=egress.open))
        provider = stack.enter_context(patch.object(ai_gateway,"_transport",wraps=ai_gateway._transport))
        stack.enter_context(patch.object(egress,"build_opener")).return_value.open.side_effect = public_source
        guards = [stack.enter_context(patch(target, side_effect=AssertionError("Unexpected server network connection")))
                  for target in ("urllib.request.urlopen", "socket.socket.connect", "socket.socket.connect_ex", "socket.socket.sendto",
                                 "socket.getaddrinfo", *(["socket.socket.sendmsg"] if hasattr(socket.socket, "sendmsg") else []))]
        stack.enter_context(redirect_stderr(access_logs))
        thread = threading.Thread(target=server.serve, args=(store,port), kwargs={"hosting_options":{
            "env":env, "fetch_keys":lambda _: signing_keys(("fixture",key))}}, daemon=True)
        # Exercise the signed Linux deployment gate on every developer platform.
        with patch.object(hosting, "platform", "linux"):
            thread.start()
            assert started.wait(20), "Server did not start"
        command = ["node", str(Path(__file__).with_suffix(".cjs")), str(folder), f"https://127.0.0.1:{port}", args.chrome]
        if args.evidence:
            args.evidence.mkdir(parents=True, exist_ok=True)
            command.append(str(args.evidence))
        try:
            subprocess.run(command, check=True, timeout=240, env=child_env)
        finally:
            http.shutdown()
            thread.join(10)
        for guard in guards:
            guard.assert_not_called()
        assert provider.called, "Missing test AI request for Ask"
    observations = json.loads((folder / "observations.json").read_text())
    private_effects = [value.encode() for value in observations["privateEffectTokens"]]
    for candidate in [*bodies, *wire, access_logs.getvalue().encode()]:
        assert not MARKERS.search(candidate), "Canary in transport or log"
        assert not any(token in candidate for token in private_effects), "Protected effect in transport or log"
    for file in workspace.rglob("*"):
        if file.is_file() and not file.is_symlink():
            data = file.read_bytes()
            assert not MARKERS.search(data), "Canary persisted in workspace"
            assert not any(token in data for token in private_effects), "Protected effect persisted in workspace"
    assert not lab_store.root.exists(), "Deleted lab account workspace still present"
    with ZipFile(folder / "evolab-account.zip") as archive:
        assert archive.testzip() is None
        assert json.loads(archive.read("account.json"))["email"] == lab_email
        prefix = "workspace/research/" + lab["id"] + "/"
        for area in ("lab/real/datasets/", "lab/real/runs/", "manuscripts/"):
            assert any(name.startswith(prefix + area) for name in archive.namelist()), area
        assert any(name.startswith("README") for name in archive.namelist())
        assert not any("clinical-results/" in name for name in archive.namelist())
    assert lab_email not in access_logs.getvalue() and "clinical-fixture@example.test" not in access_logs.getvalue()
    check_parity(folder, observations)
    timings = observations["timings"]
    print("Parity passed. CDP requests:", len(observations["requests"]), "HTTP bodies:", len(bodies), "Timings (seconds):", timings)
    if args.evidence:
        (args.evidence / "clinical-network.json").write_text(json.dumps({"requests":observations["requests"], "seconds":timings},indent=2)+"\n")
    for key, seconds in {"cold":20, "warm":3, "n200":3, "n20000":15}.items():
        assert timings[key] <= seconds, f"{key}: {timings[key]:.2f}s exceeded {seconds}s"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", default=os.getenv("CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
    parser.add_argument("--workspace-copy", type=Path, help="Copy an existing source workspace to the temporary test directory before startup")
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--debug", action="store_true", help="Use CDP to inspect worker exceptions on synthetic fixtures")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name).resolve()
        workspace = folder / "workspace"
        if args.workspace_copy:
            shutil.copytree(args.workspace_copy, workspace, symlinks=True)
        run(folder, workspace, args)
