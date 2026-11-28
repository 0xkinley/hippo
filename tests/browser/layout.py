"""Run the Playwright geometry checks against a disposable, offline hippo workspace."""
import argparse
from contextlib import ExitStack, redirect_stderr
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def run(args, temp):
    source = args.source.resolve()
    sys.path[:0] = [str(source), str(source / "tests"), str(source / "tests/browser")]
    from evolab import egress, lifecycle, server
    from evolab.storage import Store, write_json
    from scripts import eval_panel
    import design_demos

    store = Store(temp / "workspace")
    ready = threading.Event()
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"EVOLAB_AI_PROVIDER": "off", "MPLCONFIGDIR": str(temp / "mpl")}, clear=True))
        network = stack.enter_context(patch.object(egress, "open", side_effect=AssertionError("Unexpected network request")))
        lab = eval_panel.seed(store, "cardio")
        lab = lifecycle.load(store, lab["id"])
        lab["stages"].pop("frame", None)  # Exercise the existing-workspace migration.
        write_json(lifecycle.project_dir(store, lab["id"]) / "project.json", lab)
        chart, _ = design_demos.seed(store, "clinical")
        # A recorded nested run exercises real summary, step and receipt controls.
        replay = json.loads((source / "docs/reviews/milestone-7/clinical-search.json").read_text())
        folder = lifecycle.project_dir(store, chart["id"]) / "agents"
        for record in [replay["run"], *replay["children"]]:
            write_json(folder / (record["id"] + ".json"), record)
        if args.public_routes:
            from public_route_fixtures import seed
            public_ids = seed(store)
        http = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), None))

        def fixture_server(address, handler):
            http.RequestHandlerClass = handler
            ready.set()
            return http

        stack.enter_context(patch.object(server, "ThreadingHTTPServer", fixture_server))
        stack.enter_context(redirect_stderr(io.StringIO()))
        thread = threading.Thread(target=server.serve, args=(store, http.server_port), daemon=True)
        thread.start()
        try:
            if not ready.wait(10):
                raise RuntimeError("Fixture server did not start")
            command = ["node", str(Path(__file__).with_suffix(".cjs")), f"http://127.0.0.1:{http.server_port}",
                       chart["id"], lab["id"], args.chrome, args.capture, str(args.screenshots.resolve())]
            if args.public_routes:
                public_ids.update(lab=lab["id"], chart=chart["id"])
                command = ["node", str(Path(__file__).with_name("public-routes.cjs")),
                           f"http://127.0.0.1:{http.server_port}", args.chrome, json.dumps(public_ids)]
            return subprocess.run(command, check=False, env=args.browser_env, timeout=300).returncode
        finally:
            http.shutdown()
            thread.join(5)
            network.assert_not_called()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", default=os.getenv("CHROME_BIN", ""), help="Optional Chrome or Chromium executable.")
    parser.add_argument("--public-routes", action="store_true", help="Check archive routes, examples, settings and the tour in a real browser.")
    parser.add_argument("--source", type=Path, default=ROOT, help="Use another checkout to capture the historical baseline.")
    parser.add_argument("--capture", choices=("before", "after"), default="", help="Save comparative screenshots; before reports historical failures.")
    parser.add_argument("--screenshots", type=Path, default=ROOT / "docs/reviews/ui-icons")
    args = parser.parse_args()
    args.browser_env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG", "PLAYWRIGHT_BROWSERS_PATH") if k in os.environ}
    if args.capture != "before":
        subprocess.run(["node", "--test", str(ROOT / "tests/test_lucide.cjs")], check=True)
    with tempfile.TemporaryDirectory() as directory:
        sys.exit(run(args, Path(directory)))
