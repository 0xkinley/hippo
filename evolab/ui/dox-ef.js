"use strict";

const efFmt = x => x.toLocaleString(undefined,{maximumFractionDigits:1});
function efDelta(x) {
  return (x < 0 ? "−" : x > 0 ? "+" : "") + efFmt(Math.abs(x));
}

function efSource(r) {
  const title = escapeHTML(r.title);
  return /^https:\/\//.test(r.url) ? '<a href="' + escapeHTML(r.url) + '" target="_blank" rel="noopener noreferrer">' + title + '</a>' : title;
}

function simBenchmarkCard(check, detailHref) {
  if (!check) return "";
  const scope = check.studies === 1 ? "One external study only" : check.studies + " external studies";
  return '<section class="panel sim-benchmark" aria-labelledby="sim-benchmark-title"><div>' +
    '<h2 id="sim-benchmark-title">How well does this model predict?</h2>' +
    '<p>' + escapeHTML(check.label) + ' · ' + scope + ' · ' + escapeHTML(check.visits) +
    (check.visits === 1 ? ' visit' : ' visits') + '</p></div><dl>' +
    '<div><dt>Model error</dt><dd>' + efFmt(check.mae) + ' <small>EF points</small></dd></div>' +
    '<div><dt>Assuming no effect</dt><dd>' + efFmt(check.null_mae) + ' <small>EF points</small></dd></div></dl>' +
    '<p>Mean absolute error on held-out measurements. This dose-response model covers the drug alone.</p>' +
    '<details class="lc-disclosure"><summary>Show the validation receipts</summary><p>' + efSource(check.source) +
    '</p><a href="' + escapeHTML(detailHref) + '">Inspect the dose-response model and held-out visits' + uiIcon("arrow-up-right") + '</a></details></section>';
}

function efValidation(check, stamp = "SIMULATED – virtual mouse") {
  const first = check.visits[0];
  const rows = check.visits.map(v => '<tr><th scope="row">' + efFmt(v.day) + '</th><td>' + efFmt(v.dose) +
    '</td><td>' + efDelta(v.predicted_contrast) + '</td><td>' + efDelta(v.observed_contrast) +
    '</td><td>' + efDelta(v.error) + '</td></tr>').join("");
  const comparison = check.mae < check.null_mae ? "The fitted model had the smaller error on this study." :
    check.mae > check.null_mae ? "Predicting no drug effect had the smaller error on this study." : "Both approaches had the same average error.";
  return '<section class="ef-section" aria-labelledby="ef-check-title"><h2 id="ef-check-title">Test on a held-out study</h2>' +
    '<p>We froze the model and its predictions before reading these EF measurements. Each row compares the treated group with the saline group at the same visit.</p>' +
    '<p class="ef-citation">' + efSource(first) + '</p><div class="ef-table-wrap"><table><caption>Difference from saline, in EF percentage points. Predicted values: ' + escapeHTML(stamp) + '</caption>' +
    '<thead><tr><th>Day</th><th>Cumulative mg/kg</th><th>Predicted</th><th>Measured</th><th>Prediction − measurement</th></tr></thead><tbody>' +
    rows + '</tbody></table></div><p class="ef-small">' + escapeHTML(first.measurement_note || "") + '</p><p class="ef-verdict"><b>' + efFmt(check.mae) + ' points</b> mean absolute error across ' + check.visits.length +
    ' visits, compared with <b>' + efFmt(check.null_mae) + ' points</b> for predicting no drug effect. ' + comparison +
    ' These visits belong to the same study.</p><details><summary>Absolute EF and measurement sources</summary>' +
    check.visits.map(v => '<p>Day ' + efFmt(v.day) + ' · Predicted EF ' + efFmt(v.predicted_ef) + '% · Measured drug group ' +
      efFmt(v.treated) + '% · Measured control ' + efFmt(v.control) + '%. ' + escapeHTML(v.locator) + '</p>').join('') +
    '<p>Mean absolute error in absolute EF was ' + efFmt(check.absolute_ef_mae) + ' points. These predictions used the training reference EF.</p></details></section>';
}

