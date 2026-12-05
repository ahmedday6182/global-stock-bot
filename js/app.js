// 1. REMPLACEZ CES DEUX VALEURS PAR VOS CLÉS SUPABASE
const SUPABASE_URL = 'https://creruybomdpkdnuyuort.supabase.co';
const SUPABASE_ANON_KEY = 'sb_publishable_8vkiHMdFq4g8D0bzW__ucQ_VWJ_N5pG';

const sbHeaders = {
    'apikey': SUPABASE_ANON_KEY,
    'Authorization': `Bearer ${SUPABASE_ANON_KEY}`,
    'Content-Type': 'application/json',
    'Prefer': 'return=representation'
};

let isRunning = false;
let watchlist = [];

function appendUiLog(msg) {
    const logs = document.getElementById('logs');
    if (!logs) return;
    const hasPrefix = /^\[[^\]]+\]/.test(msg);
    const line = hasPrefix ? msg : `[${new Date().toLocaleTimeString()}] ${msg}`;
    logs.innerHTML += `<div>${line}</div>`;
    logs.scrollTop = logs.scrollHeight;
}

function isMarketOpen(exchange) {
    const now = new Date();
    const day = now.getDay();
    if (day === 0 || day === 6) return false;

    const minutes = now.getHours() * 60 + now.getMinutes();
    if (exchange === 'EURONEXT' || exchange === 'XETRA' || exchange === 'LSE') {
        return minutes >= (9 * 60) && minutes <= (17 * 60 + 30);
    }
    if (exchange === 'NASDAQ' || exchange === 'NYSE') {
        return minutes >= (15 * 60 + 30) && minutes <= (22 * 60);
    }
    return false;
}

function updateBotUI() {
    const btn = document.getElementById('toggle-bot');
    const status = document.getElementById('bot-status');
    if (!btn || !status) return;

    if (isRunning) {
        btn.innerText = 'Arrêter le Bot';
        btn.classList.remove('bg-emerald-600', 'hover:bg-emerald-500');
        btn.classList.add('bg-red-600', 'hover:bg-red-500');
        status.innerText = 'Actif — Surveillance des marchés';
        status.className = 'text-lg font-semibold mt-1 text-emerald-400';
    } else {
        btn.innerText = 'Démarrer le Bot';
        btn.classList.remove('bg-red-600', 'hover:bg-red-500');
        btn.classList.add('bg-emerald-600', 'hover:bg-emerald-500');
        status.innerText = 'En pause';
        status.className = 'text-lg font-semibold mt-1 text-amber-400';
    }
}

function renderWatchlist() {
    const tbody = document.getElementById('watchlist-body');
    if (!tbody) return;
    tbody.innerHTML = '';
    watchlist.forEach((item) => {
        const open = isMarketOpen(item.exchange);
        const currency = (item.exchange === 'NASDAQ' || item.exchange === 'NYSE') ? '$' : '€';
        const displayName = item.name ? item.name : item.ticker;
        const subTicker = item.name ? `<div class="text-xs text-slate-400">${item.ticker}</div>` : '';

        tbody.innerHTML += `
            <tr>
                <td class="py-3">
                    <div class="font-bold text-blue-400">${displayName}</div>
                    ${subTicker}
                </td>
                <td class="py-3">${item.exchange}</td>
                <td class="py-3">${item.budget} ${currency}</td>
                <td class="py-3 text-red-400">-${item.stop_loss}%</td>
                <td class="py-3">
                    <span class="px-2 py-0.5 rounded text-xs ${open ? 'bg-emerald-500/20 text-emerald-400' : 'bg-slate-800 text-slate-400'}">
                        ${open ? 'Ouvert' : 'Fermé'}
                    </span>
                </td>
                <td class="py-3 text-right">
                    <button onclick="removeStock(${item.id})" class="text-red-400 hover:text-red-300 text-xs">Supprimer</button>
                </td>
            </tr>
        `;
    });
}

function getCurrencySymbol(exchange) {
    if (exchange === 'NASDAQ' || exchange === 'NYSE') return '$';
    if (exchange === 'LSE') return '£';
    return '€';
}

function renderPositions() {
    const tbody = document.getElementById('positions-body');
    if (!tbody) return;
    tbody.innerHTML = '';

    positions.forEach((pos) => {
        const currency = getCurrencySymbol(pos.exchange);
        const displayName = pos.name ? pos.name : pos.ticker;
        const subTicker = pos.name ? `<div class="text-xs text-slate-400">${pos.ticker}</div>` : '';
        const entryPrice = Number(pos.entry_price || 0);
        const qty = Number(pos.quantity || 0);
        const stopLossPct = Number(pos.stop_loss_pct || 0);
        const stopPrice = entryPrice * (1 - stopLossPct / 100);

        tbody.innerHTML += `
            <tr>
                <td class="py-3">
                    <div class="font-bold text-blue-400">${displayName}</div>
                    ${subTicker}
                </td>
                <td class="py-3">${pos.exchange}</td>
                <td class="py-3">${qty}</td>
                <td class="py-3">${entryPrice.toFixed(2)} ${currency}</td>
                <td class="py-3 text-red-400">-${stopLossPct}% (${stopPrice.toFixed(2)} ${currency})</td>
            </tr>
        `;
    });
}

