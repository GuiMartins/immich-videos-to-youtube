/* =============================================================
   Immich → YouTube — interface (sem framework, sem build)
   ============================================================= */
'use strict';

const app = document.getElementById('app');
const toasts = document.getElementById('toasts');

/* ------------------------------------------------------------------ util */
const h = (s) =>
  String(s ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])
  );

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

async function req(method, url, body) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(body);
  }
  const res = await fetch(url, opt);
  const txt = await res.text();
  let data = null;
  try { data = txt ? JSON.parse(txt) : null; } catch { data = txt; }
  if (!res.ok) throw new Error((data && data.detail) || res.statusText || 'Erro');
  return data;
}
const api = {
  get: (u) => req('GET', u),
  post: (u, b) => req('POST', u, b ?? {}),
  put: (u, b) => req('PUT', u, b),
  del: (u) => req('DELETE', u),
};

function toast(msg, kind = '') {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.innerHTML = `<span>${kind === 'ok' ? '✓' : kind === 'err' ? '⚠' : 'ℹ'}</span><span>${h(msg)}</span>`;
  toasts.appendChild(el);
  setTimeout(() => {
    el.style.transition = 'opacity .3s, transform .3s';
    el.style.opacity = '0';
    el.style.transform = 'translateY(8px)';
    setTimeout(() => el.remove(), 320);
  }, 4200);
}

const relTime = (iso) => {
  if (!iso) return '';
  const diff = (new Date(iso) - new Date()) / 1000;
  const abs = Math.abs(diff);
  const txt =
    abs < 60 ? 'menos de 1 min' :
    abs < 3600 ? `${Math.round(abs / 60)} min` :
    abs < 86400 ? `${Math.round(abs / 3600)} h` :
    `${Math.round(abs / 86400)} dias`;
  return diff > 0 ? `em ${txt}` : `há ${txt}`;
};

const dateBR = (iso) => {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(d) ? '' : d.toLocaleDateString('pt-BR');
};

// O servidor guarda tudo em UTC; quem converte para o fuso de quem olha é o navegador.
const horaLocal = (iso) => {
  if (!iso) return '';
  const d = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : iso + 'Z');
  return isNaN(d) ? '' : d.toLocaleTimeString('pt-BR', { hour12: false });
};

const dataHoraBR = (iso) => {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(d)
    ? ''
    : d.toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
};

const fmtBytes = (n) => {
  if (!n) return '0 MB';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(v < 10 && i > 1 ? 1 : 0)} ${u[i]}`;
};

const fmtSpeed = (bps) => (bps > 0 ? `${fmtBytes(bps)}/s` : '—');

const fmtSegundos = (s) => {
  if (!s || s < 0) return '—';
  if (s < 60) return `${Math.round(s)}s`;
  if (s < 3600) return `${Math.floor(s / 60)}min${String(Math.round(s % 60)).padStart(2, '0')}s`;
  const h = Math.floor(s / 3600);
  return `${h}h${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}min`;
};

// Faltando quanto para um instante futuro, em texto curto.
const faltam = (iso) => {
  if (!iso) return '—';
  const s = (new Date(iso) - new Date()) / 1000;
  return s <= 0 ? 'agora' : fmtSegundos(s);
};

const plural = (n, um, muitos) => `${n} ${n === 1 ? um : muitos}`;

/* ----------------------------------------------------------------- estado */
const S = {
  state: null,
  stats: null,
  view: 'painel',
  videos: [],
  videosTotal: 0,
  filter: 'all',
  logs: [],
  logFilter: 'all',
  loadingVideos: false,
  reauth: false,
  wizard: { step: 1, detecting: false, found: null, device: null, polling: null, preview: null },
};

const PHASES = {
  idle: 'Ocioso',
  scanning: 'Procurando vídeos',
  downloading: 'Baixando do Immich',
  uploading: 'Enviando ao YouTube',
  paused: 'Pausado',
  blocked: 'Parado',
};

const BLOCKS = {
  immich_missing: 'Immich não encontrado',
  youtube_missing: 'YouTube não autorizado',
  youtube_expired: 'Autorização do YouTube venceu',
  quota_exhausted: 'Cota do YouTube esgotada por hoje',
};

const BLOCK_DICAS = {
  immich_missing: 'nada será enviado até resolver',
  youtube_missing: 'nada será enviado até resolver',
  youtube_expired:
    'refaça a autorização — e publique o projeto no Google, senão vence de novo em 7 dias',
  quota_exhausted: 'volto automaticamente amanhã',
};

const BLOCK_LABELS = {
  description: ['Descrição escrita no Immich', 'O texto que você digitou no próprio Immich'],
  datetime: ['Data e hora', 'Quando o vídeo foi gravado'],
  location: ['Local', 'Cidade, estado e país do GPS'],
  people: ['Pessoas', 'Nomes reconhecidos pelo Immich'],
  albums: ['Álbuns', 'Em quais álbuns o vídeo está'],
  tags: ['Tags', 'Etiquetas do Immich'],
  camera: ['Câmera', 'Marca e modelo do aparelho'],
  technical: ['Resolução e duração', 'Dados técnicos do arquivo'],
  file: ['Arquivo original', 'Nome e tamanho do arquivo'],
};

// Categorias aceitas pela API do YouTube em qualquer região.
const CATEGORIAS = [
  ['22', 'Pessoas e blogs'],
  ['1', 'Filmes e animação'],
  ['2', 'Automóveis e veículos'],
  ['10', 'Música'],
  ['15', 'Animais de estimação'],
  ['17', 'Esportes'],
  ['19', 'Viagens e eventos'],
  ['20', 'Jogos'],
  ['23', 'Comédia'],
  ['24', 'Entretenimento'],
  ['26', 'Estilo de vida e faça você mesmo'],
  ['27', 'Educação'],
  ['28', 'Ciência e tecnologia'],
];

const IDIOMAS = [
  ['pt-BR', 'Português (Brasil)'],
  ['pt-PT', 'Português (Portugal)'],
  ['en-US', 'Inglês'],
  ['es-ES', 'Espanhol'],
  ['fr-FR', 'Francês'],
  ['de-DE', 'Alemão'],
  ['it-IT', 'Italiano'],
];

/* ------------------------------------------------------------------ ícone */
const LOGO = `<svg viewBox="0 0 64 64" aria-hidden="true">
  <defs><linearGradient id="lg" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#6366f1"/><stop offset="1" stop-color="#f43f5e"/>
  </linearGradient></defs>
  <rect width="64" height="64" rx="15" fill="#0d1219"/>
  <path d="M14 22.5h20a5 5 0 0 1 5 5v9a5 5 0 0 1-5 5H14a5 5 0 0 1-5-5v-9a5 5 0 0 1 5-5z" fill="url(#lg)" fill-opacity=".22" stroke="url(#lg)" stroke-width="2"/>
  <path d="M43 27.5l9-5.2a1.6 1.6 0 0 1 2.4 1.4v16.6a1.6 1.6 0 0 1-2.4 1.4l-9-5.2z" fill="url(#lg)"/>
  <circle cx="21" cy="32" r="4.2" fill="none" stroke="url(#lg)" stroke-width="2"/>
