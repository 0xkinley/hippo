// The lock endpoint checks the same saved draft again inside its project transaction.
function mountDesignSupport(project, host, live) {
  host.insertAdjacentHTML("afterend", '<section class="panel" data-design-review aria-label="Pre-lock review"></section>' +
    '<section class="panel" data-feasibility aria-label="Project feasibility"></section>');
  const panel = host.nextElementSibling;
  const base = lcPath(project.id, "/design");
  const visible = () => live() && panel.isConnected;
  const route = base + "/lock-review";
  const notes = {unreviewed:"Save this draft for the pre-lock review.", reviewing:"The pre-lock review is running.",
    needs_decision:"Record a decision and reason for each high-severity issue before locking.",
    ready:"The saved draft is ready for your lock decision.", unavailable:"AI review is unavailable. The design checks still apply.",
    incomplete:"The review reached a limit. Inspect its findings before locking.",
    retry:"The pre-lock review stopped. Retry it before locking."};
  let latest, timer, dirty = false, request = 0;

  function controls() {
    const lock = host.querySelector('button[value="lock"], [data-cd-lock]');
    if (!lock || !latest) return;
    const blocked = !dirty && ["reviewing","needs_decision"].includes(latest.state);
    if (blocked && !lock.disabled) { lock.disabled = true; lock.dataset.reviewDisabled = "1"; }
    if (!blocked && lock.dataset.reviewDisabled) { lock.disabled = false; delete lock.dataset.reviewDisabled; }
    const reviewing = latest.state !== "unavailable" && (dirty || ["unreviewed","retry"].includes(latest.state));
    lock.dataset.reviewMode = reviewing ? "review" : "lock";
    lock.textContent = reviewing ? "Review before lock" : (lock.hasAttribute("data-cd-lock") ? "Lock protocol" : "Lock design");
  }

  function paint(state) {
    if (!visible()) return;
    if (JSON.stringify(latest) !== JSON.stringify(state)) {
      const issues = state.issues.map(issue => '<section><h4>High severity · ' + escapeHTML(issue.field) + '</h4>' +
        (issue.earlier_draft ? '<p>Raised on an earlier draft of this design.</p>' : '') +
        '<p>' + escapeHTML(issue.observation) + '</p><blockquote>' + escapeHTML(issue.quote || 'Field left blank') +
        '</blockquote><p>' + escapeHTML(issue.fix) + '</p>' +
        (issue.decision ? '<p>Researcher decision · ' + escapeHTML(issue.decision.decision) + '. ' +
         escapeHTML(issue.decision.reason) + '</p>' :
         '<form data-issue="' + escapeHTML(issue.code) + '" data-run="' + escapeHTML(issue.run_id) + '">' +
         '<label>Decision<select name="decision"><option value="fixed">Fixed</option><option value="dismissed">Dismissed</option></select></label>' +
         '<label>Explain how you addressed the issue or why you dismissed it<textarea name="reason" maxlength="600" required></textarea></label>' +
         '<button type="submit" class="secondary">Record decision</button></form>') + '</section>').join("");
      const summary = state.locked ? (state.run_id ? "Review for the latest locked version." :
        "The latest version was locked without a completed pre-lock review.") : notes[state.state];
      panel.innerHTML = '<h3>Pre-lock review</h3><p role="status">' + escapeHTML(summary) + '</p>' +
        (issues ? '<p>Devil’s advocate · AI agent · check before relying</p>' + issues : '') + '<p role="alert"></p>';
    }
    latest = state;
    controls();
    clearTimeout(timer);
    if (state.state === "reviewing") timer = setTimeout(refresh, 1000);
  }

  async function refresh() {
    if (!visible()) return;
    const token = ++request;
    try {
      const state = await api(route);
      if (token === request) paint(state);
      return state;
    } catch (error) {
      if (visible() && token === request) {
        latest = null;
        panel.textContent = error.message;
        clearTimeout(timer);
        timer = setTimeout(refresh, 2500);
      }
    }
  }

  panel.addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.target, button = form.querySelector("button");
    button.disabled = true;
    try {
      const data = new FormData(form);
      const state = await api(route, {run_id:form.dataset.run, code:form.dataset.issue,
        decision:data.get("decision"), reason:data.get("reason")});
      ++request;
      paint(state);
    } catch (error) {
      if (visible()) panel.querySelector('[role="alert"]').textContent = error.message;
    } finally { button.disabled = false; }
  });
  host.addEventListener("input", () => { dirty = true; controls(); });
  const sheet = panel.nextElementSibling;
  void refresh();
  void mountFeasibility(project, sheet, visible);

  return {
    controls,
    edited() { dirty = true; controls(); },
    saved() { dirty = false; void refresh(); void mountFeasibility(project, sheet, visible); },
    async lock(payload) {
      const status = await refresh();
      if (!status) throw new Error("Reopen Design to check the current lock review.");
      if ((status.state === "unavailable" && (!dirty || !status.run_id)) ||
          (!dirty && ["ready","incomplete"].includes(status.state))) {
        return {saved:await api(base + "/lock", payload), locked:true};
      }
      if (!dirty && ["needs_decision","reviewing"].includes(status.state)) throw new Error(notes[status.state]);
      const saved = await api(base + "/save", payload);
      dirty = false;
      let warning;
      try {
        const state = await api(route);
        if (state.state === "retry" && state.run_id) {
          await api(lcPath(project.id, "/agents/" + state.run_id + "/retry"), {});
        } else if (state.state === "unreviewed") {
          if (!await evoStageTrigger(project.id, "design", "before_lock")) throw new Error("Could not start the review. Try Review before lock again.");
        }
      } catch (error) { warning = error.message; }
      await refresh();
      if (visible()) {
        const alert = panel.querySelector('[role="alert"]');
        if (warning && alert) alert.textContent = warning;
        panel.scrollIntoView({block:"nearest"});
      }
      return {saved, locked:false};
    }
  };
}
