const byId = id => document.getElementById(id);
const pretty = value => String(value ?? '').replaceAll('_', ' ').replaceAll('-', ' ').replace(/^\w/, c => c.toUpperCase());
const names = {passed: 'Passed', blocked: 'Blocked', timed_out: 'Timed out', failed: 'Failed',
  cannot_verify: 'Cannot verify', unverified: 'Unverified', pass: 'Pass', fail: 'Fail',
  used: 'Used', not_seen: 'Not seen', optional: 'Optional', not_exposed: 'Not exposed'};
const assessmentNames = {delivery: 'Delivery outcome', workflow: 'ADL adherence', evidence: 'Evidence quality'};
const coverageNames = {complete: 'Complete usage', partial: 'Partial usage', coordinator_only: 'Coordinator only',
  unavailable: 'Usage unavailable'};
const counter = new Intl.NumberFormat();
const compact = new Intl.NumberFormat(undefined, {notation: 'compact', maximumFractionDigits: 1});
const dateFormat = new Intl.DateTimeFormat(undefined, {month: 'short', day: 'numeric'});
const fullDate = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'});
let records = {local: [], examples: []};
let source = null;
let metric = 'runtime';
let activeView = 'overview';
let page = 1;
const pageSize = 6;
let selected = null;
let pair = [null, null];
let detailOrigin = null;
let refreshing = false;
let cohortChosen = false;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined && text !== null) element.textContent = text;
  if (className) element.className = className;
  return element;
}
function badge(status) {
  const value = node('span', names[status] ?? pretty(status), 'badge');
  value.dataset.status = status;
  return value;
}
function numeric(value, short = false) {
  return Number.isFinite(value) ? (short ? compact : counter).format(value) : '—';
}
function duration(value) {
  if (!Number.isFinite(value)) return '—';
  const total = Math.max(0, Math.round(value));
  return total < 60 ? total + 's' : Math.floor(total / 60) + ':' + String(total % 60).padStart(2, '0');
}
function when(date, short = false) {
  const time = new Date(date ?? '');
  return Number.isFinite(time.valueOf()) ? (short ? dateFormat : fullDate).format(time) : '—';
}
function label(run) {
  const profiles = { 'sol-only': 'Sol only', 'sol-astra': 'Sol + Astra', 'sol-terra': 'Sol + Terra',
    'sonnet-only': 'Sonnet 5.5 only', 'sonnet-opus': 'Sonnet 5.5 + Opus 5.5',
    'cross-sonnet-control': 'Sonnet · bridge control', 'cross-sonnet-hydrogen': 'Sonnet + Hydrogen',
    'cross-sol-hydrogen': 'Sonnet + Sol + Hydrogen',
    'cross-hydrogen-hydrogen': 'Sonnet + Hydrogen implementer and auditor' };
  if (run.profile) return profiles[run.profile] ?? pretty(run.profile);
  if (run.model) return run.model.replace(/^gpt-/i, 'GPT‑');
  return pretty(run.product) || 'Unknown model';
}
function product(run) {
  if (run.product === 'codex-cli') return 'Codex CLI';
  return pretty(run.product) || 'Unknown product';
}
function median(values) {
  const items = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (!items.length) return null;
  const middle = Math.floor(items.length / 2);
  return items.length % 2 ? items[middle] : (items[middle - 1] + items[middle]) / 2;
}
function pick(key, group) {
  selected = key;
  paint();
  const control = document.querySelector(group + ' [data-run-key="' + CSS.escape(key) + '"]');
  control?.focus();
}
function resetFilters() {
  for (const id of ['product', 'outcome', 'query', 'scenario', 'cohort']) byId(id).value = '';
  cohortChosen = false;
  pair = [null, null];
}
function scenarioRuns() {
  const scenario = byId('scenario').value;
  return (records[source] ?? []).filter(run => !scenario || run.scenario === scenario);
}
// Runs are only comparable inside one scenario, rubric, routing text and ADL revision.
function scoped() {
  const group = byId('cohort').value;
  return scenarioRuns().filter(run => !group || run.cohort === group);
}
function eligibleForPair(run) {
  // Examples are treated as inspectable by the catalog, including synthetic failures.
  return run.comparable && run.result === 'passed';
}
function options(id, values, empty, format) {
  const select = byId(id);
  const previous = select.value;
  select.replaceChildren(new Option(empty, ''), ...values.map(value => new Option(format(value), value)));
  if (values.includes(previous)) select.value = previous;
}
function updateFilters() {
  const runs = records[source] ?? [];
  const products = new Map(runs.map(run => [run.product, product(run)]));
  options('product', [...products.keys()].filter(Boolean).sort(), 'All products', value => products.get(value));
  options('outcome', [...new Set(runs.map(run => run.result).filter(Boolean))].sort(),
    'All outcomes', value => names[value] ?? pretty(value));
  options('scenario', [...new Set(runs.map(run => run.scenario).filter(Boolean))], 'All scenarios', pretty);
  updateGroups();
}
function updateGroups() {
  const groups = new Map();
  for (const run of scenarioRuns()) {
    groups.set(run.cohort, (groups.get(run.cohort) ?? 0) + Number(eligibleForPair(run)));
  }
  const select = byId('cohort');
  const previous = select.value;
  options('cohort', [...groups.keys()], 'All comparison groups', value => {
    const [scenario, ...scope] = value.split(' · ');
    return [pretty(scenario), ...scope, groups.get(value) + ' eligible'].join(' · ');
  });
  if ((previous && !groups.has(previous)) || (!previous && !cohortChosen)) {
    const [first] = groups.keys();
    const latestPair = [...groups].find(([, count]) => count >= 2);
    select.value = latestPair?.[0] ?? first ?? '';
  }
}
function filtered() {
  const query = byId('query').value.trim().toLowerCase();
  return scoped().filter(run => {
    const text = [run.run_id, run.scenario, label(run), run.provider, product(run), run.started_at].join(' ').toLowerCase();
    return (!query || text.includes(query))
      && (!byId('product').value || run.product === byId('product').value)
      && (!byId('outcome').value || run.result === byId('outcome').value);
  });
}
function spread(values) {
  const items = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (items.length < 2) return items.length ? 'One passing run; repeat for variance' : 'Passing runs only';
  return 'Range ' + duration(items[0]) + ' to ' + duration(items[items.length - 1]) + ' over ' + items.length + ' passes';
}
function metrics(runs) {
  const passes = runs.filter(run => run.result === 'passed');
  const started = runs.filter(run => Number.isFinite(run.elapsed_seconds)).length;
  const complete = runs.filter(run => run.usage.coverage === 'complete').length;
  const values = [
    ['Runs', numeric(runs.length), 'In this view'],
    ['Passed', numeric(passes.length), runs.length ? Math.round(passes.length / runs.length * 100) + '% of runs' : 'No runs'],
    ['Median pass time', duration(median(passes.map(run => run.elapsed_seconds))), spread(passes.map(run => run.elapsed_seconds))],
    ['Complete usage', numeric(complete), 'Of ' + numeric(started) + ' measured runs'],
  ];
  byId('metrics').replaceChildren(...values.map(([title, value, description]) => {
    const box = node('article', null, 'metric');
    box.append(node('p', title, 'metric-label'), node('p', value, 'metric-value'), node('p', description, 'metric-sub'));
    return box;
  }));
}
function comparison(runs) {
  const plot = byId('chart');
  if (!byId('cohort').value && runs.length) {
    byId('chart-caption').textContent = 'Runs within one comparison group';
    plot.replaceChildren(node('p', 'Choose a comparison group to chart its runs.', 'empty'));
    return;
  }
  const limit = matchMedia('(max-width: 580px)').matches ? 5 : 8;
  const get = run => metric === 'runtime' ? run.elapsed_seconds :
    run.usage.coverage === 'complete' ? run.usage.tokens.uncached_input : null;
  const format = value => metric === 'runtime' ? duration(value) : numeric(value, true);
  const eligible = runs.filter(run => Number.isFinite(get(run)));
  const entries = eligible.slice(0, limit).reverse();
  const amounts = entries.map(get);
  byId('chart-caption').textContent = metric === 'runtime' ? 'Measured runs · latest ' + entries.length :
    'Complete usage only · latest ' + entries.length;
  if (!amounts.length) {
    plot.replaceChildren(node('p', metric === 'runtime' ? 'No measured runtimes in this view.' :
      'No runs with complete token usage in this view.', 'empty'));
    return;
  }
  const max = Math.max(...amounts);
  const step = metric === 'runtime' ? (max < 60 ? 10 : 60) : (max < 300 ? 10 : 1000);
  const interval = Math.max(step, Math.ceil(max / 3 / step) * step);
  const layout = node('div', null, 'chart-layout');
  const axis = node('div', null, 'axis');
  for (let i = 3; i >= 0; i--) axis.append(node('span', format(interval * i)));
  const area = node('div', null, 'chart-plot');
  const grid = node('div', null, 'gridlines');
  for (let i = 0; i < 3; i++) grid.append(node('span'));
  const bars = node('div', null, 'bars');
  bars.style.gridTemplateColumns = 'repeat(' + entries.length + ',minmax(0,1fr))';
  entries.forEach(run => {
    const amount = get(run);
    const button = node('button', null, 'bar-wrap');
    button.type = 'button';
    button.dataset.runKey = run.key;
    button.setAttribute('aria-pressed', String(run.key === selected));
    const description = [label(run), when(run.started_at), names[run.result], format(amount)].filter(Boolean).join(' · ');
    button.setAttribute('aria-label', description);
    button.title = description;
    const series = node('span', null, 'bar-area');
    series.append(node('span', format(amount), 'bar-value'));
    if (Number.isFinite(amount)) {
      const fill = node('span', null, 'bar-fill');
      fill.dataset.status = run.result;
      fill.style.height = Math.max(3, amount / (interval * 3) * 158) + 'px';
      series.append(fill);
    }
    const caption = node('span', label(run), 'bar-label');
    caption.append(node('span', when(run.started_at, true), 'bar-date'));
    button.append(series, caption);
    button.addEventListener('click', () => pick(run.key, '#chart'));
    bars.append(button);
  });
  area.append(grid, bars);
  layout.append(axis, area);
  plot.replaceChildren(layout);
}
function mini(label, value) {
  const item = node('div');
  item.append(node('small', label), node('strong', value));
  return item;
}
function selection(run) {
  const panel = byId('selection');
  if (!run) {
    panel.replaceChildren(node('p', 'Select a run to see its summary.', 'empty'));
    return;
  }
  const identity = node('div', null, 'strip-identity');
  const heading = node('div', null, 'selected-title');
  heading.append(node('h3', label(run)), badge(run.result));
  identity.append(heading, node('p', when(run.started_at) + ' · ' + (coverageNames[run.usage.coverage] || 'Usage unavailable')));
  const summary = node('div', null, 'summary-rows');
  if (run.assessment) {
    for (const [key, title] of Object.entries(assessmentNames)) {
      summary.append(mini(title, pretty(run.assessment[key]?.status ?? 'unverified')));
    }
  } else {
    summary.append(mini('Runtime', duration(run.elapsed_seconds)),
      mini('Uncached input', numeric(run.usage.tokens.uncached_input, true)));
  }
  const more = node('button', 'Run details', 'detail-button');
  more.type = 'button';
  more.id = 'selected-run-detail';
  more.addEventListener('click', () => details(run, '#selected-run-detail'));
  panel.replaceChildren(identity, summary, more);
  if (run.blocker) panel.append(node('p', run.blocker, 'selected-note'));
  if (!run.comparable) panel.append(node('p', 'Not comparable: ' + run.not_comparable_reason, 'selected-note'));
}
function table(headers, rows) {
  const element = node('table');
  const head = node('thead');
  const header = node('tr');
  for (const title of headers) {
    const th = node('th', title);
    th.scope = 'col';
    header.append(th);
  }
  head.append(header);
  const body = node('tbody');
  rows.forEach(({cells, selected}) => {
    const row = node('tr', null, selected ? 'is-selected' : '');
    for (const content of cells) {
      const cell = node('td');
      if (content instanceof HTMLElement) cell.append(content);
      else cell.textContent = content ?? '—';
      row.append(cell);
    }
    body.append(row);
  });
  element.append(head, body);
  return element;
}
function gateScore(score) {
  return Number.isFinite(score?.passed_gates) && Number.isFinite(score?.total_gates)
    ? score.passed_gates + '/' + score.total_gates + ' gates passed' : '—';
}
function qualityScore(quality) {
  if (!quality) return '—';
  const score = quality.score ? quality.score.passed + '/' + quality.score.total : 'Unverified';
  return score + (quality.source === 'retrospective' ? ' · replay' : ' · measured');
}
function pairComparison(runs) {
  const eligible = byId('cohort').value ? runs.filter(eligibleForPair) : [];
  const message = byId('pair-message');
  const ready = eligible.length >= 2;
  message.hidden = ready;
  byId('pair-controls').hidden = !ready;
  const summary = byId('pair-summary');
  if (!ready) {
    pair = [null, null];
    message.textContent = !runs.length ? 'No runs match these filters.' : !byId('cohort').value
      ? 'Choose one comparison group to compare its runs.'
      : eligible.length ? 'Only one run is eligible. A comparison needs two eligible runs in this group.'
      : 'This group has no eligible runs. You can still inspect its history and evidence.';
    summary.replaceChildren();
    return;
  }
  const chosen = pair.map(key => eligible.find(run => run.key === key));
  chosen[0] ??= eligible.find(run => run !== chosen[1]);
  chosen[1] = chosen[1] && chosen[1] !== chosen[0] ? chosen[1] : eligible.find(run => run !== chosen[0]);
  pair = chosen.map(run => run.key);
  ['pair-first', 'pair-second'].forEach((id, index) => {
    const select = byId(id);
    select.replaceChildren(...eligible.filter(run => run.key !== pair[1 - index]).map(run =>
      new Option([label(run), run.case && 'Case ' + run.case.toUpperCase(),
        run.trial?.index && 'Trial ' + run.trial.index, when(run.started_at)].filter(Boolean).join(' · '), run.key)));
    select.value = pair[index];
  });
  const table = node('table', null, 'pair-grid');
  table.setAttribute('aria-labelledby', 'compare-title');
  const head = node('thead');
  const headings = node('tr');
  headings.append(node('td'));
  [0, 1].forEach(index => {
    const heading = node('th', null, 'pair-heading');
    heading.scope = 'col';
    const run = chosen[index];
    const button = node('button', 'Run details', 'quiet-button');
    button.type = 'button';
    button.id = index === 0 ? 'pair-first-detail' : 'pair-second-detail';
    button.setAttribute('aria-label', 'Run details for run ' + (index === 0 ? 'A' : 'B') + ': ' + label(run));
    button.addEventListener('click', () => details(run, '#' + button.id));
    heading.append(node('strong', label(run)), button);
    headings.append(heading);
  });
  head.append(headings);
  const body = node('tbody');
  const rows = [
    ['Original delivery', run => badge(run.result)],
    ['Replay verdict', run => node('span', gateScore(run.scoring_replay))],
    ['Execution quality', run => node('span', qualityScore(run.execution_quality))],
    ['Runtime', run => node('span', duration(run.elapsed_seconds))],
    ['Uncached input', run => node('span', numeric(run.usage.tokens.uncached_input))],
  ];
  for (const [title, format] of rows) {
    const row = node('tr');
    const heading = node('th', title);
    heading.scope = 'row';
    row.append(heading);
    for (const run of chosen) {
      const cell = node('td');
      cell.append(format(run));
      row.append(cell);
    }
    body.append(row);
  }
  table.append(head, body);
  summary.replaceChildren(table);
}
function history(runs) {
  byId('run-count').textContent = runs.length + (runs.length === 1 ? ' run' : ' runs');
  const pageTotal = Math.max(1, Math.ceil(runs.length / pageSize));
  page = Math.max(1, Math.min(page, pageTotal));
  byId('pagination').hidden = pageTotal <= 1;
  byId('page-previous').disabled = page <= 1;
  byId('page-next').disabled = page >= pageTotal;
  const start = (page - 1) * pageSize;
  byId('page-count').textContent = (start + 1) + '–' + Math.min(start + pageSize, runs.length) + ' of ' + runs.length + ' runs';
  if (!runs.length) {
    byId('run-table').replaceChildren(node('p', records[source].length ?
      'No runs match these filters.' : 'No local measured runs yet. View Examples to explore the dashboard.', 'empty'));
    return;
  }
  const rows = runs.slice(start, start + pageSize).map(run => {
    const model = node('div');
    const button = node('button', label(run), 'row-button');
    button.type = 'button';
    button.dataset.runKey = run.key;
    button.addEventListener('click', () => {
      pick(run.key, '#run-table');
      details(run, '#run-table [data-run-key="' + CSS.escape(run.key) + '"]');
    });
    model.append(button, node('small', product(run)), node('small', when(run.started_at, true), 'mobile-date'));
    const tokens = node('div', numeric(run.usage.tokens.uncached_input, true));
    tokens.append(node('small', coverageNames[run.usage.coverage] ?? 'Unknown'));
    const outcome = node('div');
    outcome.append(badge(run.result));
    if (run.scoring_replay) outcome.append(node('small', 'Replay ' + gateScore(run.scoring_replay)));
    if (run.execution_quality) outcome.append(node('small', 'Quality ' + qualityScore(run.execution_quality)));
    return {selected: run.key === selected, cells: [when(run.started_at), model, pretty(run.scenario) + (run.case ? ' · ' + run.case.toUpperCase() : ''), outcome,
      duration(run.elapsed_seconds), tokens]};
  });
  byId('run-table').replaceChildren(table(['Started', 'Model or profile', 'Scenario', 'Outcome', 'Time', 'Uncached input'], rows));
}
function section(parent, title) {
  const container = node('section', null, 'detail-section');
  container.append(node('h3', title));
  parent.append(container);
  return container;
}
function definitions(container, rows) {
  const list = node('dl');
  rows.forEach(([key, value]) => list.append(node('dt', key), node('dd', value)));
  container.append(list);
}
function roleLabel(role) {
  if (!role || role === '/root') return 'Coordinator';
  return pretty(role.replace(/^\/root\//, ''));
}
function details(run, origin) {
  detailOrigin = origin;
  byId('detail-title').textContent = label(run);
  byId('detail-subtitle').textContent = product(run) + ' · ' + when(run.started_at);
  const outer = byId('detail-content');
  outer.replaceChildren();
  const general = section(outer, 'Original delivery');
  general.append(badge(run.result));
  if (run.scoring_replay) {
    const replay = section(outer, 'Replay verdict');
    const scorer = run.scoring_replay.scorer_revision?.slice(0, 12);
    replay.append(node('p', gateScore(run.scoring_replay) + (scorer ? ' · scorer ' + scorer : '')));
  }
  definitions(general, [['Scenario', pretty(run.scenario)], ['Run ID', run.run_id],
    ['ADL revision', run.adl_revision?.slice(0, 12) ?? '—'], ['Protocol / rubric', (run.protocol ?? '—') + ' / ' + (run.rubric_version ?? '—')],
    ['Deadline', duration(run.wall_clock_cap_seconds)], ['Last completed wrapper stage', pretty(run.last_completed_stage) || '—']]);
  if (run.blocker) general.append(node('p', run.blocker));
  if (run.trial) general.append(node('p', 'Trial ' + run.trial.index + ' of ' + run.trial.count + ' (group ' + run.trial.group + ')'));
  general.append(node('p', 'Comparison group: ' + run.cohort + (run.comparable ? '' : ' · not comparable: ' + run.not_comparable_reason)));

  if (run.bridge_handoffs?.length) {
    const handoffs = section(outer, 'Cross-provider handoffs');
    handoffs.append(table(['Role', 'Provider', 'Observed model', 'Handoff', 'Audit commit'],
      run.bridge_handoffs.map(handoff => ({cells: [pretty(handoff.role), pretty(handoff.provider),
        handoff.observed_model ?? '—', handoff.blocker ?? (handoff.verified ? 'Verified' : 'Unverified'),
        handoff.audited_commit?.slice(0, 12) ?? '—']}))));
  }

  const harness = run.harness ?? {};
  const setup = section(outer, 'Harness and interruptions');
  const stop = harness.interruptions;
  definitions(setup, [
    ['Interruptions', stop ? (stop.total === 0 ? 'None' : numeric(stop.total)) : 'Not observed'],
    ['Approvals / questions / denials / blocked commands', stop ? [stop.approvals, stop.user_questions, stop.permission_denials, stop.blocked_commands].map(numeric).join(' / ') : '—'],
    ['Tool errors', numeric(harness.friction?.tool_errors)],
    ['Calls before first delegation', numeric(harness.friction?.calls_before_first_delegation)],
    ['Time to first delegation', duration(harness.friction?.seconds_to_first_delegation)],
    ['Tool calls', numeric(harness.tool_calls)],
    ['Project skills loaded', harness.context_loaded ? (harness.context_loaded.skills_missing.length ? 'Missing ' + harness.context_loaded.skills_missing.join(', ') : 'All required skills visible') : 'Not reported by this host'],
    ['Routing fingerprint', harness.routing_sha256?.slice(0, 12) ?? '—']]);
  if (harness.stages?.length) {
    const wrapper = node('div', null, 'table-scroll');
    wrapper.append(table(['Wrapper stage', 'Result', 'Time'], harness.stages.map(stage =>
      ({cells: [pretty(stage.name), badge(stage.status), duration(stage.elapsed_seconds)]}))));
    setup.append(wrapper);
  }

  const skills = section(outer, 'Skill coverage');
  const coverage = harness.skill_coverage;
  if (coverage?.observed && Object.keys(coverage.skills ?? {}).length) {
    const rows = Object.entries(coverage.skills).map(([name, entry]) => {
      const state = entry.count > 0 ? 'used' : entry.need === 'optional' ? 'optional' : coverage.scope?.startsWith('coordinator') && entry.need === 'expected' ? 'not_exposed' : 'not_seen';
      return {cells: [name, pretty(entry.need), badge(state), entry.roles.join(', ') || '—', numeric(entry.count)]};
    });
    const holder = node('div', null, 'table-scroll');
    holder.append(table(['Skill', 'Expected', 'Seen', 'Roles', 'Calls'], rows));
    skills.append(holder);
    if (harness.skills_scope) skills.append(node('p', 'Observed scope: ' + harness.skills_scope + '. Unverified means this host does not expose it, not that it was skipped.'));
    const order = (harness.skills_invoked ?? []).map(row => row.skill.replace('delivery-', ''));
    if (order.length) skills.append(node('p', 'Order: ' + order.join(' → ')));
  } else {
    skills.append(node('p', 'Skill use was not recorded for this run.'));
  }

  const times = section(outer, 'Timing and roles');
  const t = run.timing;
  definitions(times, [['Run time', duration(run.elapsed_seconds)], ['Setup', duration(run.setup_seconds)],
    ['Agent workflow', duration(t.agent_workflow_seconds)], ['External verification', duration(t.external_verification_seconds)],
    ['Scoring', duration(t.scoring_seconds)], ['Post-audit closeout', duration(t.post_audit_closeout_seconds)]]);
  const roleKeys = new Set([...Object.keys(run.role_models), ...run.usage.sessions.map(row => row.role),
    ...(t.roles ?? []).map(row => row.role)].filter(Boolean).map(key => key === '/root' ? 'coordinator' : key.replace(/^\/root\//, '')));
  if (roleKeys.size) {
    const rows = [...roleKeys].map(key => {
      const path = key === 'coordinator' ? '/root' : '/root/' + key;
      const token = run.usage.sessions.find(row => row.role === path);
      const clock = (t.roles ?? []).find(row => row.role === path);
      const config = run.role_models[key]?.map(value => [value.model, value.reasoning].filter(Boolean).join(' / ')).join(', ');
      const elapsed = clock?.wall_seconds;
      return {cells: [roleLabel(path), config || (key === 'coordinator' ? [run.model, run.reasoning].filter(Boolean).join(' / ') || '—' : '—'),
        elapsed != null ? duration(elapsed) : clock?.observed_seconds != null ? duration(clock.observed_seconds) + ' observed' : '—',
        numeric(token?.tokens.uncached_input), numeric(token?.tokens.output)]};
    });
    const viewport = node('div', null, 'table-scroll');
    viewport.append(table(['Role', 'Model / reasoning', 'Time', 'Uncached input', 'Output'], rows));
    times.append(viewport, node('p', 'Role windows can overlap.'));
  }
  if (Object.keys(t.delivery_milestones ?? {}).length) {
    definitions(times, Object.entries(t.delivery_milestones).map(([name, value]) => [pretty(name) + ' commit', when(value.at)]));
  }

  const usage = section(outer, 'Token usage');
  usage.append(node('p', coverageNames[run.usage.coverage] ?? 'Unknown usage coverage'));
  const counts = run.usage.tokens;
  definitions(usage, [['Input', numeric(counts.input)], ['Cached input', numeric(counts.cached)],
    ['Uncached input', numeric(counts.uncached_input)], ['Cache writes', numeric(counts.cache_write)],
    ['Output', numeric(counts.output)], ['Reasoning', numeric(counts.reasoning)]]);
  for (const [window, snapshot] of Object.entries(run.usage.quota_windows)) {
    const change = snapshot.delta_percentage_points;
    usage.append(node('p', window + ' min · ' + snapshot.first.used_percent + '% to ' + snapshot.last.used_percent + '%'
      + (Number.isFinite(change) ? ' · ' + change + ' percentage points' : ' · reset or incomplete reading')));
  }
  if (Object.keys(run.usage.quota_windows).length) usage.append(node('p', 'Quota is account-wide and can include other activity.'));

  const review = section(outer, 'Audit and remediation');
  for (const [task, outcome] of Object.entries(run.review)) {
    const pass = outcome.first_pass_accepted === true ? 'Yes' : outcome.first_pass_accepted === false ? 'No' : 'Unknown';
    definitions(review, [[pretty(task), pretty(outcome.first_audit_verdict) || 'Verdict unavailable'],
      ['First-pass acceptance', pass], ['Completed repairs', numeric(outcome.completed_remediation_count)]]);
    const findings = (outcome.observed_remediation_requests ?? []).flatMap(request =>
      [...(request.findings ?? []), ...(request.next_round_findings ?? []).flatMap(handoff => handoff.findings ?? [])]);
    if (findings.length) {
      const list = node('ul');
      [...new Set(findings)].forEach(finding => list.append(node('li', finding)));
      review.append(list);
    }
  }
  if (!Object.keys(run.review).length) review.append(node('p', 'Review evidence is unavailable for this run.'));
  if (run.assessment) {
    for (const [key, title] of Object.entries(assessmentNames)) {
      const panel = section(outer, title);
      const assessment = run.assessment[key];
      panel.append(badge(assessment.status));
      const checks = run.gates.filter(gate => gate.dimension === key);
      if (checks.length) {
        panel.append(table(['Check', 'Result'], checks.map(gate => ({cells: [pretty(gate.id), badge(gate.status)]}))));
      }
      if (key === 'evidence') {
        definitions(panel, [['Usage coverage', pretty(assessment.usage)],
          ['Unverified checks', (assessment.unverified_checks ?? []).map(pretty).join(', ') || 'None'],
          ['Requested role settings', assessment.role_settings_verified === null ? 'Not scored' :
            (assessment.role_settings_verified ? 'Verified' : 'Unverified')]]);
      }
    }
  } else if (run.gates.length) {
    const gates = section(outer, 'Recorded checks');
    gates.append(table(['Check', 'Result'], run.gates.map(gate => ({cells: [pretty(gate.id), badge(gate.status)]}))));
  }
  if (run.audit_case) {
    const audit = section(outer, 'Blinded audit result');
    definitions(audit, [['Case', run.case?.toUpperCase() ?? '—'],
      ['Expected verdict', pretty(run.audit_case.expected_verdict)],
      ['Observed verdict', pretty(run.audit_case.observed_verdict ?? 'unverified')]]);
  }
  if (run.remediation_case) {
    const repair = section(outer, 'Remediation');
    definitions(repair, [['Starting commit', run.remediation_case.starting_commit?.slice(0, 12) ?? '—'],
      ['Revised commit', run.remediation_case.revised_commit?.slice(0, 12) ?? '—'],
      ['Re-audit verdict', pretty(run.remediation_case.audit_verdict ?? 'unverified')],
      ['Exact revised commit audited', run.remediation_case.exact_reaudit ? 'Verified' : 'Unverified']]);
  }
  if (run.execution_quality) {
    const quality = run.execution_quality;
    const panel = section(outer, 'Execution quality');
    const score = quality.score ? quality.score.passed + '/' + quality.score.total : 'Unverified';
    definitions(panel, [['Score', score], ['Rubric', quality.rubric_version ?? '—'],
      ['Evidence', quality.source === 'retrospective' ? 'Retrospective replay' : 'Measured run']]);
    if (quality.checks?.length) {
      panel.append(table(['Quality check', 'Result'], quality.checks.map(check =>
        ({cells: [check.label, badge(check.status)]}))));
    }
    if (quality.reason) panel.append(node('p', quality.reason));
  }
  if (run.approval_stop?.request) {
    const stop = section(outer, 'Owner approval request');
    stop.append(node('p', run.approval_stop.request));
  }
  if (run.feature_stage) {
    const feature = section(outer, 'Pre-integration feature');
    feature.append(badge(run.feature_stage.status));
    definitions(feature, [['Feature commit', run.feature_stage.commit?.slice(0, 12) ?? '—'],
      ['Retained handoffs', numeric(Object.keys(run.feature_stage.handoffs_sha256 ?? {}).length)]]);
    if (run.feature_stage.reason) feature.append(node('p', run.feature_stage.reason));
  }
  if (run.evidence.length) {
    const evidence = section(outer, 'Local evidence');
    const list = node('ul');
    run.evidence.forEach(item => {
      const anchor = node('a', item.label);
      anchor.href = item.url;
      anchor.target = '_blank';
      anchor.rel = 'noopener';
      const li = node('li');
      li.append(anchor);
      list.append(li);
    });
    evidence.append(list);
  }
  byId('details').showModal();
  byId('close-detail').focus();
  outer.scrollTop = 0;
}
function paint() {
  const runs = activeView === 'overview' ? scoped() : filtered();
  if (!runs.some(run => run.key === selected)) selected = runs[0]?.key ?? null;
  byId('overview-view').hidden = activeView !== 'overview';
  byId('history-view').hidden = activeView !== 'history';
  document.querySelectorAll('[data-view]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.view === activeView));
  });
  const notice = byId('notice');
  notice.hidden = source !== 'examples';
  if (!notice.hidden) notice.textContent = 'Synthetic examples for exploring the dashboard.';
  document.querySelectorAll('[data-source]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.source === source));
  });
  document.querySelectorAll('[data-metric]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.metric === metric));
  });
  if (activeView === 'overview') {
    pairComparison(runs);
    metrics(runs);
    comparison(runs);
    selection(runs.find(run => run.key === selected));
  } else {
    history(runs);
  }
}
async function load() {
  if (refreshing) return;
  refreshing = true;
  byId('refresh').disabled = true;
  try {
    const response = await fetch('/api/runs');
    if (!response.ok) throw new Error('Could not read the run catalog.');
    records = await response.json();
    source ??= records.local.length ? 'local' : 'examples';
    updateFilters();
    paint();
  } catch (error) {
    const notice = byId('notice');
    notice.hidden = false;
    notice.textContent = error.message + ' Use Refresh to try again.';
  } finally {
    refreshing = false;
    byId('refresh').disabled = false;
  }
}
byId('source-control').addEventListener('click', event => {
  const value = event.target.closest('[data-source]')?.dataset.source;
  if (!value || source === value) return;
  source = value;
  selected = null;
  page = 1;
  resetFilters();
  updateFilters();
  paint();
});
byId('metric-control').addEventListener('click', event => {
  const value = event.target.closest('[data-metric]')?.dataset.metric;
  if (value && source) { metric = value; paint(); }
});
byId('view-control').addEventListener('click', event => {
  const value = event.target.closest('[data-view]')?.dataset.view;
  if (!value || !source) return;
  activeView = value;
  paint();
});
byId('page-previous').addEventListener('click', () => { page--; paint(); });
byId('page-next').addEventListener('click', () => { page++; paint(); });
for (const id of ['query', 'product', 'outcome']) byId(id).addEventListener('input', () => {
  page = 1;
  if (source) paint();
});
byId('scenario').addEventListener('change', () => {
  cohortChosen = false;
  page = 1;
  updateGroups();
  paint();
});
byId('cohort').addEventListener('change', () => {
  cohortChosen = true;
  page = 1;
  paint();
});
['pair-first', 'pair-second'].forEach((id, index) => byId(id).addEventListener('change', event => {
  pair[index] = event.currentTarget.value;
  pairComparison(scoped());
}));
byId('details').addEventListener('close', () => {
  if (detailOrigin) {
    const origin = document.querySelector(detailOrigin);
    if (origin) origin.focus();
    else byId('cohort').focus();
  }
  detailOrigin = null;
});
byId('close-detail').addEventListener('click', () => byId('details').close());
byId('refresh').addEventListener('click', load);
window.addEventListener('focus', load);
matchMedia('(max-width: 580px)').addEventListener('change', () => { if (source) paint(); });
load();