function efMethods(data) {
  const studies = new Map();
  for (const r of data.training) {
    if (!studies.has(r.study)) studies.set(r.study,[]);
    studies.get(r.study).push(r);
  }
  const sources = Array.from(studies.values(),rs => '<details><summary>' + escapeHTML(rs[0].title) + ' · ' + rs.length +
    (rs.length === 1 ? ' comparison' : ' comparisons') + '</summary><p>' + efSource(rs[0]) + '</p>' +
    rs.map(r => '<p>Day ' + efFmt(r.day) + ' · ' + efFmt(r.dose) + ' mg/kg cumulative · Drug ' + efFmt(r.treated) +
      '% · Control ' + efFmt(r.control) + '%. ' + escapeHTML(r.locator) + ' ' + escapeHTML(r.notes || "") + '</p>').join("") + '</details>').join("");
  return '<section class="ef-section"><h2>Model and training measurements</h2><p>' + data.studies + ' training studies supplied ' +
    data.training.length + ' treated-versus-control group comparisons. Repeated measurements from one publication share its total weight.</p>' +
    '<details><summary>Equation, assumptions and scope</summary><p>At each dose, EF loss builds gradually. The model adds the contributions of all doses already given. ' +
    'The curve assumes a common response across mice and protocols. It cannot represent recovery, stress interactions, or individual variability.</p>' +
    '<p class="ef-formula">EF(t) = reference − slope × Σ doseᵢ [1 − exp(−(t − dayᵢ) / τ)]</p><p>Reference EF ' + efFmt(data.model.reference) +
    '%, slope ' + data.model.slope.toPrecision(3) + ' EF points per mg/kg, onset time τ ' + efFmt(data.model.onset) +
    ' days. Predictions are bounded to 0–100%. Reference EF is the training average across control groups.</p><p>' + escapeHTML(data.protocol.fit) +
    '</p><p>Model fingerprint <code>' + escapeHTML(data.fingerprint.slice(0,16)) + '</code></p></details>' + sources + '</section>';
}

function efScheduleLabel(s) {
  const dates = s.days;
  if (dates.length === 1) return "Single administration on day " + efFmt(dates[0]);
  if (dates.length > 1 && dates.slice(1).every((d,i) => d-dates[i] === 7)) return dates.length + " weekly administrations";
  if (dates.length > 1 && dates.slice(1).every((d,i) => d-dates[i] === 1)) return dates.length + " daily administrations";
  return "Administrations on days " + dates.map(efFmt).join(", ");
}

function efAxes(data, pts) {
  const last = pts.at(-1).day;
  const fits = [data.model,...data.sensitivity];
  const lower = Math.min(...data.training.map(r=>r.treated),...fits.map(m=>Math.max(0,m.reference-m.slope*data.max_dose)));
  const upper = Math.max(...data.training.map(r=>r.treated),...fits.map(m=>m.reference));
  const lo = Math.max(0,Math.floor((lower-2)/5)*5), hi = Math.min(100,Math.ceil((upper+2)/5)*5);
  const x = d => 48+486*d/last, y = ef => 18+170*(hi-ef)/(hi-lo);
  return {lo,hi,x,y,last};
}

function efChart(data, scenario) {
  const pts=scenario.points, {lo,hi,x,y,last}=efAxes(data,pts);
  const path = (list,key) => list.map((p,i) => (i?"L":"M")+x(p.day).toFixed(2)+" "+y(p[key]).toFixed(2)).join(" ");
  const band = Object.hasOwn(pts[0],"low") ? '<path class="ef-band" d="' + path(pts,"high") + ' ' + path([...pts].reverse(),"low").replace("M","L") + 'Z"/>' : '';
  const ticks = [];
  const yStep = Math.max(5,Math.ceil((hi-lo)/5/5)*5);
  for(let v=lo;v<=hi;v+=yStep) ticks.push('<line class="ef-grid" x1="48" x2="534" y1="'+y(v)+'" y2="'+y(v)+'"/><text x="40" y="'+(y(v)+4)+'" text-anchor="end">'+v+'</text>');
  for(const d of new Set([0,...[1,2,3].map(n=>Math.round(last*n/4)),last])) ticks.push('<text x="'+x(d)+'" y="211" text-anchor="middle">'+efFmt(d)+'</text>');
  return '<svg viewBox="0 0 556 238" class="ef-chart" role="img" aria-label="Predicted group mean ejection fraction versus days since the first dose. ' +
    escapeHTML(scenario.data_kind || "SIMULATED – virtual mouse") + '">' +
    '<text x="48" y="12">EF (%)</text>' + ticks.join("") + band + '<line class="ef-reference" x1="48" x2="534" y1="'+
    y(data.model.reference)+'" y2="'+y(data.model.reference)+'"/><path class="ef-curve" d="'+path(pts,"ef")+'"/>' +
    scenario.observations.map(o=>'<circle class="ef-observed" cx="'+x(o.day)+'" cy="'+y(o.ef)+'" r="3.5"><title>Training mean · '+efFmt(o.ef)+'% · '+escapeHTML(o.study)+'</title></circle>').join("") +
    scenario.doses.filter(([,mg]) => mg>0).map(([d])=>'<path class="ef-dose-mark" d="M'+(x(d)-3)+' 193l3 -5 3 5Z"/>').join("") +
    '<line data-ef-cursor class="ef-cursor" y1="18" y2="188"/><circle data-ef-dot class="ef-dot" r="4"/>' +
    '<text x="291" y="233" text-anchor="middle">Days since first dose</text></svg>';
}

