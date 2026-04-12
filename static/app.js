/* =============================================================
   app.js — Thread-aware RAG frontend with Agent mode
   WebSocket transport layer added alongside HTTP streaming.
   ============================================================= */

// ── State ─────────────────────────────────────────────────────
let activeThreadId = null;
let activeMode = 'standard';   // 'standard' | 'agent'

// ── WebSocket transport ───────────────────────────────────────
// useWebSocket = true  → persistent WS connection (lower per-turn latency,
//                        full-duplex, one handshake for all messages).
// useWebSocket = false → HTTP streaming fetch per message (simpler, works
//                        behind proxies that block WS upgrades).
let useWebSocket = true;

// One socket per mode — reused across turns in the same session.
const _wsSockets = { standard: null, agent: null };

function _wsEndpoint(mode) {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const path = mode === 'agent' ? '/ws/chat/agent' : '/ws/chat';
    const token = getToken();
    return `${proto}://${location.host}${path}?token=${encodeURIComponent(token || '')}`;
}

/**
 * Return (or lazily open) the WebSocket for the given mode.
 * Automatically reconnects if the socket is closed/closing.
 */
function _getSocket(mode) {
    const existing = _wsSockets[mode];
    if (existing && (existing.readyState === WebSocket.OPEN || existing.readyState === WebSocket.CONNECTING)) {
        return existing;
    }
    const ws = new WebSocket(_wsEndpoint(mode));
    _wsSockets[mode] = ws;
    ws.addEventListener('close', (e) => {
        // 4001 = auth failure — don't reconnect silently, fall back to HTTP
        if (e.code === 4001) {
            console.warn('WS auth rejected — falling back to HTTP streaming');
            useWebSocket = false;
        }
        _wsSockets[mode] = null;
    });
    ws.addEventListener('error', () => { _wsSockets[mode] = null; });
    return ws;
}

/** Close both sockets on logout so the next user gets a fresh auth'd connection. */
function _closeAllSockets() {
    for (const mode of ['standard', 'agent']) {
        const s = _wsSockets[mode];
        if (s) { s.close(1000, 'logout'); _wsSockets[mode] = null; }
    }
}

// ── Helpers ───────────────────────────────────────────────────
function escapeHtml(s) {
    if (!s) return "";
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;").replace(/'/g, "&#039;").replace(/\n/g, "<br>");
}

function getToken() {
    return localStorage.getItem('rag_jwt');
}

function getAuthHeaders() {
    const token = getToken();
    if (!token) {
        showAuth();
        return {};
    }
    return { 'Authorization': 'Bearer ' + token };
}

function showAuth() {
    document.getElementById('main-app').style.display = 'none';
    document.getElementById('auth-overlay').style.display = 'flex';
}

function hideAuth() {
    document.getElementById('main-app').style.display = 'flex';
    document.getElementById('auth-overlay').style.display = 'none';
    document.getElementById('current-user-email').textContent = localStorage.getItem('rag_email') || '';
    // Show dashboard link for parent accounts
    const role = localStorage.getItem('rag_role') || 'parent';
    const dashBtn = document.getElementById('dashboard-nav-btn');
    if (dashBtn) dashBtn.style.display = role === 'parent' ? 'flex' : 'none';
}

function resetUIState() {
    // Reset all in-memory session state so every login starts completely clean
    activeThreadId = null;

    // Clear chat messages panel
    const chatMessages = document.getElementById('chat-messages');
    if (chatMessages) chatMessages.innerHTML = '';

    // Clear thread list sidebar
    const threadList = document.getElementById('thread-list');
    if (threadList) threadList.innerHTML = '';

    // Clear active thread title
    const threadTitle = document.getElementById('active-thread-title');
    if (threadTitle) threadTitle.textContent = '';

    // Clear history view
    const historyContent = document.getElementById('history-content');
    if (historyContent) historyContent.innerHTML = '';

    // Clear sources list
    const sourcesList = document.getElementById('sources-list');
    if (sourcesList) sourcesList.innerHTML = '';
}

document.getElementById('logout-btn')?.addEventListener('click', () => {
    _closeAllSockets();   // close WS connections before clearing the token
    localStorage.removeItem('rag_jwt');
    localStorage.removeItem('rag_email');
    localStorage.removeItem('rag_role');
    resetUIState();
    showAuth();
});

