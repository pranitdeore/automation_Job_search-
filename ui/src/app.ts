import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';
import { z } from 'zod';

type Job = {
  job_key: string;
  date_found: string;
  posted_date: string;
  source: string;
  job_type: string;
  tier: string;
  role_title: string;
  company: string;
  location: string;
  mode: string;
  eligibility: string;
  stipend_ctc: string;
  public_email: string;
  apply_link: string;
  deadline: string;
  match_score: number;
  match_label: string;
  match_reasons: string;
  outreach_draft: string;
  status: string;
  notes: string;
};

type DashboardData = {
  jobs: Job[];
  stats: {
    total: number;
    with_email: number;
    by_status: Record<string, number>;
    by_tier: Record<string, number>;
    by_source: Record<string, number>;
    by_match: Record<string, number>;
    last_run: { started_at?: string; new_added?: number; excel_path?: string } | null;
  };
  config: {
    candidate?: { name?: string; degree?: string; batch?: string; cgpa?: number; home_city?: string };
    email?: { recipients?: string[]; sender_mode?: string; subject_prefix?: string };
    schedule?: { cron?: string; times_ist?: string[]; timezone?: string };
    filters?: { include_unpaid?: boolean; freshness_hours?: number };
    custom_company_urls?: string[];
    search_urls?: string[];
  };
};

const app = new App({ name: 'MH Job Finder', version: '1.0.0' }, {});

let state: {
  data: DashboardData | null;
  tab: 'openings' | 'settings';
  search: string;
  tier: string;
  source: string;
  status: string;
  hasEmail: boolean;
  busy: boolean;
  banner: { text: string; path?: string } | null;
  toast: string | null;
} = {
  data: null,
  tab: 'openings',
  search: '',
  tier: 'All',
  source: 'All',
  status: 'All',
  hasEmail: false,
  busy: false,
  banner: null,
  toast: null,
};

let toastTimer: number | null = null;
function showToast(msg: string) {
  state.toast = msg;
  render();
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    state.toast = null;
    render();
  }, 2600);
}