async function openDoxEF(project,live) {
  const apiPath = lcPath(project.id,"/simulate/dose-response");
  const data = await api(apiPath);
  if (!live()) return;
  content.innerHTML = lcHeader(project,"See how the drug dose might change heart function.","simulate") + '<div id="m2-sim-stage"><div class="ef-lab">' +
    '<section aria-labelledby="ef-title" class="ef-section"><a class="ef-back" href="' + lcHref(project.id,"simulate") +
    '">' + uiIcon("arrow-left") + 'Locked study and measurements</a><h2 id="ef-title">Ejection fraction over time</h2><p>The line estimates the average ejection fraction in mice receiving doxorubicin alone. Changing the dose recalculates the line using an equation fitted to published mouse studies. Circles mark doses and visits with actual study measurements.</p>' +
    '<div class="ef-controls"><label>Administration schedule<select data-ef-schedule>' + data.schedules.map((s,i)=>'<option value="'+i+'">'+
    escapeHTML(efScheduleLabel(s))+'</option>').join("")+'</select></label><label>Planned total dose (mg/kg)<input type="number" data-ef-total min="0" step="any"></label>' +
    '<label class="ef-slider-label">Adjust total dose<input data-ef-dose type="range" min="0" step="0.1"></label></div>' +
    '<p class="ef-small" data-ef-schedule-note></p><p role="status" data-ef-status></p><div data-ef-result></div>' +
    '<p class="ef-small">On the separate test study, the average error in the drug effect was ' + efFmt(data.validation.mae) +
    ' EF points. <a href="#ef-check-title" data-ef-jump>See measured and predicted effects</a></p></section>' +
    efValidation(data.validation, data.scenario.data_kind) + efMethods(data) + '</div></div>';
  const root = content.querySelector(".ef-lab"), select=root.querySelector("[data-ef-schedule]");
  const total=root.querySelector("[data-ef-total]"), dose=root.querySelector("[data-ef-dose]"), status=root.querySelector("[data-ef-status]");
  const result=root.querySelector("[data-ef-result]"), note=root.querySelector("[data-ef-schedule-note]");
  let scenario = data.scenario, step = scenario.points.length-1, timer=0, debounce=0, serial=0;
  function controls() {
    const s=data.schedules[Number(select.value)], limit=Math.min(data.max_dose,data.max_injection/Math.max(...s.fractions));
    dose.max=total.max=String(Math.round(limit*1e6)/1e6);
    note.textContent = "Administration days · " + s.days.map(efFmt).join(", ") + ". Available total dose for this schedule · 0–" + efFmt(limit) +
      " mg/kg total. The curve extends to some doses and days without measurements for this schedule.";
  }
  function stop() {
    clearInterval(timer); timer=0;
    const play=result.querySelector("[data-ef-play]");
    if (play) play.textContent=window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "Next visit" : "Play";
    const mouse = result.querySelector(".sim-illustration");
    if (mouse) mouse.dataset.heartActivity = "still";
  }
  function updateDay() {
    const p=scenario.points[step], pts=scenario.points;
    const axes=efAxes(data,pts);
    const x=axes.x(p.day), y=axes.y(p.ef);
    const cursor=result.querySelector("[data-ef-cursor]"),dot=result.querySelector("[data-ef-dot]");
    cursor.setAttribute("x1",x);cursor.setAttribute("x2",x);dot.setAttribute("cx",x);dot.setAttribute("cy",y);
    result.querySelector("[data-ef-day]").value=step;
    result.querySelector("[data-ef-day-value]").textContent="Day "+efFmt(p.day);
    result.querySelector("[data-ef-value]").textContent=efFmt(p.ef)+"%";
    const mouse = result.querySelector(".sim-illustration");
    mouse.dataset.heartActivity = timer ? "playing" : "still";
    mouse.style.setProperty("--heart-glow", Math.min(1, Math.abs(p.contrast) / 25));
    mouse.style.setProperty("--heart-range", Math.min(1, Math.abs((p.high ?? p.ef) - (p.low ?? p.ef)) / 50));
    result.querySelector("[data-ef-change]").textContent=efDelta(p.contrast)+" points from the control reference · "+efFmt(p.cumulative)+" mg/kg given by this day";
  }
  function render() {
    stop();
    result.innerHTML='<div class="ef-output"><div class="ef-chart-box"><p class="sim-stamp">' +
      escapeHTML(scenario.data_kind) + '</p>' + efChart(data,scenario) +
      '<p class="ef-legend"><span>Model EF</span><span>Control reference</span>' + (scenario.observations.length ? '<span>Measured at this schedule</span>' : '') +
      '</p></div><div class="ef-readout">' + virtualMouseIllustration(true) +
      '<small>Predicted mean EF</small><strong data-ef-value></strong><p data-ef-change></p></div></div>' +
      '<div class="ef-scrubber"><button type="button" data-ef-play>' + (window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "Next visit" : "Play") + '</button><label><output data-ef-day-value></output><input data-ef-day aria-label="Observation day" type="range" min="0" max="'+(scenario.points.length-1)+'" step="1"></label></div>' +
      (data.sensitivity.length ? '<p class="ef-small">The band shows how the curve changes when each training study is left out. It represents sensitivity to the training studies. Triangles mark dose days.</p>' : '');
    step=Math.min(step,scenario.points.length-1);updateDay();
  }
  function reload() {
    stop();clearTimeout(debounce);
    const id=++serial, amount=total.valueAsNumber;
    if(!total.value || !Number.isFinite(amount) || amount<0 || amount>Number(total.max)) {
      status.textContent="Enter a total dose from 0 to "+efFmt(Number(total.max))+" mg/kg for this schedule.";
      result.hidden=true;return;
    }
    dose.value=amount;status.textContent="Updating curve…";result.hidden=true;
    debounce=setTimeout(async()=>{
      try {
        const next=await api(apiPath,{schedule:Number(select.value),total:amount});
        if(id!==serial || !live()) return;
        scenario=next;status.textContent="";result.hidden=false;render();
      } catch(err) {if(id===serial && live())status.textContent=err.message;}
    },100);
  }
  select.addEventListener("change",()=>{controls();total.value=data.schedules[Number(select.value)].original_dose;reload();});
  total.addEventListener("input",reload);
  dose.addEventListener("input",()=>{total.value=dose.value;reload();});
  result.addEventListener("input",e=>{if(e.target.matches("[data-ef-day]")){stop();step=Number(e.target.value);updateDay();}});
  result.addEventListener("click",e=>{
    if(!e.target.closest("[data-ef-play]")) return;
    if(timer){stop();return;}
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      step = (step + 1) % scenario.points.length;
      updateDay();
      return;
    }
    if(step===scenario.points.length-1)step=0;
    timer=setInterval(()=>{if(!live() || step>=scenario.points.length-1){stop();return;}step++;updateDay();},750);
    updateDay();e.target.textContent="Pause";
  });
  root.querySelector("[data-ef-jump]").addEventListener("click",e=>{
    e.preventDefault();
    const heading=root.querySelector("#ef-check-title");
    heading.tabIndex=-1;heading.focus();heading.scrollIntoView({block:"start"});
  });
  select.value=String(scenario.schedule); controls();total.value=dose.value=scenario.total;render();
}