// Auth form logic
let isLoginMode = true;
document.getElementById('auth-switch-link')?.addEventListener('click', (e) => {
    e.preventDefault();
    isLoginMode = !isLoginMode;
    document.getElementById('auth-title').textContent = isLoginMode ? 'Login' : 'Sign Up';
    document.getElementById('auth-submit-btn').textContent = isLoginMode ? 'Login' : 'Create Account';
    document.getElementById('auth-switch-text').textContent = isLoginMode ? 'Need an account?' : 'Already have an account?';
    document.getElementById('auth-switch-link').textContent = isLoginMode ? 'Sign up' : 'Login';
    document.getElementById('auth-error').textContent = '';
});

document.getElementById('auth-submit-btn')?.addEventListener('click', async () => {
    const email = document.getElementById('auth-email').value.trim();
    const pass = document.getElementById('auth-password').value;
    const errDiv = document.getElementById('auth-error');
    if (!email || !pass) { errDiv.textContent = 'Please fill all fields.'; return; }

    try {
        const url = isLoginMode ? '/api/auth/login' : '/api/auth/signup';
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ email: email, password: pass })
        });
        const data = await res.json();

        if (res.ok) {
            if (isLoginMode) {
                localStorage.setItem('rag_jwt', data.access_token);
                localStorage.setItem('rag_email', data.user_id);
                localStorage.setItem('rag_role', data.role || 'parent');
                resetUIState();   // wipe any previous user's UI state before loading the new one
                hideAuth();
                loadThreads();
                fetchTokens();
                // Show dashboard button only for parent accounts
                if ((data.role || 'parent') === 'parent') {
                    document.getElementById('dashboard-nav-btn').style.display = 'flex';
                } else {
                    document.getElementById('dashboard-nav-btn').style.display = 'none';
                    // Hide upload for children with no upload permission
                    if (!data.can_upload) {
                        document.getElementById('sources-view') &&
                            document.querySelectorAll('.upload-section').forEach(el => el.style.display = 'none');
                    }
                }
            } else {
                errDiv.style.color = 'var(--brand-lime)';
                errDiv.textContent = 'Account created! Please login.';
                isLoginMode = true;
                setTimeout(() => document.getElementById('auth-switch-link').click(), 1500);
            }
        } else {
            errDiv.style.color = '#f87171';
            errDiv.textContent = data.detail || 'Authentication failed.';
        }
    } catch (e) {
        errDiv.textContent = 'Network error during auth.';
    }
});


// ── Navigation ────────────────────────────────────────────────
document.querySelectorAll('.nav-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        const target = btn.getAttribute('data-target');
        document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
        document.getElementById(target).classList.add('active');
        if (target === 'tokens-view') fetchTokens();
        if (target === 'history-view') fetchHistory();
        if (target === 'sources-view') fetchSources();
        if (target === 'chat-view' && activeThreadId) loadThreadMessages(activeThreadId);
    });
});

// ── Mode Toggle ───────────────────────────────────────────────
document.querySelectorAll('.mode-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        document.querySelectorAll('.mode-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        activeMode = btn.dataset.mode;
        const indicator = document.getElementById('mode-indicator');
        if (activeMode === 'agent') {
            indicator.innerHTML = '<i data-feather="cpu"></i> Agent mode — two-pass retrieval with provenance';
            indicator.className = 'mode-indicator agent-mode';
        } else {
            indicator.innerHTML = '<i data-feather="zap"></i> Standard mode';
            indicator.className = 'mode-indicator';
        }
        feather.replace({ 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
    });
});



// ── Thread management ─────────────────────────────────────────
async function loadThreads() {
    try {

        const res = await fetch('/api/threads', { headers: getAuthHeaders() });
        const data = await res.json();
        renderThreadList(data.threads);
        if (!activeThreadId && data.threads.length > 0) {
            selectThread(data.threads[0].id, data.threads[0].title);
        }
    } catch (e) { console.error("Failed to load threads", e); }
}

