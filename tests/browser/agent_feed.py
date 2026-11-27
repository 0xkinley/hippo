"""Exercise the nested agent feed in headless Chrome using a synthetic project and recorded Responses."""
import argparse
from contextlib import ExitStack, redirect_stderr
from http.server import ThreadingHTTPServer
import io
import json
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
import design_demos
import analysis_demos
from evolab import egress, lifecycle, literature_http, pubmed_review, server
from evolab.agents import evo
from evolab.storage import Store
from scripts.run_agent_evals import Replay
from scripts.eval_search_strategy import LiteratureReplay
from scripts import eval_claims, eval_panel


def run(temp, chrome, evidence, search, design=None, analysis=None, panel=None, claims=False):
    store = Store(temp / "workspace")
    ready = threading.Event()
    browser_env = {key: os.environ[key] for key in ("HOME", "PATH", "TMPDIR", "LANG") if key in os.environ}
    environment = {"EVOLAB_AI_PROVIDER": "openai", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "100",
                   "EVOLAB_AI_DAILY_USD_PER_USER": "20", "MPLCONFIGDIR": str(temp / "mpl")}

    with ExitStack() as stack:
        if claims:
            project, _, replay = eval_claims.demo(store, stack)
            environment["EVOLAB_AI_MODEL_STRONG"] = "gpt-4.1"
        elif panel:
            project, replay = eval_panel.demo(store, panel)
            environment["EVOLAB_AI_MODEL_STRONG"] = "gpt-4.1"
        elif analysis:
            project, replay = analysis_demos.seed(store, analysis)
        elif design:
            project, replay = design_demos.seed(store, design)
            environment["EVOLAB_AI_MODEL_STRONG"] = "gpt-4.1"
        elif search:
            case = next(c for c in json.loads((ROOT / "evals/agents/project-summary.json").read_text())
                        if c["case"] == "clinical")
            project = lifecycle.create(store, case["question"], case["study_type"])
            fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population":"Adult ward patients",
                      "exposure":"Elevated admission lactate", "outcomes":"Transfer to intensive care"}
            lifecycle.confirm(store, project["id"], {"fields": fields, "query":"admission lactate AND intensive care transfer"})
            literature = LiteratureReplay("clinical-demo")
            stack.enter_context(patch.object(pubmed_review, "_get", literature.pubmed))
            stack.enter_context(patch.object(literature_http, "read", literature.europe))
            parent = iter(json.loads((ROOT / "tests/agent_fixtures/search/orchestration.json").read_text()))

            def replay(method, url, payload, timeout):
                if "Choose specialists according to the request." in payload["instructions"]:
                    return next(parent)
                return literature.model(method, url, payload, timeout)
        else:
            project, _ = lab_demo.prepare(store)
            replay = Replay("cardio")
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
            mode = "panel-" + panel if panel else "analysis-" + analysis if analysis else design or ("search" if search else "summary")
            if claims:
                mode = "claims"
            command = ["node", str(Path(__file__).with_suffix(".cjs")), chrome, str(temp / "chrome"),
                       f"http://127.0.0.1:{http.server_port}", project["id"], mode]
            if evidence:
                evidence.mkdir(parents=True, exist_ok=True)
                command.append(str(evidence))
            subprocess.run(command, check=True, timeout=120, env=browser_env)
        finally:
            http.shutdown()
            thread.join(5)
        network.assert_not_called()
        if claims:
            from evolab import manuscript
            state = manuscript.state(store, project)
            discussion = manuscript._section(state["draft"], "discussion")
            issue, = state["writing_reviews"]["claims"]["discussion"]["claims"]
            if discussion["status"] != "accepted" or not issue["dismissal"]["reason"] or issue["label"] != "unsupported":
                raise AssertionError("Expected a saved dismissal and accepted discussion.")
        if (search or design or analysis or panel) and evidence:
            parent_run, = evo._runs(lifecycle.project_dir(store, project["id"]) / "agents")
            children = [evo.runtime.load_run(store, project["id"], key) for key in parent_run["children"]]
            filename = {"cardio":"cardio-statistician.json", "clinical":"clinical-devils-advocate.json"}.get(design, "clinical-search.json")
            if analysis:
                filename = analysis + "-analysis.json"
            if panel:
                filename = panel + "-panel.json"
            expected = 3 if panel else 2 if analysis else 1
            if (parent_run["status"] != "done" or len(children) != expected
                    or any(child["status"] != "done" for child in children)):
                raise AssertionError("Expected a completed parent and specialist transcript.")
            (evidence / filename).write_text(json.dumps({"run":parent_run,"children":children},
                                                                      indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    default = os.getenv("CHROME_BIN") or shutil.which("chromium") or shutil.which("google-chrome") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    parser.add_argument("--chrome", default=default, help="Chrome or Chromium executable (or set CHROME_BIN).")
    parser.add_argument("--evidence", type=Path, help="Write the Paper desktop and Dark mobile screenshots here.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--design", choices=("cardio","clinical"), help="Replay the Statistician or Devil's advocate in the nested feed.")
    mode.add_argument("--search", action="store_true", help="Exercise the clinical search and human handoff to Know.")
    mode.add_argument("--analysis", choices=("cardio","clinical"), help="Replay both required post-save specialists.")
    mode.add_argument("--panel", choices=("cardio","clinical"), help="Launch the independent peer reviewers from the saved manuscript.")
    mode.add_argument("--claims", action="store_true", help="Check a saved discussion, review its evidence and dismiss a blocking claim.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp), args.chrome, args.evidence, args.search, args.design, args.analysis, args.panel, args.claims)
