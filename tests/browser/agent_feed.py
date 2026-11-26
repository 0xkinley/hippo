"""Exercise the nested agent feed in headless Chrome using a synthetic project and recorded Responses."""
import argparse
from contextlib import ExitStack, redirect_stderr
from http.server import ThreadingHTTPServer
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import lab_demo
from evolab import egress, server
from evolab.agents import evo
from evolab.storage import Store
from scripts.run_agent_evals import Replay


def run(temp, chrome, evidence):
    store = Store(temp / "workspace")
    project, _ = lab_demo.prepare(store)
    ready = threading.Event()
    browser_env = {key: os.environ[key] for key in ("HOME", "PATH", "TMPDIR", "LANG") if key in os.environ}
    replay = Replay("cardio")
    environment = {"EVOLAB_AI_PROVIDER": "openai", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "100",
                   "EVOLAB_AI_DAILY_USD_PER_USER": "20", "MPLCONFIGDIR": str(temp / "mpl")}

    with ExitStack() as stack:
        http = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), None))

        def fixture_server(address, handler):
            http.RequestHandlerClass = handler
            ready.set()
            return http

        stack.enter_context(patch.dict(os.environ, environment, clear=True))
        stack.enter_context(patch.object(evo, "AGENT_SEND", replay))
        stack.enter_context(patch.object(server, "ThreadingHTTPServer", fixture_server))
        network = stack.enter_context(patch.object(egress, "open", side_effect=AssertionError("Unexpected egress")))
        stack.enter_context(redirect_stderr(io.StringIO()))
        thread = threading.Thread(target=server.serve, args=(store, http.server_port), daemon=True)
        thread.start()
        if not ready.wait(10):
            raise AssertionError("The fixture server did not start.")
        try:
            command = ["node", str(Path(__file__).with_suffix(".cjs")), chrome, str(temp / "chrome"),
                       f"http://127.0.0.1:{http.server_port}", project["id"]]
            if evidence:
                evidence.mkdir(parents=True, exist_ok=True)
                command.append(str(evidence))
            subprocess.run(command, check=True, timeout=120, env=browser_env)
        finally:
            http.shutdown()
            thread.join(5)
        network.assert_not_called()
        assert replay.calls > 0, "The feed did not use the recorded gateway responses."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    default = os.getenv("CHROME_BIN") or shutil.which("chromium") or shutil.which("google-chrome") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    parser.add_argument("--chrome", default=default, help="Chrome or Chromium executable (or set CHROME_BIN).")
    parser.add_argument("--evidence", type=Path, help="Write the Paper desktop and Dark mobile screenshots here.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp), args.chrome, args.evidence)