function renderThreadList(threadArr) {
    const list = document.getElementById('thread-list');
    list.innerHTML = '';
    threadArr.forEach(t => {
        const item = document.createElement('div');
        item.className = 'thread-item' + (t.id === activeThreadId ? ' active' : '');
        item.dataset.id = t.id;
        item.innerHTML = `
            <span class="thread-title" title="${escapeHtml(t.title)}">${escapeHtml(t.title)}</span>
            <div class="thread-actions">
                <button class="thread-action-btn rename-btn" title="Rename"><i data-feather="edit-2"></i></button>
                <button class="thread-action-btn delete delete-thread-btn" title="Delete"><i data-feather="trash-2"></i></button>
            </div>`;
        item.addEventListener('click', e => {
            if (e.target.closest('.thread-actions')) return;
            selectThread(t.id, t.title);
        });
        item.querySelector('.rename-btn').addEventListener('click', e => {
            e.stopPropagation(); renameThread(t.id, t.title);
        });
        item.querySelector('.delete-thread-btn').addEventListener('click', e => {
            e.stopPropagation(); deleteThread(t.id, t.title);
        });
        list.appendChild(item);
    });
    feather.replace({ 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
}

async function selectThread(threadId, title) {
    activeThreadId = threadId;
    document.getElementById('active-thread-title').textContent = title;
    document.querySelectorAll('.thread-item').forEach(el => {
        el.classList.toggle('active', el.dataset.id === threadId);
    });
    await loadThreadMessages(threadId);
    document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
    document.querySelector('[data-target="chat-view"]').classList.add('active');
    document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
    document.getElementById('chat-view').classList.add('active');
}

async function loadThreadMessages(threadId) {
    const container = document.getElementById('chat-messages');
    container.innerHTML = '';
    try {

        const res = await fetch(`/api/threads/${threadId}/messages`, { headers: getAuthHeaders() });
        const data = await res.json();
        if (!data.messages || data.messages.length === 0) {
            container.innerHTML = `<div class="welcome-msg">
                <strong>New conversation</strong><br>
                Ask anything based on your loaded documents.
            </div>`;
            return;
        }
        data.messages.forEach(m => {
            if (m.role === 'user') {
                appendMessage(m.content, true);
            } else {
                appendMessage(m.content, false,
                    { ...m.token_usage, elapsed_sec: m.elapsed_sec },
                    m.sources, m.mode === 'agent' ? (m.agent_trail || null) : null);
            }
        });
    } catch (e) { console.error("Failed to load messages", e); }
}

document.getElementById('new-thread-btn').addEventListener('click', async () => {
    try {

        const res = await fetch('/api/threads', {
            method: 'POST', headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
            body: JSON.stringify({})
        });
        const thread = await res.json();
        await loadThreads();
        selectThread(thread.id, thread.title);
    } catch (e) { console.error("Failed to create thread", e); }
});

async function deleteThread(threadId, title) {
    if (!confirm(`Delete "${title}"?`)) return;
    try {

        const res = await fetch(`/api/threads/${threadId}`, { method: 'DELETE', headers: getAuthHeaders() });
        if (!res.ok) { const d = await res.json(); alert(d.detail || 'Cannot delete.'); return; }
        if (activeThreadId === threadId) activeThreadId = null;
        await loadThreads();
    } catch (e) { console.error(e); }
}

async function renameThread(threadId, currentTitle) {
    const newTitle = prompt('Rename thread:', currentTitle);
    if (!newTitle || !newTitle.trim()) return;
    try {

        await fetch(`/api/threads/${threadId}`, {
            method: 'PATCH', headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
            body: JSON.stringify({ title: newTitle.trim() })
        });
        if (activeThreadId === threadId)
            document.getElementById('active-thread-title').textContent = newTitle.trim();
        await loadThreads();
    } catch (e) { console.error(e); }
}

// ── Agent Trail renderer ──────────────────────────────────────
function buildAgentTrailHTML(trail) {
    if (!trail) return '';

    const a1 = trail.agent1;
    const a2 = trail.agent2;

    // Agent 1 sources
    let a1HTML = '';
    if (a1 && a1.sources_found && a1.sources_found.length > 0) {
        a1HTML = a1.sources_found.map(s => {
            const pct = Math.round(s.score * 100);
            return `
            <div class="source-row">
                <div class="source-row-name">
                    <i data-feather="file-text"></i>
                    ${escapeHtml(s.filename)}
                    <span style="font-size:11px;color:var(--text-secondary);">(${s.chunk_count} chunk${s.chunk_count > 1 ? 's' : ''})</span>
                </div>
                <div class="source-score-bar-wrap">
                    <div class="source-score-bar">
                        <div class="source-score-fill" style="width:${pct}%"></div>
                    </div>
                    <span class="source-score-val">${s.score.toFixed(2)}</span>
                </div>
            </div>`;
        }).join('');
    } else {
        a1HTML = '<div style="color:var(--text-secondary);font-size:12px;">No sources found.</div>';
    }

    // Agent 2 provenance chunks
    let a2HTML = '';
    if (a2 && a2.provenance && a2.provenance.length > 0) {
        a2HTML = a2.provenance.map(p => `
            <div class="chunk-card">
                <div class="chunk-meta">
                    <span class="chunk-tag file"><i data-feather="file"></i> ${escapeHtml(p.source)}</span>
                    <span class="chunk-tag page">Page: ${escapeHtml(String(p.page))}</span>
                    <span class="chunk-tag chunk">Chunk #${p.chunk_index}</span>
                    <span class="chunk-tag rel">Relevance: ${p.relevance.toFixed(3)}</span>
                </div>
                <div class="chunk-preview">${escapeHtml(p.preview)}</div>
            </div>`).join('');
    } else if (a2) {
        a2HTML = '<div style="color:var(--text-secondary);font-size:12px;">No provenance data.</div>';
    }

    const a2Section = a2 ? `
        <div class="agent-section">
            <div class="agent-section-title">
                <span>Agent 2 — Detail Extractor (${a2.chunks_used} chunks read)</span>
                <span class="elapsed">${a2.elapsed_sec}s</span>
            </div>
            ${a2HTML}
        </div>` : '';

    return `
    <div class="agent-trail">
        <div class="agent-trail-header">
            <i data-feather="cpu"></i> Agent Trail
        </div>
        <div class="agent-section">
            <div class="agent-section-title">
                <span>Agent 1 — Source Locator</span>
                <span class="elapsed">${a1 ? a1.elapsed_sec : 0}s</span>
            </div>
            ${a1HTML}
        </div>
        ${a2Section}
    </div>`;
}

// ── Chat ──────────────────────────────────────────────────────
const chatInput = document.getElementById('chat-input');
const sendBtn = document.getElementById('send-btn');
const chatMessages = document.getElementById('chat-messages');

function appendMessage(text, isUser = false, tokenData = null, sources = null, agentTrail = null) {
    const welcome = chatMessages.querySelector('.welcome-msg');
    if (welcome) welcome.remove();

    const msgDiv = document.createElement('div');
    msgDiv.className = `message ${isUser ? 'user-message' : 'system-message'} message-appear`;

    let innerHtml = `<div class="message-bubble ${!isUser ? 'markdown' : ''} glass-panel">${escapeHtml(text)}</div>`;

    if (!isUser) {
        const pills = (sources && sources.length > 0)
            ? sources.map(s => `<div class="source-pill"><i data-feather="file-text"></i> ${escapeHtml(s)}</div>`).join('')
            : `<div class="source-pill" style="opacity:0.5">No sources retrieved</div>`;

        innerHtml += `<div class="sources-section">
            <span style="font-size:12px;color:var(--text-secondary);margin-right:4px;">Sources:</span>
            ${pills}</div>`;

        if (tokenData) {
            innerHtml += `<div class="message-footer">
                Tokens: ${tokenData.total_tokens} &nbsp;·&nbsp;
                ${parseFloat(tokenData.elapsed_sec || 0).toFixed(1)}s
            </div>`;
        }

        // Agent trail
        if (agentTrail) {
            innerHtml += buildAgentTrailHTML(agentTrail);
        }
    }

    msgDiv.innerHTML = innerHtml;
    chatMessages.appendChild(msgDiv);
    feather.replace({ 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
    chatMessages.scrollTop = chatMessages.scrollHeight;
}

// ── Shared event handler (used by both WS and HTTP paths) ─────
function _handleStreamEvent(data, { bubbleDiv, msgDiv, agentStatusDivRef, accTextRef, finalMetaRef }) {
    if (data.type === 'token') {
        accTextRef.value += data.text;
        bubbleDiv.innerHTML = escapeHtml(accTextRef.value) + '<span class="stream-cursor"></span>';
        chatMessages.scrollTop = chatMessages.scrollHeight;

    } else if (data.type === 'agent1_result') {
        if (agentStatusDivRef.value) {
            agentStatusDivRef.value.innerHTML = '<i data-feather="cpu"></i> Agent 2 extracting answer…';
            feather.replace({ 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
        }

    } else if (data.type === 'agent2_meta') {
        if (agentStatusDivRef.value) {
            agentStatusDivRef.value.remove();
            agentStatusDivRef.value = null;
        }

    } else if (data.type === 'metadata') {
        finalMetaRef.value = data;

    } else if (data.type === 'error') {
        bubbleDiv.innerHTML = `<span style="color:var(--brand-pink)">Error: ${escapeHtml(data.detail)}</span>`;
    }
}

function _finalizeMessage(msgDiv, bubbleDiv, agentStatusDivRef, accTextRef, finalMetaRef) {
    bubbleDiv.innerHTML = escapeHtml(accTextRef.value);
    if (agentStatusDivRef.value) { agentStatusDivRef.value.remove(); agentStatusDivRef.value = null; }

    const finalMeta = finalMetaRef.value;
    if (finalMeta) {
        const sources = finalMeta.sources || [];
        const u = finalMeta.token_usage || {};
        const elapsed = finalMeta.elapsed_sec || 0;

        const pills = sources.length > 0
            ? sources.map(s => `<div class="source-pill"><i data-feather="file-text"></i> ${escapeHtml(s)}</div>`).join('')
            : `<div class="source-pill" style="opacity:0.5">No sources retrieved</div>`;

        msgDiv.insertAdjacentHTML('beforeend', `
            <div class="sources-section">
                <span style="font-size:12px;color:var(--text-secondary);margin-right:4px;">Sources:</span>
                ${pills}
            </div>
            <div class="message-footer">
                Tokens: ${u.total_tokens || 0} &nbsp;·&nbsp; ${parseFloat(elapsed).toFixed(1)}s
            </div>
        `);

        if (finalMeta.agent_trail && activeMode === 'agent') {
            msgDiv.insertAdjacentHTML('beforeend', buildAgentTrailHTML(finalMeta.agent_trail));
        }

        feather.replace({ 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
    }
}

// ── handleSend — routes to WS or HTTP streaming ───────────────
async function handleSend() {
    const text = chatInput.value.trim();
    if (!text || !activeThreadId) return;

    sendBtn.disabled = true;
    chatInput.disabled = true;
    appendMessage(text, true);
    chatInput.value = '';

    // Create the assistant bubble immediately (empty, with cursor)
    const welcome = chatMessages.querySelector('.welcome-msg');
    if (welcome) welcome.remove();

    const msgDiv = document.createElement('div');
    msgDiv.className = 'message system-message message-appear';

    const bubbleDiv = document.createElement('div');
    bubbleDiv.className = 'message-bubble markdown glass-panel';
    bubbleDiv.innerHTML = '<span class="stream-cursor"></span>';
    msgDiv.appendChild(bubbleDiv);
    chatMessages.appendChild(msgDiv);
    chatMessages.scrollTop = chatMessages.scrollHeight;

    // In agent mode: show thinking hint before tokens arrive
    const agentStatusDivRef = { value: null };
    if (activeMode === 'agent') {
        const d = document.createElement('div');
        d.className = 'agent-status-hint';
        d.innerHTML = '<i data-feather="cpu"></i> Agent 1 identifying sources…';
        msgDiv.appendChild(d);
        agentStatusDivRef.value = d;
        feather.replace({ 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
    }

    const accTextRef = { value: '' };
    const finalMetaRef = { value: null };
    const ctx = { bubbleDiv, msgDiv, agentStatusDivRef, accTextRef, finalMetaRef };

    try {
        if (useWebSocket) {
            // ── WebSocket path ──────────────────────────────────────────────
            // Advantages over HTTP streaming:
            //   • Persistent connection — no TCP/TLS handshake per turn.
            //   • Full-duplex — server can push; client can send anytime.
            //   • Auth done once at connection open (query-param token).
            await new Promise((resolve, reject) => {
                const ws = _getSocket(activeMode);

                const onOpen = () => {
                    ws.send(JSON.stringify({ question: text, thread_id: activeThreadId }));
                };

                // Buffer messages that arrive before we attach the handler
                const onMessage = (e) => {
                    let data;
                    try { data = JSON.parse(e.data); } catch { return; }

                    _handleStreamEvent(data, ctx);

                    // metadata = final frame for this turn — detach listener
                    if (data.type === 'metadata' || data.type === 'error') {
                        ws.removeEventListener('message', onMessage);
                        ws.removeEventListener('error', onError);
                        resolve();
                    }
                };

                const onError = () => {
                    ws.removeEventListener('message', onMessage);
                    // Fall back to HTTP streaming for this turn
                    useWebSocket = false;
                    reject(new Error('websocket_error'));
                };

                if (ws.readyState === WebSocket.CONNECTING) {
                    ws.addEventListener('open', onOpen, { once: true });
                } else if (ws.readyState === WebSocket.OPEN) {
                    onOpen();
                } else {
                    // Socket closed unexpectedly — recreate next call
                    _wsSockets[activeMode] = null;
                    reject(new Error('websocket_closed'));
                }

                ws.addEventListener('message', onMessage);
                ws.addEventListener('error', onError, { once: true });
            });

        } else {
            // ── HTTP streaming path (fallback / default when useWebSocket=false) ─
            // Simple one-request-per-message fetch with ReadableStream.
            const endpoint = activeMode === 'agent'
                ? '/api/chat/agent/stream'
                : '/api/chat/stream';

            const res = await fetch(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
                body: JSON.stringify({ question: text, thread_id: activeThreadId }),
            });

            if (!res.ok) {
                const err = await res.json().catch(() => ({}));
                bubbleDiv.textContent = `Error: ${err.detail || 'Request failed.'}`;
                return;
            }

            const reader = res.body.getReader();
            const decoder = new TextDecoder();
            let buffer = '';

            while (true) {
                const { done, value } = await reader.read();
                if (done) break;

                buffer += decoder.decode(value, { stream: true });
                const lines = buffer.split('\n');
                buffer = lines.pop();

                for (const line of lines) {
                    if (!line.trim()) continue;
                    let data;
                    try { data = JSON.parse(line); } catch { continue; }
                    _handleStreamEvent(data, ctx);
                }
            }
        }

        _finalizeMessage(msgDiv, bubbleDiv, agentStatusDivRef, accTextRef, finalMetaRef);

    } catch (e) {
        if (e.message === 'websocket_error' || e.message === 'websocket_closed') {
            // WS failed — retry this turn over HTTP
            useWebSocket = false;
            sendBtn.disabled = false;
            chatInput.disabled = false;
            chatInput.value = text;
            msgDiv.remove();
            handleSend();
            return;
        }
        bubbleDiv.innerHTML = '<span style="color:var(--brand-pink)">Network error. Is the backend running?</span>';
    } finally {
        sendBtn.disabled = false;
        chatInput.disabled = false;
        chatInput.focus();
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }
}




sendBtn.addEventListener('click', handleSend);
chatInput.addEventListener('keypress', e => { if (e.key === 'Enter') handleSend(); });

// ── Tokens ────────────────────────────────────────────────────
async function fetchTokens() {
    try {
        const res = await fetch('/api/tokens', { headers: getAuthHeaders() });
        const data = await res.json();
        if (res.ok && data.total_tokens !== undefined) {
            document.getElementById('stat-queries').textContent = data.query_count ?? 0;
            document.getElementById('stat-prompt').textContent = (data.total_prompt ?? 0).toLocaleString();
            document.getElementById('stat-completion').textContent = (data.total_completion ?? 0).toLocaleString();
            document.getElementById('stat-total').textContent = (data.total_tokens ?? 0).toLocaleString();
        }
    } catch (e) { console.error("Failed to load tokens", e); }
}

// ── Memory ────────────────────────────────────────────────────
async function fetchHistory() {
    const contentDiv = document.getElementById('history-content');
    if (!activeThreadId) {
        contentDiv.innerHTML = '<div class="empty-state">Select a thread first.</div>';
        return;
    }
    try {

        const res = await fetch(`/api/history?thread_id=${activeThreadId}`, { headers: getAuthHeaders() });
        const data = await res.json();
        if (res.ok && data.history && data.history.length > 0) {
            contentDiv.innerHTML = [...data.history].reverse().map(t => `
                <div class="history-turn message-appear">
                    <div class="turn-q"><i data-feather="user"></i> ${escapeHtml(t.question)}</div>
                    <div class="turn-a">${escapeHtml(t.answer)}</div>
                </div>`).join('');
            feather.replace({ 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
        } else {
            contentDiv.innerHTML = '<div class="empty-state">No memory in this thread yet.</div>';
        }
    } catch (e) {
        contentDiv.innerHTML = '<div class="empty-state" style="color:#f87171;">Failed to load memory.</div>';
    }
}

// ── Sources ───────────────────────────────────────────────────
async function fetchSources() {
    const listDiv = document.getElementById('sources-list');
    listDiv.innerHTML = '<div class="loading-text">Loading...</div>';
    try {

        const res = await fetch('/api/sources', { headers: getAuthHeaders() });
        const data = await res.json();
        if (res.ok && data.sources) {
            if (data.sources.length === 0) {
                listDiv.innerHTML = '<div class="empty-state">No sources found.</div>';
                return;
            }
            listDiv.innerHTML = data.sources.map(f => `
                <div class="source-item message-appear">
                    <div class="source-name"><i data-feather="file-text"></i> ${escapeHtml(f)}</div>
                    <button class="delete-btn" onclick="deleteSource('${escapeHtml(f)}')">
                        <i data-feather="trash-2"></i> Delete
                    </button>
                </div>`).join('');
            feather.replace({ 'stroke-width': 1.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' });
        }
    } catch (e) {
        listDiv.innerHTML = '<div class="empty-state" style="color:#f87171;">Error connecting.</div>';
    }
}

async function deleteSource(filename) {
    if (!confirm(`Delete "${filename}"?`)) return;
    try {

        const res = await fetch(`/api/sources/${encodeURIComponent(filename)}`, { method: 'DELETE', headers: getAuthHeaders() });
        const data = await res.json();
        res.ok ? fetchSources() : alert(data.detail || 'Failed to delete.');
    } catch (e) { alert('Network error.'); }
}

document.getElementById('upload-btn')?.addEventListener('click', async () => {
    const fileInput = document.getElementById('source-upload');
    const statusDiv = document.getElementById('upload-status');
    const file = fileInput.files[0];
    if (!file) {
        statusDiv.innerHTML = '<span style="color:var(--brand-pink)">Select a file first.</span>';
        return;
    }
    if (file.size > 10 * 1024 * 1024) {
        statusDiv.innerHTML = '<span style="color:var(--brand-pink)">File too large (max 10MB).</span>';
        return;
    }
    statusDiv.innerHTML = '<span style="color:var(--brand-lime)">Uploading...</span>';
    const formData = new FormData();
    formData.append('file', file);
    try {

        const res = await fetch('/api/sources', { method: 'POST', body: formData, headers: getAuthHeaders() });
        const data = await res.json();
        if (res.ok) {
            statusDiv.innerHTML = `<span style="color:var(--brand-lime)">Uploaded ${escapeHtml(data.filename)}!</span>`;
            fileInput.value = '';
            // Navigate to sources view so the updated list is immediately visible
            document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
            const sourcesNavBtn = document.querySelector('[data-target="sources-view"]');
            if (sourcesNavBtn) sourcesNavBtn.classList.add('active');
            document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
            document.getElementById('sources-view').classList.add('active');
            fetchSources();
        } else {
            statusDiv.innerHTML = `<span style="color:var(--brand-pink)">Error: ${escapeHtml(data.detail || 'Upload failed')}</span>`;
        }
    } catch (e) {
        statusDiv.innerHTML = '<span style="color:var(--brand-pink)">Network error.</span>';
    }
});

// ── Init ──────────────────────────────────────────────────────
if (getToken()) { hideAuth(); loadThreads(); } else { showAuth(); }