async function loadPositions() {
    try {
        const res = await fetch(`${SUPABASE_URL}/rest/v1/positions?order=id.asc`, { headers: sbHeaders });
        if (!res.ok) return;
        const data = await res.json();
        renderPositions(data);
    } catch (err) {
        appendUiLog(`Erreur lecture positions : ${err.message}`);
    }
}

async function loadBotLogs() {
    try {
        const res = await fetch(`${SUPABASE_URL}/rest/v1/bot_logs?order=id.desc&limit=20`, { headers: sbHeaders });
        if (!res.ok) return;
        const rows = await res.json();
        const logsBox = document.getElementById('logs');
        if (!logsBox) return;
        logsBox.innerHTML = '';
        rows.reverse().forEach((r) => {
            logsBox.innerHTML += `<div>${r.message}</div>`;
        });
        logsBox.scrollTop = logsBox.scrollHeight;
    } catch (err) {
        appendUiLog(`Erreur lecture logs : ${err.message}`);
    }
}

async function loadStateFromSupabase() {
    try {
        const cfgRes = await fetch(`${SUPABASE_URL}/rest/v1/bot_config?id=eq.1`, { headers: sbHeaders });
        if (!cfgRes.ok) throw new Error('Erreur lecture bot_config');
        const cfgData = await cfgRes.json();
        if (cfgData[0]) {
            isRunning = cfgData[0].is_running;
            updateBotUI();
        }

        const listRes = await fetch(`${SUPABASE_URL}/rest/v1/watchlist_items?order=id.asc`, { headers: sbHeaders });
        if (!listRes.ok) throw new Error('Erreur lecture watchlist_items');
        watchlist = await listRes.json();
        renderWatchlist();

        await loadPositions();
        await loadBotLogs();
        appendUiLog('Synchronisation Supabase réussie.');
    } catch (err) {
        appendUiLog(`Erreur : ${err.message}`);
    }
}

async function toggleBot() {
    const nextState = !isRunning;
    try {
        const res = await fetch(`${SUPABASE_URL}/rest/v1/bot_config?id=eq.1`, {
            method: 'PATCH',
            headers: sbHeaders,
            body: JSON.stringify({ is_running: nextState, updated_at: new Date().toISOString() })
        });
        if (res.ok) {
            isRunning = nextState;
            updateBotUI();
            appendUiLog(isRunning ? 'Bot démarré (sauvegardé sur Supabase).' : 'Bot arrêté (sauvegardé sur Supabase).');
        }
    } catch (err) {
        appendUiLog(`Erreur mise à jour état : ${err.message}`);
    }
}

async function addStock() {
    const ticker = document.getElementById('ticker').value.trim().toUpperCase();
    const exchange = document.getElementById('exchange').value;
    const budget = parseFloat(document.getElementById('max-alloc').value);
    const stopLoss = parseFloat(document.getElementById('stop-loss').value);

    if (!ticker || isNaN(budget) || isNaN(stopLoss)) return;

    try {
        const res = await fetch(`${SUPABASE_URL}/rest/v1/watchlist_items`, {
            method: 'POST',
            headers: sbHeaders,
            body: JSON.stringify({ ticker, exchange, budget, stop_loss: stopLoss })
        });
        const created = await res.json();
        if (res.ok && created[0]) {
            watchlist.push(created[0]);
            document.getElementById('ticker').value = '';
            renderWatchlist();
            appendUiLog(`Action ${ticker} ajoutée dans Supabase.`);
        }
    } catch (err) {
        appendUiLog(`Erreur ajout action : ${err.message}`);
    }
}

async function removeStock(id) {
    try {
        const res = await fetch(`${SUPABASE_URL}/rest/v1/watchlist_items?id=eq.${id}`, {
            method: 'DELETE',
            headers: sbHeaders
        });
        if (res.ok) {
            watchlist = watchlist.filter(item => item.id !== id);
            renderWatchlist();
            appendUiLog('Action supprimée de Supabase.');
        }
    } catch (err) {
        appendUiLog(`Erreur suppression : ${err.message}`);
    }
}

document.addEventListener('DOMContentLoaded', () => {
    setInterval(() => {
        const clock = document.getElementById('market-clock');
        if (clock) {
            clock.innerText = `Heure Paris : ${new Date().toLocaleTimeString()}`;
        }
    }, 1000);

    setInterval(() => {
        loadPositions();
        loadBotLogs();
    }, 30000);

    loadStateFromSupabase();
});