function esc(v: unknown): string {
  return String(v ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function parseDashboard(result: any): DashboardData | null {
  const sc = result?.structuredContent;
  if (sc && Array.isArray(sc.jobs)) return sc as DashboardData;
  const txt = result?.content?.find((c: any) => c.type === 'text')?.text;
  if (txt) {
    try {
      const parsed = JSON.parse(txt);
      if (parsed && Array.isArray(parsed.jobs)) return parsed as DashboardData;
    } catch {
      // ignore non-JSON fallback
    }
  }
  return null;
}

async function refreshDashboard() {
  state.busy = true;
  render();
  try {
    const res = await app.callServerTool({ name: 'app_get_dashboard', arguments: {} });
    const parsed = parseDashboard(res);
    if (parsed) state.data = parsed;
    showToast('Dashboard refreshed');
  } catch (err) {
    showToast(`Refresh failed: ${err instanceof Error ? err.message : String(err)}`);
  } finally {
    state.busy = false;
    render();
  }
}

async function updateStatus(jobKey: string, newStatus: string) {
  try {
    await app.callServerTool({
      name: 'app_update_status',
      arguments: { job_key: jobKey, status: newStatus },
    });
    if (state.data) {
      const target = state.data.jobs.find((j) => j.job_key === jobKey);
      if (target) {
        const old = target.status;
        target.status = newStatus;
        state.data.stats.by_status[old] = Math.max(0, (state.data.stats.by_status[old] || 0) - 1);
        state.data.stats.by_status[newStatus] = (state.data.stats.by_status[newStatus] || 0) + 1;
      }
    }
    showToast(`Marked as ${newStatus}`);
    render();
  } catch (err) {
    showToast(`Update failed: ${err instanceof Error ? err.message : String(err)}`);
  }
}

async function exportExcel() {
  state.busy = true;
  render();
  try {
    const res = await app.callServerTool({ name: 'app_export_excel', arguments: {} });
    const sc: any = res?.structuredContent || {};
    state.banner = {
      text: `Exported ${sc.new_count ?? 0} new / ${sc.total_count ?? 0} total openings → ${sc.excel_path ?? 'reports/'}`,
      path: sc.excel_path,
    };
    showToast('Excel report generated');
  } catch (err) {
    showToast(`Export failed: ${err instanceof Error ? err.message : String(err)}`);
  } finally {
    state.busy = false;
    render();
  }
}

async function previewFile(filePath: string) {
  try {
    const normalized = filePath.replace(/\\/g, '/');
    const uri = normalized.startsWith('/') ? `file://${normalized}` : `file:///${normalized}`;
    await app.request(
      {
        method: 'com.google.antigravity/toggle-aux-pane',
        params: { tabType: 'fileView', uri },
      },
      z.object({ isError: z.boolean().optional() }).passthrough(),
    );
  } catch {
    showToast('File saved locally (preview unavailable in this view)');
  }
}

async function openExternal(url: string) {
  const caps = app.getHostCapabilities();
  if (caps?.openLinks) {
    await app.openLink({ url });
  } else {
    window.open(url, '_blank', 'noopener');
  }
}

async function saveSettings(form: HTMLFormElement) {
  const recipients = (form.querySelector('#cfg-recipients') as HTMLTextAreaElement).value
    .split(/[\n,;]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const companyUrls = (form.querySelector('#cfg-companies') as HTMLTextAreaElement).value
    .split(/\n+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const includeUnpaid = (form.querySelector('#cfg-unpaid') as HTMLInputElement).checked;
  const senderMode = (form.querySelector('#cfg-sender-mode') as HTMLSelectElement).value;
  const freshnessHours = Number((form.querySelector('#cfg-freshness') as HTMLInputElement).value || 72);

  state.busy = true;
  render();
  try {
    const res = await app.callServerTool({
      name: 'app_save_config',
      arguments: {
        recipients,
        custom_company_urls: companyUrls,
        include_unpaid: includeUnpaid,
        sender_mode: senderMode,
        freshness_hours: freshnessHours,
      },
    });
    const parsed = parseDashboard(res);
    if (parsed) state.data = parsed;
    showToast('Settings saved');
  } catch (err) {
    showToast(`Save failed: ${err instanceof Error ? err.message : String(err)}`);
  } finally {
    state.busy = false;
    render();
  }
}

function getFilteredJobs(): Job[] {
  const jobs = state.data?.jobs ?? [];
  const q = state.search.trim().toLowerCase();
  return jobs.filter((j) => {
    if (state.tier !== 'All' && j.tier !== state.tier) return false;
    if (state.source !== 'All' && j.source !== state.source) return false;
    if (state.status !== 'All' && j.status !== state.status) return false;
    if (state.hasEmail && j.public_email === 'Apply via portal') return false;
    if (q) {
      const hay = `${j.role_title} ${j.company} ${j.location} ${j.mode} ${j.match_reasons} ${j.public_email}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function render() {
  const root = document.getElementById('root');
  if (!root) return;

  if (!state.data) {
    root.innerHTML = `<div class="loading">Loading MH Job Finder…</div>`;
    return;
  }

  const { stats, config, jobs } = state.data;
  const cand = config.candidate ?? {};
  const tiers = ['All', ...Array.from(new Set(jobs.map((j) => j.tier).concat(['Tier 1 - AI/ML & Data', 'Tier 2 - Salesforce Agentforce', 'Tier 3 - Web & Software'])))];
  const sources = ['All', ...Array.from(new Set(jobs.map((j) => j.source).concat(['Internshala', 'Unstop', 'LinkedIn Jobs', 'Wellfound', 'Company Career Page'])))];
  const filtered = getFilteredJobs();
  const canRequestScan = Boolean(app.getHostCapabilities()?.message);

  root.innerHTML = `
    <div class="topbar">
      <div class="brand">
        <h1>MH Job Finder</h1>
        <p class="sub">${esc(cand.name || 'Candidate')} · ${esc(cand.degree || '')} (${esc(cand.batch || '')}, CGPA ${esc(cand.cgpa || '')}) · ${esc(cand.home_city || 'Maharashtra')}</p>
      </div>
      <div class="actions">
        ${canRequestScan ? `<button class="btn" id="btn-scan" ${state.busy ? 'disabled' : ''}>Ask Agent to Scan</button>` : ''}
        <button class="btn" id="btn-refresh" ${state.busy ? 'disabled' : ''}>Refresh</button>
        <button class="btn btn-primary" id="btn-export" ${state.busy ? 'disabled' : ''}>Export Excel</button>
      </div>
    </div>

    <div class="kpis">
      <div class="kpi"><div class="label">Tracked</div><div class="val">${stats.total}</div></div>
      <div class="kpi"><div class="label">High Match</div><div class="val">${stats.by_match?.High ?? 0}</div></div>
      <div class="kpi"><div class="label">Public Email</div><div class="val">${stats.with_email}</div></div>
      <div class="kpi"><div class="label">Applied</div><div class="val">${stats.by_status?.Applied ?? 0}</div></div>
      <div class="kpi"><div class="label">Saved</div><div class="val">${stats.by_status?.Saved ?? 0}</div></div>
    </div>

    ${
      state.banner
        ? `<div class="banner">
            <span>${esc(state.banner.text)}</span>
            ${state.banner.path ? `<button class="btn btn-sm" id="btn-preview-xlsx">Open Report</button>` : ''}
          </div>`
        : ''
    }

    <div class="tabs">
      <button class="tab ${state.tab === 'openings' ? 'active' : ''}" id="tab-openings">Openings (${filtered.length})</button>
      <button class="tab ${state.tab === 'settings' ? 'active' : ''}" id="tab-settings">Settings</button>
    </div>

    ${
      state.tab === 'openings'
        ? `
          <div class="filters">
            <input type="search" id="f-search" placeholder="Search role, company, city, skill…" value="${esc(state.search)}" />
            <select id="f-tier">${tiers.map((t) => `<option value="${esc(t)}" ${t === state.tier ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select>
            <select id="f-source">${sources.map((s) => `<option value="${esc(s)}" ${s === state.source ? 'selected' : ''}>${esc(s)}</option>`).join('')}</select>
            <select id="f-status">${['All', 'New', 'Saved', 'Applied', 'Ignored'].map((s) => `<option value="${s}" ${s === state.status ? 'selected' : ''}>${s}</option>`).join('')}</select>
            <label class="check"><input type="checkbox" id="f-email" ${state.hasEmail ? 'checked' : ''} /> Public email only</label>
          </div>
          <div class="list">
            ${
              filtered.length === 0
                ? `<div class="empty">No matching openings yet. Run a scan or adjust your filters.</div>`
                : filtered
                    .map((j) => {
                      const hasMail = j.public_email && j.public_email !== 'Apply via portal';
                      const matchCls = j.match_label === 'High' ? 'badge-high' : j.match_label === 'Medium' ? 'badge-medium' : '';
                      return `
                        <div class="card">
                          <div class="card-top">
                            <div>
                              <h3 class="role">${esc(j.role_title)}</h3>
                              <div class="company">${esc(j.company)} · ${esc(j.location)}${j.mode ? ` (${esc(j.mode)})` : ''}</div>
                            </div>
                            <span class="badge ${matchCls}">${esc(j.match_label)} · ${j.match_score}</span>
                          </div>
                          <div class="badges">
                            <span class="badge">${esc(j.tier)}</span>
                            <span class="badge">${esc(j.source)}</span>
                            <span class="badge">${esc(j.job_type)}</span>
                            ${j.stipend_ctc ? `<span class="badge">${esc(j.stipend_ctc)}</span>` : ''}
                            ${hasMail ? `<span class="badge badge-email">✉ ${esc(j.public_email)}</span>` : ''}
                          </div>
                          ${j.match_reasons ? `<div class="meta" style="margin-top:6px;">${esc(j.match_reasons)}</div>` : ''}
                          <div class="card-bottom">
                            <div class="meta">Found ${esc(j.date_found)}${j.posted_date ? ` · Posted ${esc(j.posted_date)}` : ''}${j.deadline ? ` · Deadline ${esc(j.deadline)}` : ''}</div>
                            <div class="actions">
                              ${hasMail && j.outreach_draft ? `<button class="btn btn-sm" data-copy-draft="${esc(j.job_key)}">Copy Draft</button>` : ''}
                              <button class="btn btn-sm" data-open-url="${esc(j.apply_link)}">Open Link</button>
                              <select class="status-select" data-status-key="${esc(j.job_key)}">
                                ${['New', 'Saved', 'Applied', 'Ignored'].map((st) => `<option value="${st}" ${st === j.status ? 'selected' : ''}>${st}</option>`).join('')}
                              </select>
                            </div>
                          </div>
                        </div>
                      `;
                    })
                    .join('')
            }
          </div>
        `
        : `
          <form id="settings-form" class="settings-grid">
            <div class="field">
              <label for="cfg-recipients">Recipient Email Addresses (one per line or comma-separated)</label>
              <textarea id="cfg-recipients">${esc((config.email?.recipients ?? []).join('\n'))}</textarea>
            </div>
            <div class="field">
              <label for="cfg-companies">Custom Maharashtra Company Career URLs (one per line)</label>
              <textarea id="cfg-companies" placeholder="https://example.com/careers">${esc((config.custom_company_urls ?? []).join('\n'))}</textarea>
            </div>
            <div class="field">
              <label for="cfg-sender-mode">Default Delivery Mode</label>
              <select id="cfg-sender-mode" style="padding:7px 9px;border-radius:7px;border:1px solid var(--color-border-primary,#cbd5e1);background:var(--color-background-primary,#fff);color:var(--color-text-primary,#0f172a);">
                <option value="gmail_draft" ${config.email?.sender_mode !== 'smtp_auto' ? 'selected' : ''}>Gmail Draft with .xlsx attached (unattended safe)</option>
                <option value="smtp_auto" ${config.email?.sender_mode === 'smtp_auto' ? 'selected' : ''}>Auto-send via SMTP (.env App Password)</option>
              </select>
            </div>
            <div class="field">
              <label for="cfg-freshness">Freshness Window (hours)</label>
              <input id="cfg-freshness" type="text" value="${esc(config.filters?.freshness_hours ?? 72)}" />
            </div>
            <label class="check">
              <input type="checkbox" id="cfg-unpaid" ${config.filters?.include_unpaid !== false ? 'checked' : ''} />
              Include unpaid internships
            </label>
            <div class="hint">Schedule: ${esc((config.schedule?.times_ist ?? ['09:00', '18:00']).join(' & '))} ${esc(config.schedule?.timezone ?? 'Asia/Kolkata')} (${esc(config.schedule?.cron ?? '')})</div>
            <div>
              <button class="btn btn-primary" type="submit" ${state.busy ? 'disabled' : ''}>Save Settings</button>
            </div>
          </form>
        `
    }

    ${state.toast ? `<div class="toast">${esc(state.toast)}</div>` : ''}
  `;

  root.querySelector('#btn-refresh')?.addEventListener('click', () => refreshDashboard());
  root.querySelector('#btn-export')?.addEventListener('click', () => exportExcel());
  root.querySelector('#btn-preview-xlsx')?.addEventListener('click', () => {
    if (state.banner?.path) previewFile(state.banner.path);
  });
  root.querySelector('#btn-scan')?.addEventListener('click', async () => {
    await app.sendMessage({
      role: 'user',
      content: [
        {
          type: 'text',
          text: 'Run a fresh Maharashtra fresher & internship job scan across Internshala, Unstop, LinkedIn Jobs, Wellfound, and Maharashtra company career pages using my saved search config, upsert the new listings into MH Job Finder, export the Excel sheet, and create a Gmail draft with the attachment.',
        },
      ],
    });
    showToast('Scan request sent to chat');
  });

  root.querySelector('#tab-openings')?.addEventListener('click', () => { state.tab = 'openings'; render(); });
  root.querySelector('#tab-settings')?.addEventListener('click', () => { state.tab = 'settings'; render(); });

  root.querySelector('#f-search')?.addEventListener('input', (e) => {
    state.search = (e.target as HTMLInputElement).value;
    render();
    const el = document.getElementById('f-search') as HTMLInputElement | null;
    if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
  });
  root.querySelector('#f-tier')?.addEventListener('change', (e) => { state.tier = (e.target as HTMLSelectElement).value; render(); });
  root.querySelector('#f-source')?.addEventListener('change', (e) => { state.source = (e.target as HTMLSelectElement).value; render(); });
  root.querySelector('#f-status')?.addEventListener('change', (e) => { state.status = (e.target as HTMLSelectElement).value; render(); });
  root.querySelector('#f-email')?.addEventListener('change', (e) => { state.hasEmail = (e.target as HTMLInputElement).checked; render(); });

  root.querySelectorAll<HTMLButtonElement>('[data-open-url]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const url = btn.dataset.openUrl;
      if (url) openExternal(url);
    });
  });

  root.querySelectorAll<HTMLButtonElement>('[data-copy-draft]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const key = btn.dataset.copyDraft;
      const job = state.data?.jobs.find((j) => j.job_key === key);
      if (!job?.outreach_draft) return;
      try {
        await navigator.clipboard.writeText(job.outreach_draft);
        showToast('Outreach draft copied');
      } catch {
        showToast('Clipboard blocked — see Outreach Draft column in Excel');
      }
    });
  });

  root.querySelectorAll<HTMLSelectElement>('[data-status-key]').forEach((sel) => {
    sel.addEventListener('change', () => {
      const key = sel.dataset.statusKey;
      if (key) updateStatus(key, sel.value);
    });
  });

  root.querySelector('#settings-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    saveSettings(e.target as HTMLFormElement);
  });
}

// Register handlers BEFORE connecting so no notification is missed.
app.ontoolinput = () => {
  if (!state.data) render();
};
app.ontoolresult = (result) => {
  const parsed = parseDashboard(result);
  if (parsed) {
    state.data = parsed;
    render();
  } else {
    refreshDashboard();
  }
};
app.onhostcontextchanged = (ctx) => {
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function init() {
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  if (!state.data) {
    await refreshDashboard();
  }
}

init().catch((err) => {
  const root = document.getElementById('root');
  if (root) root.innerHTML = `<div class="empty">Failed to connect UI: ${esc(err)}</div>`;
});
