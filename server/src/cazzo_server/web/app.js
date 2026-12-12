(() => {
  const state = {
    token: localStorage.getItem('cazzo_token') || '',
    user: null,
    publicServer: null,
    setupRequired: false,
    theme: localStorage.getItem('cazzo_theme') || 'light',
    route: null,
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmtDate = (s) => { if (!s) return '-'; try { return new Date(s).toLocaleString(); } catch { return s; } };
  const setTheme = (t) => { state.theme = t; localStorage.setItem('cazzo_theme', t); document.documentElement.dataset.theme = t; };
  setTheme(state.theme);

  async function api(path, opts = {}) {
    const headers = Object.assign({'Content-Type': 'application/json'}, opts.headers || {});
    if (state.token) headers['Authorization'] = 'Bearer ' + state.token;
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    const text = await res.text();
    let data; try { data = JSON.parse(text); } catch { data = { ok: false, error: 'invalid_json', raw: text }; }
    if (!res.ok) {
      const err = new Error(data.message || data.error || ('HTTP ' + res.status));
      err.status = res.status; err.data = data; throw err;
    }
    return data;
  }

  function notice(kind, msg) {
    if (!msg) { $('globalNotice').innerHTML = ''; return; }
    const cls = kind === 'error' ? 'gl-alert gl-alert-danger' : kind === 'success' ? 'gl-alert gl-alert-success' : 'gl-alert';
    $('globalNotice').innerHTML = `<div class="${cls}">${esc(msg)}</div>`;
  }

  function setBrand() {
    const name = state.publicServer?.server?.name || 'Cazzo Server';
    $('brandName').textContent = name;
    document.title = name;
  }

  function navActive(route) {
    document.querySelectorAll('.topnav a[data-route]').forEach(a => a.classList.toggle('active', a.dataset.route === route));
  }

  function renderTopbar() {
    const features = state.publicServer?.features || {};
    $('navUsers').style.display = features.public_users_directory_enabled ? '' : 'none';
    const right = $('topbarRight');
    const logged = !!state.user;
    const regEnabled = !!features.registration_enabled;
    let html = `<button class="gl-btn gl-btn-sm" id="themeBtn" type="button">${state.theme === 'dark' ? 'Light' : 'Dark'} theme</button>`;
    if (logged) {
      html += `<a class="gl-btn gl-btn-sm" href="#/dashboard">Dashboard</a>`;
      if (state.user.is_admin) html += `<a class="gl-btn gl-btn-sm" href="#/admin">Admin</a>`;
      html += `<a class="gl-btn gl-btn-sm" href="#/account">${esc(state.user.username)}</a>`;
      html += `<button class="gl-btn gl-btn-sm" id="logoutBtn" type="button">Sign out</button>`;
    } else {
      html += `<a class="gl-btn gl-btn-sm" href="#/login" id="navLogin">Sign in</a>`;
      if (regEnabled) html += `<a class="gl-btn gl-btn-sm gl-btn-confirm" href="#/register" id="navRegister">Register</a>`;
    }
    right.innerHTML = html;
    $('themeBtn').onclick = () => { setTheme(state.theme === 'dark' ? 'light' : 'dark'); renderTopbar(); };
    const lb = $('logoutBtn');
    if (lb) lb.onclick = logout;
  }

  async function loadPublicServer() {
    try {
      state.publicServer = await api('/api/v1/public/server');
      state.setupRequired = !!state.publicServer.setup_required;
    } catch (e) {
      state.publicServer = { server: { name: 'Cazzo Server', description: '' }, features: {}, stats: {} };
    }
    setBrand();
  }

  async function loadMe() {
    if (!state.token) { state.user = null; return; }
    try {
      const d = await api('/api/v1/auth/me');
      state.user = d.user;
    } catch {
      state.token = ''; state.user = null; localStorage.removeItem('cazzo_token');
    }
  }

  function parseRoute() {
    const h = location.hash.replace(/^#/, '') || '/';
    const [pathPart, qs] = h.split('?');
    const parts = pathPart.split('/').filter(Boolean);
    return { raw: h, parts, query: new URLSearchParams(qs || '') };
  }

  function go(hash) { location.hash = hash; }

  function page(title, subtitle, bodyHtml) {
    return `
      <div class="page-header">
        <div>
          <h1>${esc(title)}</h1>
          ${subtitle ? `<p>${subtitle}</p>` : ''}
        </div>
      </div>
      ${bodyHtml}
    `;
  }

  function repoItem(r, showOwner=true) {
    const owner = r.owner_username ? `<span>Owner: ${esc(r.owner_username)}</span>` : (r.owner_user_id ? `<span class="mono">Owner: ${esc(r.owner_user_id)}</span>` : '');
    return `
      <div class="repo-item">
        <div>
          <div class="repo-name"><a href="#/repositories/${encodeURIComponent(r.id)}">${esc(r.name)}</a></div>
          ${r.description ? `<div class="repo-desc">${esc(r.description)}</div>` : `<div class="repo-desc muted">No description</div>`}
          <div class="repo-meta">
            <span class="gl-badge ${r.visibility === 'public' ? 'gl-badge-success' : ''}">${esc(r.visibility || 'private')}</span>
            <span>Default branch: ${esc(r.default_branch || 'main')}</span>
            ${showOwner ? owner : ''}
          </div>
        </div>
        <div><a class="gl-btn gl-btn-sm" href="#/repositories/${encodeURIComponent(r.id)}">Open</a></div>
      </div>`;
  }

  async function viewSetup() {
    navActive('');
    if (!state.setupRequired) {
      $('viewRoot').innerHTML = page('Setup complete', 'This server already has an administrator.', `
        <div class="gl-card"><div class="gl-card-body">
          <p>The initial setup has already been completed.</p>
          <a class="gl-btn gl-btn-confirm" href="#/login">Go to sign in</a>
        </div></div>`);
      return;
    }
    $('viewRoot').innerHTML = `
      <div class="setup-wrap">
        <div class="page-header"><div><h1>Welcome to Cazzo Server</h1><p>Complete the initial setup to configure this server and create the first administrator account.</p></div></div>
        <div class="gl-alert">This setup is only available before the first administrator exists. The administrator will be able to manage users, repositories, and server settings.</div>
        <div class="gl-card"><div class="gl-card-header">Create administrator account</div><div class="gl-card-body">
          <form id="setupForm">
            <div class="grid-2">
              <div class="gl-form-group"><label class="gl-label" for="su_name">Server name</label><input class="gl-input" id="su_name" value="${esc(state.publicServer?.server?.name || 'Cazzo Server')}" maxlength="80" /></div>
              <div class="gl-form-group"><label class="gl-label" for="su_desc">Server description</label><input class="gl-input" id="su_desc" value="${esc(state.publicServer?.server?.description || '')}" maxlength="280" placeholder="Optional" /></div>
            </div>
            <div class="gl-form-group"><label class="gl-label" for="su_user">Administrator username</label><input class="gl-input" id="su_user" autocomplete="username" required minlength="3" maxlength="64" /><div class="gl-help">3-64 chars: letters, numbers, dot, underscore, dash.</div></div>
            <div class="grid-2">
              <div class="gl-form-group"><label class="gl-label" for="su_pass">Password</label><input class="gl-input" id="su_pass" type="password" autocomplete="new-password" required minlength="8" /></div>
              <div class="gl-form-group"><label class="gl-label" for="su_pass2">Confirm password</label><input class="gl-input" id="su_pass2" type="password" autocomplete="new-password" required minlength="8" /></div>
            </div>
            <div class="gl-form-group"><label class="gl-label" for="su_display">Display name (optional)</label><input class="gl-input" id="su_display" maxlength="80" /></div>
            <div class="divider"></div>
            <div class="gl-form-group"><label><input type="checkbox" id="su_reg" /> Enable public user registration</label></div>
            <div class="gl-form-group"><label><input type="checkbox" id="su_users" checked /> Enable public users directory</label></div>
            <div class="gl-form-group"><label><input type="checkbox" id="su_repos" checked /> Enable public repository browsing</label></div>
            <div id="setupMsg" class="muted small"></div>
            <div class="form-actions"><button class="gl-btn gl-btn-confirm" type="submit" id="setupSubmit">Complete setup</button></div>
          </form>
        </div></div>
      </div>`;
    $('setupForm').onsubmit = async (e) => {
      e.preventDefault();
      const msg = $('setupMsg'); msg.className = 'muted small'; msg.textContent = 'Creating administrator...';
      const pass = $('su_pass').value;
      const pass2 = $('su_pass2').value;
      if (pass !== pass2) { msg.className = 'bad small'; msg.textContent = 'Passwords do not match.'; return; }
      $('setupSubmit').disabled = true;
      try {
        const data = await api('/api/v1/setup', { method: 'POST', body: JSON.stringify({
          server_name: $('su_name').value.trim(),
          server_description: $('su_desc').value.trim(),
          username: $('su_user').value.trim(),
          password: pass,
          password_confirm: pass2,
          display_name: $('su_display').value.trim() || null,
          registration_enabled: $('su_reg').checked,
          public_users_directory_enabled: $('su_users').checked,
          public_repo_browsing_enabled: $('su_repos').checked,
        })});
        state.token = data.token; localStorage.setItem('cazzo_token', state.token);
        state.user = data.user;
        state.setupRequired = false;
        msg.className = 'ok small'; msg.textContent = 'Setup complete. Redirecting to dashboard...';
        await loadPublicServer();
        renderTopbar();
        setTimeout(() => go('#/admin'), 500);
      } catch (err) {
        msg.className = 'bad small'; msg.textContent = err.data?.message || err.message;
        $('setupSubmit').disabled = false;
        if (err.data?.error === 'setup_already_completed') { state.setupRequired = false; await loadPublicServer(); renderTopbar(); }
      }
    };
  }

  async function viewHome() {
    navActive('home');
    const s = state.publicServer || {};
    const features = s.features || {};
    const stats = s.stats || {};
    let reposHtml = '<div class="empty">Loading repositories…</div>';
    $('viewRoot').innerHTML = page(s.server?.name || 'Cazzo Server', s.server?.description || 'A self-hosted Cazzo repository server.', `
      <div class="grid-4" style="margin-bottom:16px">
        <div class="gl-card stat"><div class="stat-label">Public repositories</div><div class="stat-value">${esc(stats.public_repositories ?? '-')}</div><div class="stat-meta">Visible to everyone</div></div>
        <div class="gl-card stat"><div class="stat-label">Registered users</div><div class="stat-value">${esc(stats.users ?? (features.public_users_directory_enabled ? '-' : 'Private'))}</div><div class="stat-meta">${features.public_users_directory_enabled ? 'Public directory enabled' : 'Hidden by administrator'}</div></div>
        <div class="gl-card stat"><div class="stat-label">Server version</div><div class="stat-value" style="font-size:18px">${esc(s.server?.version || '-')}</div><div class="stat-meta">Cazzo server</div></div>
        <div class="gl-card stat"><div class="stat-label">Registration</div><div class="stat-value" style="font-size:18px">${features.registration_enabled ? 'Open' : 'Closed'}</div><div class="stat-meta">${features.registration_enabled ? 'New users can register' : 'Only admins can create users'}</div></div>
      </div>
      <div class="gl-card">
        <div class="gl-card-header"><span>Public repositories</span><a class="gl-btn gl-btn-sm" href="#/repositories">Browse all</a></div>
        <div id="homeRepos" class="repo-list"><div class="empty">Loading repositories…</div></div>
      </div>
    `);
    const container = $('homeRepos');
    if (!features.public_repo_browsing_enabled) {
      container.innerHTML = '<div class="empty"><h3>Public browsing is disabled</h3><p>The server administrator has disabled public repository browsing.</p></div>';
      return;
    }
    try {
      const d = await api('/api/v1/public/repositories');
      const repos = d.repositories || [];
      if (!repos.length) { container.innerHTML = '<div class="empty"><h3>No public repositories yet</h3><p>Public repositories created on this server will appear here.</p></div>'; return; }
      container.innerHTML = repos.slice(0, 8).map(r => repoItem(r, true)).join('');
    } catch (e) {
      container.innerHTML = `<div class="empty bad">${esc(e.data?.message || e.message)}</div>`;
    }
  }

  async function viewRepositories() {
    navActive('repositories');
    const features = state.publicServer?.features || {};
    $('viewRoot').innerHTML = page('Repositories', 'Browse repositories available to you.', `
      <div class="toolbar">
        <input class="gl-input" id="repoSearch" placeholder="Search repositories..." />
        <select class="gl-select" id="repoVisFilter"><option value="">All visibility</option><option value="public">Public</option><option value="private">Private</option></select>
        ${state.user ? `<a class="gl-btn gl-btn-confirm" href="#/dashboard" id="goCreateRepo">New repository</a>` : ''}
      </div>
      <div class="gl-card"><div id="reposList" class="repo-list"><div class="empty">Loading…</div></div></div>
    `);
    const container = $('reposList');
    let repos = [];
    try {
      if (state.user) {
        const d = await api('/api/v1/repositories');
        repos = d.repositories || [];
        // enrich owner usernames from public users if available
      } else {
        if (!features.public_repo_browsing_enabled) {
          container.innerHTML = '<div class="empty"><h3>Public browsing is disabled</h3><p>Sign in if you have access to private repositories.</p></div>';
          return;
        }
        const d = await api('/api/v1/public/repositories');
        repos = d.repositories || [];
      }
    } catch (e) {
      container.innerHTML = `<div class="empty bad">${esc(e.data?.message || e.message)}</div>`; return;
    }
    function render() {
      const q = $('repoSearch').value.trim().toLowerCase();
      const vis = $('repoVisFilter').value;
      const filtered = repos.filter(r => {
        if (vis && r.visibility !== vis) return false;
        if (!q) return true;
        return (r.name||'').toLowerCase().includes(q) || (r.description||'').toLowerCase().includes(q) || (r.owner_username||'').toLowerCase().includes(q);
      });
      if (!filtered.length) { container.innerHTML = '<div class="empty"><h3>No repositories found</h3><p>Try a different search or filter.</p></div>'; return; }
      container.innerHTML = filtered.map(r => repoItem(r, true)).join('');
    }
    $('repoSearch').oninput = render;
    $('repoVisFilter').onchange = render;
    render();
  }

  async function viewRepoDetail(id) {
    navActive('repositories');
    $('viewRoot').innerHTML = page('Repository', 'Loading repository details…', `<div class="gl-card"><div class="gl-card-body muted">Loading…</div></div>`);
    let repo, refs;
    try {
      const d = await api('/api/v1/repositories/' + encodeURIComponent(id));
      repo = d.repository;
      try { refs = (await api('/api/v1/repositories/' + encodeURIComponent(id) + '/refs')).refs; } catch { refs = null; }
    } catch (e) {
      const msg = e.status === 404 ? 'Repository not found or you do not have access.' : (e.data?.message || e.message);
      $('viewRoot').innerHTML = page('Repository unavailable', '', `<div class="gl-alert gl-alert-danger">${esc(msg)}</div><p><a class="gl-btn" href="#/repositories">Back to repositories</a></p>`);
      return;
    }
    const canManage = !!state.user && (state.user.is_admin || state.user.id === repo.owner_user_id);
    $('viewRoot').innerHTML = `
      <div class="page-header">
        <div>
          <h1>${esc(repo.name)}</h1>
          <p>${repo.description ? esc(repo.description) : '<span class="muted">No description</span>'}</p>
          <div class="repo-meta" style="margin-top:8px">
            <span class="gl-badge ${repo.visibility === 'public' ? 'gl-badge-success' : ''}">${esc(repo.visibility)}</span>
            <span>Default branch: ${esc(repo.default_branch || 'main')}</span>
            <span class="mono">ID: ${esc(repo.id)}</span>
          </div>
        </div>
        <div class="toolbar"><a class="gl-btn" href="#/repositories">Back</a></div>
      </div>
      <div class="grid-2">
        <div class="gl-card"><div class="gl-card-header">Repository details</div><div class="gl-card-body">
          <dl class="kv">
            <dt>Name</dt><dd>${esc(repo.name)}</dd>
            <dt>Visibility</dt><dd>${esc(repo.visibility)}</dd>
            <dt>Default branch</dt><dd>${esc(repo.default_branch || 'main')}</dd>
            <dt>Owner ID</dt><dd class="mono">${esc(repo.owner_user_id || '-')}</dd>
            <dt>Created</dt><dd>${esc(fmtDate(repo.created_at))}</dd>
            <dt>Updated</dt><dd>${esc(fmtDate(repo.updated_at))}</dd>
          </dl>
        </div></div>
        <div class="gl-card"><div class="gl-card-header">Refs</div><div class="gl-card-body">
          ${refs ? `
            <dl class="kv">
              <dt>HEAD</dt><dd class="mono">${esc(typeof refs.head === 'string' ? refs.head : JSON.stringify(refs.head))}</dd>
              <dt>Branches</dt><dd>${(refs.branches||[]).length ? esc((refs.branches||[]).map(b=>b.name).join(', ')) : '<span class="muted">No branches</span>'}</dd>
              <dt>Tags</dt><dd>${(refs.tags||[]).length ? esc((refs.tags||[]).map(t=>t.name).join(', ')) : '<span class="muted">No tags</span>'}</dd>
            </dl>` : `<div class="muted">Refs unavailable.</div>`}
        </div></div>
      </div>
      <div class="gl-card"><div class="gl-card-header">Snapshots</div><div class="gl-card-body" id="repoSnaps"><span class="muted">Loading snapshots…</span></div></div>
      <div class="gl-card"><div class="gl-card-header">Storage</div><div class="gl-card-body" id="repoStorage"><span class="muted">Loading storage stats…</span></div></div>
      <div class="gl-card"><div class="gl-card-header">Remote connection (CRP/1)</div><div class="gl-card-body">
        <p class="muted small">Use the Cazzo CLI to clone and sync this repository. Replace <code>OWNER</code> with the repository owner username.</p>
        <dl class="kv">
          <dt>Clone URL</dt><dd class="mono" id="cloneUrl"></dd>
          <dt>Clone</dt><dd><pre id="cloneCmd" style="margin:0"></pre></dd>
          <dt>Add remote</dt><dd><pre id="remoteCmd" style="margin:0"></pre></dd>
          <dt>Push</dt><dd><pre style="margin:0">cazzo push origin</pre></dd>
          <dt>Fetch / Pull</dt><dd><pre style="margin:0">cazzo fetch origin
cazzo pull origin</pre></dd>
        </dl>
      </div></div>
      ${canManage ? `
      <div class="gl-card"><div class="gl-card-header">Settings</div><div class="gl-card-body">
        <form id="repoEditForm">
          <div class="gl-form-group"><label class="gl-label">Name</label><input class="gl-input" id="re_name" value="${esc(repo.name)}" required /></div>
          <div class="gl-form-group"><label class="gl-label">Description</label><textarea class="gl-textarea" id="re_desc">${esc(repo.description || '')}</textarea></div>
          <div class="gl-form-group"><label class="gl-label">Visibility</label><select class="gl-select" id="re_vis"><option value="private" ${repo.visibility==='private'?'selected':''}>Private</option><option value="public" ${repo.visibility==='public'?'selected':''}>Public</option></select></div>
          <div id="repoEditMsg" class="small muted"></div>
          <div class="form-actions"><button class="gl-btn gl-btn-confirm" type="submit">Save changes</button></div>
        </form>
        <div class="divider"></div>
        <div class="danger-zone gl-card" style="margin:0"><div class="gl-card-body">
          <h3 style="margin-bottom:8px">Danger zone</h3>
          <p class="muted small">Delete this repository. This performs a soft-delete (hidden from normal access). Type the repository name to confirm.</p>
          <div class="toolbar"><input class="gl-input" id="repoDeleteConfirm" placeholder="Repository name" /><button class="gl-btn gl-btn-danger" id="repoDeleteBtn" type="button">Delete repository</button></div>
          <div id="repoDeleteMsg" class="small muted"></div>
        </div></div>
      </div></div>` : `
      <div class="gl-card"><div class="gl-card-body muted">Sign in with repository admin access to manage settings.</div></div>`}
    `;

    // snapshots
    try {
      const sd = await api('/api/v1/repositories/' + encodeURIComponent(id) + '/snapshots');
      const snaps = sd.snapshots || [];
      $('repoSnaps').innerHTML = snaps.length ? `<div style="overflow:auto"><table><thead><tr><th>ID</th><th>Message</th><th>Author</th><th>Created</th></tr></thead><tbody>${snaps.map(s=>`<tr><td class="mono">${esc(s.id)}</td><td>${esc(s.message||'')}</td><td>${esc(s.author||'-')}</td><td>${esc(fmtDate(s.created_at))}</td></tr>`).join('')}</tbody></table></div>` : '<div class="muted">No snapshots found.</div>';
    } catch (e) { $('repoSnaps').innerHTML = `<div class="bad">${esc(e.data?.message || e.message)}</div>`; }
    // storage
    try {
      const st = await api('/api/v1/repositories/' + encodeURIComponent(id) + '/storage');
      const storage = st.storage || st;
      $('repoStorage').innerHTML = `<pre>${esc(JSON.stringify(storage, null, 2))}</pre>`;
    } catch (e) { $('repoStorage').innerHTML = `<div class="bad">${esc(e.data?.message || e.message)}</div>`; }
    // remote connection helpers
    const origin = window.location.origin;
    const ownerHint = (state.user && state.user.username) ? state.user.username : 'OWNER';
    const cloneUrl = origin + '/' + encodeURIComponent(ownerHint) + '/' + encodeURIComponent(repo.name);
    const cloneUrlEl = document.getElementById('cloneUrl');
    const cloneCmdEl = document.getElementById('cloneCmd');
    const remoteCmdEl = document.getElementById('remoteCmd');
    if (cloneUrlEl) cloneUrlEl.textContent = cloneUrl;
    if (cloneCmdEl) cloneCmdEl.textContent = 'cazzo clone ' + cloneUrl;
    if (remoteCmdEl) remoteCmdEl.textContent = 'cazzo remote add origin ' + cloneUrl;

    const form = $('repoEditForm');
    if (form) {
      form.onsubmit = async (e) => {
        e.preventDefault();
        const msg = $('repoEditMsg'); msg.className = 'small muted'; msg.textContent = 'Saving...';
        try {
          await api('/api/v1/repositories/' + encodeURIComponent(id), { method:'PATCH', body: JSON.stringify({ name: $('re_name').value.trim(), description: $('re_desc').value, visibility: $('re_vis').value })});
          msg.className = 'small ok'; msg.textContent = 'Saved.';
          await viewRepoDetail(id);
          notice('success', 'Repository updated.');
        } catch (err) { msg.className = 'small bad'; msg.textContent = err.data?.message || err.message; }
      };
      $('repoDeleteBtn').onclick = async () => {
        const confirmName = $('repoDeleteConfirm').value;
        const msg = $('repoDeleteMsg');
        if (confirmName !== repo.name) { msg.className='small bad'; msg.textContent='Confirmation name does not match.'; return; }
        if (!confirm('Delete repository "' + repo.name + '"? This is a soft-delete.')) return;
        msg.className='small muted'; msg.textContent='Deleting...';
        try {
          await api('/api/v1/repositories/' + encodeURIComponent(id), { method:'DELETE', body: JSON.stringify({ confirm_name: confirmName })});
          notice('success', 'Repository deleted.');
          go('#/repositories');
        } catch (err) { msg.className='small bad'; msg.textContent = err.data?.message || err.message; }
      };
    }
  }

  async function viewUsers() {
    navActive('users');
    const features = state.publicServer?.features || {};
    if (!features.public_users_directory_enabled) {
      $('viewRoot').innerHTML = page('Users', '', `<div class="gl-alert gl-alert-warning">The public users directory is disabled by the server administrator.</div>`);
      return;
    }
    $('viewRoot').innerHTML = page('Users', 'Browse registered users on this server.', `
      <div class="toolbar"><input class="gl-input" id="userSearch" placeholder="Search users..." /></div>
      <div class="gl-card"><div id="usersList"><div class="empty">Loading…</div></div></div>
    `);
    let users = [];
    try {
      const d = await api('/api/v1/public/users');
      users = d.users || [];
    } catch (e) {
      $('usersList').innerHTML = `<div class="empty bad">${esc(e.data?.message || e.message)}</div>`; return;
    }
    function render() {
      const q = $('userSearch').value.trim().toLowerCase();
      const filtered = users.filter(u => !q || (u.username||'').toLowerCase().includes(q) || (u.display_name||'').toLowerCase().includes(q));
      if (!filtered.length) { $('usersList').innerHTML = '<div class="empty"><h3>No users found</h3></div>'; return; }
      $('usersList').innerHTML = filtered.map(u => `
        <div class="list-row">
          <div>
            <div class="list-row-title"><a href="#/users/${encodeURIComponent(u.username)}">${esc(u.display_name || u.username)}</a></div>
            <div class="list-row-sub">@${esc(u.username)} ${u.is_admin ? '· <span class="gl-badge gl-badge-info">admin</span>' : ''}</div>
          </div>
          <div><a class="gl-btn gl-btn-sm" href="#/users/${encodeURIComponent(u.username)}">View profile</a></div>
        </div>`).join('');
    }
    $('userSearch').oninput = render;
    render();
  }

  async function viewUserProfile(username) {
    navActive('users');
    $('viewRoot').innerHTML = page('User profile', 'Loading…', `<div class="gl-card"><div class="gl-card-body muted">Loading…</div></div>`);
    let user;
    try { user = (await api('/api/v1/public/users/' + encodeURIComponent(username))).user; }
    catch (e) { $('viewRoot').innerHTML = page('User not found', '', `<div class="gl-alert gl-alert-danger">${esc(e.data?.message || e.message)}</div>`); return; }
    $('viewRoot').innerHTML = `
      <div class="page-header"><div><h1>${esc(user.display_name || user.username)}</h1><p>@${esc(user.username)} ${user.is_admin ? '<span class="gl-badge gl-badge-info">admin</span>' : ''}</p></div></div>
      <div class="grid-2">
        <div class="gl-card"><div class="gl-card-header">Profile</div><div class="gl-card-body">
          <dl class="kv">
            <dt>Username</dt><dd>${esc(user.username)}</dd>
            <dt>Display name</dt><dd>${esc(user.display_name || '-')}</dd>
            <dt>Role</dt><dd>${user.is_admin ? 'Administrator' : 'User'}</dd>
            <dt>Joined</dt><dd>${esc(fmtDate(user.created_at))}</dd>
          </dl>
        </div></div>
        <div class="gl-card"><div class="gl-card-header">Public repositories</div><div id="userRepos" class="repo-list"><div class="empty">Loading…</div></div></div>
      </div>`;
    try {
      const d = await api('/api/v1/public/users/' + encodeURIComponent(username) + '/repositories');
      const repos = d.repositories || [];
      $('userRepos').innerHTML = repos.length ? repos.map(r => repoItem(r, false)).join('') : '<div class="empty"><h3>No public repositories</h3></div>';
    } catch (e) {
      $('userRepos').innerHTML = `<div class="empty muted">${esc(e.data?.message || e.message)}</div>`;
    }
  }

  async function viewLogin() {
    navActive('');
    if (state.user) { go('#/dashboard'); return; }
    $('viewRoot').innerHTML = `
      <div class="auth-wrap">
        <div class="page-header"><div><h1>Sign in</h1><p>Sign in to manage repositories and your account.</p></div></div>
        <div class="gl-card"><div class="gl-card-body">
          <form id="loginForm">
            <div class="gl-form-group"><label class="gl-label" for="li_user">Username</label><input class="gl-input" id="li_user" autocomplete="username" required /></div>
            <div class="gl-form-group"><label class="gl-label" for="li_pass">Password</label><input class="gl-input" id="li_pass" type="password" autocomplete="current-password" required /></div>
            <div id="loginMsg" class="small muted"></div>
            <div class="form-actions"><button class="gl-btn gl-btn-confirm" type="submit">Sign in</button>${state.publicServer?.features?.registration_enabled ? `<a class="gl-btn" href="#/register">Create account</a>` : ''}</div>
          </form>
        </div></div>
      </div>`;
    $('loginForm').onsubmit = async (e) => {
      e.preventDefault();
      const msg = $('loginMsg'); msg.className='small muted'; msg.textContent='Signing in...';
      try {
        const d = await api('/api/v1/auth/login', { method:'POST', body: JSON.stringify({ username: $('li_user').value.trim(), password: $('li_pass').value }) });
        state.token = d.token; localStorage.setItem('cazzo_token', state.token); state.user = d.user;
        msg.className='small ok'; msg.textContent='Signed in.';
        renderTopbar();
        go('#/dashboard');
      } catch (err) { msg.className='small bad'; msg.textContent = err.data?.message || (err.status === 401 ? 'Invalid username or password.' : err.message); }
    };
  }

  async function viewRegister() {
    navActive('');
    const features = state.publicServer?.features || {};
    if (!features.registration_enabled) {
      $('viewRoot').innerHTML = page('Registration closed', '', `<div class="gl-alert gl-alert-warning">Registration is disabled by the server administrator. Existing users can still <a href="#/login">sign in</a>.</div>`);
      return;
    }
    if (state.user) { go('#/dashboard'); return; }
    $('viewRoot').innerHTML = `
      <div class="auth-wrap">
        <div class="page-header"><div><h1>Create account</h1><p>Register a new account on this server.</p></div></div>
        <div class="gl-card"><div class="gl-card-body">
          <form id="regForm">
            <div class="gl-form-group"><label class="gl-label" for="re_user">Username</label><input class="gl-input" id="re_user" autocomplete="username" required minlength="3" maxlength="64" /><div class="gl-help">3-64 chars: letters, numbers, dot, underscore, dash.</div></div>
            <div class="gl-form-group"><label class="gl-label" for="re_display">Display name (optional)</label><input class="gl-input" id="re_display" maxlength="80" /></div>
            <div class="gl-form-group"><label class="gl-label" for="re_pass">Password</label><input class="gl-input" id="re_pass" type="password" autocomplete="new-password" required minlength="8" /><div class="gl-help">Minimum 8 characters.</div></div>
            <div class="gl-form-group"><label class="gl-label" for="re_pass2">Confirm password</label><input class="gl-input" id="re_pass2" type="password" autocomplete="new-password" required minlength="8" /></div>
            <div id="regMsg" class="small muted"></div>
            <div class="form-actions"><button class="gl-btn gl-btn-confirm" type="submit">Create account</button><a class="gl-btn" href="#/login">Sign in instead</a></div>
          </form>
        </div></div>
      </div>`;
    $('regForm').onsubmit = async (e) => {
      e.preventDefault();
      const msg = $('regMsg'); msg.className='small muted';
      const pass = $('re_pass').value, pass2 = $('re_pass2').value;
      if (pass !== pass2) { msg.className='small bad'; msg.textContent='Passwords do not match.'; return; }
      msg.textContent = 'Creating account...';
      try {
        await api('/api/v1/auth/register', { method:'POST', body: JSON.stringify({ username: $('re_user').value.trim(), password: pass, password_confirm: pass2, display_name: $('re_display').value.trim() || null }) });
        msg.className='small ok'; msg.textContent='Account created. You can now sign in.';
        setTimeout(() => go('#/login'), 1200);
      } catch (err) { msg.className='small bad'; msg.textContent = err.data?.message || err.message; }
    };
  }

  async function viewAccount() {
    navActive('');
    if (!state.user) { go('#/login'); return; }
    $('viewRoot').innerHTML = page('Account', 'Manage your profile and password.', `
      <div class="grid-2">
        <div class="gl-card"><div class="gl-card-header">Profile</div><div class="gl-card-body">
          <form id="profileForm">
            <div class="gl-form-group"><label class="gl-label">Username</label><input class="gl-input" value="${esc(state.user.username)}" disabled /><div class="gl-help">Username cannot be changed.</div></div>
            <div class="gl-form-group"><label class="gl-label" for="pf_display">Display name</label><input class="gl-input" id="pf_display" value="${esc(state.user.display_name || '')}" maxlength="80" /></div>
            <div id="profileMsg" class="small muted"></div>
            <div class="form-actions"><button class="gl-btn gl-btn-confirm" type="submit">Save profile</button></div>
          </form>
        </div></div>
        <div class="gl-card"><div class="gl-card-header">Change password</div><div class="gl-card-body">
          <form id="pwForm">
            <div class="gl-form-group"><label class="gl-label" for="pw_cur">Current password</label><input class="gl-input" id="pw_cur" type="password" autocomplete="current-password" required /></div>
            <div class="gl-form-group"><label class="gl-label" for="pw_new">New password</label><input class="gl-input" id="pw_new" type="password" autocomplete="new-password" required minlength="8" /></div>
            <div class="gl-form-group"><label class="gl-label" for="pw_new2">Confirm new password</label><input class="gl-input" id="pw_new2" type="password" autocomplete="new-password" required minlength="8" /></div>
            <div id="pwMsg" class="small muted"></div>
            <div class="form-actions"><button class="gl-btn gl-btn-confirm" type="submit">Change password</button></div>
          </form>
          <div class="gl-help" style="margin-top:8px">Changing your password will sign out existing sessions. You will need to sign in again.</div>
        </div></div>
      </div>
      <div class="gl-card"><div class="gl-card-header">Account information</div><div class="gl-card-body">
        <dl class="kv">
          <dt>User ID</dt><dd class="mono">${esc(state.user.id)}</dd>
          <dt>Role</dt><dd>${state.user.is_admin ? 'Administrator' : 'User'}</dd>
          <dt>Created</dt><dd>${esc(fmtDate(state.user.created_at))}</dd>
        </dl>
      </div></div>
    `);
    $('profileForm').onsubmit = async (e) => {
      e.preventDefault();
      const msg = $('profileMsg'); msg.className='small muted'; msg.textContent='Saving...';
      try {
        const d = await api('/api/v1/auth/profile', { method:'PATCH', body: JSON.stringify({ display_name: $('pf_display').value }) });
        state.user = d.user; renderTopbar();
        msg.className='small ok'; msg.textContent='Profile updated.';
      } catch (err) { msg.className='small bad'; msg.textContent = err.data?.message || err.message; }
    };
    $('pwForm').onsubmit = async (e) => {
      e.preventDefault();
      const msg = $('pwMsg'); msg.className='small muted';
      const n1 = $('pw_new').value, n2 = $('pw_new2').value;
      if (n1 !== n2) { msg.className='small bad'; msg.textContent='New passwords do not match.'; return; }
      msg.textContent = 'Changing password...';
      try {
        await api('/api/v1/auth/password', { method:'POST', body: JSON.stringify({ current_password: $('pw_cur').value, new_password: n1, new_password_confirm: n2 }) });
        msg.className='small ok'; msg.textContent='Password changed. Please sign in again.';
        state.token=''; state.user=null; localStorage.removeItem('cazzo_token'); renderTopbar();
        setTimeout(() => go('#/login'), 800);
      } catch (err) { msg.className='small bad'; msg.textContent = err.data?.message || err.message; }
    };
  }

  async function viewDashboard() {
    navActive('');
    if (!state.user) { go('#/login'); return; }
    $('viewRoot').innerHTML = page('Dashboard', `Signed in as ${state.user.username}.`, `
      <div class="grid-2">
        <div class="gl-card"><div class="gl-card-header"><span>Your repositories</span><button class="gl-btn gl-btn-sm gl-btn-confirm" id="showCreateRepo">New repository</button></div>
          <div id="myRepos" class="repo-list"><div class="empty">Loading…</div></div>
        </div>
        <div>
          <div class="gl-card hidden" id="createRepoCard"><div class="gl-card-header">Create repository</div><div class="gl-card-body">
            <form id="createRepoForm">
              <div class="gl-form-group"><label class="gl-label">Name</label><input class="gl-input" id="cr_name" required maxlength="100" /><div class="gl-help">Letters, numbers, dot, underscore, dash.</div></div>
              <div class="gl-form-group"><label class="gl-label">Description</label><textarea class="gl-textarea" id="cr_desc" placeholder="Optional"></textarea></div>
              <div class="gl-form-group"><label class="gl-label">Visibility</label><select class="gl-select" id="cr_vis"><option value="private">Private</option><option value="public">Public</option></select></div>
              <div class="gl-form-group"><label class="gl-label">Default branch</label><input class="gl-input" id="cr_branch" value="main" /></div>
              <div id="crMsg" class="small muted"></div>
              <div class="form-actions"><button class="gl-btn gl-btn-confirm" type="submit">Create repository</button><button class="gl-btn" type="button" id="cancelCreateRepo">Cancel</button></div>
            </form>
          </div></div>
          <div class="gl-card"><div class="gl-card-header">Account</div><div class="gl-card-body">
            <p class="muted">Manage your profile and password.</p>
            <a class="gl-btn" href="#/account">Account settings</a>
          </div></div>
        </div>
      </div>
    `);
    async function loadMine() {
      try {
        const d = await api('/api/v1/repositories');
        const repos = (d.repositories || []).filter(r => r.owner_user_id === state.user.id || true); // show all visible; dashboard is "your access"
        const mine = (d.repositories || []).filter(r => r.owner_user_id === state.user.id);
        const other = (d.repositories || []).filter(r => r.owner_user_id !== state.user.id);
        const list = mine.length ? mine : [];
        let html = '';
        if (mine.length) {
          html += mine.map(r => repoItem(r, false)).join('');
        } else {
          html += '<div class="empty"><h3>No repositories yet</h3><p>Create your first repository.</p></div>';
        }
        if (other.length) {
          html += `<div style="padding:12px 16px;border-top:1px solid var(--gl-border-default);background:var(--gl-bg-subtle);font-weight:600">Also visible to you</div>`;
          html += other.map(r => repoItem(r, true)).join('');
        }
        $('myRepos').innerHTML = html;
      } catch (e) { $('myRepos').innerHTML = `<div class="empty bad">${esc(e.data?.message || e.message)}</div>`; }
    }
    $('showCreateRepo').onclick = () => $('createRepoCard').classList.remove('hidden');
    $('cancelCreateRepo').onclick = () => $('createRepoCard').classList.add('hidden');
    $('createRepoForm').onsubmit = async (e) => {
      e.preventDefault();
      const msg = $('crMsg'); msg.className='small muted'; msg.textContent='Creating...';
      try {
        const d = await api('/api/v1/repositories', { method:'POST', body: JSON.stringify({ name: $('cr_name').value.trim(), description: $('cr_desc').value, visibility: $('cr_vis').value, default_branch: $('cr_branch').value.trim() || 'main' }) });
        msg.className='small ok'; msg.textContent='Repository created.';
        $('createRepoForm').reset();
        $('cr_branch').value='main';
        await loadMine();
        if (d.repository?.id) go('#/repositories/' + encodeURIComponent(d.repository.id));
      } catch (err) { msg.className='small bad'; msg.textContent = err.data?.message || err.message; }
    };
    await loadMine();
  }

  async function viewAdmin() {
    navActive('');
    if (!state.user) { go('#/login'); return; }
    if (!state.user.is_admin) {
      $('viewRoot').innerHTML = page('Access denied', '', `<div class="gl-alert gl-alert-danger">You do not have permission to access the administration area.</div>`);
      return;
    }
    $('viewRoot').innerHTML = page('Administration', 'Manage server settings, users, and repositories.', `
      <div class="grid-4" id="adminStats" style="margin-bottom:16px">
        <div class="gl-card stat"><div class="stat-label">Users</div><div class="stat-value" id="adUsers">-</div></div>
        <div class="gl-card stat"><div class="stat-label">Repositories</div><div class="stat-value" id="adRepos">-</div></div>
        <div class="gl-card stat"><div class="stat-label">Public repos</div><div class="stat-value" id="adPub">-</div></div>
        <div class="gl-card stat"><div class="stat-label">Private repos</div><div class="stat-value" id="adPriv">-</div></div>
      </div>

      <div class="gl-card"><div class="gl-card-header">Server settings</div><div class="gl-card-body">
        <form id="adminSettingsForm">
          <div class="grid-2">
            <div class="gl-form-group"><label class="gl-label" for="as_name">Server name</label><input class="gl-input" id="as_name" maxlength="80" required /></div>
            <div class="gl-form-group"><label class="gl-label" for="as_desc">Server description</label><input class="gl-input" id="as_desc" maxlength="280" /></div>
          </div>
          <div class="gl-form-group"><label><input type="checkbox" id="as_reg" /> Enable user registration</label></div>
          <div class="gl-form-group"><label><input type="checkbox" id="as_users" /> Enable public users directory</label><div class="gl-help">When disabled, the users directory and public profiles are not accessible.</div></div>
          <div class="gl-form-group"><label><input type="checkbox" id="as_repos" /> Enable public repository browsing</label><div class="gl-help">When disabled, anonymous visitors cannot browse public repositories.</div></div>
          <div id="asMsg" class="small muted"></div>
          <div class="form-actions"><button class="gl-btn gl-btn-confirm" type="submit">Save settings</button></div>
        </form>
      </div></div>

      <div class="gl-card"><div class="gl-card-header"><span>User management</span><span class="muted small">Admin only</span></div><div class="gl-card-body">
        <form id="adminCreateUserForm" style="margin-bottom:16px">
          <div class="grid-3">
            <div class="gl-form-group"><label class="gl-label">Username</label><input class="gl-input" id="au_user" required minlength="3" /></div>
            <div class="gl-form-group"><label class="gl-label">Temporary password</label><input class="gl-input" id="au_pass" type="password" required minlength="8" /></div>
            <div class="gl-form-group"><label class="gl-label">Display name</label><input class="gl-input" id="au_display" /></div>
          </div>
          <div class="gl-form-group"><label><input type="checkbox" id="au_admin" /> Administrator</label></div>
          <div id="auMsg" class="small muted"></div>
          <div class="form-actions"><button class="gl-btn gl-btn-confirm" type="submit">Create user</button></div>
        </form>
        <div class="divider"></div>
        <div style="overflow:auto"><table><thead><tr><th>Username</th><th>Display name</th><th>Role</th><th>Active</th><th>Created</th><th>Actions</th></tr></thead><tbody id="adminUsersBody"><tr><td colspan="6" class="muted">Loading…</td></tr></tbody></table></div>
      </div></div>

      <div class="gl-card"><div class="gl-card-header"><span>Repository management</span><span class="muted small">All repositories</span></div><div class="gl-card-body">
        <div class="toolbar"><input class="gl-input" id="adminRepoSearch" placeholder="Search repositories..." /></div>
        <div style="overflow:auto"><table><thead><tr><th>Name</th><th>Visibility</th><th>Owner ID</th><th>Default branch</th><th>Updated</th><th></th></tr></thead><tbody id="adminReposBody"><tr><td colspan="6" class="muted">Loading…</td></tr></tbody></table></div>
      </div></div>

      <div class="gl-card"><div class="gl-card-header">Server information</div><div class="gl-card-body" id="adminServerInfo"><span class="muted">Loading…</span></div></div>
    `);

    // Load settings
    try {
      const sd = await api('/api/v1/admin/settings');
      const s = sd.settings || {};
      $('as_name').value = s.server_name || '';
      $('as_desc').value = s.server_description || '';
      $('as_reg').checked = !!s.registration_enabled;
      $('as_users').checked = !!s.public_users_directory_enabled;
      $('as_repos').checked = !!s.public_repo_browsing_enabled;
    } catch (e) { $('asMsg').className='small bad'; $('asMsg').textContent = e.data?.message || e.message; }

    $('adminSettingsForm').onsubmit = async (e) => {
      e.preventDefault();
      const msg = $('asMsg'); msg.className='small muted'; msg.textContent='Saving...';
      try {
        await api('/api/v1/admin/settings', { method:'PATCH', body: JSON.stringify({
          server_name: $('as_name').value.trim(),
          server_description: $('as_desc').value.trim(),
          registration_enabled: $('as_reg').checked,
          public_users_directory_enabled: $('as_users').checked,
          public_repo_browsing_enabled: $('as_repos').checked,
        })});
        msg.className='small ok'; msg.textContent='Settings saved.';
        await loadPublicServer(); renderTopbar();
      } catch (err) { msg.className='small bad'; msg.textContent = err.data?.message || err.message; }
    };

    // Users
    async function loadAdminUsers() {
      try {
        const d = await api('/api/v1/admin/users');
        const users = d.users || [];
        $('adUsers').textContent = String(users.length);
        const body = $('adminUsersBody');
        if (!users.length) { body.innerHTML = '<tr><td colspan="6" class="muted">No users.</td></tr>'; return; }
        body.innerHTML = users.map(u => `
          <tr>
            <td>${esc(u.username)}${u.id === state.user.id ? ' <span class="gl-badge">you</span>' : ''}</td>
            <td>${esc(u.display_name || '-')}</td>
            <td>${u.is_admin ? '<span class="gl-badge gl-badge-info">admin</span>' : 'user'}</td>
            <td>${u.is_active ? '<span class="ok">active</span>' : '<span class="bad">disabled</span>'}</td>
            <td class="muted">${esc(fmtDate(u.created_at))}</td>
            <td>
              <div class="toolbar" style="margin:0">
                <button class="gl-btn gl-btn-sm" data-act="toggle" data-username="${esc(u.username)}" data-active="${u.is_active ? '1':'0'}">${u.is_active ? 'Disable' : 'Enable'}</button>
                <button class="gl-btn gl-btn-sm" data-act="resetpw" data-username="${esc(u.username)}">Reset password</button>
                <button class="gl-btn gl-btn-sm" data-act="role" data-username="${esc(u.username)}" data-admin="${u.is_admin ? '1':'0'}">${u.is_admin ? 'Remove admin' : 'Make admin'}</button>
                <button class="gl-btn gl-btn-sm gl-btn-danger" data-act="delete" data-username="${esc(u.username)}">Delete</button>
              </div>
            </td>
          </tr>`).join('');
        body.querySelectorAll('button[data-act]').forEach(btn => {
          btn.onclick = async () => {
            const act = btn.dataset.act; const username = btn.dataset.username;
            try {
              if (act === 'toggle') {
                const makeActive = btn.dataset.active !== '1';
                if (!confirm((makeActive ? 'Enable' : 'Disable') + ' user ' + username + '?')) return;
                await api('/api/v1/admin/users/' + encodeURIComponent(username), { method:'PATCH', body: JSON.stringify({ is_active: makeActive }) });
                notice('success', 'User updated.');
              } else if (act === 'resetpw') {
                const np = prompt('New password for ' + username + ' (min 8 chars):');
                if (!np) return;
                await api('/api/v1/admin/users/' + encodeURIComponent(username) + '/password', { method:'POST', body: JSON.stringify({ new_password: np }) });
                notice('success', 'Password reset.');
              } else if (act === 'role') {
                const makeAdmin = btn.dataset.admin !== '1';
                if (!confirm((makeAdmin ? 'Grant admin to ' : 'Remove admin from ') + username + '?')) return;
                await api('/api/v1/admin/users/' + encodeURIComponent(username), { method:'PATCH', body: JSON.stringify({ is_admin: makeAdmin }) });
                notice('success', 'User role updated.');
              } else if (act === 'delete') {
                const confirmName = prompt('Delete user "' + username + '"? This cannot be undone. Type the username to confirm:');
                if (confirmName !== username) { if (confirmName !== null) notice('error','Delete cancelled: username did not match.'); return; }
                await api('/api/v1/admin/users/' + encodeURIComponent(username), { method:'DELETE', body: '{}' });
                notice('success', 'User deleted.');
              }
              await loadAdminUsers();
            } catch (err) { notice('error', err.data?.message || err.message); }
          };
        });
      } catch (e) { $('adminUsersBody').innerHTML = `<tr><td colspan="6" class="bad">${esc(e.data?.message || e.message)}</td></tr>`; }
    }

    $('adminCreateUserForm').onsubmit = async (e) => {
      e.preventDefault();
      const msg = $('auMsg'); msg.className='small muted'; msg.textContent='Creating user...';
      try {
        await api('/api/v1/admin/users', { method:'POST', body: JSON.stringify({ username: $('au_user').value.trim(), password: $('au_pass').value, display_name: $('au_display').value.trim() || null, is_admin: $('au_admin').checked }) });
        msg.className='small ok'; msg.textContent='User created.';
        $('adminCreateUserForm').reset();
        await loadAdminUsers();
      } catch (err) { msg.className='small bad'; msg.textContent = err.data?.message || err.message; }
    };

    // Repos
    let adminRepos = [];
    async function loadAdminRepos() {
      try {
        const d = await api('/api/v1/repositories');
        adminRepos = d.repositories || [];
        $('adRepos').textContent = String(adminRepos.length);
        $('adPub').textContent = String(adminRepos.filter(r=>r.visibility==='public').length);
        $('adPriv').textContent = String(adminRepos.filter(r=>r.visibility==='private').length);
        renderAdminRepos();
      } catch (e) { $('adminReposBody').innerHTML = `<tr><td colspan="6" class="bad">${esc(e.data?.message || e.message)}</td></tr>`; }
    }
    function renderAdminRepos() {
      const q = ($('adminRepoSearch').value || '').trim().toLowerCase();
      const filtered = adminRepos.filter(r => !q || (r.name||'').toLowerCase().includes(q) || (r.id||'').toLowerCase().includes(q));
      const body = $('adminReposBody');
      if (!filtered.length) { body.innerHTML = '<tr><td colspan="6" class="muted">No repositories.</td></tr>'; return; }
      body.innerHTML = filtered.map(r => `<tr>
        <td><a href="#/repositories/${encodeURIComponent(r.id)}">${esc(r.name)}</a></td>
        <td><span class="gl-badge ${r.visibility==='public'?'gl-badge-success':''}">${esc(r.visibility)}</span></td>
        <td class="mono">${esc(r.owner_user_id||'-')}</td>
        <td>${esc(r.default_branch||'-')}</td>
        <td class="muted">${esc(fmtDate(r.updated_at))}</td>
        <td><a class="gl-btn gl-btn-sm" href="#/repositories/${encodeURIComponent(r.id)}">Open</a></td>
      </tr>`).join('');
    }
    $('adminRepoSearch').oninput = renderAdminRepos;

    // Server info
    try {
      const info = await api('/api/v1/server/info');
      $('adminServerInfo').innerHTML = `<pre>${esc(JSON.stringify(info, null, 2))}</pre>`;
    } catch (e) { $('adminServerInfo').innerHTML = `<div class="bad">${esc(e.data?.message || e.message)}</div>`; }

    await Promise.all([loadAdminUsers(), loadAdminRepos()]);
  }

  async function logout() {
    try { if (state.token) await api('/api/v1/auth/logout', { method:'POST', body:'{}' }); } catch {}
    state.token = ''; state.user = null; localStorage.removeItem('cazzo_token');
    renderTopbar();
    notice('success', 'Signed out.');
    go('#/');
  }

  async function router() {
    notice('');
    const r = parseRoute();
    state.route = r;
    // refresh setup/public state on first load or when needed
    if (!state.publicServer) await loadPublicServer();

    if (state.setupRequired && !(r.parts[0] === 'setup')) {
      go('#/setup');
      return;
    }
    if (!state.setupRequired && r.parts[0] === 'setup') {
      // allow viewing setup page which will show "complete"
    }

    const p = r.parts;
    if (p.length === 0) return viewHome();
    if (p[0] === 'setup') return viewSetup();
    if (p[0] === 'login') return viewLogin();
    if (p[0] === 'register') return viewRegister();
    if (p[0] === 'account') return viewAccount();
    if (p[0] === 'dashboard') return viewDashboard();
    if (p[0] === 'admin') return viewAdmin();
    if (p[0] === 'repositories' && p.length === 1) return viewRepositories();
    if (p[0] === 'repositories' && p.length === 2) return viewRepoDetail(decodeURIComponent(p[1]));
    if (p[0] === 'users' && p.length === 1) return viewUsers();
    if (p[0] === 'users' && p.length === 2) return viewUserProfile(decodeURIComponent(p[1]));

    $('viewRoot').innerHTML = page('Page not found', '', `<div class="gl-card"><div class="gl-card-body">The page you requested does not exist. <a href="#/">Go home</a></div></div>`);
  }

  window.addEventListener('hashchange', () => { router().catch(err => { console.error(err); notice('error', err.message || 'Unexpected error'); }); });

  async function init() {
    setTheme(state.theme);
    await loadPublicServer();
    await loadMe();
    // if setup required, force setup
    if (state.setupRequired) {
      // hide nav items that don't make sense
      renderTopbar();
      if (!location.hash.startsWith('#/setup')) location.hash = '#/setup';
      await router();
      return;
    }
    renderTopbar();
    // default route
    if (!location.hash) location.hash = '#/';
    await router();
  }

  init().catch(err => {
    console.error(err);
    $('viewRoot').innerHTML = `<div class="gl-alert gl-alert-danger">Failed to load the interface: ${esc(err.message || String(err))}</div>`;
  });
})();
