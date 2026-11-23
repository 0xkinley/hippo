"use strict";

const playbackSeriesColors = ["#258b9b","#b76d3c","#8973bd","#4e976a","#b85e7c","#687fa8"];

function playbackSeriesColor(index) {
  const n = index % playbackSeriesColors.length;
  return "var(--lab-series-" + n + "," + playbackSeriesColors[n] + ")";
}

function playbackSymbol(index,x,y,open) {
  const shapes = [
    '<circle r="3.7"/>', '<path d="M0 -4.7L4.5 3.6H-4.5Z"/>',
    '<path d="M0 -4.7L4.5 0L0 4.7L-4.5 0Z"/>', '<rect x="-3.6" y="-3.6" width="7.2" height="7.2"/>',
    '<path d="M-1.5 -4.3H1.5V-1.5H4.3V1.5H1.5V4.3H-1.5V1.5H-4.3V-1.5H-1.5Z"/>',
  ];
  return '<g transform="translate(' + x + ' ' + y + ')" stroke="currentColor" stroke-width="' + (open ? 1.7 : 1) +
    '" fill="' + (open ? 'var(--lab-plot-bg,var(--card))' : 'currentColor') + '">' + shapes[index % shapes.length] + '</g>';
}

function playbackSeriesKey(index) {
  return '<svg class="lab-series-key" aria-hidden="true" width="14" height="14" viewBox="0 0 14 14" style="color:' +
    playbackSeriesColor(index) + '">' + playbackSymbol(index,7,7,false) + '</svg>';
}

function playbackTickLabel(number) {
  if (number === 0) return "0";
  if (Math.abs(number) < .001 || Math.abs(number) >= 10000) return number.toExponential(1);
  return String(Number(number.toPrecision(4)));
}