</svg>`;

/* =========================================================== ASSISTENTE */
function renderWizard() {
  const w = S.wizard;
  const passos = ['Immich', 'YouTube', 'Preferências'];
  const trilha = passos
    .map((nome, i) => {
      const n = i + 1;
      const cls = w.step === n ? 'on' : w.step > n ? 'ok' : '';
      return `<div class="step ${cls}"><span class="num">${w.step > n ? '✓' : n}</span>${nome}</div>`;
    })
    .join('<div class="step-line"></div>');

  app.innerHTML = `
    <div class="topbar">
      <div class="logo">${LOGO}<span><span class="from">Immich</span> <span class="arrow">→</span> <span class="to">YouTube</span></span></div>
    </div>
    <div class="wrap narrow fade">
      <div class="steps">${trilha}</div>
      <div id="stepbox"></div>
    </div>`;

  if (w.step === 1) stepImmich();
  else if (w.step === 2) stepYouTube();
  else stepPrefs();
}

/* ---------------------------------------------------------- passo Immich */
function stepImmich() {
  const w = S.wizard;
  const box = $('#stepbox');
  const achado = w.found;

  let alvo = '';
  if (w.detecting) {
    alvo = `<div class="card"><div class="scanning"><div class="spinner"></div>
      Procurando o Immich neste servidor…</div></div>`;
  } else if (achado && achado.found) {
    alvo = `<div class="card">
      <div class="found">
        <div class="ic">✅</div>
        <div class="txt">
          <b>Immich encontrado</b>
          <span>${h(achado.url)}${achado.version ? ' · v' + h(achado.version) : ''}</span>
        </div>
        <button class="btn ghost sm" id="redetect">Procurar de novo</button>
      </div>
      <div class="field mt">
        <label for="key">Chave de API do Immich</label>
        <input type="password" id="key" placeholder="cole aqui a chave" autocomplete="off" />
        <div class="hint">No Immich: foto do seu perfil → <b>Configurações da conta</b> → <b>Chaves de API</b> → <b>Nova chave</b>.</div>
      </div>
      <button class="btn primary block" id="connect">Conectar ao Immich</button>
    </div>`;
  } else {
    alvo = `<div class="card">
      <div class="found miss">
        <div class="ic">🔍</div>
        <div class="txt">
          <b>Não achei o Immich sozinho</b>
          <span>informe o endereço abaixo</span>
        </div>
        <button class="btn ghost sm" id="redetect">Tentar de novo</button>
      </div>
      ${achado && achado.docker_socket === false ? `
        <div class="note warn mt"><span class="ic">💡</span><span>
          O acesso ao Docker não está liberado. Monte <span class="mono">/var/run/docker.sock</span>
          no container (somente leitura) para a detecção automática funcionar.
        </span></div>` : ''}
      <div class="field mt">
        <label for="url">Endereço do Immich</label>
        <input type="text" id="url" placeholder="192.168.1.10:2283" />
        <div class="hint">O mesmo endereço que você usa no navegador. A porta padrão é 2283.</div>
      </div>
      <div class="field">
        <label for="key">Chave de API do Immich</label>
        <input type="password" id="key" placeholder="cole aqui a chave" autocomplete="off" />
        <div class="hint">No Immich: <b>Configurações da conta</b> → <b>Chaves de API</b> → <b>Nova chave</b>.</div>
      </div>
      <button class="btn primary block" id="connect">Conectar ao Immich</button>
    </div>`;
  }

  box.innerHTML = `
    <div class="hero">
      <div class="icon">🖼️</div>
      <h1>Vamos achar sua biblioteca</h1>
      <p class="lead">Sem o Immich conectado o app não faz nada — é ele quem manda os vídeos.</p>
    </div>
    ${alvo}`;

  const redetect = $('#redetect');
  if (redetect) redetect.onclick = detectImmich;

  const connect = $('#connect');
  if (connect) {
    connect.onclick = async () => {
      const url = $('#url') ? $('#url').value.trim() : (achado && achado.url) || '';
      const key = $('#key').value.trim();
      if (!key) return toast('Cole a chave de API do Immich.', 'err');
      connect.disabled = true;
      connect.textContent = 'Conectando…';
      try {
        const r = await api.post('/api/immich/connect', { url, api_key: key });
        toast(`Conectado! ${r.videos} vídeo(s) encontrados.`, 'ok');
        S.wizard.step = 2;
        await refreshState();
        renderWizard();
      } catch (e) {
        toast(e.message, 'err');
        connect.disabled = false;
        connect.textContent = 'Conectar ao Immich';
      }
    };
  }

  if (!w.detecting && !w.found) detectImmich();
}

async function detectImmich() {
  S.wizard.detecting = true;
  stepImmich();
  try {
    S.wizard.found = await api.post('/api/immich/detect');
  } catch {
    S.wizard.found = { found: false };
  }
  S.wizard.detecting = false;
  stepImmich();
}

/* --------------------------------------------------------- passo YouTube */
function stepYouTube() {
  const w = S.wizard;
  const box = $('#stepbox');

  if (w.device) {
    box.innerHTML = `
      <div class="hero">
        <div class="icon">🔑</div>
        <h1>Autorize o canal</h1>
        <p class="lead">Abra o endereço abaixo no celular ou no computador e digite o código.</p>
      </div>
      <div class="card">
        <div class="code-box">
          <div class="faint" style="font-size:13px">acesse</div>
          <a href="${h(w.device.verification_url)}" target="_blank" rel="noopener" style="font-size:16px;font-weight:600">
            ${h(w.device.verification_url.replace(/^https?:\/\//, ''))}
          </a>
          <div class="code">${h(w.device.user_code)}</div>
          <button class="btn ghost sm" id="copy">Copiar código</button>
          <div class="waiting"><div class="spinner"></div> Esperando você autorizar…</div>
        </div>
        <div class="note mt"><span class="ic">👤</span><span>
          Entre com a conta do <b>canal</b> que vai receber os vídeos. O Google vai avisar que o app
          não é verificado — clique em <b>Avançado</b> e depois em <b>Acessar</b>.
        </span></div>
        <button class="btn ghost block mt" id="cancel">Cancelar</button>
      </div>`;

    $('#copy').onclick = () => {
      navigator.clipboard?.writeText(w.device.user_code);
      toast('Código copiado.', 'ok');
    };
    $('#cancel').onclick = () => {
      clearInterval(w.polling);
      w.polling = null;
      w.device = null;
      stepYouTube();
    };
    return;
  }

  const yt = (S.state && S.state.settings.youtube) || {};
  box.innerHTML = `
    <div class="hero">
      <div class="icon">▶️</div>
      <h1>Liberar o YouTube</h1>
      <p class="lead">O Google exige uma credencial própria sua. São 5 minutos, uma vez só.</p>
    </div>
    <div class="card">
      <ol class="howto">
        <li>Abra o <a href="https://console.cloud.google.com/projectcreate" target="_blank" rel="noopener">Google Cloud Console</a> e crie um projeto.</li>
        <li>Em <b>APIs e Serviços → Biblioteca</b>, ative a <a href="https://console.cloud.google.com/apis/library/youtube.googleapis.com" target="_blank" rel="noopener">YouTube Data API v3</a>.</li>
        <li>Em <b>Tela de permissão OAuth</b>, escolha <b>Externo</b> e preencha o básico.</li>
        <li>Ainda ali, em <b>Público-alvo</b>, clique em <b>Publicar app</b>.
          <span class="faint">Deixar em “Testes” faz a autorização vencer a cada 7 dias.</span></li>
        <li>Em <b>Credenciais → Criar credenciais → ID do cliente OAuth</b>, escolha o tipo <b>TVs e dispositivos com entrada limitada</b>.</li>
        <li>Copie o <b>Client ID</b> e o <b>Client Secret</b> e cole aqui embaixo.</li>
      </ol>
      <div class="note mb"><span class="ic">🔒</span><span>
        Ao autorizar, o Google vai avisar que o app não é verificado — é o seu próprio app, com a sua
        credencial. Clique em <b>Avançado</b> e depois em <b>Acessar</b>.
        Se aparecer <b>“Acesso bloqueado … 403 access_denied”</b>, é porque o projeto continua em modo
        de teste: volte em <b>Público-alvo</b> e publique, ou adicione seu e-mail em
        <b>Usuários de teste</b>.
      </span></div>
      <div class="field">
        <label for="cid">Client ID</label>
        <input type="text" id="cid" placeholder="123456.apps.googleusercontent.com" value="${h(yt.client_id || '')}" />
      </div>
      <div class="field">
        <label for="csec">Client Secret</label>
        <input type="password" id="csec" placeholder="GOCSPX-…" autocomplete="off" />
      </div>
      <button class="btn primary block" id="gen">Gerar código de autorização</button>
      ${S.reauth ? '<button class="btn ghost block mt" id="voltar">Voltar aos ajustes</button>' : ''}
      <div class="note warn mt"><span class="ic">⚠️</span><span>
        O Google libera <b>10.000 unidades por dia</b> e cada envio custa 1.600 — dá cerca de
        <b>6 vídeos por dia</b>. Enquanto seu projeto não passar pela verificação do Google,
        todo vídeo enviado fica <b>privado</b>. Isso vale para qualquer app, não é limitação daqui.
      </span></div>
    </div>`;

  if ($('#voltar')) {
    $('#voltar').onclick = () => {
      S.reauth = false;
      S.view = 'ajustes';
      render();
    };
  }

  $('#gen').onclick = async () => {
    const client_id = $('#cid').value.trim();
    const client_secret = $('#csec').value.trim();
    if (!client_id || !client_secret) return toast('Preencha os dois campos.', 'err');
    const btn = $('#gen');
    btn.disabled = true;
    btn.textContent = 'Falando com o Google…';
    try {
      S.wizard.device = await api.post('/api/youtube/start', { client_id, client_secret });
      stepYouTube();
      startPolling();
    } catch (e) {
      toast(e.message, 'err');
      btn.disabled = false;
      btn.textContent = 'Gerar código de autorização';
    }
  };
}

function startPolling() {
  const w = S.wizard;
  clearInterval(w.polling);
  const intervalo = Math.max(3, (w.device && w.device.interval) || 5) * 1000;
  w.polling = setInterval(async () => {
    try {
      const r = await api.post('/api/youtube/poll');
      if (r.status === 'authorized') {
        clearInterval(w.polling);
        w.polling = null;
        w.device = null;
        toast(r.channel ? `Canal autorizado: ${r.channel}` : 'Canal autorizado!', 'ok');
        await refreshState();
        if (S.reauth) {
          // Veio dos Ajustes só para renovar a autorização: volta para lá.
          S.reauth = false;
          S.view = 'ajustes';
          return render();
        }
        w.step = 3;
        renderWizard();
      }
    } catch (e) {
      clearInterval(w.polling);
      w.polling = null;
      w.device = null;
      toast(e.message, 'err');
      stepYouTube();
    }
  }, intervalo);
}

/* ----------------------------------------------------- passo preferências */
function stepPrefs() {
  const box = $('#stepbox');
  const st = S.state.settings;
  const yt = st.youtube || {};
  const blocos = yt.blocks || {};

  box.innerHTML = `
    <div class="hero">
      <div class="icon">🎬</div>
      <h1>Como publicar</h1>
      <p class="lead">O título é o nome do arquivo. A descrição leva o que o Immich souber do vídeo.</p>
    </div>

    <div class="card mb">
      <div class="card-head"><h2>Privacidade dos vídeos</h2></div>
      <div class="seg" id="priv">
        ${['private', 'unlisted', 'public']
          .map(
            (p) =>
              `<button data-v="${p}" class="${(yt.privacy || 'private') === p ? 'on' : ''}">${
                { private: 'Privado', unlisted: 'Não listado', public: 'Público' }[p]
              }</button>`
          )
          .join('')}
      </div>
      <div class="hint mt faint" style="font-size:12.5px">
        Enquanto o Google não verificar seu projeto, tudo entra como privado de qualquer jeito.
      </div>
    </div>

    <div class="card mb">
      <div class="card-head">
        <h2>O que vai na descrição</h2>
        <span class="sub">tudo vem do Immich</span>
      </div>
      <div id="blocos">
        ${Object.entries(BLOCK_LABELS)
          .map(
            ([k, [nome, desc]]) => `
          <label class="switch">
            <input type="checkbox" data-b="${k}" ${blocos[k] ? 'checked' : ''} />
            <span class="track"></span>
            <span class="txt">${nome}<small>${desc}</small></span>
          </label>`
          )
          .join('')}
      </div>
      <div class="section-title">Prévia</div>
      <div id="prev" class="preview"><div class="faint">carregando…</div></div>
    </div>

    <div class="card mb">
      <div class="card-head"><h2>Ritmo</h2></div>
      <div class="field">
        <label for="intv">Verificar o Immich a cada</label>
        <select id="intv">
          ${[[60, '1 hora'], [180, '3 horas'], [360, '6 horas'], [720, '12 horas'], [1440, '1 dia']]
            .map(
              ([v, t]) =>
                `<option value="${v}" ${(st.schedule.interval_minutes | 0) === v ? 'selected' : ''}>${t}</option>`
            )
            .join('')}
        </select>
        <div class="hint">Como a cota é de ~6 vídeos por dia, não adianta verificar de minuto em minuto.</div>
      </div>
    </div>

    <button class="btn primary block" id="done">Começar a enviar</button>`;

  $$('#priv button').forEach((b) => {
    b.onclick = () => {
      $$('#priv button').forEach((x) => x.classList.remove('on'));
      b.classList.add('on');
    };
  });

  $$('#blocos input').forEach((inp) => {
    inp.onchange = async () => {
      await salvarBlocos();
      carregarPrevia();
    };
  });

  $('#done').onclick = async () => {
    const btn = $('#done');
    btn.disabled = true;
    await salvarBlocos();
    await api.put('/api/settings', {
      youtube: { privacy: $('#priv button.on').dataset.v },
      schedule: { interval_minutes: parseInt($('#intv').value, 10) },
    });
    await api.post('/api/settings/onboarding-done');
    await refreshState();
    S.view = 'painel';
    render();
    toast('Tudo pronto. Já comecei a trabalhar.', 'ok');
  };

  carregarPrevia();
}

async function salvarBlocos() {
  const blocks = {};
  $$('#blocos input').forEach((i) => (blocks[i.dataset.b] = i.checked));
  await api.put('/api/settings', { youtube: { blocks } });
}

async function carregarPrevia() {
  const alvo = $('#prev');
  if (!alvo) return;
  try {
    const p = await api.get('/api/preview/sample');
    alvo.innerHTML = `<div class="t">${h(p.title)}</div><div class="d">${h(p.description) || '<span class="faint">(sem descrição)</span>'}</div>`;
  } catch (e) {
    alvo.innerHTML = `<div class="faint">${h(e.message)}</div>`;
  }
}

/* ============================================================== APLICAÇÃO */
function renderShell(conteudo) {
  const st = S.state.status;
  const fase = st.paused ? 'paused' : st.phase;
  const classe =
    fase === 'blocked' ? 'err' : fase === 'paused' ? 'warn' :
    fase === 'downloading' || fase === 'uploading' || fase === 'scanning' ? 'busy' : 'live';
  const rotulo = fase === 'blocked' ? BLOCKS[st.blocked] || 'Parado' : PHASES[fase] || fase;

  app.innerHTML = `
    <div class="topbar">
      <div class="logo">${LOGO}<span><span class="from">Immich</span> <span class="arrow">→</span> <span class="to">YouTube</span></span></div>
      <div class="tabs">
        ${[['painel', 'Painel'], ['videos', 'Vídeos'], ['ajustes', 'Ajustes']]
          .map(([k, t]) => `<button class="tab ${S.view === k ? 'active' : ''}" data-view="${k}">${t}</button>`)
          .join('')}
      </div>
      <div class="spacer"></div>
      <div class="pill" id="pill"><span class="dot ${classe}"></span>${h(rotulo)}</div>
    </div>
    <div class="wrap fade" id="body">${conteudo}</div>`;

  $$('.tab').forEach((b) => {
    b.onclick = () => {
      S.view = b.dataset.view;
      render();
    };
  });
}

function render() {
  if (!S.state) return;
  // Reautorização depois do setup: reaproveita o passo do YouTube do assistente.
  if (S.reauth) {
    S.wizard.step = 2;
    return renderWizard();
  }
  if (!S.state.setup.onboarding_done) return renderWizard();
  if (S.view === 'videos') return renderVideos();
  if (S.view === 'ajustes') return renderSettings();
  return renderDash();
}

/* -------------------------------------------------------------- painel */
function cardGeral() {
  const e = S.stats;
  if (!e) return '<div class="card"><div class="skel" style="height:86px"></div></div>';

  const total = e.library_total || 0;
  const enviados = e.uploaded || 0;
  const pct = total ? (enviados / total) * 100 : 0;
  const previsao = e.estimated_finish
    ? `previsão de terminar em <b>${h(dateBR(e.estimated_finish))}</b>`
    : enviados
    ? 'biblioteca em dia'
    : 'nada enviado ainda';

  return `<div class="card" id="geral">
    <div class="card-head">
      <h2>Progresso da biblioteca</h2>
      <span class="sub">${h(fmtBytes(e.uploaded_bytes))} já enviados</span>
    </div>
    <div class="row between" style="align-items:flex-end;margin-bottom:12px">
      <div>
        <span style="font-size:32px;font-weight:680;letter-spacing:-.03em">${enviados}</span>
        <span class="faint" style="font-size:15px"> de ${total} vídeos</span>
      </div>
      <div class="muted" style="font-size:13px">${pct.toFixed(1)}%</div>
    </div>
    <div class="bar" style="height:10px"><i style="width:${pct}%"></i></div>
    <div class="row between mt" style="font-size:12.5px" class="faint">
      <span class="faint">${h(plural(e.pending || 0, 'vídeo na fila', 'vídeos na fila'))}${
        e.ignored ? ` · ${h(plural(e.ignored, 'ignorado', 'ignorados'))}` : ''
      }</span>
      <span class="faint">${
        e.days_left ? `~${h(plural(e.days_left, 'dia', 'dias'))} no ritmo atual · ` : ''
      }${previsao}</span>
    </div>
  </div>`;
}

function cardRitmo() {
  const e = S.stats;
  if (!e || !e.per_day) return '';
  const maximo = Math.max(1, ...e.per_day.map((d) => d.count));
  const barras = e.per_day
    .map((d) => {
      const altura = d.count ? Math.max(8, (d.count / maximo) * 100) : 3;
      const dia = d.day.slice(8, 10) + '/' + d.day.slice(5, 7);
      return `<div class="spark" title="${h(dia)}: ${d.count} envio(s)">
        <i style="height:${altura}%;${d.count ? '' : 'opacity:.3'}"></i>
      </div>`;
    })
    .join('');
  const soma = e.per_day.reduce((a, d) => a + d.count, 0);
  return `<div class="card">
    <div class="card-head">
      <h2>Últimos 14 dias</h2>
      <span class="sub">${h(plural(soma, 'envio', 'envios'))}</span>
    </div>
    <div class="sparkline">${barras}</div>
    <div class="row between mt faint" style="font-size:11.5px">
      <span>${h(e.per_day[0] ? dateBR(e.per_day[0].day) : '')}</span>
      <span>hoje</span>
    </div>
  </div>`;
}

function cardCota() {
  const q = S.state.status.quota;
  const pct = q.limit ? Math.min(100, (q.used / q.limit) * 100) : 0;
  return `<div class="card" id="cota">
    <div class="card-head">
      <h2>Cota do YouTube hoje</h2>
      <span class="sub" data-countdown="${h(q.resets_at || '')}">renova em ${h(faltam(q.resets_at))}</span>
    </div>
    <div class="row between" style="align-items:flex-end;margin-bottom:10px">
      <div>
        <span style="font-size:26px;font-weight:660">${q.remaining_uploads}</span>
        <span class="faint" style="font-size:14px"> envios ainda cabem</span>
      </div>
      <span class="faint mono" style="font-size:12px">${q.used} / ${q.limit}</span>
    </div>
    <div class="bar"><i style="width:${pct}%"></i></div>
    <div class="faint mt" style="font-size:12px">
      Cada envio custa ${q.cost_per_upload} unidades — no seu limite, ${h(
        plural(q.uploads_per_day, 'vídeo por dia', 'vídeos por dia')
      )}.
    </div>
  </div>`;
}

function cardAgora() {
  const st = S.state.status;
  const fase = st.paused ? 'paused' : st.phase;

  if (fase === 'blocked') {
    const motivo = BLOCKS[st.blocked] || 'Parado';
    const acao =
      st.blocked === 'immich_missing'
        ? '<button class="btn primary sm" data-go="ajustes">Configurar o Immich</button>'
        : st.blocked === 'youtube_missing'
        ? '<button class="btn primary sm" data-go="ajustes">Autorizar o YouTube</button>'
        : st.blocked === 'youtube_expired'
        ? '<button class="btn primary sm" data-go="ajustes">Autorizar de novo</button>'
        : '';
    return `<div class="card" id="now">
      <div class="found miss">
        <div class="ic">⏸️</div>
        <div class="txt"><b>${h(motivo)}</b>
          <span>${h(BLOCK_DICAS[st.blocked] || '')}</span>
        </div>
        ${acao}
      </div>
    </div>`;
  }

  if (fase === 'downloading' || fase === 'uploading') {
    const pct = Math.max(0, Math.min(100, st.percent || 0));
    const thumb = st.asset_id ? `background-image:url(/api/videos/${st.asset_id}/thumb)` : '';
    const etapas = [
      ['downloading', 'Baixando do Immich'],
      ['uploading', 'Enviando ao YouTube'],
    ]
      .map(([k, t], i) => {
        const estado = fase === k ? 'on' : i === 0 ? 'ok' : '';
        return `<span class="chip ${estado}">${estado === 'ok' ? '✓' : i + 1} ${t}</span>`;
      })
      .join('');

    return `<div class="card" id="now">
      <div class="now">
        <div class="thumb" style="${thumb}"></div>
        <div class="info">
          <div class="row between" style="margin-bottom:2px">
            <div class="phase">${h(PHASES[fase])}</div>
            ${
              st.queue_total
                ? `<span class="faint" style="font-size:12px">vídeo ${st.queue_index} de ${st.queue_total} desta rodada</span>`
                : ''
            }
          </div>
          <div class="name" title="${h(st.filename)}">${h(st.title || st.filename)}</div>
          <div class="chips">${etapas}</div>
          <div class="bar live" style="margin-top:10px"><i style="width:${pct}%"></i></div>
          <div class="meta">
            <span>${h(fmtBytes(st.bytes_done))} de ${h(fmtBytes(st.bytes_total))} · ${h(fmtSpeed(st.speed_bps))}</span>
            <span><b style="color:var(--text)">${pct.toFixed(0)}%</b> · falta ${h(fmtSegundos(st.eta_seconds))}</span>
          </div>
          ${
            st.attempt > 1
              ? `<div class="faint mt" style="font-size:12px">tentativa ${st.attempt}</div>`
              : ''
          }
        </div>
      </div>
    </div>`;
  }

  const prox = st.next_run_at
    ? `Próxima verificação em <span data-countdown="${h(st.next_run_at)}">${h(faltam(st.next_run_at))}</span>`
    : 'Aguardando';
  return `<div class="card" id="now">
    <div class="now">
      <div class="thumb" style="display:grid;place-items:center;font-size:26px">${fase === 'paused' ? '⏸️' : '💤'}</div>
      <div class="info">
        <div class="phase">${h(PHASES[fase] || fase)}</div>
        <div class="name">${fase === 'paused' ? 'Envios pausados por você' : prox}</div>
        <div class="meta">
          <span>${h(plural(st.pending || 0, 'vídeo na fila', 'vídeos na fila'))}</span>
          <span>${
            st.sent_this_run ? `${h(plural(st.sent_this_run, 'envio', 'envios'))} na última rodada` : ''
          }</span>
        </div>
      </div>
    </div>
  </div>`;
}

function cardStats() {
  const st = S.state.status;
  const c = st.counts;
  const e = S.stats || {};
  return `
    <div class="grid stats" id="stats">
      <div class="card stat ok"><div class="n">${c.done}</div><div class="k">enviados</div></div>
      <div class="card stat"><div class="n">${e.pending ?? st.pending ?? 0}</div><div class="k">na fila</div></div>
      <div class="card stat err"><div class="n">${c.failed}</div><div class="k">com falha</div></div>
      <div class="card stat warn"><div class="n">${c.skipped}</div><div class="k">ignorados pelos filtros</div></div>
    </div>`;
}

function renderDash() {
  const st = S.state.status;
  renderShell(`
    <div class="grid" style="gap:18px">
      ${cardAgora()}
      ${cardGeral()}
      ${cardStats()}
      <div class="grid two">
        <div class="card flush">
          <div style="padding:20px 22px 0">
            <div class="card-head">
              <h2>Atividade</h2>
              <div class="seg sm" id="logfiltro">
                ${[['all', 'Tudo'], ['success', 'Envios'], ['error', 'Erros']]
                  .map(
                    ([k, t]) =>
                      `<button data-l="${k}" class="${S.logFilter === k ? 'on' : ''}">${t}</button>`
                  )
                  .join('')}
              </div>
            </div>
          </div>
          <div class="log" id="log" style="padding:0 22px 18px">${linhasLog()}</div>
        </div>
        <div class="card">
          <div class="card-head"><h2>Controles</h2></div>
          <div class="grid" style="gap:10px">
            <button class="btn primary block" id="now-btn">Sincronizar agora</button>
            <button class="btn block ${st.paused ? 'primary' : 'ghost'}" id="pause-btn">
              ${st.paused ? 'Retomar envios' : 'Pausar envios'}
            </button>
            <button class="btn ghost block" id="retry-btn" ${st.counts.failed ? '' : 'disabled'}>
              ${st.counts.failed === 1 ? 'Tentar 1 falha de novo' : `Tentar as ${st.counts.failed} falhas de novo`}
            </button>
          </div>
          <div class="section-title">Conexões</div>
          <div class="row between" style="font-size:13px">
            <span class="muted">Immich</span>
            <span class="mono faint">${h((S.state.setup.immich_url || '').replace(/^https?:\/\//, ''))}</span>
          </div>
          <div class="row between mt" style="font-size:13px">
            <span class="muted">YouTube</span>
            <span class="${S.state.setup.youtube_authorized ? '' : 'faint'}" style="font-size:13px">
              ${S.state.setup.youtube_authorized ? '✓ autorizado' : 'não autorizado'}
            </span>
          </div>
        </div>
      </div>
      <div class="grid two">
        ${cardCota()}
        ${cardRitmo()}
      </div>
    </div>`);

  $$('#logfiltro button').forEach((b) => {
    b.onclick = () => {
      S.logFilter = b.dataset.l;
      $$('#logfiltro button').forEach((x) => x.classList.toggle('on', x === b));
      $('#log').innerHTML = linhasLog();
    };
  });

  $('#now-btn').onclick = async () => {
    await api.post('/api/sync/now');
    toast('Sincronização iniciada.', 'ok');
  };
  $('#pause-btn').onclick = async () => {
    const r = await api.post('/api/sync/pause', { paused: !st.paused });
    toast(r.paused ? 'Envios pausados.' : 'Envios retomados.', 'ok');
    await refreshState();
    render();
  };
  $('#retry-btn').onclick = async () => {
    const r = await api.post('/api/uploads/retry-failed');
    toast(`${r.reset} vídeo(s) de volta na fila.`, 'ok');
    await refreshState();
    render();
  };
  $$('[data-go]').forEach((b) => (b.onclick = () => { S.view = b.dataset.go; render(); }));
}

function linhasLog() {
  if (!S.logs.length) return '<div class="faint" style="padding:8px 0">Nada por aqui ainda.</div>';
  const visiveis = S.logFilter === 'all' ? S.logs : S.logs.filter((l) => l.level === S.logFilter);
  if (!visiveis.length) return '<div class="faint" style="padding:8px 0">Nada com esse filtro.</div>';
  return visiveis
    .map(
      (l) => `<div class="line ${h(l.level)}">
        <span class="t">${h(horaLocal(l.ts))}</span>
        <span class="m">${h(l.message)}</span>
      </div>`
    )
    .join('');
}

/* -------------------------------------------------------------- vídeos */
function renderVideos() {
  const filtros = [
    ['all', 'Todos'],
    ['pending', 'Na fila'],
    ['done', 'Enviados'],
    ['failed', 'Falhas'],
    ['ignored', 'Ignorados'],
  ];
  renderShell(`
    <div class="row between mb">
      <div class="seg" id="filtro">
        ${filtros.map(([k, t]) => `<button data-f="${k}" class="${S.filter === k ? 'on' : ''}">${t}</button>`).join('')}
      </div>
      <button class="btn ghost sm" id="reload">Atualizar lista</button>
    </div>
    <div id="lista">${S.loadingVideos ? esqueletos() : gradeVideos()}</div>`);

  $$('#filtro button').forEach((b) => {
    b.onclick = () => {
      S.filter = b.dataset.f;
      carregarVideos();
    };
  });
  $('#reload').onclick = () => carregarVideos(true);
  if (!S.videos.length && !S.loadingVideos) carregarVideos();
  else {
    observarThumbs();
    ligarCliqueNosVideos();
  }
}

const esqueletos = () =>
  `<div class="videos">${Array(8).fill('<div class="skel card-skel"></div>').join('')}</div>`;

function gradeVideos() {
  if (!S.videos.length) {
    return `<div class="card empty"><div class="big">📭</div>
      <b>Nenhum vídeo aqui</b><p>Troque o filtro ou atualize a lista.</p></div>`;
  }
  const rotulos = { done: 'enviado', pending: 'na fila', failed: 'falhou', skipped: 'ignorado', ignored: 'ignorado' };
  return `<div class="videos">
    ${S.videos
      .map((v) => {
        const local = [v.city, v.country].filter(Boolean).join(', ');
        const sub = [dateBR(v.taken_at), local, v.size].filter(Boolean).join(' · ');
        return `<div class="video" data-id="${h(v.id)}" role="button" tabindex="0">
          <div class="shot">
            <span class="badge ${h(v.status)}">${h(rotulos[v.status] || v.status)}</span>
            <img data-src="/api/videos/${v.id}/thumb" alt="" loading="lazy" />
            ${v.duration ? `<span class="dur">${h(v.duration)}</span>` : ''}
          </div>
          <div class="body">
            <div class="fn" title="${h(v.filename)}">${h(v.title || v.filename)}</div>
            <div class="sub" title="${h(v.reason || sub)}">${h(v.reason || sub || '—')}</div>
          </div>
        </div>`;
      })
      .join('')}
  </div>
  ${S.videosTotal > S.videos.length ? `<div class="center mt faint">mostrando ${S.videos.length} de ${S.videosTotal}</div>` : ''}`;
}

/* ------------------------------------------------------ detalhe do vídeo */
async function abrirDetalhe(id) {
  const fundo = document.createElement('div');
  fundo.className = 'drawer-bg';
  fundo.innerHTML = `<aside class="drawer" role="dialog" aria-label="Detalhe do vídeo">
    <div class="drawer-head">
      <b>Detalhe do vídeo</b>
      <button class="btn ghost sm" id="fechar">Fechar</button>
    </div>
    <div class="drawer-body" id="corpo">
      <div class="skel" style="height:150px;margin-bottom:14px"></div>
      <div class="skel" style="height:80px"></div>
    </div>
  </aside>`;
  document.body.appendChild(fundo);
  requestAnimationFrame(() => fundo.classList.add('open'));

  const fechar = () => {
    fundo.classList.remove('open');
    setTimeout(() => fundo.remove(), 220);
    document.removeEventListener('keydown', porEsc);
  };
  const porEsc = (ev) => ev.key === 'Escape' && fechar();
  document.addEventListener('keydown', porEsc);
  fundo.onclick = (ev) => ev.target === fundo && fechar();
  $('#fechar', fundo).onclick = fechar;

  let d;
  try {
    d = await api.get(`/api/videos/${id}/detail`);
  } catch (e) {
    $('#corpo', fundo).innerHTML = `<div class="note err"><span class="ic">⚠️</span><span>${h(e.message)}</span></div>`;
    return;
  }

  const rotulos = { done: 'enviado', pending: 'na fila', failed: 'falhou', skipped: 'ignorado' };
  const linhas = [
    ['Gravado em', dataHoraBR(d.meta.taken_at)],
    ['Duração', d.meta.duration],
    ['Tamanho', d.meta.size],
    ['Resolução', d.meta.resolution],
    ['Câmera', d.meta.camera],
    ['Local', d.meta.location],
    ['Pessoas', (d.meta.people || []).join(', ')],
    ['Álbuns', (d.meta.albums || []).join(', ')],
    ['Tags', (d.meta.tags || []).join(', ')],
  ].filter(([, v]) => v);

  $('#corpo', fundo).innerHTML = `
    <img class="drawer-shot" src="/api/videos/${h(id)}/thumb" alt="" />
    <div class="row between mt mb">
      <span class="badge ${h(d.status)}" style="position:static">${h(rotulos[d.status] || d.status)}</span>
      ${
        d.video_id
          ? `<a class="btn sm" href="https://youtu.be/${h(d.video_id)}" target="_blank" rel="noopener">Abrir no YouTube</a>`
          : ''
      }
    </div>
    ${
      d.last_error
        ? `<div class="note err mb"><span class="ic">⚠️</span><span>${h(d.last_error)}${
            d.attempts ? ` (${plural(d.attempts, 'tentativa', 'tentativas')})` : ''
          }</span></div>`
        : ''
    }
    ${
      d.skip_reason && d.status !== 'done'
        ? `<div class="note warn mb"><span class="ic">🚫</span><span>Fora dos filtros: ${h(d.skip_reason)}</span></div>`
        : ''
    }
    <div class="section-title">Como vai ser publicado</div>
    <div class="preview">
      <div class="t">${h(d.title)}</div>
      <div class="d">${h(d.description) || '<span class="faint">(sem descrição)</span>'}</div>
    </div>
    <div class="section-title">No Immich</div>
    <table class="kv">
      ${linhas.map(([k, v]) => `<tr><td>${h(k)}</td><td>${h(v)}</td></tr>`).join('')}
      <tr><td>Arquivo</td><td class="mono">${h(d.filename)}</td></tr>
    </table>`;
}

async function carregarVideos(forcar = false) {
  S.loadingVideos = true;
  const alvo = $('#lista');
  if (alvo) alvo.innerHTML = esqueletos();
  try {
    const r = await api.get(
      `/api/videos?status=${S.filter}&limit=120${forcar ? '&refresh=true' : ''}`
    );
    S.videos = r.items;
    S.videosTotal = r.total;
  } catch (e) {
    toast(e.message, 'err');
    S.videos = [];
  }
  S.loadingVideos = false;
  if ($('#lista')) {
    $('#lista').innerHTML = gradeVideos();
    observarThumbs();
    ligarCliqueNosVideos();
  }
}

function ligarCliqueNosVideos() {
  $$('.video[data-id]').forEach((card) => {
    const abrir = () => abrirDetalhe(card.dataset.id);
    card.onclick = abrir;
    card.onkeydown = (ev) => {
      if (ev.key === 'Enter' || ev.key === ' ') {
        ev.preventDefault();
        abrir();
      }
    };
  });
}

function observarThumbs() {
  const imgs = $$('img[data-src]');
  if (!imgs.length) return;
  const io = new IntersectionObserver(
    (entradas) => {
      entradas.forEach((e) => {
        if (!e.isIntersecting) return;
        const img = e.target;
        img.src = img.dataset.src;
        img.removeAttribute('data-src');
        img.onload = () => img.classList.add('loaded');
        img.onerror = () => (img.style.display = 'none');
        io.unobserve(img);
      });
    },
    { rootMargin: '250px' }
  );
  imgs.forEach((i) => io.observe(i));
}

/* -------------------------------------------------------------- ajustes */
function renderSettings() {
  const st = S.state.settings;
  const im = st.immich || {};
  const yt = st.youtube || {};
  const sel = st.selection || {};
  const sch = st.schedule || {};
  const adv = st.advanced || {};
  const blocos = yt.blocks || {};

  renderShell(`
    <div class="grid two" style="align-items:start">
      <div class="grid" style="gap:18px">
        <div class="card">
          <div class="card-head"><h2>Immich</h2>
            <span class="sub">${S.state.setup.immich_connected ? '✓ conectado' : 'não conectado'}</span>
          </div>
          <div class="field">
            <label>Endereço</label>
            <input type="text" id="s-url" value="${h(im.url || '')}" placeholder="192.168.1.10:2283" />
          </div>
          <div class="field">
            <label>Chave de API</label>
            <input type="password" id="s-key" placeholder="${im.api_key_set ? '•••••• (já salva)' : 'cole a chave'}" autocomplete="off" />
            <div class="hint">Deixe em branco para manter a chave atual.</div>
          </div>
          <div class="row">
            <button class="btn ghost sm" id="s-detect">Detectar automaticamente</button>
            <button class="btn primary sm" id="s-conn">Testar e salvar</button>
          </div>
        </div>

        <div class="card">
          <div class="card-head"><h2>Descrição dos vídeos</h2></div>
          <div id="blocos">
            ${Object.entries(BLOCK_LABELS)
              .map(
                ([k, [nome, desc]]) => `
              <label class="switch">
                <input type="checkbox" data-b="${k}" ${blocos[k] ? 'checked' : ''} />
                <span class="track"></span>
                <span class="txt">${nome}<small>${desc}</small></span>
              </label>`
              )
              .join('')}
          </div>
          <div class="field mt">
            <label for="s-footer">Rodapé fixo</label>
            <textarea id="s-footer" placeholder="texto no fim de toda descrição">${h(yt.footer || '')}</textarea>
          </div>
          <div class="section-title">Prévia</div>
          <div id="prev" class="preview"><div class="faint">carregando…</div></div>
        </div>

        <div class="card">
          <div class="card-head"><h2>Quais vídeos enviar</h2></div>
          <label class="switch">
            <input type="checkbox" id="s-fav" ${sel.only_favorites ? 'checked' : ''} />
            <span class="track"></span><span class="txt">Só os favoritos<small>ignora o resto da biblioteca</small></span>
          </label>
          <label class="switch">
            <input type="checkbox" id="s-arch" ${sel.include_archived ? 'checked' : ''} />
            <span class="track"></span><span class="txt">Incluir arquivados<small>vídeos arquivados no Immich</small></span>
          </label>
          <label class="switch">
            <input type="checkbox" id="s-old" ${sel.oldest_first !== false ? 'checked' : ''} />
            <span class="track"></span><span class="txt">Mais antigos primeiro<small>desligado, começa pelos recentes</small></span>
          </label>
          <div class="field mt">
            <label for="s-albums">Somente estes álbuns</label>
            <select id="s-albums" multiple size="5"></select>
            <div class="hint">Nada selecionado = biblioteca inteira. Segure Ctrl para marcar vários.</div>
          </div>
          <div class="row">
            <div class="field grow">
              <label for="s-mindur">Duração mínima (s)</label>
              <input type="number" id="s-mindur" min="0" value="${sel.min_duration_seconds || 0}" />
            </div>
            <div class="field grow">
              <label for="s-minmb">Tamanho mínimo (MB)</label>
              <input type="number" id="s-minmb" min="0" step="1" value="${sel.min_file_size_mb || 0}" />
              <div class="hint">0 = sem mínimo. Útil para pular clipes curtos e gastar a cota diária com os vídeos que importam.</div>
            </div>
            <div class="field grow">
              <label for="s-maxgb">Tamanho máximo (GB)</label>
              <input type="number" id="s-maxgb" min="1" step="0.5" value="${sel.max_file_size_gb || 100}" />
            </div>
          </div>
          <div class="row">
            <div class="field grow">
              <label for="s-after">Gravados a partir de</label>
              <input type="date" id="s-after" value="${h((sel.taken_after || '').slice(0, 10))}" />
            </div>
            <div class="field grow">
              <label for="s-before">Até</label>
              <input type="date" id="s-before" value="${h((sel.taken_before || '').slice(0, 10))}" />
            </div>
          </div>
        </div>
      </div>

      <div class="grid" style="gap:18px">
        <div class="card">
          <div class="card-head"><h2>YouTube</h2>
            <span class="sub" id="canal">${S.state.setup.youtube_authorized ? 'verificando…' : 'não autorizado'}</span>
          </div>
          <div class="field">
            <label>Privacidade</label>
            <div class="seg" id="priv">
              ${['private', 'unlisted', 'public']
                .map(
                  (p) =>
                    `<button data-v="${p}" class="${(yt.privacy || 'private') === p ? 'on' : ''}">${
                      { private: 'Privado', unlisted: 'Não listado', public: 'Público' }[p]
                    }</button>`
                )
                .join('')}
            </div>
          </div>
          <label class="switch">
            <input type="checkbox" id="s-ext" ${yt.keep_extension ? 'checked' : ''} />
            <span class="track"></span><span class="txt">Manter a extensão no título<small>ex.: “PXL_1234.mp4”</small></span>
          </label>
          <label class="switch">
            <input type="checkbox" id="s-kids" ${yt.made_for_kids ? 'checked' : ''} />
            <span class="track"></span><span class="txt">Conteúdo para crianças<small>exigência do YouTube</small></span>
          </label>
          <div class="field mt">
            <label for="s-cat">Categoria no YouTube</label>
            <select id="s-cat">
              ${CATEGORIAS.map(
                ([id, nome]) =>
                  `<option value="${id}" ${(yt.category_id || '22') === id ? 'selected' : ''}>${nome}</option>`
              ).join('')}
            </select>
          </div>
          <div class="field">
            <label for="s-lang">Idioma dos vídeos</label>
            <select id="s-lang">
              ${IDIOMAS.map(
                ([code, nome]) =>
                  `<option value="${code}" ${(yt.default_language || 'pt-BR') === code ? 'selected' : ''}>${nome}</option>`
              ).join('')}
            </select>
          </div>
          <div class="field">
            <label for="s-playlist">Playlist (opcional)</label>
            <input type="text" id="s-playlist" value="${h(yt.playlist_id || '')}" placeholder="PLxxxxxxxx" />
          </div>
          <div class="field">
            <label for="s-tags">Tags fixas</label>
            <input type="text" id="s-tags" value="${h((yt.tags || []).join(', '))}" placeholder="familia, viagem" />
          </div>
          ${
            S.state.setup.youtube_authorized
              ? '<button class="btn danger block mt" id="s-logout">Desconectar o canal</button>'
              : '<button class="btn primary block mt" id="s-auth">Autorizar o canal</button>'
          }
        </div>

        <div class="card">
          <div class="card-head"><h2>Ritmo e cota</h2></div>
          <div class="field">
            <label for="s-intv">Verificar a cada (min)</label>
            <input type="number" id="s-intv" min="5" value="${sch.interval_minutes || 360}" />
          </div>
          <div class="field">
            <label for="s-quota">Cota diária (unidades)</label>
            <input type="number" id="s-quota" min="1600" step="100" value="${sch.daily_quota || 10000}" />
            <div class="hint">Cada envio custa 1.600. Só aumente se o Google aprovar mais cota pra você.</div>
          </div>
          <div class="field">
            <label for="s-max">Máximo por rodada</label>
            <input type="number" id="s-max" min="0" value="${sch.max_per_run || 0}" />
            <div class="hint">0 = sem limite além da cota.</div>
          </div>
          <div class="field">
            <label for="s-att">Tentativas por vídeo</label>
            <input type="number" id="s-att" min="1" max="10" value="${sch.max_attempts || 3}" />
            <div class="hint">Depois disso o vídeo é marcado como falha e a fila segue.</div>
          </div>
        </div>

        <div class="card">
          <div class="card-head"><h2>Avançado</h2></div>
          <label class="switch">
            <input type="checkbox" id="s-auto" ${im.auto_detect !== false ? 'checked' : ''} />
            <span class="track"></span>
            <span class="txt">Procurar o Immich sozinho<small>quando o endereço salvo parar de responder</small></span>
          </label>
          <div class="field mt">
            <label for="s-timeout">Tempo limite do Immich (s)</label>
            <input type="number" id="s-timeout" min="5" max="600" value="${adv.immich_timeout || 60}" />
          </div>
          <div class="field">
            <label for="s-chunk">Bloco de envio (MB)</label>
            <input type="number" id="s-chunk" min="1" max="128" value="${adv.chunk_size_mb || 16}" />
            <div class="hint">Blocos menores retomam mais rápido em conexão instável.</div>
          </div>
          <div class="field">
            <label for="s-log">Nível de log</label>
            <select id="s-log">
              ${['DEBUG', 'INFO', 'WARNING', 'ERROR']
                .map(
                  (n) =>
                    `<option value="${n}" ${(adv.log_level || 'INFO') === n ? 'selected' : ''}>${n}</option>`
                )
                .join('')}
            </select>
          </div>
        </div>
      </div>
    </div>
    <div class="row end mt"><button class="btn primary" id="save">Salvar alterações</button></div>`);

  carregarAlbuns(sel);
  carregarPrevia();
  if (S.state.setup.youtube_authorized) {
    api.get('/api/youtube/account')
      .then((r) => ($('#canal').textContent = r.channel ? `✓ ${r.channel}` : '✓ autorizado'))
      .catch(() => ($('#canal').textContent = 'erro ao ler o canal'));
  }

  $$('#priv button').forEach((b) => {
    b.onclick = () => {
      $$('#priv button').forEach((x) => x.classList.remove('on'));
      b.classList.add('on');
    };
  });
  $$('#blocos input').forEach((i) => (i.onchange = async () => { await salvarBlocos(); carregarPrevia(); }));

  $('#s-detect').onclick = async () => {
    const btn = $('#s-detect');
    btn.disabled = true;
    btn.textContent = 'Procurando…';
    try {
      const r = await api.post('/api/immich/detect');
      if (r.found) {
        $('#s-url').value = r.url;
        toast(`Achei em ${r.url}`, 'ok');
      } else toast('Não encontrei o Immich por aqui.', 'err');
    } finally {
      btn.disabled = false;
      btn.textContent = 'Detectar automaticamente';
    }
  };

  $('#s-conn').onclick = async () => {
    try {
      const r = await api.post('/api/immich/connect', {
        url: $('#s-url').value.trim(),
        api_key: $('#s-key').value.trim(),
      });
      toast(`Conectado. ${r.videos} vídeo(s).`, 'ok');
      await refreshState();
      render();
    } catch (e) {
      toast(e.message, 'err');
    }
  };

  if ($('#s-logout')) {
    $('#s-logout').onclick = async () => {
      await api.del('/api/youtube/account');
      toast('Canal desconectado.', 'ok');
      await refreshState();
      render();
    };
  }

  if ($('#s-auth')) {
    $('#s-auth').onclick = () => {
      S.reauth = true;
      S.wizard.device = null;
      render();
    };
  }

  $('#save').onclick = async () => {
    const albuns = $$('#s-albums option:checked').map((o) => o.value);
    const patch = {
      immich: { url: $('#s-url').value.trim(), auto_detect: $('#s-auto').checked },
      youtube: {
        privacy: $('#priv button.on').dataset.v,
        category_id: $('#s-cat').value,
        default_language: $('#s-lang').value,
        playlist_id: $('#s-playlist').value.trim(),
        tags: $('#s-tags').value.split(',').map((t) => t.trim()).filter(Boolean),
        keep_extension: $('#s-ext').checked,
        made_for_kids: $('#s-kids').checked,
        footer: $('#s-footer').value,
      },
      advanced: {
        immich_timeout: parseInt($('#s-timeout').value, 10) || 60,
        chunk_size_mb: parseInt($('#s-chunk').value, 10) || 16,
        log_level: $('#s-log').value,
      },
      selection: {
        only_favorites: $('#s-fav').checked,
        include_archived: $('#s-arch').checked,
        oldest_first: $('#s-old').checked,
        album_ids: albuns,
        min_duration_seconds: parseInt($('#s-mindur').value, 10) || 0,
        min_file_size_mb: parseFloat($('#s-minmb').value) || 0,
        max_file_size_gb: parseFloat($('#s-maxgb').value) || 100,
        taken_after: $('#s-after').value,
        taken_before: $('#s-before').value,
      },
      schedule: {
        interval_minutes: parseInt($('#s-intv').value, 10) || 360,
        daily_quota: parseInt($('#s-quota').value, 10) || 10000,
        max_per_run: parseInt($('#s-max').value, 10) || 0,
        max_attempts: parseInt($('#s-att').value, 10) || 3,
      },
    };
    const chave = $('#s-key').value.trim();
    if (chave) patch.immich.api_key = chave;
    try {
      await api.put('/api/settings', patch);
      toast('Configurações salvas.', 'ok');
      await refreshState();
      carregarPrevia();
    } catch (e) {
      toast(e.message, 'err');
    }
  };
}

async function carregarAlbuns(sel) {
  const alvo = $('#s-albums');
  if (!alvo) return;
  try {
    const albuns = await api.get('/api/immich/albums');
    const escolhidos = new Set(sel.album_ids || []);
    alvo.innerHTML = albuns
      .map(
        (a) =>
          `<option value="${h(a.id)}" ${escolhidos.has(a.id) ? 'selected' : ''}>${h(a.name)} (${a.count})</option>`
      )
      .join('');
  } catch {
    alvo.innerHTML = '<option disabled>não consegui listar os álbuns</option>';
  }
}

/* ----------------------------------------------------------- tempo real */
function conectarEventos() {
  const es = new EventSource('/api/events');

  es.addEventListener('progress', (e) => {
    try {
      const status = JSON.parse(e.data);
      const mudouFase = !S.state.status || S.state.status.phase !== status.phase ||
        S.state.status.paused !== status.paused || S.state.status.blocked !== status.blocked;
      S.state.status = status;
      if (S.view !== 'painel' || !S.state.setup.onboarding_done) {
        atualizarPill();
        return;
      }
      if (mudouFase) {
        renderDash();
      } else {
        const now = $('#now');
        if (now) now.outerHTML = cardAgora();
        const stats = $('#stats');
        if (stats) stats.outerHTML = cardStats();
        atualizarPill();
      }
    } catch { /* ignora quadro inválido */ }
  });

  es.addEventListener('log', (e) => {
    try {
      const linha = JSON.parse(e.data);
      S.logs.unshift(linha);
      S.logs = S.logs.slice(0, 120);
      const log = $('#log');
      if (log) log.innerHTML = linhasLog();
      // Terminou um envio: os números do painel mudaram.
      if (linha.level === 'success') {
        refreshStats().then(() => {
          const geral = $('#geral');
          if (geral) geral.outerHTML = cardGeral();
          const cota = $('#cota');
          if (cota) cota.outerHTML = cardCota();
        });
      }
    } catch { /* ignora */ }
  });

  es.onerror = () => { /* o navegador reconecta sozinho */ };
}

function atualizarPill() {
  const pill = $('#pill');
  if (!pill || !S.state) return;
  const st = S.state.status;
  const fase = st.paused ? 'paused' : st.phase;
  const classe =
    fase === 'blocked' ? 'err' : fase === 'paused' ? 'warn' :
    ['downloading', 'uploading', 'scanning'].includes(fase) ? 'busy' : 'live';
  const rotulo = fase === 'blocked' ? BLOCKS[st.blocked] || 'Parado' : PHASES[fase] || fase;
  pill.innerHTML = `<span class="dot ${classe}"></span>${h(rotulo)}`;
}

/* ------------------------------------------------------------------ boot */
async function refreshState() {
  S.state = await api.get('/api/state');
  return S.state;
}

async function refreshStats() {
  try {
    S.stats = await api.get('/api/stats');
  } catch { /* sem Immich ainda, o painel mostra o que dá */ }
  return S.stats;
}

// Mantém "renova em 3h12min" e "próxima verificação em 5min" andando sozinhos.
function ligarContagens() {
  setInterval(() => {
    $$('[data-countdown]').forEach((el) => {
      const alvo = el.dataset.countdown;
      if (!alvo) return;
      const texto = faltam(alvo);
      el.textContent = el.classList.contains('sub') ? `renova em ${texto}` : texto;
    });
  }, 1000);
}

async function init() {
  try {
    await refreshState();
    S.logs = await api.get('/api/logs?limit=80');
    if (S.state.setup.onboarding_done) await refreshStats();
  } catch (e) {
    app.innerHTML = `<div class="wrap narrow"><div class="card note err">
      <span class="ic">⚠️</span><span>Não consegui falar com o serviço: ${h(e.message)}</span></div></div>`;
    return;
  }
  render();
  conectarEventos();
  ligarContagens();
  // Recarrega estado e números de vez em quando, caso o SSE caia sem avisar.
  setInterval(async () => {
    try {
      const antes = S.state.setup.onboarding_done;
      await refreshState();
      if (antes !== S.state.setup.onboarding_done) return render();
      atualizarPill();
      if (S.state.setup.onboarding_done) {
        await refreshStats();
        if (S.view === 'painel') {
          const geral = $('#geral');
          if (geral) geral.outerHTML = cardGeral();
        }
      }
    } catch { /* offline momentâneo */ }
  }, 30000);
}

init();
