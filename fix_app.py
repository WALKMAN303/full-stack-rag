import codecs

with codecs.open('c:\\Users\\User\\Documents\\RAG\\static\\app.js', 'r', 'utf-8') as f:
    text = f.read()

# 1. Replace getUserId logic with auth logic
text = text.replace(
"""function getUserId() {
    const el = document.getElementById('user-id-input');
    return el && el.value.trim() ? el.value.trim() : 'default_user';
}""",
"""function getToken() {
    return localStorage.getItem('rag_jwt');
}

function getAuthHeaders() {
    const token = getToken();
    if (!token) {
        showAuth();
        throw new Error('Not logged in');
    }
    return { 'Authorization': 'Bearer ' + token };
}

function showAuth() {
    document.getElementById('main-app').style.display = 'none';
    document.getElementById('auth-overlay').style.display = 'flex';
}

function hideAuth() {
    document.getElementById('main-app').style.display = 'block';
    document.getElementById('auth-overlay').style.display = 'none';
    document.getElementById('current-user-email').textContent = localStorage.getItem('rag_email') || '';
}

document.getElementById('logout-btn')?.addEventListener('click', () => {
    localStorage.removeItem('rag_jwt');
    localStorage.removeItem('rag_email');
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
                hideAuth();
                loadThreads();
                fetchTokens();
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
    } catch(e) {
        errDiv.textContent = 'Network error during auth.';
    }
});
"""
)

text = text.replace("document.getElementById('user-id-input')?.addEventListener('change', () => {", "/* deprecated change listener */")

text = text.replace("const userId = getUserId();", "")
text = text.replace("fetch(`/api/threads?user_id=${encodeURIComponent(userId)}`)", "fetch('/api/threads', { headers: getAuthHeaders() })")
text = text.replace("fetch(`/api/threads/${threadId}/messages?user_id=${encodeURIComponent(userId)}`)", "fetch(`/api/threads/${threadId}/messages`, { headers: getAuthHeaders() })")

text = text.replace("fetch(`/api/threads?user_id=${encodeURIComponent(userId)}`, {", "fetch('/api/threads', {")
text = text.replace("method: 'POST', headers: { 'Content-Type': 'application/json' },", "method: 'POST', headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },")

text = text.replace("fetch(`/api/threads/${threadId}?user_id=${encodeURIComponent(userId)}`, { method: 'DELETE' });", "fetch(`/api/threads/${threadId}`, { method: 'DELETE', headers: getAuthHeaders() });")

text = text.replace("fetch(`/api/threads/${threadId}?user_id=${encodeURIComponent(userId)}`, {", "fetch(`/api/threads/${threadId}`, {")
text = text.replace("method: 'PATCH', headers: { 'Content-Type': 'application/json' },", "method: 'PATCH', headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },")

text = text.replace("fetch('/api/tokens')", "fetch('/api/tokens', { headers: getAuthHeaders() })")

text = text.replace("fetch(`/api/history?thread_id=${activeThreadId}&user_id=${encodeURIComponent(userId)}`)", "fetch(`/api/history?thread_id=${activeThreadId}`, { headers: getAuthHeaders() })")

text = text.replace("fetch(`/api/sources?user_id=${encodeURIComponent(userId)}`)", "fetch('/api/sources', { headers: getAuthHeaders() })")

text = text.replace("fetch(`/api/sources/${encodeURIComponent(filename)}?user_id=${encodeURIComponent(userId)}`, { method: 'DELETE' });", "fetch(`/api/sources/${encodeURIComponent(filename)}`, { method: 'DELETE', headers: getAuthHeaders() });")

text = text.replace("fetch(`/api/sources?user_id=${encodeURIComponent(userId)}`, { method: 'POST', body: formData });", "fetch('/api/sources', { method: 'POST', body: formData, headers: getAuthHeaders() });")

# stream fetching
text = text.replace("const res = await fetch(url, {", "const res = await fetch(url, { headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },")
text = text.replace("headers: { 'Content-Type': 'application/json' },", "")

text = text.replace("loadThreads();", "if(getToken()) { hideAuth(); loadThreads(); } else { showAuth(); }")

with codecs.open('c:\\Users\\User\\Documents\\RAG\\static\\app.js', 'w', 'utf-8') as f:
    f.write(text)

print("Done")