function playbackFacet(series, model, scale) {
  const x0 = 46, x1 = 382, y0 = 14, y1 = 134;
  const values = [0];
  for (const {group} of series) {
    for (const point of group.observations) values.push(point.effect);
    if (group.forecast) {
      values.push(group.effect);
      if (group.interval?.length === 2 && group.interval.every(Number.isFinite)) values.push(...group.interval);
    }
  }
  let lo = Math.min(...values), hi = Math.max(...values);
  if (lo === hi) { lo -= 1; hi += 1; }
  const range = hi-lo, exponent = 10 ** Math.floor(Math.log10(range/4));
  const step = ([1,2,2.5,5,10].find(n => n*exponent >= range/4) || 10) * exponent;
  const lowTick = Math.floor(lo/step), highTick = Math.ceil(hi/step);
  lo = lowTick * step;
  hi = highTick * step;
  const y = v => y1 - (y1-y0) * (v-lo)/(hi-lo);
  const x = d => model.day === 0 ? x0 : x0 + (x1-x0)*d/model.day;
  const grids = [];
  for (let i = lowTick; i <= highTick; i++) {
    const yy = y(i*step);
    grids.push('<line class="' + (i === 0 ? "lab-zero" : "lab-grid") + '" x1="' + x0 + '" x2="' + x1 +
      '" y1="' + yy + '" y2="' + yy + '" stroke="currentColor" opacity="' + (i === 0 ? ".48" : ".14") + '"/>' +
      '<text class="lab-tick" text-anchor="end" x="' + (x0-7) + '" y="' + (yy+4) + '">' +
      playbackTickLabel(i*step) + '</text>');
  }
  const ticks = model.day === 0 ? [0] : [0,model.day];
  const interior = (Number.isInteger(model.day) ? [1,2,3].map(i => Math.round(model.day*i/4)) :
    [model.day/2]).filter(d => d > 0 && d < model.day);
  for (const d of new Set([...ticks,...interior])) {
    const xx = x(d);
    grids.push('<line class="lab-axis" x1="' + xx + '" x2="' + xx + '" y1="' + (y1+5) + '" y2="' + (y1+9) +
      '" stroke="currentColor" opacity=".55"/><text class="lab-tick" x="' + xx + '" y="' + (y1+23) +
      '" text-anchor="middle">' + playbackTickLabel(d) + '</text>');
  }

  function mark(group,index,day,value,note,isForecast) {
    const xx = x(day), yy = y(value);
    let whisker = "";
    const interval = group.interval;
    if (isForecast && interval?.length === 2 && interval.every(Number.isFinite)) {
      const high = y(interval[1]), low = y(interval[0]);
      whisker = '<path d="M' + xx + ' ' + low + 'V' + high + 'M' + (xx-4) + ' ' + high + 'h8M' +
        (xx-4) + ' ' + low + 'h8" fill="none" stroke="currentColor" stroke-width="1.4"/>';
    }
    return '<g class="lab-mark" style="color:' + playbackSeriesColor(index) + '" data-reveal-day="' + day +
      '" data-revealed="false"' + (isForecast ? ' data-forecast' : '') + '><title>' +
      escapeHTML(group.displayName + ' · Day ' + mouseNumber(day) + ' · ' + mouseNumber(value) + ' ' + scale + ' · ' + note) +
      '</title>' + whisker + playbackSymbol(index,xx,yy,isForecast) + '</g>';
  }
  const marks = [];
  for (const {group,index} of series) {
    for (const o of group.observations) {
      marks.push(mark(group,index,o.day,o.effect,o.pmid ? "Published · PMID " + o.pmid : "Published measurement",false));
    }
    if (group.forecast) marks.push(mark(group,index,model.day,group.effect,
      group.conditional ? "Conditional forecast" : "Forecast",true));
  }
  const label = model.endpoint + ' versus reference group (' + scale + ')';
  return '<figure class="lab-facet"><figcaption class="lab-axis-title">' + escapeHTML(label) +
    '</figcaption><svg class="lab-chart" viewBox="0 0 412 182" width="100%" role="img" aria-label="' +
    escapeHTML(label + " by study day") + '" fill="currentColor" font-size="12">' + grids.join("") +
    '<line class="lab-cursor" data-figure-cursor data-x0="' + x0 + '" data-x1="' + x(model.day) +
    '" x1="' + x0 + '" x2="' + x0 + '" y1="' + (y0-5) + '" y2="' + (y1+5) +
    '" stroke="currentColor" opacity=".6" stroke-dasharray="3 3"/>' + marks.join("") +
    '<text class="lab-axis-label" x="' + ((x0+x1)/2) + '" y="177" text-anchor="middle">Study day</text></svg></figure>';
}

function playbackFigure(model) {
  const comparable = model.groups.filter(g => !g.reference);
  const series = comparable.map((group,index) => ({group,index})).filter(({group}) => group.observations.length || group.forecast);
  if (!series.length) return '<p class="lab-figure-empty">No observed effects or supported forecasts are available through day ' +
    escapeHTML(mouseNumber(model.day)) + '.</p>';
  const facets = new Map();
  for (const item of series) {
    const {group,index} = item;
    // A missing scale cannot establish comparability with another arm.
    const key = group.scale || index;
    if (!facets.has(key)) facets.set(key,[]);
    facets.get(key).push(item);
  }
  const forecasts = series.some(({group}) => group.forecast);
  const observed = series.some(({group}) => group.observations.length);
  const interval = series.some(({group}) => group.forecast && group.interval?.length === 2 && group.interval.every(Number.isFinite));
  const note = [observed && "Filled symbols show published measurements.", forecasts && (interval ?
    "Open symbols show forecasts with 95% prediction intervals where available." : "Open symbols show forecasts."),
    "The dashed cursor shows the playback day."].filter(Boolean).join(" ");
  return '<div class="lab-figure">' + Array.from(facets.values(),items =>
    playbackFacet(items,model,items[0].group.scale || "scale unspecified")).join("") +
    '<ul class="lab-series-list" aria-label="Plotted groups">' + series.map(({group,index}) =>
      '<li>' + playbackSeriesKey(index) + '<span>' + escapeHTML(group.displayName) + '</span></li>').join("") +
    '</ul><p class="lab-figure-note">' + note + '</p></div>';
}
