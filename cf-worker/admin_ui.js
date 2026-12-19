export const ADMIN_HTML = `<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>OBHOD Office — Панель подписок</title>
<style>
  *, *::before, *::after { box-sizing: border-box; }
  :root {
    --bg: #f5f5f3; --surface: #ffffff; --surface-2: #efefec;
    --border: #dcdcd6; --border-strong: #b4b4ac;
    --ink: #111111; --ink-2: #3f3f3c; --muted: #6e6e68;
    --inv-bg: #141414; --inv-ink: #ffffff;
    --danger: #b91c1c; --danger-bg: #fef2f2;
    --ok: #15803d; --ok-bg: #f0fdf4;
    --warn: #b45309; --warn-bg: #fffbeb;
    --radius: 6px;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  }
  body { margin: 0; background: var(--bg); color: var(--ink); font-family: var(--sans); font-size: 14px; line-height: 1.45; }
  .wrap { max-width: 1060px; margin: 0 auto; padding: 20px 18px 60px; }
  header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-bottom: 16px; border-bottom: 1px solid var(--border); margin-bottom: 20px; flex-wrap: wrap; }
  .brand { display: flex; align-items: center; gap: 12px; }
  .brand-title { font-size: 19px; font-weight: 700; letter-spacing: -0.02em; }
  .brand-sub { font-size: 12px; color: var(--muted); }
  .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .tabs { display: flex; gap: 6px; margin-bottom: 18px; }
  .btn { appearance: none; border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink); padding: 7px 13px; border-radius: var(--radius); font-size: 13px; font-weight: 600; cursor: pointer; transition: background 0.12s; }
  .btn:hover { background: var(--surface-2); }
  .btn-primary { background: var(--inv-bg); color: var(--inv-ink); border-color: var(--inv-bg); }
  .btn-primary:hover { opacity: 0.9; background: var(--inv-bg); }
  .btn-danger { color: var(--danger); border-color: #fecaca; background: var(--danger-bg); }
  .btn-danger:hover { background: #fee2e2; }
  .btn-sm { padding: 4px 9px; font-size: 12px; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); padding: 16px; margin-bottom: 16px; }
  .card h2, .card h3 { margin: 0 0 12px; font-size: 15px; font-weight: 700; }
  label { display: block; font-size: 12px; font-weight: 600; color: var(--ink-2); margin-bottom: 4px; }
  input[type="text"], input[type="password"], input[type="number"], input[type="search"], select, textarea { width: 100%; padding: 8px 10px; border: 1px solid var(--border-strong); border-radius: var(--radius); background: var(--surface); color: var(--ink); font-family: inherit; font-size: 13px; }
  textarea { font-family: var(--mono); font-size: 12px; min-height: 110px; resize: vertical; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
  .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; }
  .field { margin-bottom: 10px; }
  .table { width: 100%; border-collapse: collapse; }
  .table th, .table td { text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--border); vertical-align: middle; font-size: 13px; }
  .table th { font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }
  .badge { display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; border: 1px solid var(--border); background: var(--surface-2); color: var(--ink-2); }
  .badge-ok { background: var(--ok-bg); color: var(--ok); border-color: #bbf7d0; }
  .badge-off { background: var(--danger-bg); color: var(--danger); border-color: #fecaca; }
  .mono { font-family: var(--mono); font-size: 12px; }
  .muted { color: var(--muted); font-size: 12px; }
  .hidden { display: none !important; }
  .toast { position: fixed; right: 18px; bottom: 18px; background: var(--inv-bg); color: var(--inv-ink); padding: 10px 14px; border-radius: var(--radius); font-size: 13px; font-weight: 600; box-shadow: 0 8px 24px rgba(0,0,0,0.18); z-index: 999; max-width: 420px; }
  .modal-backdrop { position: fixed; inset: 0; background: rgba(0,0,0,0.45); display: flex; align-items: center; justify-content: center; padding: 16px; z-index: 500; }
  .modal { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; width: 100%; max-width: 780px; max-height: 90vh; overflow-y: auto; padding: 20px; }
  .modal-head { display: flex; align-items: center; justify-content: space-between; padding-bottom: 12px; margin-bottom: 14px; border-bottom: 1px solid var(--border); }
  .profile-item { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 12px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--bg); margin-bottom: 8px; flex-wrap: wrap; }
  .profile-item.editing { border-color: var(--inv-bg); background: #ffffff; }
  .login-box { max-width: 420px; margin: 90px auto; }
  .checkbox-row { display: flex; align-items: center; gap: 8px; font-size: 13px; cursor: pointer; }
  .checkbox-row input { width: auto; }
  .val-msg { font-size: 12px; padding: 6px 10px; border-radius: var(--radius); margin-top: 6px; }
  .val-ok { background: var(--ok-bg); color: var(--ok); border: 1px solid #bbf7d0; }
  .val-err { background: var(--danger-bg); color: var(--danger); border: 1px solid #fecaca; }
  .val-warn { background: var(--warn-bg); color: var(--warn); border: 1px solid #fde68a; }
  pre.json-preview { background: #141414; color: #f5f5f3; padding: 12px; border-radius: var(--radius); overflow: auto; max-height: 420px; font-size: 12px; font-family: var(--mono); }
</style>
</head>
<body>
<div id="loginView" class="wrap hidden">
  <div class="card login-box">
    <div class="brand" style="margin-bottom: 16px;">
      <svg width="40" height="40" viewBox="0 0 52 52" fill="none"><rect width="52" height="52" rx="10" fill="#141414"/><path d="M26 11L38 15.8V24.6C38 32.1 32.9 38.4 26 41C19.1 38.4 14 32.1 14 24.6V15.8L26 11Z" stroke="#FFF" stroke-width="2.4" stroke-linejoin="round"/><circle cx="26" cy="25.5" r="4.5" stroke="#FFF" stroke-width="2.2"/><path d="M26 17.5V21M26 30V33.5" stroke="#FFF" stroke-width="2" stroke-linecap="round"/></svg>
      <div><div class="brand-title">OBHOD Office</div><div class="brand-sub">Управление подписками сотрудников</div></div>
    </div>
    <div class="field"><label for="tokenInput">Admin Token</label><input id="tokenInput" type="password" placeholder="Вставьте ADMIN_TOKEN" autocomplete="current-password" /></div>
    <div id="loginErr" class="muted" style="color: var(--danger); margin-bottom: 10px;"></div>
    <button class="btn btn-primary" style="width: 100%;" onclick="doLogin()">Войти</button>
  </div>
</div>

<div id="appView" class="wrap hidden">
  <header>
    <div class="brand">
      <svg width="38" height="38" viewBox="0 0 52 52" fill="none"><rect width="52" height="52" rx="10" fill="#141414"/><path d="M26 11L38 15.8V24.6C38 32.1 32.9 38.4 26 41C19.1 38.4 14 32.1 14 24.6V15.8L26 11Z" stroke="#FFF" stroke-width="2.4" stroke-linejoin="round"/><circle cx="26" cy="25.5" r="4.5" stroke="#FFF" stroke-width="2.2"/><path d="M26 17.5V21M26 30V33.5" stroke="#FFF" stroke-width="2" stroke-linecap="round"/></svg>
      <div><div class="brand-title">OBHOD Office</div><div class="brand-sub">Центр раздачи VPN-подписок</div></div>
    </div>
    <div class="row">
      <button class="btn btn-sm" onclick="reloadAll()">Обновить</button>
      <button class="btn btn-sm" onclick="doLogout()">Выйти</button>
    </div>
  </header>

  <div class="tabs">
    <button id="tabUsers" class="btn btn-primary" onclick="switchTab('users')">Сотрудники</button>
    <button id="tabShared" class="btn" onclick="switchTab('shared')">Общий пул (всем)</button>
  </div>

  <section id="paneUsers">
    <div class="card">
      <h2>Добавить сотрудника</h2>
      <div class="grid-3" style="align-items: end;">
        <div class="field" style="margin:0;"><label for="newUserName">Имя сотрудника</label><input id="newUserName" type="text" placeholder="Например: Татьяна" /></div>
        <div class="field" style="margin:0;"><label for="newUserNote">Отдел / заметка (опционально)</label><input id="newUserNote" type="text" placeholder="Бухгалтерия, 1С" /></div>
        <div class="row" style="justify-content: space-between;">
          <label class="checkbox-row" style="margin:0;"><input id="newUserShared" type="checkbox" checked />Общий пул</label>
          <button class="btn btn-primary" onclick="createUser()">Создать ссылку</button>
        </div>
      </div>
    </div>
    <div class="card">
      <div class="row" style="justify-content: space-between; margin-bottom: 12px;">
        <h2 style="margin:0;">Список сотрудников (<span id="usersCount">0</span>)</h2>
        <input id="userSearch" type="search" placeholder="Поиск по имени, отделу или токену..." style="max-width: 280px;" oninput="renderUsers()" />
      </div>
      <div style="overflow-x: auto;">
        <table class="table">
          <thead><tr><th>Сотрудник</th><th>Статус</th><th>Профили</th><th>Последний визит</th><th>Действия</th></tr></thead>
          <tbody id="usersTbody"></tbody>
        </table>
      </div>
    </div>
  </section>

  <section id="paneShared" class="hidden">
    <div class="card">
      <h2>Настройки общего пула</h2>
      <div class="grid-3">
        <div class="field"><label for="sharedTitle">Название по умолчанию</label><input id="sharedTitle" type="text" placeholder="Офисный VPN" /></div>
        <div class="field"><label for="sharedIntervalMin">Автообновление (минут)</label><input id="sharedIntervalMin" type="number" min="5" max="43200" value="30" /></div>
        <div class="field"><label for="sharedMode">Режим по умолчанию</label><select id="sharedMode"><option value="all">Весь трафик (all)</option><option value="ru_direct">РФ напрямую (ru_direct)</option><option value="vpn_rules">Только по правилам (vpn_rules)</option></select></div>
      </div>
      <div class="field"><label for="sharedFallbacks">Резервные зеркала подписки (по одному HTTPS URL на строку, опционально)</label><textarea id="sharedFallbacks" style="min-height: 60px;" placeholder="https://mirror.example.com/sub/..."></textarea></div>
      <button class="btn btn-primary" onclick="saveSharedSettings()">Сохранить настройки пула</button>
    </div>
    <div class="card">
      <h2>Общие / временные VPN-профили (<span id="sharedCount">0</span>)</h2>
      <p class="muted" style="margin-top: -6px;">Эти профили автоматически прилетают всем сотрудникам, у которых включён «Общий пул».</p>
      <div id="sharedProfilesList"></div>
      <hr style="border:none; border-top:1px solid var(--border); margin: 16px 0;" />
      <h3 id="sharedFormTitle">Добавить профиль в общий пул</h3>
      <div id="sharedProfileForm"></div>
    </div>
  </section>
</div>

<div id="userModal" class="modal-backdrop hidden" onclick="if(event.target===this) closeUserModal()">
  <div class="modal">
    <div class="modal-head">
      <div><h2 id="modalUserTitle" style="margin:0;">Сотрудник</h2><div id="modalUserUrl" class="mono muted" style="word-break: break-all; margin-top: 2px;"></div></div>
      <button class="btn btn-sm" onclick="closeUserModal()">✕</button>
    </div>
    <div class="row" style="margin-bottom: 12px;">
      <button class="btn btn-sm btn-primary" onclick="copyText(currentUserUrl, 'HTTPS-ссылка скопирована')">Копировать HTTPS</button>
      <button class="btn btn-sm" onclick="copyDeepLink(currentUserUrl)">Копировать obhod://</button>
      <button class="btn btn-sm" onclick="downloadBootstrap()">bootstrap.json</button>
      <button class="btn btn-sm" onclick="previewUserBundle()">JSON</button>
      <label class="checkbox-row" style="margin-left: auto;"><input id="modalIncludeShared" type="checkbox" onchange="toggleUserIncludeShared()" />Общий пул</label>
    </div>
    <div class="grid-2" style="margin-bottom: 12px;">
      <div class="field" style="margin:0;"><label>Имя</label><input id="modalUserNameInput" type="text" /></div>
      <div class="row" style="align-items: end;">
        <div class="field" style="margin:0; flex:1;"><label>Отдел / заметка</label><input id="modalUserNoteInput" type="text" placeholder="Бухгалтерия" /></div>
        <button class="btn btn-sm" style="height: 35px;" onclick="saveUserMeta()">Сохранить</button>
      </div>
    </div>
    <div id="modalPreviewBox" class="hidden" style="margin-bottom: 14px;">
      <div class="row" style="justify-content: space-between; margin-bottom: 6px;"><strong>Итоговый OBHOD Bundle JSON</strong><button class="btn btn-sm" onclick="document.getElementById('modalPreviewBox').classList.add('hidden')">Скрыть</button></div>
      <pre id="modalPreviewPre" class="json-preview"></pre>
    </div>
    <h3>Личные профили сотрудника (<span id="modalProfilesCount">0</span>)</h3>
    <div id="modalProfilesList"></div>
    <hr style="border:none; border-top:1px solid var(--border); margin: 16px 0;" />
    <h3 id="userFormTitle">Подкинуть личный VPN этому сотруднику</h3>
    <div id="userProfileForm"></div>
  </div>
</div>

<div id="toast" class="toast hidden"></div>

<script>
  const STORAGE_KEY = "obhod_admin_token";
  let adminToken = sessionStorage.getItem(STORAGE_KEY) || "";
  let usersData = [];
  let sharedData = null;
  let currentUserToken = null;
  let currentUserUrl = "";
  let currentUserObj = null;
  let editingIndex = { shared: -1, user: -1 };

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.add("hidden"), 2800);
  }
  function esc(str) {
    return String(str ?? "").replace(/[&<>"']/g, s => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[s]));
  }
  function makeDeepLink(httpsUrl) {
    return "obhod://subscribe?url=" + encodeURIComponent(httpsUrl) + "&theme=classic&connect=1";
  }
  function copyDeepLink(httpsUrl) {
    copyText(makeDeepLink(httpsUrl), "Ссылка obhod:// скопирована (откроет OBHOD в 1 клик)");
  }
  async function api(method, path, body) {
    const res = await fetch(path, {
      method,
      headers: { "Authorization": "Bearer " + adminToken, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401) doLogout("Неверный токен или сессия истекла");
      throw new Error(data.error || ("HTTP " + res.status));
    }
    return data;
  }
  async function doLogin() {
    const val = document.getElementById("tokenInput").value.trim();
    if (!val) return;
    adminToken = val;
    document.getElementById("loginErr").textContent = "";
    try {
      await api("GET", "/admin/users");
      sessionStorage.setItem(STORAGE_KEY, adminToken);
      showApp();
    } catch (e) {
      adminToken = "";
      document.getElementById("loginErr").textContent = "Ошибка входа: " + e.message;
    }
  }
  function doLogout(reason) {
    sessionStorage.removeItem(STORAGE_KEY);
    adminToken = "";
    document.getElementById("appView").classList.add("hidden");
    document.getElementById("loginView").classList.remove("hidden");
    document.getElementById("tokenInput").value = "";
    document.getElementById("loginErr").textContent = reason || "";
  }
  async function showApp() {
    document.getElementById("loginView").classList.add("hidden");
    document.getElementById("appView").classList.remove("hidden");
    renderProfileForm("sharedProfileForm", "shared");
    renderProfileForm("userProfileForm", "user");
    await reloadAll();
  }
  async function reloadAll() {
    try {
      const [uRes, sRes] = await Promise.all([api("GET", "/admin/users"), api("GET", "/admin/shared")]);
      usersData = uRes.users || [];
      sharedData = sRes || { profiles: [] };
      renderUsers();
      renderShared();
    } catch (e) { showToast("Ошибка загрузки: " + e.message); }
  }
  function switchTab(tab) {
    document.getElementById("paneUsers").classList.toggle("hidden", tab !== "users");
    document.getElementById("paneShared").classList.toggle("hidden", tab !== "shared");
    document.getElementById("tabUsers").className = tab === "users" ? "btn btn-primary" : "btn";
    document.getElementById("tabShared").className = tab === "shared" ? "btn btn-primary" : "btn";
  }
  function fmtDate(iso) {
    if (!iso) return "Ещё не подключался";
    try { return new Date(iso).toLocaleString("ru-RU", { day:"2-digit", month:"2-digit", hour:"2-digit", minute:"2-digit" }); } catch { return iso; }
  }
  function copyText(text, label) {
    navigator.clipboard.writeText(text).then(() => showToast(label || "Скопировано")).catch(() => prompt("Скопируйте вручную:", text));
  }
  function renderUsers() {
    const q = (document.getElementById("userSearch")?.value || "").trim().toLowerCase();
    const filtered = q
      ? usersData.filter(u => (u.name || "").toLowerCase().includes(q) || (u.note || "").toLowerCase().includes(q) || (u.token || "").toLowerCase().includes(q))
      : usersData;
    document.getElementById("usersCount").textContent = q ? (filtered.length + " / " + usersData.length) : usersData.length;
    const tb = document.getElementById("usersTbody");
    if (!filtered.length) {
      tb.innerHTML = '<tr><td colspan="5" class="muted" style="text-align:center; padding:24px;">Никого не найдено.</td></tr>';
      return;
    }
    tb.innerHTML = filtered.map(u => {
      const seen = u.last_seen
        ? '<div>' + esc(fmtDate(u.last_seen.at)) + '</div><div class="muted">' + esc(u.last_seen.os || "") + ' ' + esc(u.last_seen.model || "") + '</div>'
        : '<span class="muted">Ещё не обновлялся</span>';
      const statusBadge = u.active ? '<span class="badge badge-ok">Активен</span>' : '<span class="badge badge-off">Отключён</span>';
      const sharedInfo = u.include_shared ? "+ общий пул" : "только личные";
      const noteBadge = u.note ? ' <span class="badge">' + esc(u.note) + '</span>' : "";
      return '<tr>' +
        '<td><strong>' + esc(u.name || "Без имени") + '</strong>' + noteBadge + '<div class="mono muted">' + esc(u.token.slice(0, 14)) + '…</div></td>' +
        '<td>' + statusBadge + '</td>' +
        '<td><strong>' + u.personal_profiles + '</strong> личн. <span class="muted">(' + sharedInfo + ')</span></td>' +
        '<td>' + seen + '</td>' +
        '<td><div class="row">' +
          '<button class="btn btn-sm btn-primary" data-act="open" data-tok="' + esc(u.token) + '">Профили</button>' +
          '<button class="btn btn-sm" data-act="copy" data-url="' + esc(u.subscription_url) + '">HTTPS</button>' +
          '<button class="btn btn-sm" data-act="deep" data-url="' + esc(u.subscription_url) + '">obhod://</button>' +
          '<button class="btn btn-sm" data-act="toggle" data-tok="' + esc(u.token) + '" data-next="' + (!u.active) + '">' + (u.active ? "Выкл" : "Вкл") + '</button>' +
          '<button class="btn btn-sm btn-danger" data-act="del" data-tok="' + esc(u.token) + '" data-name="' + esc(u.name) + '">Удалить</button>' +
        '</div></td></tr>';
    }).join("");
  }
  document.getElementById("usersTbody").addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-act]");
    if (!btn) return;
    const act = btn.dataset.act;
    if (act === "open") openUserModal(btn.dataset.tok);
    else if (act === "copy") copyText(btn.dataset.url, "HTTPS-ссылка скопирована");
    else if (act === "deep") copyDeepLink(btn.dataset.url);
    else if (act === "toggle") toggleUserActive(btn.dataset.tok, btn.dataset.next === "true");
    else if (act === "del") deleteUser(btn.dataset.tok, btn.dataset.name);
  });
  async function createUser() {
    const name = document.getElementById("newUserName").value.trim();
    const note = document.getElementById("newUserNote").value.trim();
    const include_shared = document.getElementById("newUserShared").checked;
    if (!name) { showToast("Введите имя сотрудника"); return; }
    try {
      const res = await api("POST", "/admin/users", { name, note, include_shared });
      document.getElementById("newUserName").value = "";
      document.getElementById("newUserNote").value = "";
      await reloadAll();
      copyText(res.subscription_url, "Сотрудник создан, ссылка скопирована!");
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  async function toggleUserActive(token, nextActive) {
    try {
      await api("PUT", "/admin/users/" + token, { active: nextActive });
      showToast(nextActive ? "Доступ включён" : "Доступ отключён");
      await reloadAll();
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  async function deleteUser(token, name) {
    if (!confirm('Удалить ссылку сотрудника "' + (name || token) + '"?')) return;
    try {
      await api("DELETE", "/admin/users/" + token);
      showToast("Ссылка удалена");
      await reloadAll();
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  function renderShared() {
    if (!sharedData) return;
    document.getElementById("sharedTitle").value = sharedData.title || "Офисный VPN";
    document.getElementById("sharedIntervalMin").value = sharedData.update_interval_minutes || 30;
    document.getElementById("sharedMode").value = (sharedData.defaults && sharedData.defaults.vpn_mode) || "all";
    document.getElementById("sharedFallbacks").value = (sharedData.fallback_urls || []).join("\\n");
    const profs = sharedData.profiles || [];
    document.getElementById("sharedCount").textContent = profs.length;
    renderProfilesList("sharedProfilesList", profs, "shared");
  }
  async function saveSharedSettings() {
    const title = document.getElementById("sharedTitle").value.trim() || "Офисный VPN";
    const ivMin = Math.max(5, Number(document.getElementById("sharedIntervalMin").value) || 30);
    const vpn_mode = document.getElementById("sharedMode").value;
    const fallback_urls = document.getElementById("sharedFallbacks").value.split(/\\r?\\n/).map(s => s.trim()).filter(s => s.startsWith("https://"));
    try {
      await api("PUT", "/admin/shared", {
        title, update_interval_minutes: ivMin, update_interval: Math.max(1, Math.round(ivMin / 60)),
        fallback_urls, defaults: { ...(sharedData.defaults || {}), vpn_mode, auto_select: true },
      });
      showToast("Настройки общего пула сохранены");
      await reloadAll();
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  function profileTypeBadge(p) {
    const t = (p.type || (p.uri ? "uri" : "unknown")).toLowerCase();
    if (t === "amneziawg" || t === "awg") {
      const cfg = String(p.config || "").toLowerCase();
      return /\\b(jc|jmin|jmax|s1|s2|h1|h2|h3|h4)\\s*=/.test(cfg) ? "AmneziaWG" : "WireGuard";
    }
    if (t === "openvpn" || t === "ovpn") return "OpenVPN";
    if (t === "singbox") return "sing-box JSON";
    if (p.uri) return String(p.uri).split("://")[0].toUpperCase() || "URI";
    return t;
  }
  function validateProfileInput(type, val) {
    const text = String(val || "").trim();
    if (!text) return { ok: false, level: "err", msg: "Поле конфига пустое" };
    if (type === "uri") {
      if (!/^(vless|vmess|trojan|ss|hysteria2|hy2|tuic|wg|wireguard):\\/\\//i.test(text)) {
        return { ok: false, level: "err", msg: "Ожидается VPN-ссылка (vless://, hysteria2://, ss://, trojan:// и т.д.)" };
      }
      return { ok: true, level: "ok", msg: "URI выглядит корректно" };
    }
    if (type === "amneziawg") {
      const hasIface = /\\[interface\\]/i.test(text);
      const hasPeer = /\\[peer\\]/i.test(text);
      const hasPriv = /^\\s*privatekey\\s*=/im.test(text);
      const hasAddr = /^\\s*address\\s*=/im.test(text);
      const hasPub = /^\\s*publickey\\s*=/im.test(text);
      const hasEp = /^\\s*endpoint\\s*=/im.test(text);
      const hasAllow = /^\\s*allowedips\\s*=/im.test(text);
      if (!hasIface || !hasPeer || !hasPriv || !hasAddr || !hasPub || !hasEp || !hasAllow) {
        return { ok: false, level: "err", msg: "В конфиге WG/AWG не хватает обязательных полей ([Interface], PrivateKey, Address, [Peer], PublicKey, Endpoint, AllowedIPs)" };
      }
      const hasObfs = /^\\s*(jc|jmin|jmax|s1|s2|h1|h2|h3|h4)\\s*=/im.test(text);
      const isSplit = !/0\\.0\\.0\\.0\\/0/.test(text);
      return {
        ok: true,
        level: "ok",
        msg: (hasObfs ? "AmneziaWG" : "WireGuard") + " валиден" + (isSplit ? " · офисный split-tunnel" : " · полный туннель"),
      };
    }
    if (type === "openvpn") {
      const hasClient = /^\\s*client\\b/m.test(text);
      const hasDev = /^\\s*dev\\s+tun\\b/m.test(text);
      const hasRemote = /^\\s*remote\\s+/m.test(text);
      const hasCa = /<ca>[\\s\\S]*<\\/ca>/.test(text);
      if (!hasClient || !hasDev || !hasRemote || !hasCa) {
        return { ok: false, level: "err", msg: "OpenVPN требует автономный профиль с client, dev tun, remote и встроенным блоком <ca>...</ca>" };
      }
      return { ok: true, level: "ok", msg: "OpenVPN профиль валиден" };
    }
    return { ok: true, level: "ok", msg: "OK" };
  }
  function renderProfilesList(containerId, profiles, scope) {
    const el = document.getElementById(containerId);
    if (!profiles || !profiles.length) {
      el.innerHTML = '<div class="muted" style="padding: 8px 0;">Профилей пока нет.</div>';
      return;
    }
    el.innerHTML = profiles.map((p, idx) => {
      const isEd = editingIndex[scope] === idx;
      return '<div class="profile-item' + (isEd ? ' editing' : '') + '"><div><strong>' + esc(p.name || p.id || ("Профиль #" + (idx+1))) + '</strong><span class="badge" style="margin-left: 6px;">' + esc(profileTypeBadge(p)) + '</span><span class="muted" style="margin-left: 6px;">приоритет: ' + esc(p.priority ?? 100) + '</span>' + (p.id ? '<div class="mono muted">id: ' + esc(p.id) + '</div>' : '') + '</div><div class="row"><button class="btn btn-sm" data-ed-scope="' + scope + '" data-ed-idx="' + idx + '">Изменить</button><button class="btn btn-sm btn-danger" data-rm-scope="' + scope + '" data-rm-idx="' + idx + '">Удалить</button></div></div>';
    }).join("");
  }
  document.addEventListener("click", (ev) => {
    const rmBtn = ev.target.closest("button[data-rm-scope]");
    if (rmBtn) { removeProfile(rmBtn.dataset.rmScope, Number(rmBtn.dataset.rmIdx)); return; }
    const edBtn = ev.target.closest("button[data-ed-scope]");
    if (edBtn) { startEditProfile(edBtn.dataset.edScope, Number(edBtn.dataset.edIdx)); return; }
    const cancelBtn = ev.target.closest("button[data-pf-cancel]");
    if (cancelBtn) { cancelEditProfile(cancelBtn.dataset.pfCancel); return; }
    const subBtn = ev.target.closest("button[data-pf-submit]");
    if (subBtn) { submitProfile(subBtn.dataset.pfSubmit); return; }
  });
  function renderProfileForm(containerId, scope) {
    const pfx = scope + "_pf_";
    document.getElementById(containerId).innerHTML =
      '<div class="grid-3">' +
        '<div class="field"><label>Тип протокола</label><select id="' + pfx + 'type" data-pf-type="' + scope + '"><option value="uri">URI ссылка (VLESS / Hy2 / SS / Trojan)</option><option value="amneziawg">WireGuard / AmneziaWG (.conf)</option><option value="openvpn">OpenVPN (.ovpn)</option></select></div>' +
        '<div class="field"><label>Название в OBHOD</label><input id="' + pfx + 'name" type="text" placeholder="Например: Офис WG или Временный Hy2" /></div>' +
        '<div class="field"><label>Приоритет (меньше = выше)</label><input id="' + pfx + 'prio" type="number" value="50" /></div>' +
      '</div>' +
      '<div class="field">' +
        '<div class="row" style="justify-content: space-between; margin-bottom: 4px;"><label id="' + pfx + 'label" style="margin:0;">VPN-ссылка (vless://, hysteria2://, ss://, trojan://)</label><label id="' + pfx + 'fileWrap" class="btn btn-sm hidden" style="margin:0; cursor:pointer;">Загрузить файл (.conf / .ovpn)<input id="' + pfx + 'file" type="file" accept=".conf,.ovpn,.txt" class="hidden" data-pf-file="' + scope + '" /></label></div>' +
        '<textarea id="' + pfx + 'val" data-pf-val="' + scope + '" placeholder="Вставьте ссылку или содержимое конфига..."></textarea>' +
        '<div id="' + pfx + 'valMsg" class="val-msg hidden"></div>' +
      '</div>' +
      '<div class="row">' +
        '<button id="' + pfx + 'submit" class="btn btn-primary" data-pf-submit="' + scope + '">Добавить профиль</button>' +
        '<button id="' + pfx + 'cancel" class="btn hidden" data-pf-cancel="' + scope + '">Отмена</button>' +
      '</div>';
  }
  document.addEventListener("change", (ev) => {
    if (ev.target.dataset.pfType) { updateProfileFormHint(ev.target.dataset.pfType); runLiveValidation(ev.target.dataset.pfType); }
    if (ev.target.dataset.pfFile) loadFileIntoTextarea(ev.target.dataset.pfFile, ev.target);
  });
  document.addEventListener("input", (ev) => {
    if (ev.target.dataset.pfVal) runLiveValidation(ev.target.dataset.pfVal);
  });
  function runLiveValidation(scope) {
    const pfx = scope + "_pf_";
    const box = document.getElementById(pfx + "valMsg");
    const val = document.getElementById(pfx + "val").value.trim();
    if (!val) { box.classList.add("hidden"); return; }
    const type = document.getElementById(pfx + "type").value;
    const res = validateProfileInput(type, val);
    box.textContent = res.msg;
    box.className = "val-msg val-" + res.level;
  }
  function updateProfileFormHint(scope) {
    const pfx = scope + "_pf_";
    const t = document.getElementById(pfx + "type").value;
    const lbl = document.getElementById(pfx + "label");
    const fw = document.getElementById(pfx + "fileWrap");
    const ta = document.getElementById(pfx + "val");
    if (t === "uri") {
      lbl.textContent = "VPN-ссылка (vless://, hysteria2://, ss://, trojan://)";
      ta.placeholder = "hysteria2://... или vless://...";
      fw.classList.add("hidden");
    } else if (t === "amneziawg") {
      lbl.textContent = "Содержимое файла WireGuard / AmneziaWG (.conf)";
      ta.placeholder = "[Interface]\\nPrivateKey = ...\\n[Peer]\\n...";
      fw.classList.remove("hidden");
    } else {
      lbl.textContent = "Содержимое автономного файла OpenVPN (.ovpn)";
      ta.placeholder = "client\\ndev tun\\nremote ...";
      fw.classList.remove("hidden");
    }
  }
  function startEditProfile(scope, idx) {
    const list = scope === "shared" ? (sharedData.profiles || []) : (currentUserObj.profiles || []);
    const p = list[idx];
    if (!p) return;
    editingIndex[scope] = idx;
    const pfx = scope + "_pf_";
    const type = (p.type === "awg" ? "amneziawg" : p.type === "ovpn" ? "openvpn" : p.type) || (p.uri ? "uri" : "amneziawg");
    document.getElementById(pfx + "type").value = type;
    updateProfileFormHint(scope);
    document.getElementById(pfx + "name").value = p.name || "";
    document.getElementById(pfx + "prio").value = p.priority ?? 50;
    document.getElementById(pfx + "val").value = type === "uri" ? (p.uri || "") : (p.config || "");
    document.getElementById(pfx + "submit").textContent = "Сохранить изменения";
    document.getElementById(pfx + "cancel").classList.remove("hidden");
    document.getElementById(scope === "shared" ? "sharedFormTitle" : "userFormTitle").textContent = "Редактирование профиля: " + (p.name || p.id);
    runLiveValidation(scope);
    if (scope === "shared") renderProfilesList("sharedProfilesList", list, "shared");
    else renderProfilesList("modalProfilesList", list, "user");
  }
  function cancelEditProfile(scope) {
    editingIndex[scope] = -1;
    const pfx = scope + "_pf_";
    document.getElementById(pfx + "name").value = "";
    document.getElementById(pfx + "val").value = "";
    document.getElementById(pfx + "valMsg").classList.add("hidden");
    document.getElementById(pfx + "submit").textContent = "Добавить профиль";
    document.getElementById(pfx + "cancel").classList.add("hidden");
    document.getElementById(scope === "shared" ? "sharedFormTitle" : "userFormTitle").textContent =
      scope === "shared" ? "Добавить профиль в общий пул" : "Подкинуть личный VPN этому сотруднику";
    if (scope === "shared") renderProfilesList("sharedProfilesList", sharedData?.profiles || [], "shared");
    else if (currentUserObj) renderProfilesList("modalProfilesList", currentUserObj.profiles || [], "user");
  }
  function loadFileIntoTextarea(scope, input) {
    const file = input.files && input.files[0];
    if (!file) return;
    const pfx = scope + "_pf_";
    const reader = new FileReader();
    reader.onload = () => {
      document.getElementById(pfx + "val").value = String(reader.result || "");
      const nameInput = document.getElementById(pfx + "name");
      if (!nameInput.value.trim()) nameInput.value = file.name.replace(/\\.(conf|ovpn|txt)$/i, "");
      runLiveValidation(scope);
      showToast("Файл загружен: " + file.name);
    };
    reader.readAsText(file);
    input.value = "";
  }
  function slugId(name) {
    const base = String(name || "vpn").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 24) || "vpn";
    return base + "-" + Math.random().toString(36).slice(2, 6);
  }
  async function submitProfile(scope) {
    const pfx = scope + "_pf_";
    const type = document.getElementById(pfx + "type").value;
    const name = document.getElementById(pfx + "name").value.trim();
    const priority = Number(document.getElementById(pfx + "prio").value) || 100;
    const val = document.getElementById(pfx + "val").value.trim();
    if (!name || !val) { showToast("Заполните название и конфиг/ссылку"); return; }
    const check = validateProfileInput(type, val);
    if (!check.ok) { runLiveValidation(scope); showToast("Ошибка проверки: " + check.msg); return; }

    const list = scope === "shared" ? [...(sharedData.profiles || [])] : [...(currentUserObj.profiles || [])];
    const edIdx = editingIndex[scope];
    const existingId = (edIdx >= 0 && list[edIdx] && list[edIdx].id) ? list[edIdx].id : slugId(name);
    const profile = { id: existingId, name, type, priority };
    if (type === "uri") profile.uri = val;
    else profile.config = val;

    if (edIdx >= 0 && edIdx < list.length) list[edIdx] = profile;
    else list.push(profile);

    try {
      if (scope === "shared") {
        await api("PUT", "/admin/shared", { ...sharedData, profiles: list });
        cancelEditProfile("shared");
        showToast(edIdx >= 0 ? "Профиль обновлён в общем пуле" : "Профиль добавлен в общий пул");
        await reloadAll();
      } else {
        const res = await api("PUT", "/admin/users/" + currentUserToken, { profiles: list });
        currentUserObj = res.user;
        cancelEditProfile("user");
        showToast(edIdx >= 0 ? "Личный профиль обновлён" : "Личный профиль добавлен");
        renderModalUser();
        await reloadAll();
      }
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  async function removeProfile(scope, idx) {
    try {
      if (editingIndex[scope] === idx) cancelEditProfile(scope);
      if (scope === "shared") {
        const next = (sharedData.profiles || []).filter((_, i) => i !== idx);
        await api("PUT", "/admin/shared", { ...sharedData, profiles: next });
        showToast("Профиль удалён из общего пула");
        await reloadAll();
      } else {
        const next = (currentUserObj.profiles || []).filter((_, i) => i !== idx);
        const res = await api("PUT", "/admin/users/" + currentUserToken, { profiles: next });
        currentUserObj = res.user;
        showToast("Личный профиль удалён");
        renderModalUser();
        await reloadAll();
      }
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  async function openUserModal(token) {
    try {
      const res = await api("GET", "/admin/users/" + token);
      currentUserToken = token;
      currentUserUrl = res.subscription_url;
      currentUserObj = res.user;
      cancelEditProfile("user");
      document.getElementById("modalPreviewBox").classList.add("hidden");
      renderModalUser();
      document.getElementById("userModal").classList.remove("hidden");
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  function renderModalUser() {
    document.getElementById("modalUserTitle").textContent = currentUserObj.name || "Сотрудник";
    document.getElementById("modalUserUrl").textContent = currentUserUrl;
    document.getElementById("modalUserNameInput").value = currentUserObj.name || "";
    document.getElementById("modalUserNoteInput").value = currentUserObj.note || "";
    document.getElementById("modalIncludeShared").checked = currentUserObj.include_shared !== false;
    const profs = currentUserObj.profiles || [];
    document.getElementById("modalProfilesCount").textContent = profs.length;
    renderProfilesList("modalProfilesList", profs, "user");
  }
  async function saveUserMeta() {
    const name = document.getElementById("modalUserNameInput").value.trim();
    const note = document.getElementById("modalUserNoteInput").value.trim();
    try {
      const res = await api("PUT", "/admin/users/" + currentUserToken, { name, note });
      currentUserObj = res.user;
      renderModalUser();
      showToast("Данные сотрудника сохранены");
      await reloadAll();
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  function closeUserModal() {
    cancelEditProfile("user");
    document.getElementById("userModal").classList.add("hidden");
    currentUserToken = null;
  }
  async function toggleUserIncludeShared() {
    const val = document.getElementById("modalIncludeShared").checked;
    try {
      const res = await api("PUT", "/admin/users/" + currentUserToken, { include_shared: val });
      currentUserObj = res.user;
      showToast(val ? "Общий пул подключён" : "Общий пул отключён для сотрудника");
      await reloadAll();
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  async function previewUserBundle() {
    try {
      const data = await api("GET", "/admin/users/" + currentUserToken + "/preview");
      document.getElementById("modalPreviewPre").textContent = JSON.stringify(data, null, 2);
      document.getElementById("modalPreviewBox").classList.remove("hidden");
    } catch (e) { showToast("Ошибка: " + e.message); }
  }
  function downloadBootstrap() {
    const payload = {
      theme: "classic",
      subscription_url: currentUserUrl,
      subscription_name: currentUserObj.name ? ("Офисный VPN — " + currentUserObj.name) : "Офисный VPN",
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "bootstrap.json";
    a.click();
    URL.revokeObjectURL(a.href);
    showToast("bootstrap.json скачан (тема Классика + ссылка)");
  }
  document.getElementById("tokenInput").addEventListener("keydown", e => { if (e.key === "Enter") doLogin(); });
  if (adminToken) showApp();
  else document.getElementById("loginView").classList.remove("hidden");
</script>
</body>
</html>`;
