/* SHOWREEL REFEITORIO — aplicação (JavaScript simples, sem dependências) */
(() => {
  "use strict";

  const CATS = ["carne", "peixe", "vegan", "dieta"];
  const CAT_LABEL = { carne: "Carne", peixe: "Peixe", vegan: "Vegan", dieta: "Dieta", sem_escolha: "Sem escolha" };
  const CAT_ICON = { carne: "🥩", peixe: "🐟", vegan: "🥦", dieta: "🥗" };
  // Estrutura da ementa de cada dia: 2 pratos de carne, 1 de peixe, 1 vegan e 1 de dieta
  const CAT_MAX = { carne: 2, peixe: 1, vegan: 1, dieta: 1 };
  // Separadores da carne: 1 prato de carne vermelha + 1 de carne branca
  const MEAT_KINDS = ["vermelha", "branca"];
  const KIND_LABEL = { vermelha: "Carne vermelha", branca: "Carne branca" };
  const catLabel = (c, kind) => (c === "carne" && KIND_LABEL[kind]) || CAT_LABEL[c] || c;
  const PROFILE_EMOJIS = ["😀", "😎", "🤓", "🥳", "😇", "🤠", "👩‍🍳", "👨‍🍳", "🧑‍💻", "👩‍💼", "👨‍💼", "🎬", "🎥", "📸", "🎞️", "🎧",
    "⚽", "🚴", "🏃", "🌻", "🌈", "⭐", "🔥", "🍀", "🐱", "🐶", "🦊", "🐼", "🦁", "🐧", "🍕", "🍔", "🥗", "🍣", "🍰", "☕"];
  const WEEKDAYS = ["domingo", "segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado"];
  const MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"];

  const $app = document.getElementById("app");
  const $user = document.getElementById("topbar-user");
  const $toast = document.getElementById("toast");
  const $offline = document.getElementById("offline");

  const state = {
    session: null,
    overview: null,
    selection: {},      // meal_date -> dish_id escolhido (colaborador)
    timers: [],
    busy: false,
    editor: null,       // estado do editor de ementa (cozinha)
  };

  // ------------------------------------------------------------------ utilitários
  const h = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function parseISODate(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d);
  }
  function longDate(iso) {
    const d = parseISODate(iso);
    return `${WEEKDAYS[d.getDay()]}, ${d.getDate()} de ${MONTHS[d.getMonth()]}`;
  }
  const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);
  const deadlineText = () => {
    const s = state.session || {};
    return `${s.deadline_label || "15h00"} do ${s.deadline_weekdays === false ? "dia anterior" : "dia útil anterior"}`;
  };
  const companyOptions = (selected, name = "company") => ((state.session && state.session.companies) || ["Nova Imagem", "Showreel", "Light Film", "Contracampo", "Outro"])
    .map((c) => `<label class="company-opt"><input type="radio" name="${name}" value="${h(c)}" ${selected === c ? "checked" : ""} required><span>${h(c)}</span></label>`).join("");
  function shortDate(iso) {
    const [y, m, d] = iso.split("-");
    return `${d}/${m}/${y}`;
  }
  function timeOf(isoDateTime) {
    if (!isoDateTime) return "";
    return isoDateTime.slice(11, 16);
  }
  function dateTimeOf(isoDateTime) {
    if (!isoDateTime) return "";
    return `${shortDate(isoDateTime.slice(0, 10))} ${isoDateTime.slice(11, 16)}`;
  }
  function addDays(iso, n) {
    const d = parseISODate(iso);
    d.setDate(d.getDate() + n);
    const p = (x) => String(x).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  }
  function todayISO() {
    // Data de hoje em Lisboa, corrigida pelo relógio do servidor
    const offset = state.session && state.session.clockOffset ? state.session.clockOffset : 0;
    try {
      return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Lisbon", year: "numeric", month: "2-digit", day: "2-digit" })
        .format(new Date(Date.now() + offset));
    } catch (e) {
      const d = new Date(Date.now() + offset);
      const p = (x) => String(x).padStart(2, "0");
      return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
    }
  }
  // Fotografia de perfil, emoji ou iniciais
  function avatarHtml(u, size = "") {
    if (!u) return "";
    const cls = `avatar ${size}`;
    if (u.avatar_at && (u.id || u.user_id)) {
      return `<img class="${cls}" src="/avatar/${u.id || u.user_id}?v=${encodeURIComponent(u.avatar_at)}" alt="" loading="lazy">`;
    }
    if (u.emoji) return `<span class="${cls} emoji" aria-hidden="true">${h(u.emoji)}</span>`;
    const name = u.name || u.user_name || "";
    const ini = name.split(/\s+/).filter(Boolean).map((p) => p[0]).slice(0, 2).join("").toUpperCase();
    return `<span class="${cls}" aria-hidden="true">${h(ini || "?")}</span>`;
  }
  const canOrder = () => !!(state.session && state.session.can_order);
  const nextMealDay = () => (state.session && state.session.next_meal_day) || addDays(todayISO(), 1);

  function clearTimers() {
    state.timers.forEach((t) => { clearInterval(t); clearTimeout(t); });
    state.timers = [];
  }

  let toastTimer = null;
  function toast(msg, kind = "") {
    $toast.textContent = msg;
    $toast.className = `toast ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => $toast.classList.add("hidden"), kind === "err" ? 7000 : 4500);
  }

  async function api(method, path, body) {
    let res;
    try {
      res = await fetch(path, {
        method,
        credentials: "same-origin",
        headers: body ? { "Content-Type": "application/json" } : {},
        body: body ? JSON.stringify(body) : undefined,
      });
      $offline.classList.add("hidden");
    } catch (e) {
      $offline.classList.remove("hidden");
      throw new Error("Sem ligação ao servidor. Verifique a rede e tente novamente.");
    }
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (res.status === 401 && !path.startsWith("/api/auth/")) {
      state.session = { ...(state.session || {}), role: null, user: null };
      renderTopbar();
      go(path.startsWith("/api/admin") ? "#/cozinha" : "#/entrar");
      throw new Error((data && data.detail) || "Sessão expirada. Inicie sessão novamente.");
    }
    if (!res.ok) {
      const err = new Error((data && data.detail) || `Erro ${res.status}`);
      err.data = data || {};
      throw err;
    }
    return data;
  }

  function go(hash) {
    if (location.hash === hash) route();
    else location.hash = hash;
  }

  function parseHash() {
    const raw = location.hash.replace(/^#/, "") || "/";
    const [path, query] = raw.split("?");
    return { path, params: new URLSearchParams(query || "") };
  }

  function loading() {
    $app.innerHTML = `<div class="loading"><div class="spinner"></div><p>A carregar…</p></div>`;
  }

  function setBusy(btn, busy, label) {
    if (!btn) return;
    if (busy) {
      btn.dataset.label = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = label || "A processar…";
    } else {
      btn.disabled = false;
      if (btn.dataset.label) btn.innerHTML = btn.dataset.label;
    }
  }

  // ------------------------------------------------------------------ topo
  function renderTopbar() {
    const s = state.session;
    if (!s || !s.role) { $user.innerHTML = ""; return; }
    let who;
    if (s.role === "admin") who = `<span class="who">👩‍🍳 ${h(s.user.name)}</span>`;
    else if (s.role === "sysadmin" && !s.can_order) who = `<span class="who">🛡️ Administração</span>`;
    else {
      const label = s.role === "sysadmin" ? `🛡️ ${h(s.user.name.split(" ")[0])}` : `Olá, ${h(s.user.name.split(" ")[0])}`;
      who = `<a class="who" href="#/perfil" title="O meu perfil">${avatarHtml(s.user)}<span>${label}</span></a>`;
    }
    $user.innerHTML = `${who}<button class="btn-ghost" id="logout">Sair</button>`;
    document.getElementById("logout").onclick = async () => {
      try { await api("POST", "/api/auth/logout"); } catch (e) { /* ignora */ }
      state.session = { ...s, role: null, user: null };
      renderTopbar();
      go(s.role === "sysadmin" ? "#/admin" : s.role === "admin" ? "#/cozinha" : "#/entrar");
    };
  }

  async function loadSession() {
    state.session = await api("GET", "/api/session");
    state.session.clockOffset = Date.parse(state.session.server_time) - Date.now();
    renderTopbar();
    showVersion(state.session.version);
  }

  // Versão da app (rodapé, «O meu perfil», definições da cozinha) e aviso quando a app foi atualizada
  function showVersion(version) {
    if (!version) return;
    const el = document.getElementById("app-version");
    if (el) el.textContent = `v${version}`;
    let seen = null;
    try { seen = localStorage.getItem("refeitorio-versao"); localStorage.setItem("refeitorio-versao", version); } catch (e) { /* sem armazenamento */ }
    if (seen && seen !== version && !state.versionToast) {
      state.versionToast = true;
      setTimeout(() => toast(`A app foi atualizada para a versão ${version}.`, "ok"), 600);
    }
  }

  // ------------------------------------------------------------------ router
  async function route() {
    clearTimers();
    const { path, params } = parseHash();
    if (!state.session) {
      try { await loadSession(); } catch (e) { renderFatal(e.message); return; }
    }
    const role = state.session.role;

    if (path === "/entrar" || path === "/registo") {
      if (role === "user") return go("#/");
      return renderAuth(path === "/registo" ? "register" : "login");
    }
    // Refeições e perfil: colaboradores e também contas de Administração
    if (path === "/almoco" || path === "/perfil" || path === "/convites") {
      if (!canOrder()) return go(role === "sysadmin" ? "#/admin" : "#/entrar");
      if (path === "/convites") return renderInvites();
      return path === "/perfil" ? renderProfile() : renderUserHome();
    }
    const kitchenOk = role === "admin" || role === "sysadmin";
    if (path === "/cozinha" && !kitchenOk) return renderAdminLogin();
    if (path.startsWith("/cozinha")) {
      if (!kitchenOk) return go("#/cozinha");
      const tab = path.split("/")[2] || "confirmados";
      return renderKitchen(tab, params);
    }
    if (path === "/admin" && role !== "sysadmin") return renderSysLogin();
    if (path.startsWith("/admin")) {
      if (role !== "sysadmin") return go("#/admin");
      return renderSys(path.split("/")[2] || "listas", params);
    }
    // início
    if (role === "sysadmin") return go("#/admin/listas");
    if (role === "admin") return go("#/cozinha/confirmados");
    if (role === "user") return renderUserHome();
    return renderAuth("login");
  }

  function renderFatal(msg) {
    $app.innerHTML = `<div class="card center"><div class="empty"><div class="big">📡</div><p>${h(msg)}</p>
      <button class="btn btn-accent" id="retry">Tentar novamente</button></div></div>`;
    document.getElementById("retry").onclick = () => { state.session = null; route(); };
  }

  // ------------------------------------------------------------------ autenticação
  function demoBox() {
    if (!state.session || !state.session.demo) return "";
    return `
      <div class="card" style="margin-top:18px;border:2px dashed var(--accent)">
        <div class="eyebrow">🧪 Modo de teste</div>
        <p class="small" style="margin-bottom:12px">Dados fictícios, sem envio de emails. Entre com um toque:</p>
        <div class="actions" style="margin-top:0">
          <a class="btn btn-accent" href="/_demo/entrar?perfil=user">Entrar como colaborador</a>
          <a class="btn" href="/_demo/entrar?perfil=admin">Entrar como cozinha</a>
        </div>
        <a class="btn btn-outline btn-block" style="margin-top:10px" href="/_demo/entrar?perfil=sysadmin">🛡️ Entrar como administrador</a>
        <p class="small muted" style="margin:12px 0 0">Ou à mão — colaborador: <b>ana@exemplo.pt</b> / <b>demo1234</b> · cozinha: <b>cozinha</b> / <b>demo</b>
        · administrador: <b>administrador</b> / <b>demo</b> · administrador que também faz pedidos: <b>admin@exemplo.pt</b> / <b>demo1234</b>
        (no ecrã inicial ou em «Administração»). Também pode criar uma conta nova.</p>
      </div>`;
  }

  function renderAuth(mode) {
    const iosHint = isIOS() && !isStandalone()
      ? `<p class="small muted center" style="margin-top:14px">📱 No iPhone: toque em <b>Partilhar</b> e depois em <b>Adicionar ao ecrã principal</b> para instalar a app.</p>` : "";
    $app.innerHTML = `
      <div class="auth-wrap">
        <div class="auth-hero">
          <div class="plate" aria-hidden="true">🍽️</div>
          <h1>Reserve o seu almoço</h1>
          <p class="muted">Escolha o prato até às ${deadlineText()} e confirme a presença no próprio dia.</p>
        </div>
        <div class="card">
          <div class="tabs" role="tablist">
            <button type="button" class="${mode === "login" ? "active" : ""}" data-mode="login">Entrar</button>
            <button type="button" class="${mode === "register" ? "active" : ""}" data-mode="register">Criar conta</button>
          </div>
          <form id="auth-form" novalidate>
            ${mode === "register" ? `
            <label class="field"><span>Nome</span><input class="input" name="name" autocomplete="name" required placeholder="Nome e apelido"></label>
            <div class="field"><span>Empresa</span><div class="company-pick">${companyOptions("")}</div></div>` : ""}
            <label class="field"><span>Email</span><input class="input" name="email" type="email" autocomplete="email" inputmode="email" required placeholder="nome@empresa.pt"></label>
            <label class="field"><span>Palavra-passe</span><input class="input" name="password" type="password" autocomplete="${mode === "register" ? "new-password" : "current-password"}" required minlength="6" placeholder="${mode === "register" ? "Mínimo 6 caracteres" : "A sua palavra-passe"}"></label>
            <button class="btn btn-accent btn-block" type="submit">${mode === "register" ? "Criar conta e entrar" : "Entrar"}</button>
          </form>
          <div id="sys-status"></div>
        </div>
        <nav class="acessos" aria-label="Outros acessos">
          <a href="#/cozinha">👩‍🍳 Acesso da cozinha</a>
          <a href="#/admin">🛡️ Administração</a>
        </nav>
        ${demoBox()}
        ${iosHint}
      </div>`;
    $app.querySelectorAll(".tabs button").forEach((b) => {
      b.onclick = () => go(b.dataset.mode === "register" ? "#/registo" : "#/entrar");
    });
    const form = document.getElementById("auth-form");
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = Object.fromEntries(new FormData(form).entries());
      if (!fd.email || !fd.password || (mode === "register" && !fd.name)) { toast("Preencha todos os campos.", "err"); return; }
      if (mode === "register" && !fd.company) { toast("Escolha a empresa a que pertence.", "err"); return; }
      const btn = form.querySelector("button[type=submit]");
      setBusy(btn, true);
      try {
        const r = await api("POST", mode === "register" ? "/api/auth/register" : "/api/auth/login", fd);
        await loadSession();
        toast(mode === "register" ? "Conta criada. Bem-vindo(a)!" : "Sessão iniciada.", "ok");
        go(r && r.role === "sysadmin" ? "#/almoco" : "#/");
      } catch (e) {
        setBusy(btn, false);
        const slot = document.getElementById("sys-status");
        if (e.data && e.data.unverified && slot) { slot.innerHTML = confirmBox({ message: e.message }, e.data.email); bindResend(slot); }
        else toast(e.message, "err");
      }
    };
  }

  function renderAdminLogin() {
    $app.innerHTML = `
      <div class="auth-wrap">
        <div class="auth-hero">
          <div class="plate" aria-hidden="true">👩‍🍳</div>
          <h1>Painel da cozinha</h1>
          <p class="muted">Acesso exclusivo com as credenciais da cozinha ou da Administração.</p>
        </div>
        <div class="card">
          <form id="admin-form">
            <label class="field"><span>Utilizador ou email</span><input class="input" name="username" autocomplete="username" required></label>
            <label class="field"><span>Palavra-passe</span><input class="input" name="password" type="password" autocomplete="current-password" required></label>
            <button class="btn btn-block" type="submit">Entrar na cozinha</button>
          </form>
          <div id="sys-status"></div>
        </div>
        <a class="kitchen-link" href="#/entrar">← Voltar ao acesso dos colaboradores</a>
        ${demoBox()}
      </div>`;
    const form = document.getElementById("admin-form");
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const btn = form.querySelector("button");
      setBusy(btn, true);
      try {
        await api("POST", "/api/auth/admin-login", Object.fromEntries(new FormData(form).entries()));
        await loadSession();
        go("#/cozinha/confirmados");
      } catch (e) {
        setBusy(btn, false);
        const slot = document.getElementById("sys-status");
        if (e.data && e.data.unverified) { slot.innerHTML = confirmBox({ message: e.message }, e.data.email); bindResend(slot); }
        else toast(e.message, "err");
      }
    };
  }

  // ------------------------------------------------------------------ colaborador
  async function renderUserHome(silent) {
    clearTimers();
    if (!silent) loading();
    let ov;
    try { ov = await api("GET", "/api/me/overview"); } catch (e) { if (!silent) renderFatal(e.message); return; }
    if (!["/", "/almoco"].includes(parseHash().path) || !canOrder()) return;
    state.overview = ov;
    ov.upcoming.forEach((u) => {
      if (!(u.meal_date in state.selection)) state.selection[u.meal_date] = u.my_order ? u.my_order.dish_id : null;
    });
    drawUserHome();

    // Atualiza automaticamente quando chega a hora limite (15h00) de alguma ementa aberta.
    const offset = Date.parse(ov.server_time) - Date.now();
    ov.upcoming.filter((u) => u.open).forEach((u) => {
      const ms = Date.parse(u.deadline) - (Date.now() + offset) + 1000;
      if (ms > 0 && ms < 24 * 3600 * 1000) state.timers.push(setTimeout(() => renderUserHome(true), ms));
    });
    // Atualização periódica leve (ex.: nova ementa publicada)
    state.timers.push(setInterval(() => { if (!state.busy && document.visibilityState === "visible") renderUserHome(true); }, 60000));
  }

  // Separadores da área pessoal (o separador «Convites» só aparece se a Administração o ativar nesta conta)
  function userNav(active) {
    const s = state.session;
    const invites = !!(s.user && s.user.can_invite);
    const tabs = [];
    if (s.role === "sysadmin") tabs.push(["#/admin/listas", "🛡️ Voltar à Administração", ""]);
    tabs.push([s.role === "sysadmin" ? "#/almoco" : "#/", s.role === "sysadmin" ? "🍽️ O meu almoço" : "🍽️ Ementas e reservas", "almoco"]);
    if (invites) tabs.push(["#/convites", "👥 Convites", "convites"]);
    tabs.push(["#/perfil", "🙂 O meu perfil", "perfil"]);
    if (s.role !== "sysadmin" && !invites) return "";
    return `<nav class="nav-tabs">${tabs.map(([href, label, key]) => `<a href="${href}" class="${key === active ? "active" : ""}">${label}</a>`).join("")}</nav>`;
  }

  function drawUserHome() {
    const ov = state.overview;
    const firstName = h(ov.user.name.split(" ")[0]);
    const t = ov.today_order;
    const tg = ov.today_guests || [];
    const guestsToday = tg.length ? `
      <div class="guest-today"><div class="eyebrow">👥 Os seus convidados hoje</div>
        <ul>${tg.map((g) => `<li><b>${h(g.guest_name)}</b> · ${h(g.label)}: ${h(g.dish_name)} ${g.confirmed_at ? `<span class="tick">✓</span>` : ""}</li>`).join("")}</ul></div>` : "";

    let todayInner;
    // A reserva de hoje é uma «senha de almoço»: o talão destaca-se ao confirmar e a senha fica carimbada
    const senha = (stub) => `
        <div class="senha ${t.confirmed_at ? "is-stamped" : ""}">
          <div class="senha-corpo">
            <span class="senha-cat"><i class="dot ${t.category === "carne" && t.kind === "branca" ? "carne_branca" : t.category}"></i>${catLabel(t.category, t.kind)}</span>
            <div class="senha-prato">${t.category === "sem_escolha" ? "O que houver disponível" : h(t.dish_name)}</div>
            ${t.confirmed_at ? `<div class="carimbo" aria-hidden="true">Confirmado<small>${timeOf(t.confirmed_at)}</small></div>` : ""}
          </div>
          <div class="senha-talao">${stub}</div>
        </div>`;
    const noChoiceBox = `
        <div class="sem-escolha">
          <p><b>Não reservou almoço para hoje.</b> Pode confirmar na mesma, <b>sem escolha</b>:
            fica com o que houver disponível na cozinha.</p>
          <button class="btn btn-hero btn-block" id="checkin-sem-escolha">Confirmar almoço sem escolha</button>
        </div>`;
    if (t && t.category === "sem_escolha") {
      todayInner = senha(`<p class="senha-nota">Almoço sem reserva, confirmado às ${timeOf(t.confirmed_at)}. Bom apetite!</p>`);
    } else if (t && t.confirmed_at) {
      todayInner = senha(`<p class="senha-nota">Presença registada às ${timeOf(t.confirmed_at)}. Bom apetite!</p>`);
    } else if (t) {
      todayInner = senha(`<button class="btn btn-hero btn-block" id="checkin">Confirmar o meu almoço</button>
          <p class="senha-nota">Carregue quando estiver no refeitório.</p>`);
    } else if (tg.length && tg.some((g) => !g.confirmed_at)) {
      todayInner = `<p class="muted" style="margin-top:10px">Não tem reserva própria para hoje.</p>
        <button class="btn btn-hero btn-block" id="checkin"><span class="ico">👥</span> CONFIRMAR ALMOÇO DOS CONVIDADOS</button>
        ${ov.today_no_choice ? noChoiceBox : ""}`;
    } else if (tg.length) {
      todayInner = `<div class="confirmed-big">✅ Almoço dos convidados confirmado</div>${ov.today_no_choice ? noChoiceBox : ""}`;
    } else if (ov.today_meal_day === false) {
      todayInner = `<p class="muted" style="margin-top:10px">🗓️ ${h(ov.today_no_meal)}</p>
        <p class="small muted">Há almoços de segunda a sexta-feira, exceto feriados.</p>`;
    } else if (ov.today_no_choice) {
      todayInner = noChoiceBox;
    } else {
      todayInner = `<p class="muted" style="margin-top:10px">Não tem reserva de almoço para hoje.</p>
        <p class="small muted">As reservas são feitas até às ${deadlineText()}.</p>`;
    }

    const cards = ov.upcoming.map(menuCard).join("");
    const noTomorrow = ov.tomorrow_published ? "" : `
      <div class="card"><div class="notice notice-info"><span class="ico">🕒</span>
        <div>A ementa do próximo dia com almoço (${h(ov.tomorrow_long)}) ainda não foi publicada pela cozinha. Volte mais tarde.</div></div></div>`;

    setTimeout(refreshInstallUI, 0);
    const adminNav = userNav("almoco");
    $app.innerHTML = `${adminNav}
      <div class="user-layout">
        <aside class="side">
          <section class="card today-card">
            <h2 class="today-date">Hoje<small>${h(cap(ov.today_long))}</small></h2>
            ${todayInner}
            ${guestsToday}
          </section>
          ${adminNav ? "" : `<a class="kitchen-link" href="#/perfil" style="margin-top:12px">🙂 O meu perfil · fotografia e emoji</a>`}
        </aside>
        <section>
          <div id="install-card"></div>
          <h1 style="margin:6px 2px 14px">Ementas e reservas</h1>
          ${ov.user.company ? "" : `
          <div class="card" style="border:2px solid var(--accent)">
            <div class="eyebrow">Falta um dado</div>
            <h2>A que empresa pertence?</h2>
            <form id="company-form"><div class="company-pick">${companyOptions("")}</div>
              <button class="btn btn-accent btn-block" type="submit" style="margin-top:12px">Guardar empresa</button></form>
          </div>`}
          ${noTomorrow}
          ${cards || (ov.tomorrow_published ? "" : "")}
          ${!ov.upcoming.length ? `<div class="card empty"><div class="big">📋</div><p>Ainda não há ementas publicadas para os próximos dias.</p></div>` : ""}
        </section>
      </div>`;

    const companyForm = document.getElementById("company-form");
    if (companyForm) companyForm.onsubmit = async (ev) => {
      ev.preventDefault();
      const company = new FormData(companyForm).get("company");
      if (!company) { toast("Escolha uma empresa.", "err"); return; }
      try { const r = await api("PUT", "/api/me/company", { company }); toast(r.message, "ok"); renderUserHome(true); }
      catch (e) { toast(e.message, "err"); }
    };

    const noChoiceBtn = document.getElementById("checkin-sem-escolha");
    if (noChoiceBtn) noChoiceBtn.onclick = async () => {
      if (!confirm("Confirmar o almoço de hoje sem escolha?\nFica com o prato que houver disponível na cozinha.")) return;
      setBusy(noChoiceBtn, true, "A confirmar…");
      try {
        const r = await api("POST", "/api/checkin/sem-escolha");
        toast(r.message, "ok");
        renderUserHome(true);
      } catch (e) { toast(e.message, "err"); setBusy(noChoiceBtn, false); }
    };
    const checkinBtn = document.getElementById("checkin");
    if (checkinBtn) checkinBtn.onclick = async () => {
      setBusy(checkinBtn, true, "A confirmar…");
      try {
        const r = await api("POST", "/api/checkin");
        toast(r.message, "ok");
        renderUserHome(true);
      } catch (e) { toast(e.message, "err"); setBusy(checkinBtn, false); }
    };

    $app.querySelectorAll(".dish[data-date]").forEach((btn) => {
      btn.onclick = () => {
        state.selection[btn.dataset.date] = Number(btn.dataset.id);
        drawUserHome();
      };
    });
    $app.querySelectorAll("[data-action=save]").forEach((btn) => { btn.onclick = () => saveOrder(btn.dataset.date, btn); });
    $app.querySelectorAll("[data-action=cancel]").forEach((btn) => { btn.onclick = () => cancelOrder(btn.dataset.date, btn); });
  }

  function menuCard(u) {
    const menu = u.menu;
    const mine = u.my_order;
    const sel = state.selection[u.meal_date];
    const dishById = {};
    const cats = Object.keys(menu.dishes).filter((c) => menu.dishes[c] && menu.dishes[c].length)
      .sort((a, b) => (CATS.indexOf(a) + 1 || 99) - (CATS.indexOf(b) + 1 || 99));
    cats.forEach((c) => menu.dishes[c].forEach((d) => { dishById[d.id] = { ...d, category: c }; }));

    const badge = u.open
      ? `<span class="badge badge-open">● Aberto até ${h(u.deadline_label)}</span>`
      : `<span class="badge badge-closed">🔒 Prazo encerrado</span>`;

    const catsHtml = cats.map((c) => `
      <div class="category">
        <span class="cat-label c-${c}">${catLabel(c)}</span>
        <div class="dish-list">
          ${menu.dishes[c].map((d) => `
            ${c === "carne" && KIND_LABEL[d.kind] ? `<span class="kind-label kind-${d.kind}">${KIND_LABEL[d.kind]}</span>` : ""}
            <button type="button" class="dish ${c} ${sel === d.id ? "selected" : ""}" data-date="${u.meal_date}" data-id="${d.id}"
              ${u.open ? "" : "disabled"} aria-pressed="${sel === d.id}">
              <span class="radio" aria-hidden="true"></span><span class="name">${h(d.name)}</span>
            </button>`).join("")}
        </div>
      </div>`).join("");

    let status = "";
    if (mine) {
      status = `<div class="notice notice-ok" style="margin-top:14px"><span class="ico">✅</span><div>
        A sua reserva: <b>${catLabel(mine.category, mine.kind)} — ${h(mine.dish_name)}</b><br>
        <span class="small">Registada em ${dateTimeOf(mine.updated_at)} · <a href="/api/me/orders/${u.meal_date}/pdf" target="_blank" rel="noopener">ver comprovativo PDF</a></span>
      </div></div>`;
    }
    if (u.my_guests && u.my_guests.length) {
      status += `<div class="notice notice-info" style="margin-top:12px"><span class="ico">👥</span><div>
        ${u.my_guests.length} convidado${u.my_guests.length > 1 ? "s" : ""}: ${u.my_guests.map((g) => `<b>${h(g.guest_name)}</b> (${h(g.dish_name)})`).join(", ")}
        ${state.session.user.can_invite ? ` · <a href="#/convites">gerir convites</a>` : ""}</div></div>`;
    }
    if (!u.open) {
      status += `<div class="notice notice-danger" style="margin-top:12px"><span class="ico">⛔</span><div>${h(u.closed_message)}</div></div>`;
    }

    let actions = "";
    if (u.open) {
      const changed = sel && (!mine || mine.dish_id !== sel);
      const label = mine ? "Guardar alteração" : "Confirmar escolha";
      const chosen = sel && dishById[sel] ? `${catLabel(dishById[sel].category, dishById[sel].kind)}: ${dishById[sel].name}` : "";
      actions = `
        <div class="actions ${mine ? "" : "single"}">
          <button class="btn btn-accent" data-action="save" data-date="${u.meal_date}" ${changed ? "" : "disabled"}>
            ${changed ? `✔ ${label}` : (mine ? "Escolha outro prato para alterar" : "Escolha um prato acima")}
          </button>
          ${mine ? `<button class="btn btn-danger" data-action="cancel" data-date="${u.meal_date}">Cancelar reserva</button>` : ""}
        </div>
        ${changed ? `<p class="small muted" style="margin:8px 2px 0">Selecionado: ${h(chosen)}</p>` : ""}`;
    }

    return `
      <article class="card">
        <div class="menu-head">
          <h2 class="menu-date">${h(cap(u.long_date))}</h2>
          ${badge}
        </div>
        ${menu.notes ? `<p class="small muted" style="margin:8px 0 0">📝 ${h(menu.notes)}</p>` : ""}
        <div class="menu-cats">${catsHtml}</div>
        ${status}
        ${actions}
      </article>`;
  }

  async function saveOrder(date, btn) {
    const dishId = state.selection[date];
    if (!dishId) return;
    state.busy = true;
    setBusy(btn, true, "A registar pedido…");
    try {
      const r = await api("PUT", `/api/orders/${date}`, { dish_id: dishId });
      toast(r.message, "ok");
      await renderUserHome(true);
    } catch (e) {
      toast(e.message, "err");
      await renderUserHome(true);
    } finally { state.busy = false; }
  }

  async function cancelOrder(date, btn) {
    if (!confirm(`Cancelar a reserva de ${longDate(date)}?`)) return;
    state.busy = true;
    setBusy(btn, true, "A cancelar…");
    try {
      const r = await api("DELETE", `/api/orders/${date}`);
      state.selection[date] = null;
      toast(r.message, "ok");
    } catch (e) { toast(e.message, "err"); }
    state.busy = false;
    renderUserHome(true);
  }

  // ------------------------------------------------------------------ cozinha
  function kitchenNav(tab) {
    const items = [
      ["confirmados", "✅ Confirmados hoje"],
      ["lista", "🧾 Lista de pedidos"],
      ["ementas", "📋 Ementas"],
      ["reservas", "🗓️ Reservas"],
      ["colaboradores", "👥 Colaboradores"],
      ["definicoes", "⚙️ Definições"],
    ];
    const back = state.session.role === "sysadmin" ? `<a href="#/admin/listas">🛡️ Voltar à Administração</a>` : "";
    return `<nav class="nav-tabs">${back}${items.map(([k, l]) => `<a href="#/cozinha/${k}" class="${tab === k ? "active" : ""}">${l}</a>`).join("")}</nav>`;
  }

  function renderKitchen(tab, params) {
    const views = { confirmados: kitchenConfirmed, lista: kitchenOrdersList, ementas: kitchenMenus, reservas: kitchenOrders, colaboradores: kitchenUsers, definicoes: kitchenSettings };
    (views[tab] || kitchenConfirmed)(params);
  }

  // colunas por categoria; «Sem escolha» só quando há alguma nas linhas da tabela
  const countCats = (rows) => ((rows || []).some((r) => r.sem_escolha) ? [...CATS, "sem_escolha"] : CATS);
  const catTh = (rows) => countCats(rows).map((c) => `<th>${c === "sem_escolha" ? "S/ escolha" : CAT_LABEL[c]}</th>`).join("");
  const catTd = (row, rows) => countCats(rows).map((c) => `<td>${row[c] || 0}</td>`).join("");

  // Caixas coloridas dos totais: a Carne tem duas caixas (carne vermelha e carne branca)
  const BOXES = [["carne_vermelha", "Carne vermelha", "carne"], ["carne_branca", "Carne branca", "carne_branca"],
    ["peixe", "Peixe", "peixe"], ["vegan", "Vegan", "vegan"], ["dieta", "Dieta", "dieta"], ["sem_escolha", "Sem escolha", "sem_escolha"]];
  const boxNote = (t, key) => (key === "carne_vermelha" && t && t.carne_outros
    ? `<small class="box-note">+ ${t.carne_outros} de carne sem tipo (ementas antigas)</small>` : "");

  // «Sem escolha» já diz tudo: não repete a categoria e o prato
  const dishLine = (o) => (o.category === "sem_escolha" ? "Sem escolha · o que houver disponível" : `${catLabel(o.category, o.kind)} · ${h(o.dish_name)}`);
  // a caixa «Sem escolha» só aparece quando há almoços sem escolha
  const boxesFor = (...totals) => BOXES.filter(([k]) => k !== "sem_escolha" || totals.some((x) => x && x[k]));

  function statsHtml(confirmed, reserved, showOf) {
    return `<div class="stats">
      ${boxesFor(confirmed, reserved).map(([k, label, css]) => `<div class="stat ${css}"><span>${label}</span><b>${confirmed[k] || 0}</b>${showOf ? `<small>${k === "sem_escolha" ? "sem reserva" : `de ${reserved[k] || 0} reservas`}</small>` : ""}${boxNote(confirmed, k)}</div>`).join("")}
      <div class="stat total"><span>Total</span><b>${confirmed.total}</b>${showOf ? `<small>de ${reserved.total} reservas</small>` : ""}</div>
    </div>`;
  }

  // --- Confirmados (tempo real)
  async function kitchenConfirmed(params) {
    const date = params.get("data") || todayISO();
    $app.innerHTML = `${kitchenNav("confirmados")}
      <section class="card">
        <div class="row">
          <div><div class="eyebrow">Almoços confirmados</div><h1 id="k-title">${h(cap(longDate(date)))}</h1></div>
          <div class="spacer"></div>
          <input type="date" class="input" style="max-width:200px" id="k-date" value="${date}" aria-label="Escolher dia">
        </div>
        <p class="live" id="k-live">Em tempo real</p>
        <div id="k-stats"></div>
        <div class="actions" style="grid-template-columns:repeat(auto-fit,minmax(200px,1fr))">
          <a class="btn" href="/api/admin/report/${date}/pdf" target="_blank" rel="noopener">📄 Gerar PDF final</a>
          <button class="btn btn-accent" id="k-print">🖨️ Imprimir (A4)</button>
          <button class="btn btn-outline" id="k-email">✉️ Enviar PDF por email</button>
          ${netPrintButton("confirmados", date)}
        </div>
      </section>
      <div class="kitchen-layout" style="margin-top:16px">
        <section class="card"><h2>Confirmaram presença</h2><ul class="list" id="k-confirmed"></ul></section>
        <section class="card"><h2>Reservas por confirmar</h2><ul class="list" id="k-pending"></ul></section>
      </div>
      <section class="card dinner-day" id="k-dinners-card" style="margin-top:16px" hidden>
        <div class="row"><div><div class="eyebrow">Sem escolha · o que houver disponível</div><h2 style="margin:0">🌙 Jantares de convidados</h2></div>
          <div class="spacer"></div><span class="badge badge-open" id="k-dinners-n"></span></div>
        <p class="small muted" id="k-dinners-note" style="margin:6px 0 0"></p>
        <ul class="list" id="k-dinners" style="margin-top:8px"></ul>
      </section>`;

    document.getElementById("k-date").onchange = (e) => { if (e.target.value) go(`#/cozinha/confirmados?data=${e.target.value}`); };
    document.getElementById("k-print").onclick = () => {
      const w = window.open(`/cozinha/imprimir?data=${date}`, "_blank");
      if (!w) location.href = `/cozinha/imprimir?data=${date}`;
    };
    bindNetPrint($app);
    const emailBtn = document.getElementById("k-email");
    emailBtn.onclick = async () => {
      setBusy(emailBtn, true, "A enviar…");
      try { const r = await api("POST", `/api/admin/report/${date}/email`); toast(r.message, "ok"); }
      catch (e) { toast(e.message, "err"); }
      setBusy(emailBtn, false);
    };

    const refresh = async () => {
      let d;
      try { d = await api("GET", `/api/admin/day/${date}`); } catch (e) { return; }
      if (parseHash().path !== "/cozinha/confirmados") return;
      const $stats = document.getElementById("k-stats");
      if (!$stats) return;
      $stats.innerHTML = statsHtml(d.confirmed_totals, d.reserved_totals, true);
      const conf = d.orders.filter((o) => o.confirmed_at).sort((a, b) => b.confirmed_at.localeCompare(a.confirmed_at));
      const pend = d.orders.filter((o) => !o.confirmed_at);
      document.getElementById("k-confirmed").innerHTML = conf.length ? conf.map((o) => `
        <li>${avatarHtml(o, "sm")}<span class="dot ${o.category}"></span><div class="grow"><div class="title">${h(o.user_name)}</div>
        <div class="sub">${dishLine(o)}${o.company ? ` · <b>${h(o.company)}</b>` : ""}</div></div><span class="tick">✓ ${timeOf(o.confirmed_at)}</span></li>`).join("")
        : `<li class="empty" style="display:block">Ainda ninguém confirmou presença.</li>`;
      document.getElementById("k-pending").innerHTML = pend.length ? pend.map((o) => `
        <li>${avatarHtml(o, "sm")}<span class="dot ${o.category}"></span><div class="grow"><div class="title">${h(o.user_name)}</div>
        <div class="sub">${dishLine(o)}${o.company ? ` · <b>${h(o.company)}</b>` : ""}</div></div><span class="wait">a aguardar</span></li>`).join("")
        : `<li class="empty" style="display:block">${d.orders.length ? "Todas as reservas foram confirmadas. 🎉" : "Não há reservas para este dia."}</li>`;
      const din = d.dinners || [];
      const dCard = document.getElementById("k-dinners-card");
      dCard.hidden = !din.length;
      document.getElementById("k-dinners-n").textContent = `${din.length} ao jantar`;
      document.getElementById("k-dinners-note").textContent = `Os jantares podem ser marcados até às ${d.dinner_label || "14h30"} do próprio dia.`;
      document.getElementById("k-dinners").innerHTML = din.map((x) => `
        <li><span class="dot jantar"></span><div class="grow"><div class="title">${h(x.guest_name)} <span class="muted small">(convidado de ${h(x.host_name)})</span></div>
        <div class="sub">Jantar · sem escolha${x.company ? ` · <b>${h(x.company)}</b>` : ""}</div></div></li>`).join("");
      document.getElementById("k-live").textContent = `Em tempo real · atualizado às ${d.server_time.slice(11, 19)}`;
    };
    await refresh();
    state.timers.push(setInterval(() => { if (document.visibilityState === "visible") refresh(); }, 5000));
  }

  // --- Impressão direta na impressora da rede (configurada na Administração)
  function netPrintButton(doc, date) {
    return `<button class="btn btn-outline" data-netprint="${doc}" data-date="${date}">🖨️ Impressora da rede</button>`;
  }

  function bindNetPrint(root) {
    root.querySelectorAll("[data-netprint]").forEach((b) => {
      b.onclick = async () => {
        let list;
        try { list = (await api("GET", "/api/admin/printers")).printers; } catch (e) { toast(e.message, "err"); return; }
        if (!list.length) { toast("Ainda não há impressora de rede configurada (Administração → Impressora).", "err"); return; }
        let printerId = (list.find((p) => p.is_default) || list[0]).id;
        if (list.length > 1) {
          const names = list.map((p, i) => `${i + 1}) ${p.name}${p.is_default ? " (predefinida)" : ""}`).join("\n");
          const pick = prompt(`Em que impressora quer imprimir?\n${names}`, String(list.findIndex((p) => p.id === printerId) + 1));
          if (pick === null) return;
          const chosen = list[Number(pick) - 1];
          if (!chosen) { toast("Escolha um número da lista.", "err"); return; }
          printerId = chosen.id;
        }
        setBusy(b, true, "A imprimir…");
        try {
          const r = await api("POST", "/api/admin/print", { doc: b.dataset.netprint, date: b.dataset.date, printer_id: printerId });
          toast(r.message, "ok");
        } catch (e) { toast(e.message, "err"); }
        setBusy(b, false);
      };
    });
  }

  // --- Lista de pedidos (organizada para a cozinha; fechada e enviada automaticamente no prazo)
  async function kitchenOrdersList(params) {
    let date = params.get("data");
    $app.innerHTML = `${kitchenNav("lista")}<div id="ol-body"><div class="loading"><div class="spinner"></div></div></div>`;
    const draw = async () => {
      let d;
      try { d = await api("GET", date ? `/api/admin/orders-list/${date}` : "/api/admin/orders-list"); } catch (e) { return; }
      date = d.meal_date;
      const body = document.getElementById("ol-body");
      if (!body || parseHash().path !== "/cozinha/lista") return;
      const t = d.totals;
      const status = d.closed
        ? (d.list_sent_at
          ? `<div class="notice notice-ok"><span class="ico">✅</span><div>Pedidos fechados (${h(d.deadline_text)}). Lista gerada automaticamente em ${dateTimeOf(d.list_sent_at)} — ${h(d.list_status)}.</div></div>`
          : `<div class="notice notice-ok"><span class="ico">🔒</span><div>Pedidos fechados (${h(d.deadline_text)}). A lista está completa.</div></div>`)
        : `<div class="notice notice-warn"><span class="ico">⏳</span><div>Pedidos ainda abertos até <b>${h(d.deadline_text)}</b>. Nessa hora a lista fecha e é enviada por email à cozinha; às ${h((state.session && state.session.print_label) || "15h30")} sai na impressora da rede.</div></div>`;
      body.innerHTML = `
        <section class="card">
          <div class="row">
            <div><div class="eyebrow">Lista de pedidos para a cozinha</div><h1 style="margin:0">${h(cap(d.long_date))}</h1></div>
            <div class="spacer"></div>
            <input type="date" class="input" style="max-width:200px" id="ol-date" value="${d.meal_date}" aria-label="Escolher dia">
          </div>
          <div style="margin:14px 0">${status}</div>
          ${d.has_menu ? "" : `<div class="notice notice-info" style="margin-bottom:14px"><span class="ico">ℹ️</span><div>Ainda não há ementa publicada para este dia.</div></div>`}
          ${statsHtml(t, t, false)}
          <div class="actions" style="grid-template-columns:repeat(auto-fit,minmax(200px,1fr))">
            <button class="btn btn-accent" id="ol-print">🖨️ Imprimir lista (A4)</button>
            <a class="btn" href="/api/admin/orders-list/${d.meal_date}/pdf" target="_blank" rel="noopener">📄 PDF</a>
            <button class="btn btn-outline" id="ol-email">✉️ Enviar por email</button>
            ${netPrintButton("lista", d.meal_date)}
          </div>
        </section>
        <div class="kitchen-layout" style="margin-top:16px">
          <section class="card"><h2>Quantidades por prato</h2>
            <ul class="list">${d.dishes.length ? d.dishes.map((x) => `<li><span class="dot ${x.category}"></span><div class="grow"><div class="title">${h(x.dish_name)}</div><div class="sub">${catLabel(x.category, x.kind)}</div></div><b style="font-size:1.4rem">${x.count}</b></li>`).join("")
              : `<li class="empty" style="display:block">Sem pedidos para este dia.</li>`}</ul>
          </section>
          <section class="card"><h2>Por empresa</h2>
            <div class="table-wrap"><table class="data"><thead><tr><th>Empresa</th>${catTh(d.companies)}<th>Total</th></tr></thead>
            <tbody>${d.companies.length ? d.companies.map((c) => `<tr><td><b>${h(c.company)}</b></td>${catTd(c, d.companies)}<td><b>${c.total}</b></td></tr>`).join("")
              : `<tr><td colspan="${CATS.length + 2}" class="empty">—</td></tr>`}</tbody></table></div>
          </section>
        </div>
        <section class="card" style="margin-top:16px"><h2>Lista nominal por prato</h2>
          ${d.dishes.length ? d.dishes.map((x) => `
            <div class="ol-group ${x.category}"><div class="ol-head">${catLabel(x.category, x.kind)} — ${h(x.dish_name)} <span>(${x.count})</span></div>
              <ul>${x.people.slice().sort((a, b) => (a.company + a.name).localeCompare(b.company + b.name)).map((p) => `<li>${h(p.name)} <small>${h(p.company)}</small></li>`).join("")}</ul></div>`).join("")
            : `<p class="muted">Sem pedidos.</p>`}
        </section>
        ${(d.dinners || []).length ? `<section class="card dinner-day" style="margin-top:16px">
          <h2 style="margin-bottom:4px">🌙 Jantares de convidados (${d.dinners.length})</h2>
          <p class="small muted" style="margin:0 0 8px">Sem escolha: com o que houver disponível. Ainda se podem marcar até às ${h(d.dinner_label || "14h30")} do próprio dia.</p>
          <ul class="list">${d.dinners.map((x) => `<li><span class="dot jantar"></span><div class="grow"><div class="title">${h(x.guest_name)}</div>
            <div class="sub">${x.company ? `<b>${h(x.company)}</b> · ` : ""}convidado de ${h(x.host_name)}</div></div></li>`).join("")}</ul></section>` : ""}`;
      document.getElementById("ol-date").onchange = (e) => { if (e.target.value) go(`#/cozinha/lista?data=${e.target.value}`); };
      document.getElementById("ol-print").onclick = () => {
        const w = window.open(`/cozinha/lista-pedidos?data=${d.meal_date}`, "_blank");
        if (!w) location.href = `/cozinha/lista-pedidos?data=${d.meal_date}`;
      };
      bindNetPrint(body);
      const eb = document.getElementById("ol-email");
      eb.onclick = async () => {
        setBusy(eb, true, "A enviar…");
        try { const r = await api("POST", `/api/admin/orders-list/${d.meal_date}/email`); toast(r.message, "ok"); } catch (e) { toast(e.message, "err"); }
        setBusy(eb, false);
      };
    };
    await draw();
    state.timers.push(setInterval(() => { if (document.visibilityState === "visible") draw(); }, 30000));
  }

  // --- Ementas
  async function kitchenMenus(params) {
    const date = params.get("data") || nextMealDay();
    $app.innerHTML = `${kitchenNav("ementas")}
      <div class="kitchen-layout">
        <section class="card menu-editor" id="editor"><div class="loading"><div class="spinner"></div></div></section>
        <section class="card"><h2>Ementas publicadas</h2><div id="menu-list"><div class="loading"><div class="spinner"></div></div></div></section>
      </div>`;
    loadEditor(date);
    loadMenuList();
  }

  async function loadEditor(date) {
    let d;
    try { d = await api("GET", `/api/admin/menus/${date}`); } catch (e) { toast(e.message, "err"); return; }
    state.editor = { date, dishes: editorSlots(d.menu, true), notes: d.menu ? d.menu.notes : "", exists: !!d.menu, orders: d.orders, open: d.open, long: d.long_date,
      mealDay: d.meal_day !== false, noMeal: d.no_meal_reason || "", nextDay: d.next_meal_day, repeat: null };
    drawEditor();
  }

  // Pratos de uma ementa nos espaços fixos do editor (carne vermelha + carne branca, 1 de peixe, 1 vegan, 1 de dieta).
  // keepIds=false quando se copia de outra ementa (os pratos são novos neste dia).
  function editorSlots(menu, keepIds) {
    const dishes = {};
    CATS.forEach((c) => {
      const saved = menu ? (menu.dishes[c] || []).map((x) => ({ id: keepIds ? x.id : null, name: x.name, kind: x.kind || "" })) : [];
      if (c === "carne") {
        const slots = MEAT_KINDS.map((k) => saved.find((x) => x.kind === k) || null);
        saved.filter((x) => !MEAT_KINDS.includes(x.kind)).forEach((x) => {   // pratos antigos sem tipo: 1.º livre, 2.º livre
          const i = slots.indexOf(null);
          if (i >= 0) slots[i] = x;
        });
        dishes[c] = slots.map((x, i) => ({ id: x ? x.id : null, name: x ? x.name : "", kind: MEAT_KINDS[i] }));
      } else {
        dishes[c] = saved;
        while (dishes[c].length < CAT_MAX[c]) dishes[c].push({ id: null, name: "", kind: "" });
      }
    });
    return dishes;
  }

  // --- Repetir uma ementa anterior: copia os pratos para o editor (só fica publicada ao carregar em Publicar)
  function repeatMenu(m) {
    const ed = state.editor;
    if (!ed) return;
    const typed = CATS.some((c) => ed.dishes[c].some((d) => d.name.trim()));
    if (typed && !confirm(`Substituir os pratos que estão no editor pelos de ${shortDate(m.meal_date)}?`)) return;
    // mantém os ids dos pratos já gravados neste dia (as reservas ficam ligadas ao mesmo espaço)
    const copy = editorSlots(m, false);
    CATS.forEach((c) => copy[c].forEach((x, i) => { const old = ed.dishes[c][i]; if (old && old.id && (c !== "carne" || old.kind === x.kind)) x.id = old.id; }));
    ed.dishes = copy;
    ed.notes = m.notes || "";
    ed.repeat = null;
    ed.copiedFrom = m.meal_date;
    drawEditor();
    toast(`Pratos de ${shortDate(m.meal_date)} copiados. Reveja e carregue em «${ed.exists ? "Guardar alterações" : "Publicar ementa"}».`, "ok");
    const el = document.getElementById("editor");
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function repeatPanel(ed) {
    if (!ed.repeat) return "";
    const weeks = ed.repeat.weeks;
    const since = addDays(todayISO(), -7 * weeks);
    const menus = (ed.repeat.menus || []).filter((m) => m.meal_date !== ed.date && m.meal_date >= since)
      .sort((a, b) => (a.meal_date < b.meal_date ? 1 : -1));
    const ago = (iso) => {
      const n = Math.round((Date.parse(todayISO()) - Date.parse(iso)) / 86400000);
      return n === 0 ? "hoje" : n < 0 ? (n === -1 ? "amanhã" : `daqui a ${-n} dias`) : n === 1 ? "ontem" : `há ${n} dias`;
    };
    return `<div class="repeat-panel">
      <div class="repeat-head"><b>Repetir uma ementa anterior</b>
        <button type="button" class="icon-btn" id="rp-close" aria-label="Fechar">✕</button></div>
      <div class="acessos cor-pick repeat-weeks" role="radiogroup" aria-label="Ementas dos últimos">
        ${[1, 2, 4].map((w) => `<button type="button" role="radio" data-weeks="${w}" aria-checked="${w === weeks}">${w === 1 ? "1 semana" : `${w} semanas`}</button>`).join("")}
      </div>
      ${ed.repeat.loading ? `<div class="loading"><div class="spinner"></div></div>`
        : !menus.length ? `<p class="small muted" style="margin:12px 0 0">Não há ementas ${weeks === 1 ? "na última semana" : `nas últimas ${weeks} semanas`}.</p>`
        : `<ul class="repeat-list">${menus.map((m) => `
          <li>
            <div class="grow">
              <div class="title">${h(cap(m.long_date))} <span class="muted small">· ${ago(m.meal_date)}</span></div>
              <div class="menu-summary">${CATS.map((c) => (m.dishes[c] || []).length ? `<div><b class="c-${c}">${CAT_LABEL[c]}</b> ${(m.dishes[c] || []).map((x) => (c === "carne" && KIND_LABEL[x.kind] ? `<span class="muted small">${KIND_LABEL[x.kind].replace("Carne ", "")}:</span> ` : "") + h(x.name)).join(" · ")}</div>` : "").join("")}</div>
            </div>
            <button type="button" class="btn btn-accent btn-sm" data-use="${m.meal_date}">Usar esta</button>
          </li>`).join("")}</ul>`}
    </div>`;
  }

  async function openRepeat(weeks) {
    const ed = state.editor;
    ed.repeat = { weeks, menus: ed.repeat && ed.repeat.menus, loading: !(ed.repeat && ed.repeat.menus) };
    drawEditor();
    if (ed.repeat.menus) return;
    try {
      const d = await api("GET", "/api/admin/menus");
      if (state.editor !== ed || !ed.repeat) return;
      ed.repeat = { weeks: ed.repeat.weeks, menus: d.menus, loading: false };
    } catch (e) { toast(e.message, "err"); ed.repeat = null; }
    drawEditor();
  }

  function drawEditor() {
    const ed = state.editor;
    const el = document.getElementById("editor");
    if (!el) return;
    const past = ed.date < todayISO();
    el.innerHTML = `
      <div class="eyebrow">${ed.exists ? "Editar ementa" : "Nova ementa"}</div>
      <h2>Ementa do dia</h2>
      <label class="field"><span>Data do almoço</span><input type="date" class="input" id="ed-date" value="${ed.date}" min="${todayISO()}"></label>
      <p class="small muted" style="text-transform:none">${h(cap(ed.long))} · pedidos até às ${deadlineText()}
        ${!ed.mealDay ? `<span class="badge badge-closed">sem almoços</span>` : ed.open ? `<span class="badge badge-open">aberto</span>` : `<span class="badge badge-closed">prazo encerrado</span>`}
        ${ed.orders ? `· <b>${ed.orders} reserva(s)</b>` : ""}</p>
      ${past ? `<div class="notice notice-warn"><span class="ico">⚠️</span><div>Este dia já passou e não pode ser alterado.</div></div>` : ""}
      ${!past && ed.mealDay ? (ed.repeat ? repeatPanel(ed)
        : `<button type="button" class="btn btn-light repeat-btn" id="ed-repeat">🔁 Repetir uma ementa anterior</button>`) : ""}
      ${ed.copiedFrom && !ed.repeat ? `<p class="small copied-note">🔁 Pratos copiados de ${h(shortDate(ed.copiedFrom))} — ainda não publicados.</p>` : ""}
      ${!ed.mealDay ? `<div class="notice notice-danger"><span class="ico">🗓️</span><div>${h(ed.noMeal)} As ementas são só de segunda a sexta-feira, exceto feriados.
        <div style="margin-top:8px"><button type="button" class="btn btn-light btn-sm" id="ed-next">Ir para ${h(shortDate(ed.nextDay))} →</button></div></div></div>` : ""}
      <div class="cats">
      ${CATS.map((c) => `
        <div class="cat-block ${c}">
          <span class="cat-label c-${c}">${CAT_ICON[c]} ${CAT_LABEL[c]} <small class="muted" style="text-transform:none;letter-spacing:0">${c === "carne" ? "" : "(1 prato)"}</small></span>
          ${ed.dishes[c].map((d, i) => `
            ${c === "carne" ? `<span class="kind-label kind-${d.kind}">${KIND_LABEL[d.kind]}</span>` : ""}
            <div class="dish-input">
              <input class="input" data-cat="${c}" data-i="${i}" value="${h(d.name)}" placeholder="${c === "carne" ? `Prato de ${KIND_LABEL[d.kind].toLowerCase()}` : `Prato de ${CAT_LABEL[c].toLowerCase()}`}" maxlength="120" ${!ed.mealDay ? "disabled" : ""}>
              ${ed.dishes[c].length > CAT_MAX[c] ? `<button type="button" class="icon-btn" data-remove="${c}" data-i="${i}" aria-label="Remover prato">✕</button>` : ""}
            </div>`).join("")}
        </div>`).join("")}
      </div>
      <label class="field"><span>Observações (opcional)</span><textarea class="input" id="ed-notes" maxlength="300" placeholder="Ex.: sopa de legumes e fruta incluídas">${h(ed.notes)}</textarea></label>
      <div class="actions ${ed.exists && !ed.orders ? "" : "single"}">
        <button class="btn btn-accent" id="ed-save" ${past || !ed.mealDay ? "disabled" : ""}>📣 ${ed.exists ? "Guardar alterações" : "Publicar ementa"}</button>
        ${ed.exists && !ed.orders ? `<button class="btn btn-danger" id="ed-delete">Apagar ementa</button>` : ""}
      </div>`;

    el.querySelector("#ed-date").onchange = (e) => { if (e.target.value) { history.replaceState(null, "", `#/cozinha/ementas?data=${e.target.value}`); loadEditor(e.target.value); } };
    el.querySelectorAll("input[data-cat]").forEach((inp) => {
      inp.oninput = () => { ed.dishes[inp.dataset.cat][Number(inp.dataset.i)].name = inp.value; };
    });
    el.querySelector("#ed-notes").oninput = (e) => { ed.notes = e.target.value; };
    const repBtn = el.querySelector("#ed-repeat");
    if (repBtn) repBtn.onclick = () => openRepeat(2);
    const rpClose = el.querySelector("#rp-close");
    if (rpClose) rpClose.onclick = () => { ed.repeat = null; drawEditor(); };
    el.querySelectorAll("[data-weeks]").forEach((b) => { b.onclick = () => openRepeat(Number(b.dataset.weeks)); });
    el.querySelectorAll("[data-use]").forEach((b) => {
      b.onclick = () => { const m = ed.repeat.menus.find((x) => x.meal_date === b.dataset.use); if (m) repeatMenu(m); };
    });
    const nextBtn = el.querySelector("#ed-next");
    if (nextBtn) nextBtn.onclick = () => { history.replaceState(null, "", `#/cozinha/ementas?data=${ed.nextDay}`); loadEditor(ed.nextDay); };
    el.querySelectorAll("[data-remove]").forEach((b) => {
      b.onclick = () => { ed.dishes[b.dataset.remove].splice(Number(b.dataset.i), 1); drawEditor(); };
    });
    const save = el.querySelector("#ed-save");
    save.onclick = async () => {
      for (const c of CATS) {
        const n = ed.dishes[c].filter((d) => d.name.trim()).length;
        if (!n) { toast(c === "carne" ? "Indique pelo menos um prato de carne (vermelha ou branca)." : `A categoria ${CAT_LABEL[c]} é obrigatória: indique o prato.`, "err"); return; }
        if (n > CAT_MAX[c]) { toast(`A categoria ${CAT_LABEL[c]} tem no máximo ${CAT_MAX[c]} prato(s): remova o que está a mais.`, "err"); return; }
      }
      setBusy(save, true, "A publicar…");
      try {
        const r = await api("PUT", `/api/admin/menus/${ed.date}`, {
          notes: ed.notes,
          dishes: Object.fromEntries(CATS.map((c) => [c, ed.dishes[c].filter((d) => d.name.trim()).map((d) => ({ id: d.id, name: d.name, kind: d.kind || "" }))])),
        });
        toast(r.message, "ok");
        loadEditor(ed.date);
        loadMenuList();
      } catch (e) { toast(e.message, "err"); setBusy(save, false); }
    };
    const del = el.querySelector("#ed-delete");
    if (del) del.onclick = async () => {
      if (!confirm(`Apagar a ementa de ${shortDate(ed.date)}?`)) return;
      try { const r = await api("DELETE", `/api/admin/menus/${ed.date}`); toast(r.message, "ok"); loadEditor(ed.date); loadMenuList(); }
      catch (e) { toast(e.message, "err"); }
    };
  }

  async function loadMenuList() {
    let d;
    try { d = await api("GET", "/api/admin/menus"); } catch (e) { return; }
    const el = document.getElementById("menu-list");
    if (!el) return;
    if (!d.menus.length) { el.innerHTML = `<div class="empty"><div class="big">📋</div><p>Ainda não há ementas publicadas.</p></div>`; return; }
    const today = todayISO();
    el.innerHTML = `<ul class="list">${d.menus.map((m) => `
      <li style="align-items:flex-start">
        <div class="grow">
          <div class="title">${h(cap(m.long_date))}</div>
          <div class="menu-summary">${CATS.map((c) => `<div><b class="c-${c}">${CAT_LABEL[c]}</b> ${(m.dishes[c] || []).map((x) => (c === "carne" && KIND_LABEL[x.kind] ? `<span class="muted small">${KIND_LABEL[x.kind].replace("Carne ", "")}:</span> ` : "") + h(x.name)).join(" · ")}</div>`).join("")}</div>
          <div class="small muted">${m.orders} reserva(s) · ${m.open ? "pedidos abertos" : "prazo encerrado"}</div>
        </div>
        <div class="list-actions">
          ${m.meal_date >= today ? `<a class="btn btn-light btn-sm" href="#/cozinha/ementas?data=${m.meal_date}">Editar</a>` : `<a class="btn btn-light btn-sm" href="#/cozinha/reservas?data=${m.meal_date}">Ver</a>`}
          <button type="button" class="btn btn-light btn-sm" data-repeat="${m.meal_date}" title="Copiar estes pratos para a ementa que está a editar">🔁 Repetir</button>
        </div>
      </li>`).join("")}</ul>`;
    el.querySelectorAll("[data-repeat]").forEach((b) => {
      b.onclick = () => {
        const ed = state.editor;
        if (!ed || ed.date < todayISO() || !ed.mealDay) { toast("Escolha primeiro, no editor, um dia com almoço para onde copiar a ementa.", "err"); return; }
        if (b.dataset.repeat === ed.date) { toast("Esta já é a ementa do dia que está a editar.", "err"); return; }
        repeatMenu(d.menus.find((x) => x.meal_date === b.dataset.repeat));
      };
    });
  }

  // --- Reservas
  const EMAIL_STATUS = {
    enviado: ["badge-open", "✉️ enviado"],
    a_enviar: ["badge-muted", "a enviar…"],
    pendente: ["badge-muted", "pendente"],
    erro: ["badge-closed", "erro no envio"],
    nao_configurado: ["badge-muted", "SMTP por configurar"],
    sem_email: ["badge-muted", "sem escolha (no dia)"],
  };

  async function kitchenOrders(params) {
    const date = params.get("data") || nextMealDay();
    $app.innerHTML = `${kitchenNav("reservas")}
      <section class="card">
        <div class="row">
          <div><div class="eyebrow">Reservas do dia</div><h1>${h(cap(longDate(date)))}</h1></div>
          <div class="spacer"></div>
          <input type="date" class="input" style="max-width:200px" id="r-date" value="${date}" aria-label="Escolher dia">
        </div>
        <div id="r-body"><div class="loading"><div class="spinner"></div></div></div>
      </section>`;
    document.getElementById("r-date").onchange = (e) => { if (e.target.value) go(`#/cozinha/reservas?data=${e.target.value}`); };

    const draw = async () => {
      let d;
      try { d = await api("GET", `/api/admin/day/${date}`); } catch (e) { return; }
      const body = document.getElementById("r-body");
      if (!body) return;
      body.innerHTML = `
        <p class="small muted">${d.open ? `Pedidos abertos até ${dateTimeOf(d.deadline)}.` : "Prazo de pedidos encerrado."} ${d.menu ? "" : "<b>Sem ementa publicada.</b>"}</p>
        ${statsHtml(d.reserved_totals, d.reserved_totals, false)}
        <div class="table-wrap" style="margin-top:16px">
          <table class="data">
            <thead><tr><th>Nome</th><th>Empresa</th><th>Categoria</th><th>Prato</th><th>Registo</th><th>Email à cozinha</th><th>Presença</th></tr></thead>
            <tbody>${d.orders.length ? d.orders.map((o) => {
              const st = EMAIL_STATUS[o.email_status] || ["badge-muted", o.email_status];
              return `<tr>
                <td><b>${h(o.user_name)}</b><div class="small muted">${h(o.user_email)}</div></td>
                <td>${h(o.company || "—")}</td>
                <td><span class="cat-label c-${o.category}">${catLabel(o.category, o.kind)}</span></td>
                <td>${h(o.dish_name)}</td>
                <td class="small">${dateTimeOf(o.updated_at)}</td>
                <td>${o.is_guest ? `<span class="badge badge-muted">👥 convidado</span>` : `<span class="badge ${st[0]}" title="${h(o.email_error)}">${st[1]}</span>
                  ${o.category === "sem_escolha" ? "" : `<button class="btn btn-light btn-sm" data-resend="${o.id}" style="margin-top:4px">Reenviar</button>`}`}</td>
                <td>${o.confirmed_at ? `<span class="tick">✓ ${timeOf(o.confirmed_at)}</span>` : `<span class="wait">—</span>`}</td>
              </tr>`;
            }).join("") : `<tr><td colspan="7" class="empty">Não há reservas para este dia.</td></tr>`}</tbody>
          </table>
        </div>`;
      body.querySelectorAll("[data-resend]").forEach((b) => {
        b.onclick = async () => {
          setBusy(b, true, "…");
          try { const r = await api("POST", `/api/admin/orders/${b.dataset.resend}/resend`); toast(r.message, "ok"); }
          catch (e) { toast(e.message, "err"); }
          draw();
        };
      });
    };
    await draw();
    state.timers.push(setInterval(() => { if (document.visibilityState === "visible") draw(); }, 15000));
  }

  // --- Colaboradores
  async function kitchenUsers() {
    $app.innerHTML = `${kitchenNav("colaboradores")}<section class="card"><h2>Colaboradores registados</h2><div id="u-body"><div class="loading"><div class="spinner"></div></div></div></section>`;
    let d;
    try { d = await api("GET", "/api/admin/users"); } catch (e) { return; }
    const body = document.getElementById("u-body");
    if (!d.users.length) { body.innerHTML = `<div class="empty"><div class="big">👥</div><p>Ainda não há colaboradores registados.</p></div>`; return; }
    body.innerHTML = `<p class="small muted">${d.users.length} colaborador(es)</p><ul class="list">${d.users.map((u) => `
      <li>${avatarHtml(u, "sm")}<div class="grow"><div class="title">${h(u.name)}</div><div class="sub">${h(u.company || "sem empresa")} · ${h(u.email)} · registado em ${shortDate(u.created_at.slice(0, 10))} · ${u.orders} pedido(s)</div></div>
      <button class="btn btn-danger btn-sm" data-del="${u.id}" data-name="${h(u.name)}">Remover</button></li>`).join("")}</ul>`;
    body.querySelectorAll("[data-del]").forEach((b) => {
      b.onclick = async () => {
        if (!confirm(`Remover ${b.dataset.name}? As reservas desta pessoa também serão apagadas.`)) return;
        try { const r = await api("DELETE", `/api/admin/users/${b.dataset.del}`); toast(r.message, "ok"); kitchenUsers(); }
        catch (e) { toast(e.message, "err"); }
      };
    });
  }

  // --- Definições
  async function kitchenSettings() {
    $app.innerHTML = `${kitchenNav("definicoes")}<section class="card" id="s-body"><div class="loading"><div class="spinner"></div></div></section>`;
    let d;
    try { d = await api("GET", "/api/admin/status"); } catch (e) { return; }
    document.getElementById("s-body").innerHTML = `
      <h2>Definições</h2>
      <ul class="list">
        <li><div class="grow"><div class="title">Envio de email (SMTP)</div><div class="sub">${d.smtp_configured ? `Servidor ${h(d.smtp_host)}` : "Não configurado — defina SMTP_HOST e KITCHEN_EMAIL no ficheiro .env"}</div></div>
          <span class="badge ${d.smtp_configured ? "badge-open" : "badge-closed"}">${d.smtp_configured ? "ativo" : "inativo"}</span></li>
        <li><div class="grow"><div class="title">Email da cozinha</div><div class="sub">${h(d.kitchen_email || "—")}</div></div></li>
        <li><div class="grow"><div class="title">Versão da app</div><div class="sub">Versão instalada no servidor</div></div><b>v${h(d.version || "")}</b></li>
        <li><div class="grow"><div class="title">Hora limite dos pedidos</div><div class="sub">${h(d.deadline_label)} do dia útil anterior (${h(d.timezone)}) — ex.: almoço de segunda → sexta às ${h(d.deadline_label)}</div></div></li>
        <li><div class="grow"><div class="title">Impressão automática da lista de pedidos</div><div class="sub">${d.auto_print_list
          ? (d.printers ? `Às ${h(d.print_label)} a lista do dia que fechou às ${h(d.deadline_label)} sai na impressora da rede predefinida, ${d.auto_print_color === "pb" ? "a preto e branco" : "a cores"}.` : "Ligada, mas ainda não há impressora da rede configurada (Administração → Impressora).")
          : "Desligada (Administração → Impressora)."}</div></div>
          <span class="badge ${d.auto_print_list && d.printers ? "badge-open" : "badge-closed"}">${d.auto_print_list && d.printers ? "ativa" : "inativa"}</span></li>
        <li><div class="grow"><div class="title">Dias com almoço</div><div class="sub">Segunda a sexta-feira, exceto feriados</div></div></li>
        <li><div class="grow"><div class="title">Colaboradores registados</div><div class="sub">${d.users}</div></div></li>
        <li><div class="grow"><div class="title">Hora do servidor</div><div class="sub">${dateTimeOf(d.server_time)}</div></div></li>
      </ul>
      <div class="actions single"><button class="btn btn-outline" id="s-test">✉️ Enviar email de teste à cozinha</button></div>
      <p class="small muted" style="margin-top:14px">As credenciais são alteradas no ficheiro <b>.env</b> do servidor (reinicie o contentor depois de alterar).</p>`;
    const b = document.getElementById("s-test");
    b.onclick = async () => {
      setBusy(b, true, "A enviar…");
      try { const r = await api("POST", "/api/admin/test-email"); toast(r.message, "ok"); } catch (e) { toast(e.message, "err"); }
      setBusy(b, false);
    };
  }

  // ------------------------------------------------------------------ Administração
  // Caixa "confirme o seu email" (com o link direto em modo de teste)
  function confirmBox(result, email) {
    return `
      <div class="notice notice-warn" style="margin-top:14px"><span class="ico">📧</span><div>
        <div>${h(result.message)}</div>
        ${result.link ? `<a class="btn btn-accent btn-sm" style="margin-top:10px" href="${h(result.link)}">Abrir link de confirmação (modo de teste)</a>` : ""}
        ${email ? `<button type="button" class="btn btn-light btn-sm" style="margin-top:10px" data-resend-email="${h(email)}">Reenviar email de confirmação</button>` : ""}
      </div></div>`;
  }

  function bindResend(root) {
    root.querySelectorAll("[data-resend-email]").forEach((b) => {
      b.onclick = async () => {
        setBusy(b, true, "A enviar…");
        try {
          const r = await api("POST", "/api/auth/resend-confirmation", { email: b.dataset.resendEmail });
          const slot = document.getElementById("sys-status");
          if (slot) { slot.innerHTML = confirmBox(r, b.dataset.resendEmail); bindResend(slot); }
          toast(r.message, "ok");
        } catch (e) { toast(e.message, "err"); setBusy(b, false); }
      };
    });
  }

  async function renderSysLogin(mode) {
    let canCreate = false, initialActive = false;
    try { const st = await api("GET", "/api/auth/sysadmin-setup"); canCreate = st.can_create; initialActive = st.initial_active; } catch (e) { /* ignora */ }
    if (mode !== "create" || !canCreate) mode = "login";
    $app.innerHTML = `
      <div class="auth-wrap">
        <div class="auth-hero">
          <div class="plate" aria-hidden="true">🛡️</div>
          <h1>Administração</h1>
          <p class="muted">Acesso exclusivo com as credenciais da Administração.</p>
        </div>
        <div class="card">
          ${canCreate ? `<div class="tabs" role="tablist">
            <button type="button" class="${mode === "login" ? "active" : ""}" data-mode="login">Entrar</button>
            <button type="button" class="${mode === "create" ? "active" : ""}" data-mode="create">Criar credenciais</button>
          </div>` : ""}
          ${mode === "login" ? `
          <form id="sys-form">
            <label class="field"><span>Email ou utilizador</span><input class="input" name="username" autocomplete="username" required></label>
            <label class="field"><span>Palavra-passe</span><input class="input" name="password" type="password" autocomplete="current-password" required></label>
            <button class="btn btn-block" type="submit">Entrar na Administração</button>
          </form>
          ${initialActive ? `<div class="notice notice-info" style="margin-top:14px"><span class="ico">🔑</span><div>
            <b>Primeira vez?</b> Entre com as <b>credenciais iniciais</b>: utilizador <b>administrador</b> e a palavra-passe
            mostrada no fim da instalação (também no ficheiro <code>credenciais-iniciais.txt</code> do servidor).
            Depois crie a sua conta de Administração — quando confirmar o email, as credenciais iniciais deixam de funcionar.</div></div>` : ""}` : `
          <p class="small muted" style="margin-top:0">Crie as credenciais da primeira conta de Administração. Só ficam ativas depois de
            <b>confirmar o email</b> através do link que lhe vamos enviar.</p>
          <form id="sys-create">
            <label class="field"><span>Nome</span><input class="input" name="name" autocomplete="name" required maxlength="80"></label>
            <label class="field"><span>Email</span><input class="input" name="email" type="email" autocomplete="email" required placeholder="nome@empresa.pt"></label>
            <label class="field"><span>Palavra-passe</span><input class="input" name="password" type="password" autocomplete="new-password" required minlength="8" placeholder="Mínimo 8 caracteres"></label>
            <label class="field"><span>Repetir palavra-passe</span><input class="input" name="password2" type="password" autocomplete="new-password" required minlength="8"></label>
            <button class="btn btn-accent btn-block" type="submit">Criar e enviar email de confirmação</button>
          </form>`}
          <div id="sys-status"></div>
        </div>
        <a class="kitchen-link" href="#/entrar">← Voltar ao início</a>
        ${demoBox()}
      </div>`;
    $app.querySelectorAll(".tabs button").forEach((b) => { b.onclick = () => renderSysLogin(b.dataset.mode); });
    const status = document.getElementById("sys-status");

    const form = document.getElementById("sys-form");
    if (form) form.onsubmit = async (ev) => {
      ev.preventDefault();
      const btn = form.querySelector("button");
      setBusy(btn, true);
      status.innerHTML = "";
      try {
        await api("POST", "/api/auth/sysadmin-login", Object.fromEntries(new FormData(form).entries()));
        await loadSession();
        go("#/admin/listas");
      } catch (e) {
        setBusy(btn, false);
        if (e.data && e.data.unverified) {
          status.innerHTML = confirmBox({ message: e.message }, e.data.email);
          bindResend(status);
        } else toast(e.message, "err");
      }
    };

    const create = document.getElementById("sys-create");
    if (create) create.onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = Object.fromEntries(new FormData(create).entries());
      if (fd.password !== fd.password2) { toast("As palavras-passe não coincidem.", "err"); return; }
      if (fd.password.length < 8) { toast("A palavra-passe deve ter pelo menos 8 caracteres.", "err"); return; }
      const btn = create.querySelector("button");
      setBusy(btn, true, "A enviar email…");
      try {
        const r = await api("POST", "/api/auth/sysadmin-register", { name: fd.name, email: fd.email, password: fd.password });
        create.remove();
        status.innerHTML = `<h2 style="margin-top:4px">Confirme o seu email</h2>` + confirmBox(r, fd.email.trim().toLowerCase());
        bindResend(status);
      } catch (e) { toast(e.message, "err"); setBusy(btn, false); }
    };
  }

  function initialBanner() {
    if (!state.session || !state.session.initial) return "";
    return `<div class="card" style="border:2px solid var(--accent);margin-bottom:16px"><div class="notice notice-warn"><span class="ico">🔑</span><div>
      <b>Está a usar as credenciais iniciais.</b> Crie agora a sua conta de Administração (será confirmada por email).
      Assim que o email for confirmado, as credenciais iniciais deixam de funcionar.
      <div style="margin-top:10px"><a class="btn btn-accent btn-sm" href="#/admin/contas?novo=admin">➕ Criar a minha conta de Administração</a></div></div></div></div>`;
  }

  function sysNav(tab) {
    const items = [
      ["listas", "📊 Listas de refeições"],
      ["contas", "👥 Contas"],
      ["email", "✉️ Contas de email"],
      ["impressora", "🖨️ Impressora"],
      ["feriados", "📅 Feriados"],
    ];
    return `${initialBanner()}<nav class="nav-tabs">${items.map(([k, l]) => `<a href="#/admin/${k}" class="${tab === k ? "active" : ""}">${l}</a>`).join("")}
      <a href="#/cozinha/confirmados">👩‍🍳 Painel da cozinha</a>
      ${canOrder() ? `<a href="#/almoco">🍽️ O meu almoço</a>` : ""}</nav>`;
  }

  function renderSys(tab, params) {
    const views = { listas: sysLists, contas: sysAccounts, email: sysEmail, impressora: sysPrinter, feriados: sysHolidays };
    (views[tab] || sysLists)(params);
  }

  // --- Listas de refeições
  function mondayOf(iso) {
    const d = parseISODate(iso);
    const back = (d.getDay() + 6) % 7;
    return addDays(iso, -back);
  }

  async function sysLists(params) {
    const today = todayISO();
    const f = {
      de: params.get("de") || today.slice(0, 8) + "01",
      ate: params.get("ate") || addDays(today, 7),
      categoria: params.get("categoria") || "",
      utilizador: params.get("utilizador") || "",
      estado: params.get("estado") || "",
      empresa: params.get("empresa") || "",
    };
    $app.innerHTML = `${sysNav("listas")}
      <section class="card">
        <div class="eyebrow">Administração</div>
        <h1>Listas de refeições</h1>
        <form id="l-form" class="filters">
          <label class="field"><span>De</span><input type="date" class="input" name="de" value="${f.de}" required></label>
          <label class="field"><span>Até</span><input type="date" class="input" name="ate" value="${f.ate}" required></label>
          <label class="field"><span>Categoria</span><select class="input" name="categoria">
            <option value="">Todas</option>${[...CATS, "sem_escolha"].map((c) => `<option value="${c}" ${f.categoria === c ? "selected" : ""}>${CAT_LABEL[c]}</option>`).join("")}</select></label>
          <label class="field"><span>Colaborador</span><select class="input" name="utilizador" id="l-user"><option value="">Todos</option></select></label>
          <label class="field"><span>Empresa</span><select class="input" name="empresa">
            <option value="">Todas</option>${(state.session.companies || []).map((c) => `<option ${f.empresa === c ? "selected" : ""}>${h(c)}</option>`).join("")}</select></label>
          <label class="field"><span>Estado</span><select class="input" name="estado">
            <option value="">Todas</option>
            <option value="confirmados" ${f.estado === "confirmados" ? "selected" : ""}>Só confirmadas</option>
            <option value="por_confirmar" ${f.estado === "por_confirmar" ? "selected" : ""}>Só por confirmar</option></select></label>
          <button class="btn btn-accent" type="submit" style="align-self:end;margin-bottom:14px">📊 Gerar lista</button>
        </form>
        <div class="row">
          <button class="btn btn-light btn-sm" data-range="hoje">Hoje</button>
          <button class="btn btn-light btn-sm" data-range="amanha">Amanhã</button>
          <button class="btn btn-light btn-sm" data-range="semana">Esta semana</button>
          <button class="btn btn-light btn-sm" data-range="proxima">Próxima semana</button>
          <button class="btn btn-light btn-sm" data-range="mes">Este mês</button>
          <button class="btn btn-light btn-sm" data-range="passado">Mês passado</button>
        </div>
      </section>
      <div id="l-result" style="margin-top:16px"><div class="loading"><div class="spinner"></div></div></div>`;

    const form = document.getElementById("l-form");
    api("GET", "/api/sys/users?role=user").then((d) => {
      const sel = document.getElementById("l-user");
      if (!sel) return;
      sel.innerHTML = `<option value="">Todos</option>` + d.users.map((u) => `<option value="${u.id}" ${String(u.id) === f.utilizador ? "selected" : ""}>${h(u.name)}</option>`).join("");
    }).catch(() => {});

    const qs = () => new URLSearchParams(Object.entries(Object.fromEntries(new FormData(form).entries())).filter(([, v]) => v)).toString();
    form.onsubmit = (ev) => { ev.preventDefault(); history.replaceState(null, "", `#/admin/listas?${qs()}`); draw(); };
    $app.querySelectorAll("[data-range]").forEach((b) => {
      b.onclick = () => {
        const t = todayISO();
        let a = t, z = t;
        if (b.dataset.range === "amanha") { a = z = addDays(t, 1); }
        if (b.dataset.range === "semana") { a = mondayOf(t); z = addDays(a, 6); }
        if (b.dataset.range === "proxima") { a = addDays(mondayOf(t), 7); z = addDays(a, 6); }
        if (b.dataset.range === "mes") { a = t.slice(0, 8) + "01"; z = addDays(addDays(a, 32).slice(0, 8) + "01", -1); }
        if (b.dataset.range === "passado") { z = addDays(t.slice(0, 8) + "01", -1); a = z.slice(0, 8) + "01"; }
        form.de.value = a; form.ate.value = z;
        form.requestSubmit ? form.requestSubmit() : form.onsubmit(new Event("submit"));
      };
    });

    async function draw() {
      const q = qs();
      const box = document.getElementById("l-result");
      let d;
      try { d = await api("GET", `/api/sys/meals?${q}`); } catch (e) { box.innerHTML = `<div class="card"><div class="notice notice-danger"><span class="ico">⚠️</span><div>${h(e.message)}</div></div></div>`; return; }
      const t = d.totals;
      box.innerHTML = `
        <section class="card">
          <div class="row"><div><div class="eyebrow">Resultado</div><h2 style="margin:0">${h(d.label)}</h2></div></div>
          <div class="stats" style="margin-top:14px">
            ${boxesFor(t).map(([k, label, css]) => `<div class="stat ${css}"><span>${label}</span><b>${t[k] || 0}</b>${boxNote(t, k)}</div>`).join("")}
            <div class="stat total"><span>Total</span><b>${t.total}</b><small>${t.confirmed} confirmadas</small></div>
          </div>
          <div class="actions" style="grid-template-columns:repeat(auto-fit,minmax(170px,1fr))">
            <button class="btn btn-accent" id="l-print">🖨️ Imprimir (A4)</button>
            <a class="btn" href="/api/sys/meals/pdf?${q}" target="_blank" rel="noopener">📄 PDF</a>
            <a class="btn btn-outline" href="/api/sys/meals/csv?${q}">📗 Excel (CSV)</a>
            <button class="btn btn-outline" id="l-email">✉️ Enviar por email</button>
          </div>
        </section>
        <div class="kitchen-layout" style="margin-top:16px">
          <section class="card"><h2>Resumo por dia</h2>
            <div class="table-wrap"><table class="data"><thead><tr><th>Dia</th>${catTh(d.per_day)}<th>Total</th><th>Confirm.</th></tr></thead>
            <tbody>${d.per_day.length ? d.per_day.map((x) => `<tr><td>${h(cap(longDate(x.meal_date)))}</td>${catTd(x, d.per_day)}<td><b>${x.total}</b></td><td>${x.confirmed}</td></tr>`).join("")
              : `<tr><td colspan="${CATS.length + 3}" class="empty">Sem refeições neste período.</td></tr>`}</tbody></table></div>
          </section>
          <section class="card"><h2>Totais por prato</h2>
            <ul class="list">${d.per_dish.length ? d.per_dish.map((x) => `<li><span class="dot ${x.category}"></span><div class="grow"><div class="title">${h(x.dish_name)}</div><div class="sub">${catLabel(x.category, x.kind)}</div></div><b>${x.count}</b></li>`).join("")
              : `<li class="empty" style="display:block">—</li>`}</ul>
          </section>
        </div>
        <section class="card" style="margin-top:16px"><h2>Por empresa</h2>
          <div class="table-wrap"><table class="data"><thead><tr><th>Empresa</th>${catTh(d.per_company)}<th>Total</th></tr></thead>
          <tbody>${d.per_company.length ? d.per_company.map((c) => `<tr><td><b>${h(c.company)}</b></td>${catTd(c, d.per_company)}<td><b>${c.total}</b></td></tr>`).join("")
            : `<tr><td colspan="${CATS.length + 2}" class="empty">—</td></tr>`}</tbody></table></div>
        </section>
        <section class="card" style="margin-top:16px"><h2>Detalhe (${d.rows.length})</h2>
          <div class="table-wrap"><table class="data"><thead><tr><th>Data</th><th>Nome</th><th>Empresa</th><th>Categoria</th><th>Prato</th><th>Presença</th></tr></thead>
          <tbody>${d.rows.length ? d.rows.map((r) => `<tr><td>${shortDate(r.meal_date)}</td><td><b>${h(r.user_name)}</b></td><td>${h(r.company || "—")}</td><td><span class="cat-label c-${r.category}">${catLabel(r.category, r.kind)}</span></td><td>${h(r.dish_name)}</td>
            <td>${r.confirmed_at ? `<span class="tick">✓ ${timeOf(r.confirmed_at)}</span>` : `<span class="wait">—</span>`}</td></tr>`).join("")
            : `<tr><td colspan="6" class="empty">Sem refeições neste período.</td></tr>`}</tbody></table></div>
        </section>`;
      document.getElementById("l-print").onclick = () => {
        const w = window.open(`/admin/imprimir-lista?${q}`, "_blank");
        if (!w) location.href = `/admin/imprimir-lista?${q}`;
      };
      const eb = document.getElementById("l-email");
      eb.onclick = async () => {
        setBusy(eb, true, "A enviar…");
        try { const r = await api("POST", `/api/sys/meals/email?${q}`); toast(r.message, "ok"); } catch (e) { toast(e.message, "err"); }
        setBusy(eb, false);
      };
    }
    draw();
  }

  // --- Contas de utilizadores
  async function sysAccounts(params) {
    const filter = params.get("tipo") || "";
    const newAdmin = params.get("novo") === "admin";
    $app.innerHTML = `${sysNav("contas")}
      <div class="kitchen-layout">
        <section class="card" id="a-editor"></section>
        <section class="card">
          <div class="row"><h2 style="margin:0">Contas</h2><div class="spacer"></div>
            <select class="input" id="a-filter" style="max-width:200px" aria-label="Filtrar">
              <option value="">Todas</option><option value="user" ${filter === "user" ? "selected" : ""}>Colaboradores</option>
              <option value="kitchen" ${filter === "kitchen" ? "selected" : ""}>Cozinha</option>
              <option value="sysadmin" ${filter === "sysadmin" ? "selected" : ""}>Administração</option></select></div>
          <div id="a-notice"></div>
          <div id="a-list"><div class="loading"><div class="spinner"></div></div></div>
        </section>
      </div>`;
    document.getElementById("a-filter").onchange = (e) => go(`#/admin/contas${e.target.value ? `?tipo=${e.target.value}` : ""}`);
    let users = [];

    function editor(u) {
      const editing = !!u;
      u = u || { name: "", email: "", role: newAdmin ? "sysadmin" : "user", active: 1, company: "" };
      const el = document.getElementById("a-editor");
      el.innerHTML = `
        <div class="eyebrow">${editing ? "Editar conta" : "Nova conta"}</div>
        <h2>${editing ? h(u.name) : "Adicionar utilizador"}</h2>
        <form id="a-form">
          <label class="field"><span>Tipo de conta</span><select class="input" name="role">
            <option value="user" ${u.role === "user" ? "selected" : ""}>Colaborador (faz pedidos)</option>
            <option value="kitchen" ${u.role === "kitchen" ? "selected" : ""}>Cozinha (painel da cozinha · confirmação por email)</option>
            <option value="sysadmin" ${u.role === "sysadmin" ? "selected" : ""}>Administração (também faz pedidos · confirmação por email)</option></select></label>
          <label class="field"><span>Nome</span><input class="input" name="name" value="${h(u.name)}" required maxlength="80"></label>
          <label class="field"><span>Empresa (obrigatória para colaboradores)</span><select class="input" name="company">
            <option value="">—</option>${(state.session.companies || []).map((c) => `<option ${u.company === c ? "selected" : ""}>${h(c)}</option>`).join("")}</select></label>
          <label class="field"><span>Email (é o nome de utilizador)</span><input class="input" name="email" type="email" value="${h(u.email)}" required></label>
          <label class="field"><span>${editing ? "Nova palavra-passe (deixe vazio para manter)" : "Palavra-passe"}</span>
            <input class="input" name="password" type="text" autocomplete="new-password" minlength="6" placeholder="Mínimo 6 caracteres"></label>
          <label class="check"><input type="checkbox" name="active" ${u.active ? "checked" : ""}> Conta ativa (pode entrar na app)</label>
          <label class="check" id="a-invite-row"><input type="checkbox" name="can_invite" ${u.can_invite ? "checked" : ""}>
            <span>👥 Pode fazer convites<small class="muted" style="display:block;font-weight:400">Mostra o separador «Convites»: pede almoço para convidados, que fica registado nesta conta.</small></span></label>
          <div class="actions ${editing ? "" : "single"}">
            <button class="btn btn-accent" type="submit">${editing ? "💾 Guardar alterações" : "➕ Criar conta"}</button>
            ${editing ? `<button class="btn btn-light" type="button" id="a-cancel">Cancelar</button>` : ""}
          </div>
        </form>
        <p class="small muted" style="margin-top:12px">As contas da <b>cozinha</b> e de <b>Administração</b> só ficam ativas depois de a pessoa
          <b>confirmar o email</b> no link que recebe. As da cozinha entram em «Acesso da cozinha» com o email e a palavra-passe.
          As de Administração precisam de palavra-passe com 8 ou mais caracteres e podem também pedir e confirmar as suas refeições
          (em «O meu almoço», ou entrando no ecrã inicial com as mesmas credenciais).</p>`;
      const form = document.getElementById("a-form");
      if (editing) document.getElementById("a-cancel").onclick = () => editor(null);
      // as contas da cozinha não pedem refeições, por isso não têm convites
      const syncInvite = () => { document.getElementById("a-invite-row").style.display = form.role.value === "kitchen" ? "none" : ""; };
      form.role.addEventListener("change", syncInvite);
      syncInvite();
      form.onsubmit = async (ev) => {
        ev.preventDefault();
        const fd = Object.fromEntries(new FormData(form).entries());
        const body = { name: fd.name, email: fd.email, role: fd.role, active: !!fd.active, password: fd.password || null, company: fd.company || "",
          can_invite: !!fd.can_invite };
        const btn = form.querySelector("button[type=submit]");
        setBusy(btn, true);
        try {
          const r = editing ? await api("PUT", `/api/sys/users/${u.id}`, body) : await api("POST", "/api/sys/users", body);
          toast(r.message, r.error ? "err" : "ok");
          const notice = document.getElementById("a-notice");
          if (notice) notice.innerHTML = (r.link || r.sent === false || r.sent === true) ? confirmBox(r, null) : "";
          editor(null);
          load();
        } catch (e) { toast(e.message, "err"); setBusy(btn, false); }
      };
    }

    async function load() {
      let d;
      try { d = await api("GET", `/api/sys/users${filter ? `?role=${filter}` : ""}`); } catch (e) { return; }
      users = d.users;
      const el = document.getElementById("a-list");
      if (!el) return;
      el.innerHTML = users.length ? `<p class="small muted">${users.length} conta(s)</p><ul class="list">${users.map((u) => `
        <li>${avatarHtml(u, "sm")}<div class="grow"><div class="title">${h(u.name)} <span class="badge ${u.role === "user" ? "badge-open" : "badge-muted"}">${u.role === "sysadmin" ? "🛡️ " : ""}${h(u.role_label)}</span>
          ${u.active ? "" : `<span class="badge badge-closed">desativada</span>`}
          ${u.email_verified ? "" : `<span class="badge badge-closed">📧 email por confirmar</span>`}
          ${u.can_invite ? `<span class="badge badge-open">👥 convites</span>` : ""}</div>
          <div class="sub">${u.company ? `<b>${h(u.company)}</b> · ` : ""}${h(u.email)} · ${u.orders} pedido(s)${u.guests ? ` · ${u.guests} convidado(s)` : ""}</div></div>
          ${u.email_verified ? "" : `<button class="btn btn-outline btn-sm" data-resend="${u.id}">Reenviar confirmação</button>`}
          <button class="btn btn-light btn-sm" data-edit="${u.id}">Editar</button>
          ${u.id === state.session.user.id ? "" : `<button class="btn btn-danger btn-sm" data-del="${u.id}">Remover</button>`}</li>`).join("")}</ul>`
        : `<div class="empty"><div class="big">👥</div><p>Ainda não há contas.</p></div>`;
      el.querySelectorAll("[data-edit]").forEach((b) => { b.onclick = () => { editor(users.find((x) => x.id === Number(b.dataset.edit))); window.scrollTo({ top: 0, behavior: "smooth" }); }; });
      el.querySelectorAll("[data-resend]").forEach((b) => {
        b.onclick = async () => {
          setBusy(b, true, "A enviar…");
          try {
            const r = await api("POST", `/api/sys/users/${b.dataset.resend}/resend`);
            toast(r.message, "ok");
            document.getElementById("a-notice").innerHTML = confirmBox(r, null);
          } catch (e) { toast(e.message, "err"); }
          setBusy(b, false);
        };
      });
      el.querySelectorAll("[data-del]").forEach((b) => {
        b.onclick = async () => {
          const u = users.find((x) => x.id === Number(b.dataset.del));
          if (!confirm(`Remover a conta de ${u.name}? Os pedidos desta pessoa também serão apagados.`)) return;
          try { const r = await api("DELETE", `/api/sys/users/${u.id}`); toast(r.message, "ok"); load(); } catch (e) { toast(e.message, "err"); }
        };
      });
    }
    editor(null);
    load();
  }

  // --- Contas de email
  async function sysEmail() {
    $app.innerHTML = `${sysNav("email")}<div id="e-body"><div class="loading"><div class="spinner"></div></div></div>`;
    let d;
    try { d = await api("GET", "/api/sys/email"); } catch (e) { return; }
    const s = d.smtp;
    const recips = d.recipients;
    document.getElementById("e-body").innerHTML = `
      <div class="kitchen-layout">
        <section class="card">
          <div class="eyebrow">Conta que envia os emails</div>
          <h2>Conta de envio (SMTP)</h2>
          <div class="notice ${s.source === "app" ? "notice-ok" : "notice-info"}" style="margin-bottom:14px"><span class="ico">${s.source === "app" ? "✅" : "ℹ️"}</span>
            <div>${s.source === "app" ? "A usar a conta definida aqui na Administração." : (s.host ? "A usar a conta do ficheiro .env do servidor. Pode substituí-la aqui." : "Ainda não há conta de envio. Preencha os dados abaixo.")}</div></div>
          <div class="row" style="margin-bottom:12px"><span class="small muted">Preencher com:</span>
            <button class="btn btn-light btn-sm" data-preset="m365">Microsoft 365</button>
            <button class="btn btn-light btn-sm" data-preset="gmail">Gmail</button></div>
          <form id="smtp-form">
            <label class="field"><span>Servidor SMTP</span><input class="input" name="host" value="${h(s.host)}" placeholder="smtp.exemplo.pt"></label>
            <label class="field"><span>Porta</span><input class="input" name="port" type="number" min="1" max="65535" value="${s.port || 587}"></label>
            <label class="field"><span>Utilizador</span><input class="input" name="user" value="${h(s.user)}" autocomplete="off" placeholder="refeitorio@empresa.pt"></label>
            <label class="field"><span>Palavra-passe</span><input class="input" name="password" type="password" autocomplete="new-password" placeholder="${s.has_password ? "•••••• (guardada — deixe vazio para manter)" : "Palavra-passe da conta"}"></label>
            <label class="field"><span>Remetente (aparece como «De»)</span><input class="input" name="sender" value="${h(s.sender)}" placeholder="refeitorio@empresa.pt"></label>
            <label class="check"><input type="checkbox" name="secure" ${s.secure ? "checked" : ""}> Ligação SSL direta (normalmente porta 465)</label>
            <label class="check"><input type="checkbox" name="starttls" ${s.starttls ? "checked" : ""}> Usar STARTTLS (normalmente porta 587)</label>
            <div class="actions ${s.saved_in_app ? "" : "single"}">
              <button class="btn btn-accent" type="submit">💾 Guardar conta de envio</button>
              ${s.saved_in_app ? `<button class="btn btn-light" type="button" id="smtp-reset">Voltar a usar o .env</button>` : ""}
            </div>
          </form>
          <p class="small muted" style="margin-top:12px">A palavra-passe fica guardada apenas no servidor do refeitório.</p>
        </section>
        <div>
          <section class="card">
            <div class="eyebrow">Quem recebe os emails</div>
            <h2>Contas de email de destino</h2>
            ${recips.length ? "" : `<div class="notice notice-info" style="margin-bottom:12px"><span class="ico">ℹ️</span><div>Sem contas na lista: os emails vão para <b>${h(d.env_kitchen_email || "— (nenhum definido no .env)")}</b>.</div></div>`}
            <ul class="list">${recips.map((r) => `
              <li style="flex-wrap:wrap"><div class="grow"><div class="title">${h(r.email)}</div><div class="sub">${h(r.name || "")}</div>
                <label class="check small"><input type="checkbox" data-r="${r.id}" data-k="receive_orders" ${r.receive_orders ? "checked" : ""}> PDF de cada pedido</label>
                <label class="check small"><input type="checkbox" data-r="${r.id}" data-k="receive_reports" ${r.receive_reports ? "checked" : ""}> Relatórios e listas</label>
                <label class="check small"><input type="checkbox" data-r="${r.id}" data-k="active" ${r.active ? "checked" : ""}> Ativa</label></div>
                <button class="btn btn-danger btn-sm" data-rdel="${r.id}">Remover</button></li>`).join("")}</ul>
            <form id="r-form" style="margin-top:14px">
              <label class="field"><span>Nome (opcional)</span><input class="input" name="name" placeholder="Ex.: Chefe de cozinha"></label>
              <label class="field"><span>Email</span><input class="input" name="email" type="email" required placeholder="cozinha@empresa.pt"></label>
              <label class="check"><input type="checkbox" name="receive_orders" checked> Recebe o PDF de cada pedido</label>
              <label class="check"><input type="checkbox" name="receive_reports" checked> Recebe relatórios e listas</label>
              <button class="btn btn-block" type="submit" style="margin-top:8px">➕ Adicionar conta de email</button>
            </form>
          </section>
          <section class="card">
            <h2>Enviar email de teste</h2>
            <form id="t-form">
              <label class="field"><span>Para (vazio = contas de destino)</span><input class="input" name="to" type="email" placeholder="${h(d.effective_orders.join(", ") || "email@empresa.pt")}"></label>
              <button class="btn btn-outline btn-block" type="submit">✉️ Enviar teste</button>
            </form>
          </section>
        </div>
      </div>`;

    const sf = document.getElementById("smtp-form");
    $app.querySelectorAll("[data-preset]").forEach((b) => {
      b.onclick = () => {
        const m365 = b.dataset.preset === "m365";
        sf.host.value = m365 ? "smtp.office365.com" : "smtp.gmail.com";
        sf.port.value = m365 ? 587 : 465;
        sf.secure.checked = !m365;
        sf.starttls.checked = m365;
        toast(m365 ? "Microsoft 365: use o email e a palavra-passe da conta (SMTP autenticado ativo)." : "Gmail: use uma «palavra-passe de aplicação» da conta Google.");
      };
    });
    sf.onsubmit = async (ev) => {
      ev.preventDefault();
      const btn = sf.querySelector("button[type=submit]");
      setBusy(btn, true);
      try {
        const r = await api("PUT", "/api/sys/email/smtp", {
          host: sf.host.value, port: Number(sf.port.value) || 587, user: sf.user.value, password: sf.password.value || null,
          secure: sf.secure.checked, starttls: sf.starttls.checked, sender: sf.sender.value,
        });
        toast(r.message, "ok"); sysEmail();
      } catch (e) { toast(e.message, "err"); setBusy(btn, false); }
    };
    const reset = document.getElementById("smtp-reset");
    if (reset) reset.onclick = async () => {
      if (!confirm("Remover a conta de envio guardada na app e voltar a usar a do ficheiro .env?")) return;
      try { const r = await api("PUT", "/api/sys/email/smtp", { host: "" }); toast(r.message, "ok"); sysEmail(); } catch (e) { toast(e.message, "err"); }
    };
    $app.querySelectorAll("input[data-r]").forEach((cb) => {
      cb.onchange = async () => {
        const r = recips.find((x) => x.id === Number(cb.dataset.r));
        r[cb.dataset.k] = cb.checked ? 1 : 0;
        try {
          await api("PUT", `/api/sys/email/recipients/${r.id}`, { name: r.name, email: r.email, receive_orders: !!r.receive_orders, receive_reports: !!r.receive_reports, active: !!r.active });
          toast("Conta de email atualizada.", "ok");
        } catch (e) { toast(e.message, "err"); }
      };
    });
    $app.querySelectorAll("[data-rdel]").forEach((b) => {
      b.onclick = async () => {
        if (!confirm("Remover esta conta de email?")) return;
        try { const r = await api("DELETE", `/api/sys/email/recipients/${b.dataset.rdel}`); toast(r.message, "ok"); sysEmail(); } catch (e) { toast(e.message, "err"); }
      };
    });
    const rf = document.getElementById("r-form");
    rf.onsubmit = async (ev) => {
      ev.preventDefault();
      try {
        const r = await api("POST", "/api/sys/email/recipients", { name: rf.elements["name"].value, email: rf.email.value, receive_orders: rf.receive_orders.checked, receive_reports: rf.receive_reports.checked, active: true });
        toast(r.message, "ok"); sysEmail();
      } catch (e) { toast(e.message, "err"); }
    };
    const tf = document.getElementById("t-form");
    tf.onsubmit = async (ev) => {
      ev.preventDefault();
      const btn = tf.querySelector("button");
      setBusy(btn, true, "A enviar…");
      try { const r = await api("POST", "/api/sys/email/test", { to: tf.to.value }); toast(r.message, "ok"); } catch (e) { toast(e.message, "err"); }
      setBusy(btn, false);
    };
  }

  // --- Testes de impressora
  function sysPrinter() {
    const open = (url) => { const w = window.open(url, "_blank"); if (!w) location.href = url; };
    const tests = [
      ["🧾", "Página de teste A4", "Margens, régua de 10 cm, cores, cinzentos, tamanhos de letra e acentos. Abre o diálogo de impressão.", "/admin/teste-impressora?tipo=a4", "btn-accent"],
      ["📄", "PDF de teste A4", "O mesmo teste em PDF — útil para imprimir a partir de outro computador ou guardar.", "/api/sys/printer-test.pdf", ""],
      ["🎫", "Talão 80 mm", "Para impressoras térmicas de talões (largura 80 mm).", "/admin/teste-impressora?tipo=talao", "btn-outline"],
      ["✅", "Relatório real de hoje", "Imprime o relatório de almoços confirmados de hoje, tal como a cozinha o vê.", `/cozinha/imprimir?data=${todayISO()}`, "btn-outline"],
    ];
    $app.innerHTML = `${sysNav("impressora")}
      <section class="card" id="np-card" style="margin-bottom:16px"><div class="loading"><div class="spinner"></div></div></section>
      <h2 style="margin:8px 2px 12px">Testes a partir deste browser</h2>
      <div class="grid printer-grid">
        ${tests.map(([ico, title, text, url, cls], i) => `
          <section class="card">
            <div class="printer-ico" aria-hidden="true">${ico}</div>
            <h2>${title}</h2>
            <p class="muted small">${text}</p>
            <button class="btn ${cls} btn-block" data-test="${i}">🖨️ Testar</button>
          </section>`).join("")}
      </div>
      <section class="card" style="margin-top:16px">
        <h2>Dicas para imprimir bem</h2>
        <ul class="tips">
          <li>No diálogo de impressão escolha <b>A4</b>, escala <b>100%</b> (não «ajustar à página») e margens <b>predefinidas</b>.</li>
          <li>Ative <b>«Gráficos de fundo»</b> para as cores das categorias saírem impressas.</li>
          <li>A régua da página de teste deve medir <b>exatamente 10 cm</b>; se não medir, a escala não está a 100%.</li>
          <li>Se os quatro cantos não aparecerem completos, a impressora está a cortar margens — aumente as margens.</li>
        </ul>
      </section>`;
    $app.querySelectorAll("[data-test]").forEach((b) => { b.onclick = () => open(tests[Number(b.dataset.test)][3]); });
    networkPrinters();
  }

  // --- Impressoras da rede onde está o servidor
  async function networkPrinters(scanResult) {
    const card = document.getElementById("np-card");
    if (!card) return;
    let d;
    try { d = await api("GET", "/api/sys/printers"); } catch (e) { card.innerHTML = `<p class="muted">${h(e.message)}</p>`; return; }
    const pdfBadge = (v) => v === 1 || v === true ? `<span class="badge badge-open">aceita PDF</span>`
      : v === 0 || v === false ? `<span class="badge badge-closed">PDF não indicado</span>` : `<span class="badge badge-muted">PDF por confirmar</span>`;
    card.innerHTML = `
      <div class="eyebrow">Impressão direta pelo servidor</div>
      <h2>Impressoras da rede</h2>
      <p class="small muted">O servidor (${h(d.server_ip)}) envia os PDFs diretamente para a impressora escolhida — sem diálogo de impressão.
        A <b>predefinida</b> é usada pela cozinha no botão «Impressora da rede».</p>
      <ul class="list">${d.printers.length ? d.printers.map((p) => `
        <li style="flex-wrap:wrap"><div class="grow"><div class="title">${h(p.name)} ${p.is_default ? `<span class="badge badge-open">★ predefinida</span>` : ""} ${pdfBadge(p.pdf_ok)}</div>
          <div class="sub">${h(p.host)}:${p.port} · ${p.protocol === "ipp" ? "IPP" : "RAW 9100"}${p.model ? " · " + h(p.model) : ""}</div></div>
          <button class="btn btn-accent btn-sm" data-ptest="${p.id}">🖨️ Imprimir teste</button>
          ${p.is_default ? "" : `<button class="btn btn-light btn-sm" data-pdef="${p.id}">Tornar predefinida</button>`}
          <button class="btn btn-danger btn-sm" data-pdel="${p.id}">Remover</button></li>`).join("")
        : `<li class="empty" style="display:block">Ainda não há impressoras configuradas. Procure na rede ou adicione pelo endereço IP.</li>`}</ul>
      <label class="check" style="margin-top:10px"><input type="checkbox" id="np-auto" ${d.auto_print_list ? "checked" : ""}>
        Imprimir automaticamente a lista de pedidos na impressora predefinida às ${h((state.session && state.session.print_label) || "15h30")}
        (os pedidos fecham às ${h((state.session && state.session.deadline_label) || "15h00")}; só a lista do dia que fecha)</label>
      <div class="field" style="margin-top:10px"><span>Impressão automática</span>
        <div class="acessos cor-pick" role="radiogroup" aria-label="Cor da impressão automática">
          <button type="button" role="radio" data-pcolor="cor" aria-checked="${d.auto_print_color !== "pb"}">🎨 A cores</button>
          <button type="button" role="radio" data-pcolor="pb" aria-checked="${d.auto_print_color === "pb"}">⚫ Preto e branco</button>
        </div></div>
      <div class="kitchen-layout" style="margin-top:14px">
        <div>
          <h3>Procurar na rede</h3>
          <form id="np-scan" class="row">
            <input class="input" name="network" value="${h((scanResult && scanResult.network) || d.network)}" style="flex:1;min-width:160px" aria-label="Rede">
            <button class="btn" type="submit">🔎 Procurar impressoras</button>
          </form>
          <p class="small muted" style="margin-top:6px">Procura impressoras com IPP (porta 631) ou JetDirect (porta 9100). Demora alguns segundos.</p>
          <div id="np-found">${scanResult ? (scanResult.printers.length ? `<ul class="list">${scanResult.printers.map((p, i) => `
            <li><div class="grow"><div class="title">${h(p.name || p.host)} ${pdfBadge(p.pdf_ok)}</div>
              <div class="sub">${h(p.host)} · ${p.ipp ? "IPP" : ""}${p.ipp && p.raw ? " + " : ""}${p.raw ? "RAW 9100" : ""}${p.model ? " · " + h(p.model) : ""}</div></div>
              ${p.saved ? `<span class="badge badge-muted">já adicionada</span>` : `<button class="btn btn-accent btn-sm" data-padd="${i}">Adicionar</button>`}</li>`).join("")}</ul>`
            : `<div class="notice notice-info"><span class="ico">ℹ️</span><div>Nenhuma impressora encontrada em ${h(scanResult.network)}. Confirme a rede ou adicione pelo IP.</div></div>`) : ""}</div>
        </div>
        <div>
          <h3>Adicionar pelo endereço</h3>
          <form id="np-add">
            <label class="field"><span>Nome (opcional)</span><input class="input" name="name" placeholder="Ex.: Impressora da cozinha"></label>
            <label class="field"><span>Endereço IP da impressora</span><input class="input" name="host" required placeholder="192.168.1.60"></label>
            <label class="field"><span>Ligação</span><select class="input" name="protocol">
              <option value="ipp">IPP — porta 631 (recomendado)</option><option value="raw">RAW / JetDirect — porta 9100</option></select></label>
            <button class="btn btn-block" type="submit">➕ Adicionar impressora</button>
          </form>
        </div>
      </div>`;
    const reload = () => networkPrinters(scanResult);
    card.querySelectorAll("[data-ptest]").forEach((b) => { b.onclick = async () => {
      setBusy(b, true, "A enviar…");
      try { const r = await api("POST", `/api/sys/printers/${b.dataset.ptest}/test`); toast(r.message, "ok"); } catch (e) { toast(e.message, "err"); }
      setBusy(b, false); }; });
    card.querySelectorAll("[data-pdef]").forEach((b) => { b.onclick = async () => {
      try { const r = await api("PUT", `/api/sys/printers/${b.dataset.pdef}/default`); toast(r.message, "ok"); reload(); } catch (e) { toast(e.message, "err"); } }; });
    card.querySelectorAll("[data-pdel]").forEach((b) => { b.onclick = async () => {
      if (!confirm("Remover esta impressora?")) return;
      try { const r = await api("DELETE", `/api/sys/printers/${b.dataset.pdel}`); toast(r.message, "ok"); reload(); } catch (e) { toast(e.message, "err"); } }; });
    document.getElementById("np-auto").onchange = async (e) => {
      try { const r = await api("PUT", "/api/sys/printers/settings", { auto_print_list: e.target.checked }); toast(r.message, "ok"); }
      catch (err) { toast(err.message, "err"); e.target.checked = !e.target.checked; }
    };
    card.querySelectorAll("[data-pcolor]").forEach((b) => { b.onclick = async () => {
      if (b.getAttribute("aria-checked") === "true") return;
      try {
        const r = await api("PUT", "/api/sys/printers/settings", { auto_print_color: b.dataset.pcolor });
        card.querySelectorAll("[data-pcolor]").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
        toast(r.message, "ok");
      } catch (e) { toast(e.message, "err"); } }; });
    const scanForm = document.getElementById("np-scan");
    scanForm.onsubmit = async (ev) => {
      ev.preventDefault();
      const btn = scanForm.querySelector("button");
      setBusy(btn, true, "A procurar…");
      try { const r = await api("POST", "/api/sys/printers/scan", { network: scanForm.network.value }); networkPrinters(r); }
      catch (e) { toast(e.message, "err"); setBusy(btn, false); }
    };
    card.querySelectorAll("[data-padd]").forEach((b) => { b.onclick = async () => {
      const p = scanResult.printers[Number(b.dataset.padd)];
      setBusy(b, true, "…");
      try {
        const r = await api("POST", "/api/sys/printers", { name: p.name, host: p.host, port: p.port, protocol: p.protocol, path: p.path });
        toast(r.message, "ok"); p.saved = true; reload();
      } catch (e) { toast(e.message, "err"); setBusy(b, false); } }; });
    const addForm = document.getElementById("np-add");
    addForm.onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = Object.fromEntries(new FormData(addForm).entries());
      const btn = addForm.querySelector("button");
      setBusy(btn, true, "A ligar à impressora…");
      try {
        const r = await api("POST", "/api/sys/printers", { name: fd.name, host: fd.host, protocol: fd.protocol, port: fd.protocol === "raw" ? 9100 : 631 });
        toast(r.message, "ok"); reload();
      } catch (e) { toast(e.message, "err"); setBusy(btn, false); }
    };
  }



  // ------------------------------------------------------------------ convites (almoço para convidados)
  async function renderInvites() {
    await loadSession();
    if (!canOrder()) return go("#/");
    if (!state.session.user.can_invite) {
      $app.innerHTML = `${userNav("convites")}<div class="card empty"><div class="big">👥</div>
        <p>Os convites não estão ativos na sua conta.<br>Peça à Administração para os ativar.</p></div>`;
      return;
    }
    $app.innerHTML = `${userNav("convites")}<div id="inv-body"><div class="loading"><div class="spinner"></div></div></div>`;
    let d;
    try { d = await api("GET", "/api/me/guests"); } catch (e) { return; }
    const companySelect = (attrs, selected) => `<select class="input ${attrs.includes("data-gcomp") ? "input-sm" : ""}" ${attrs} aria-label="Empresa">
      ${d.companies.map((c) => `<option value="${h(c)}" ${c === selected ? "selected" : ""}>${h(c)}</option>`).join("")}</select>`;
    const dishOptions = (menu, selected) => CATS.filter((c) => (menu.dishes[c] || []).length).map((c) =>
      menu.dishes[c].map((x) => `<option value="${x.id}" ${x.id === selected ? "selected" : ""}>${h(catLabel(c, x.kind))} — ${h(x.name)}</option>`).join("")).join("");
    const dayCard = (u) => `
      <section class="card invite-day">
        <div class="row"><div><div class="eyebrow">${u.open ? `Aberto até ${h(u.deadline_label)}` : "Prazo encerrado"}</div>
          <h2 style="margin:0">${u.same_day ? "Hoje · " : ""}${h(cap(u.long_date))}</h2></div><div class="spacer"></div>
          <span class="badge ${u.guests.length ? "badge-open" : "badge-muted"}">👥 ${u.guests.length} convidado${u.guests.length === 1 ? "" : "s"}</span></div>
        ${u.guests.length ? `<ul class="list" style="margin-top:10px">${u.guests.map((g) => `
          <li><span class="dot ${g.category}"></span><div class="grow"><div class="title">${h(g.guest_name)}</div>
            <div class="sub">${g.company ? `<b>${h(g.company)}</b> · ` : ""}${g.category === "sem_escolha" ? "Sem escolha · o que houver disponível" : `${h(g.label)} · ${h(g.dish_name)}`}</div></div>
            ${u.open ? `<div class="guest-ctrl">${companySelect(`data-gcomp="${g.id}"`, g.company || d.my_company)}
            ${u.same_day ? "" : `<select class="input input-sm" data-gdish="${g.id}" aria-label="Mudar prato">${dishOptions(u.menu, g.dish_id)}</select>`}
            <button class="btn btn-danger btn-sm" data-gdel="${g.id}">Anular</button></div>` : ""}</li>`).join("")}</ul>` : ""}
        ${u.open ? (u.guests.length >= d.per_day ? `<p class="small muted">Máximo de ${d.per_day} convidados por dia.</p>` : `
          ${u.same_day ? `<p class="sem-escolha-nota">🍽️ Convites de última hora: no próprio dia não se escolhe o prato. O convidado fica <b>sem escolha</b>,
            com o que houver disponível na cozinha, e fica logo confirmado.</p>` : ""}
          <form class="invite-form ${u.same_day ? "invite-form-hoje" : ""}" data-date="${u.meal_date}">
            <input class="input" name="guest_name" maxlength="80" placeholder="Nome do convidado" required>
            ${companySelect('name="company" required', d.my_company)}
            ${u.same_day ? "" : `<select class="input" name="dish_id" required><option value="">Escolha o prato…</option>${dishOptions(u.menu)}</select>`}
            <button class="btn btn-accent" type="submit">➕ Convidar${u.same_day ? " sem escolha" : ""}</button>
          </form>`) : `<p class="small muted" style="margin-top:8px">${h(u.closed_message || "")}</p>`}
      </section>`;
    // jantares de convidados: sem escolha de prato, até às 14h30 do próprio dia
    const dinnerCard = (u) => `
      <section class="card invite-day dinner-day">
        <div class="row"><div><div class="eyebrow">${u.open ? `Aberto até ${h(u.deadline_label)}` : "Prazo encerrado"}</div>
          <h2 style="margin:0">🌙 ${u.same_day ? "Hoje · " : ""}${h(cap(u.long_date))}</h2></div><div class="spacer"></div>
          <span class="badge ${u.guests.length ? "badge-open" : "badge-muted"}">🌙 ${u.guests.length} ao jantar</span></div>
        ${u.guests.length ? `<ul class="list" style="margin-top:10px">${u.guests.map((g) => `
          <li><span class="dot jantar"></span><div class="grow"><div class="title">${h(g.guest_name)}</div>
            <div class="sub">${g.company ? `<b>${h(g.company)}</b> · ` : ""}Jantar · sem escolha</div></div>
            ${u.open ? `<div class="guest-ctrl">${companySelect(`data-jcomp="${g.id}"`, g.company || d.my_company)}
            <button class="btn btn-danger btn-sm" data-jdel="${g.id}">Anular</button></div>` : ""}</li>`).join("")}</ul>` : ""}
        ${u.open ? (u.guests.length >= d.per_day ? `<p class="small muted">Máximo de ${d.per_day} convidados ao jantar por dia.</p>` : `
          <form class="invite-form invite-form-hoje dinner-form" data-date="${u.meal_date}">
            <input class="input" name="guest_name" maxlength="80" placeholder="Nome do convidado" required>
            ${companySelect('name="company" required', d.my_company)}
            <button class="btn btn-accent" type="submit">🌙 Marcar jantar</button>
          </form>`) : `<p class="small muted" style="margin-top:8px">${h(u.closed_message || "")}</p>`}
      </section>`;
    const tab = state.invTab === "jantar" ? "jantar" : "almoco";
    const tabs = `<div class="acessos cor-pick inv-tabs" role="tablist" aria-label="Almoço ou jantar">
        <button type="button" role="tab" data-invtab="almoco" aria-checked="${tab === "almoco"}" aria-selected="${tab === "almoco"}">🍽️ Almoços</button>
        <button type="button" role="tab" data-invtab="jantar" aria-checked="${tab === "jantar"}" aria-selected="${tab === "jantar"}">🌙 Jantares</button>
      </div>`;
    const todayIso = todayISO();
    const dinnerHtml = `
      <div class="invite-layout">
        <section>
          <div class="card"><div class="eyebrow">👥 Convites</div><h1 style="margin:0 0 6px">Jantar para convidados</h1>
            <p class="small muted" style="margin:0">Marque jantar para visitas, clientes ou outras pessoas sem conta na app, da mesma forma que os almoços.
              Ao jantar não se escolhe o prato: o convidado fica <b>sem escolha</b>, com o que houver disponível na cozinha.
              Pode marcar, mudar a empresa ou anular até às ${h(d.dinner_label || "14h30")} do próprio dia (dias úteis).</p>
            ${tabs}</div>
          ${(d.dinners || []).map(dinnerCard).join("")}
        </section>
        <section class="card">
          <div class="eyebrow">Registo da sua conta</div>
          <h2 style="margin:0 0 4px">Todos os jantares</h2>
          <p class="small muted">${d.dinner_total || 0} convidado(s) ao jantar no total.</p>
          ${(d.dinner_history || []).length ? `<ul class="list">${d.dinner_history.map((x) => `
            <li><span class="dot jantar"></span><div class="grow"><div class="title">${h(x.guest_name)}</div>
              <div class="sub">${h(shortDate(x.meal_date))}${x.company ? ` · <b>${h(x.company)}</b>` : ""} · Jantar, sem escolha</div></div>
              ${x.meal_date >= todayIso ? `<span class="badge badge-open">marcado</span>` : `<span class="wait">—</span>`}</li>`).join("")}</ul>`
            : `<div class="empty"><div class="big">🌙</div><p>Ainda não marcou jantares.</p></div>`}
        </section>
      </div>`;
    document.getElementById("inv-body").innerHTML = tab === "jantar" ? dinnerHtml : `
      <div class="invite-layout">
        <section>
          <div class="card"><div class="eyebrow">👥 Convites</div><h1 style="margin:0 0 6px">Almoço para convidados</h1>
            <p class="small muted" style="margin:0">Reserve almoço para visitas, clientes ou outras pessoas sem conta na app. Os convidados ficam
              registados na sua conta e seguem na lista da cozinha, na empresa que escolher para cada convidado. Aplica-se o mesmo prazo: até às ${deadlineText()}.
              No próprio dia ainda pode convidar até às ${h(d.same_day_label || "14h30")}, sem escolha (com o que houver disponível na cozinha).
              No dia, os convidados ficam confirmados quando confirmar o seu almoço (ou com o botão «Confirmar almoço dos convidados»).</p>
            ${tabs}</div>
          ${d.upcoming.length ? d.upcoming.map(dayCard).join("") : `<div class="card empty"><div class="big">📋</div><p>Ainda não há ementas publicadas para os próximos dias.</p></div>`}
        </section>
        <section class="card">
          <div class="eyebrow">Registo da sua conta</div>
          <h2 style="margin:0 0 4px">Todos os convites</h2>
          <p class="small muted">${d.total} convidado(s) no total.</p>
          ${d.history.length ? `<ul class="list">${d.history.map((x) => `
            <li><span class="dot ${x.category}"></span><div class="grow"><div class="title">${h(x.guest_name)}</div>
              <div class="sub">${h(shortDate(x.meal_date))}${x.company ? ` · <b>${h(x.company)}</b>` : ""} · ${x.category === "sem_escolha" ? "Sem escolha" : `${h(x.label)}: ${h(x.dish_name)}`}</div></div>
              ${x.confirmed_at ? `<span class="tick">✓ ${timeOf(x.confirmed_at)}</span>`
                : x.meal_date > todayIso ? `<span class="badge badge-open">marcado</span>` : `<span class="wait">—</span>`}</li>`).join("")}</ul>`
            : `<div class="empty"><div class="big">🗂️</div><p>Ainda não convidou ninguém.</p></div>`}
        </section>
      </div>`;
    const root = document.getElementById("inv-body");
    root.querySelectorAll("[data-invtab]").forEach((b) => { b.onclick = () => { state.invTab = b.dataset.invtab; renderInvites(); }; });
    root.querySelectorAll(".dinner-form").forEach((f) => {
      f.onsubmit = async (ev) => {
        ev.preventDefault();
        const btn = f.querySelector("button");
        setBusy(btn, true);
        try {
          const r = await api("POST", "/api/guests/jantar", { meal_date: f.dataset.date, guest_name: f.guest_name.value, company: f.company.value });
          toast(r.message, "ok"); renderInvites();
        } catch (e) { toast(e.message, "err"); setBusy(btn, false); }
      };
    });
    root.querySelectorAll("[data-jdel]").forEach((b) => {
      b.onclick = async () => {
        if (!confirm("Anular este jantar?")) return;
        try { const r = await api("DELETE", `/api/guests/jantar/${b.dataset.jdel}`); toast(r.message, "ok"); renderInvites(); } catch (e) { toast(e.message, "err"); }
      };
    });
    root.querySelectorAll("[data-jcomp]").forEach((sel) => {
      sel.onchange = async () => {
        try { await api("PUT", `/api/guests/jantar/${sel.dataset.jcomp}`, { company: sel.value }); toast(`Empresa do convidado: ${sel.value}.`, "ok"); renderInvites(); }
        catch (e) { toast(e.message, "err"); renderInvites(); }
      };
    });
    root.querySelectorAll(".invite-form:not(.dinner-form)").forEach((f) => {
      f.onsubmit = async (ev) => {
        ev.preventDefault();
        const btn = f.querySelector("button");
        setBusy(btn, true);
        try {
          const r = await api("POST", "/api/guests", { meal_date: f.dataset.date, guest_name: f.guest_name.value,
            company: f.company.value, dish_id: f.dish_id ? Number(f.dish_id.value) : null });
          toast(r.message, "ok"); renderInvites();
        } catch (e) { toast(e.message, "err"); setBusy(btn, false); }
      };
    });
    root.querySelectorAll("[data-gdel]").forEach((b) => {
      b.onclick = async () => {
        if (!confirm("Anular este convite?")) return;
        try { const r = await api("DELETE", `/api/guests/${b.dataset.gdel}`); toast(r.message, "ok"); renderInvites(); } catch (e) { toast(e.message, "err"); }
      };
    });
    root.querySelectorAll("[data-gcomp]").forEach((sel) => {
      sel.onchange = async () => {
        try { const r = await api("PUT", `/api/guests/${sel.dataset.gcomp}`, { company: sel.value }); toast(`Empresa do convidado: ${sel.value}.`, "ok"); renderInvites(); }
        catch (e) { toast(e.message, "err"); renderInvites(); }
      };
    });
    root.querySelectorAll("[data-gdish]").forEach((sel) => {
      sel.onchange = async () => {
        try { const r = await api("PUT", `/api/guests/${sel.dataset.gdish}`, { dish_id: Number(sel.value) }); toast(r.message, "ok"); renderInvites(); }
        catch (e) { toast(e.message, "err"); renderInvites(); }
      };
    });
  }

  // ------------------------------------------------------------------ perfil (fotografia e emoji)
  function resizeImage(file, size = 256) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        const side = Math.min(img.naturalWidth, img.naturalHeight);
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = size;
        const ctx = canvas.getContext("2d");
        ctx.fillStyle = "#fff";
        ctx.fillRect(0, 0, size, size);
        ctx.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, size, size);
        URL.revokeObjectURL(url);
        resolve(canvas.toDataURL("image/jpeg", 0.85));
      };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("Não foi possível ler esta imagem. Experimente outra fotografia.")); };
      img.src = url;
    });
  }

  async function renderProfile() {
    await loadSession();
    if (!canOrder()) return go("#/");
    const u = state.session.user;
    const back = userNav("perfil") || `<a class="kitchen-link" href="#/" style="margin:0 0 12px">← Voltar às ementas</a>`;
    $app.innerHTML = `${back}
      <div class="auth-wrap" style="max-width:620px">
        <section class="card">
          <div class="eyebrow">O meu perfil</div>
          <div class="profile-head">
            <div id="p-preview">${avatarHtml(u, "xl")}</div>
            <div><h1 style="margin:0">${h(u.name)}</h1><p class="muted" style="margin:4px 0 0">${h(u.email || "")}${u.company ? ` · ${h(u.company)}` : ""}</p></div>
          </div>
          <h2 style="margin-top:22px">📷 Fotografia</h2>
          <p class="small muted">Tire uma fotografia ou escolha uma imagem. É cortada em quadrado e reduzida automaticamente.</p>
          <div class="actions" style="grid-template-columns:repeat(auto-fit,minmax(170px,1fr))">
            <label class="btn btn-accent" style="cursor:pointer">📷 Escolher fotografia<input type="file" id="p-file" accept="image/*" hidden></label>
            ${u.avatar_at ? `<button class="btn btn-light" id="p-remove">Remover fotografia</button>` : ""}
          </div>
          <h2 style="margin-top:22px">😀 Emoji</h2>
          <p class="small muted">Aparece no seu perfil quando não há fotografia (e junto ao seu nome nas listas da cozinha).</p>
          <div class="emoji-grid">${PROFILE_EMOJIS.map((e) => `<button type="button" data-emoji="${e}" class="${u.emoji === e ? "selected" : ""}" aria-label="${e}">${e}</button>`).join("")}</div>
          <form id="p-emoji-form" class="row">
            <input class="input" name="emoji" id="p-emoji" value="${h(u.emoji || "")}" maxlength="16" placeholder="Ou escreva/cole outro emoji 🙂" style="flex:1;min-width:160px;font-size:1.3rem">
            <button class="btn" type="submit">Guardar emoji</button>
            ${u.emoji ? `<button class="btn btn-light" type="button" id="p-emoji-clear">Sem emoji</button>` : ""}
          </form>
        </section>
        <div id="install-card" data-always="1" style="margin-top:16px"></div>
      </div>`;
    refreshInstallUI();
    const saveEmoji = async (emoji) => {
      try { const r = await api("PUT", "/api/me/emoji", { emoji }); toast(r.message, "ok"); renderProfile(); }
      catch (e) { toast(e.message, "err"); }
    };
    $app.querySelectorAll("[data-emoji]").forEach((b) => { b.onclick = () => saveEmoji(b.dataset.emoji); });
    document.getElementById("p-emoji-form").onsubmit = (ev) => { ev.preventDefault(); saveEmoji(document.getElementById("p-emoji").value); };
    const clear = document.getElementById("p-emoji-clear");
    if (clear) clear.onclick = () => saveEmoji("");
    document.getElementById("p-file").onchange = async (ev) => {
      const file = ev.target.files && ev.target.files[0];
      if (!file) return;
      try {
        const image = await resizeImage(file);
        document.getElementById("p-preview").innerHTML = `<img class="avatar xl" src="${image}" alt="">`;
        const r = await api("PUT", "/api/me/avatar", { image });
        toast(r.message, "ok");
        renderProfile();
      } catch (e) { toast(e.message, "err"); }
    };
    const rm = document.getElementById("p-remove");
    if (rm) rm.onclick = async () => {
      if (!confirm("Remover a fotografia de perfil?")) return;
      try { const r = await api("DELETE", "/api/me/avatar"); toast(r.message, "ok"); renderProfile(); } catch (e) { toast(e.message, "err"); }
    };
  }

  // --- Feriados (dias sem almoços)
  async function sysHolidays(params) {
    const year = Number(params.get("ano")) || Number(todayISO().slice(0, 4));
    $app.innerHTML = `${sysNav("feriados")}<div id="h-body"><div class="loading"><div class="spinner"></div></div></div>`;
    let d;
    try { d = await api("GET", `/api/sys/holidays?ano=${year}`); } catch (e) { return; }
    const extraKeys = new Set(d.extra.map((x) => x.date));
    document.getElementById("h-body").innerHTML = `
      <div class="kitchen-layout">
        <section class="card">
          <div class="row"><div><div class="eyebrow">Dias sem almoços</div><h2 style="margin:0">Feriados de ${d.year}</h2></div><div class="spacer"></div>
            <a class="btn btn-light btn-sm" href="#/admin/feriados?ano=${d.year - 1}">← ${d.year - 1}</a>
            <a class="btn btn-light btn-sm" href="#/admin/feriados?ano=${d.year + 1}">${d.year + 1} →</a></div>
          <p class="small muted">Há almoços de <b>segunda a sexta-feira</b>. Ao sábado, ao domingo e nos feriados abaixo não há almoços:
            a cozinha não consegue publicar ementas e o prazo dos pedidos passa para o dia útil anterior.</p>
          <ul class="list holiday-list">${d.days.map((x) => {
            const key = extraKeys.has(x.date) ? x.date : (extraKeys.has(x.date.slice(5)) ? x.date.slice(5) : "");
            return `<li><div class="grow"><div class="title">${h(x.name)} ${x.national ? `<span class="badge badge-muted">nacional</span>` : `<span class="badge badge-open">acrescentado</span>`}</div>
              <div class="sub">${h(x.weekday)}, ${shortDate(x.date)}</div></div>
              ${key ? `<button class="btn btn-danger btn-sm" data-hdel="${h(key)}">Remover</button>` : ""}</li>`;
          }).join("")}</ul>
        </section>
        <section class="card">
          <h2>Acrescentar feriado</h2>
          <p class="small muted">Para o feriado municipal, pontes ou outros dias em que a cozinha fecha.</p>
          <form id="h-form">
            <label class="field"><span>Data</span><input class="input" type="date" name="date" required></label>
            <label class="field"><span>Nome</span><input class="input" name="name" maxlength="60" placeholder="Ex.: Feriado municipal"></label>
            <label class="check"><input type="checkbox" name="yearly"> Repete todos os anos (no mesmo dia)</label>
            <button class="btn btn-accent btn-block" type="submit" style="margin-top:8px">➕ Acrescentar</button>
          </form>
          <label class="check" style="margin-top:18px"><input type="checkbox" id="h-carnaval" ${d.carnaval ? "checked" : ""}>
            Sem almoços na terça-feira de Carnaval</label>
        </section>
      </div>`;
    const form = document.getElementById("h-form");
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      try {
        const r = await api("POST", "/api/sys/holidays", { date: form.date.value, name: form.elements["name"].value, yearly: form.yearly.checked });
        toast(r.message, "ok"); await loadSession(); sysHolidays(params);
      } catch (e) { toast(e.message, "err"); }
    };
    $app.querySelectorAll("[data-hdel]").forEach((b) => {
      b.onclick = async () => {
        if (!confirm("Remover este feriado? Passa a haver almoço nesse dia (se for dia útil).")) return;
        try { const r = await api("DELETE", `/api/sys/holidays/${encodeURIComponent(b.dataset.hdel)}`); toast(r.message, "ok"); await loadSession(); sysHolidays(params); }
        catch (e) { toast(e.message, "err"); }
      };
    });
    document.getElementById("h-carnaval").onchange = async (e) => {
      try { const r = await api("PUT", "/api/sys/holidays/settings", { carnaval: e.target.checked }); toast(r.message, "ok"); await loadSession(); sysHolidays(params); }
      catch (err) { toast(err.message, "err"); e.target.checked = !e.target.checked; }
    };
  }

  // ------------------------------------------------------------------ PWA: instalar a app (Android, iPhone, Windows)
  const ua = navigator.userAgent;
  function isIOS() { return /iphone|ipad|ipod/i.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1); }
  function isAndroid() { return /android/i.test(ua); }
  function isStandalone() { return window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true; }
  const STORE_KEY = "refeitorio-instalar-dispensado";
  const dismissed = () => { try { return localStorage.getItem(STORE_KEY) === "1"; } catch (e) { return false; } };
  const setDismissed = () => { try { localStorage.setItem(STORE_KEY, "1"); } catch (e) { /* sem armazenamento */ } };

  let deferredPrompt = null;   // pedido de instalação do browser (Chrome/Edge em Android e Windows)
  let justInstalled = false;

  // Passos de instalação para cada aparelho/browser
  function installSteps() {
    if (isIOS()) {
      const safari = /Safari/.test(ua) && !/CriOS|FxiOS|EdgiOS/.test(ua);
      return { device: "iPhone / iPad", steps: [
        safari ? "Toque no botão <b>Partilhar</b> <span class='kbd'>⬆️</span> (em baixo, ou ao lado do endereço)."
          : "Toque no botão <b>Partilhar</b> <span class='kbd'>⬆️</span> (no Chrome fica ao lado do endereço; se não aparecer, abra esta página no <b>Safari</b>).",
        "Deslize e escolha <b>Adicionar ao ecrã principal</b> <span class='kbd'>➕</span>.",
        "Confirme em <b>Adicionar</b>. O ícone «Refeitório» fica no ecrã principal, como uma app.",
      ] };
    }
    if (isAndroid()) {
      return { device: "Android", steps: [
        "Toque no menu <span class='kbd'>⋮</span> do browser (canto superior direito).",
        "Escolha <b>Instalar app</b> (ou <b>Adicionar ao ecrã principal</b>).",
        "Confirme em <b>Instalar</b>. A app fica no ecrã principal e na lista de aplicações.",
      ] };
    }
    const windows = /Windows/i.test(ua);
    if (/Firefox/i.test(ua)) {
      return { device: windows ? "Windows" : "computador", steps: [
        "O Firefox não instala apps de páginas web. Abra este endereço no <b>Microsoft Edge</b> ou no <b>Google Chrome</b>.",
        "Depois clique no ícone <b>Instalar</b> <span class='kbd'>⊕</span> na barra de endereço e confirme.",
      ] };
    }
    if (/Safari/.test(ua) && !/Chrome|Chromium|Edg\//.test(ua)) {
      return { device: "Mac", steps: ["No Safari, menu <b>Ficheiro → Adicionar à Dock</b>."] };
    }
    const edge = /Edg\//.test(ua);
    return { device: windows ? "Windows" : "computador", steps: [
      `Clique no ícone <b>Instalar</b> <span class='kbd'>⊕</span> no lado direito da barra de endereço${edge ? " (ou menu <span class='kbd'>…</span> → <b>Aplicações</b> → <b>Instalar este site como aplicação</b>)" : " (ou menu <span class='kbd'>⋮</span> → <b>Transmitir, guardar e partilhar</b> → <b>Instalar página como app</b>)"}.`,
      `Confirme em <b>Instalar</b>. A app abre na sua própria janela e fica no menu Iniciar${windows ? " e pode ser afixada na barra de tarefas" : ""}.`,
    ] };
  }

  function refreshInstallUI() {
    // botão no rodapé
    const slot = document.getElementById("install-slot");
    if (slot) {
      slot.innerHTML = deferredPrompt && !isStandalone() ? ` · <button class="btn btn-accent btn-sm" id="install-btn">📲 Instalar app</button>` : "";
      const b = document.getElementById("install-btn");
      if (b) b.onclick = installNow;
    }
    // cartão dentro da app (área do colaborador e «O meu perfil»)
    const card = document.getElementById("install-card");
    if (!card) return;
    const always = card.dataset.always === "1";
    if (isStandalone() || justInstalled) {
      card.innerHTML = always ? `<section class="card install-card"><div class="eyebrow">📲 App</div>
        <p style="margin:0">✅ A app está instalada neste aparelho.</p>${versionLine()}</section>` : "";
      return;
    }
    if (!always && dismissed()) { card.innerHTML = ""; return; }
    const info = installSteps();
    const secure = window.isSecureContext;
    card.innerHTML = `
      <section class="card install-card">
        <div class="install-head">
          <img src="/static/icons/icon-192.png" alt="" width="52" height="52">
          <div><div class="eyebrow">Instalar a app · ${h(info.device)}</div>
            <h2 style="margin:0">Tenha o Refeitório no ${isIOS() || isAndroid() ? "ecrã principal" : "computador"}</h2></div>
        </div>
        <p class="small muted" style="margin:8px 0 0">Abre com um toque, em ecrã inteiro, como as outras apps — sem lojas de aplicações.</p>
        ${!secure ? `<div class="notice notice-warn" style="margin-top:10px"><span class="ico">🔒</span><div>A instalação só fica disponível quando a app é aberta pelo endereço seguro (<b>https://</b>). Peça o endereço à Administração.</div></div>`
          : deferredPrompt ? `<button class="btn btn-accent btn-block" id="install-now" style="margin-top:12px">📲 Instalar agora</button>`
          : `<ol class="install-steps">${info.steps.map((x) => `<li>${x}</li>`).join("")}</ol>`}
        ${always ? versionLine() : `<button class="btn-link small" id="install-dismiss" type="button">Agora não</button>`}
      </section>`;
    const now = document.getElementById("install-now");
    if (now) now.onclick = installNow;
    const dis = document.getElementById("install-dismiss");
    if (dis) dis.onclick = () => { setDismissed(); card.innerHTML = ""; toast("Pode instalar mais tarde em «O meu perfil».", "ok"); };
  }

  function versionLine() {
    const v = state.session && state.session.version;
    return v ? `<p class="small muted" style="margin:8px 0 0">Versão da app: <b>v${h(v)}</b></p>` : "";
  }

  async function installNow() {
    if (!deferredPrompt) return refreshInstallUI();
    deferredPrompt.prompt();
    const choice = await deferredPrompt.userChoice.catch(() => null);
    deferredPrompt = null;
    if (choice && choice.outcome === "accepted") justInstalled = true;
    refreshInstallUI();
  }

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    refreshInstallUI();
  });
  window.addEventListener("appinstalled", () => {
    justInstalled = true;
    deferredPrompt = null;
    refreshInstallUI();
    toast("App instalada! Já a pode abrir a partir do ecrã principal / menu Iniciar.", "ok");
  });

  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
    window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
  }

  window.addEventListener("hashchange", route);
  window.addEventListener("online", () => $offline.classList.add("hidden"));
  window.addEventListener("offline", () => $offline.classList.remove("hidden"));
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && canOrder() && ["/", "/almoco"].includes(parseHash().path)) renderUserHome(true);
  });
  route();
})();
