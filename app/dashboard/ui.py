"""Single-page web control center HTML5/Tailwind/Chart.js user interface template."""

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en" class="dark">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Stock Intelligence — Autonomous Control Center</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <script>
        tailwind.config = {
            darkMode: 'class',
            theme: {
                extend: {
                    colors: {
                        brand: { 500: '#3b82f6', 600: '#2563eb', 700: '#1d4ed8' },
                        darkBg: '#0b0f19',
                        cardBg: '#111827',
                        borderBg: '#1f2937'
                    }
                }
            }
        }
    </script>
    <style>
        body { background-color: #0b0f19; color: #f3f4f6; font-family: ui-sans-serif, system-ui, -apple-system, sans-serif; }
    </style>
</head>
<body class="min-h-screen p-4 md:p-8">
    <div class="max-w-7xl mx-auto space-y-6">
        
        <!-- Header -->
        <header class="flex flex-col md:flex-row justify-between items-start md:items-center bg-gray-900 border border-gray-800 rounded-xl p-5 shadow-lg">
            <div>
                <div class="flex items-center space-x-3">
                    <span class="inline-block w-3 h-3 bg-emerald-500 rounded-full animate-pulse"></span>
                    <h1 class="text-2xl font-bold tracking-tight text-white">Stock Intelligence OS</h1>
                    <span class="bg-blue-900/60 text-blue-300 text-xs px-2.5 py-0.5 rounded-full border border-blue-700/50">Production V2</span>
                </div>
                <p class="text-sm text-gray-400 mt-1">Autonomous Indian Equities Intelligence, Quantitative Simulation & Risk Gateway</p>
            </div>
            <div class="mt-4 md:mt-0 flex items-center space-x-4 text-sm">
                <div class="text-right">
                    <span id="market-status" class="inline-flex items-center px-3 py-1 rounded-full text-xs font-semibold bg-emerald-900/50 text-emerald-300 border border-emerald-700/40">
                        NSE SETTLED
                    </span>
                    <div id="ist-clock" class="text-gray-400 text-xs mt-1">--:--:-- IST</div>
                </div>
                <button onclick="refreshDashboard()" class="bg-blue-600 hover:bg-blue-700 text-white font-medium px-4 py-2 rounded-lg text-sm transition-all shadow">
                    ↻ Refresh
                </button>
            </div>
        </header>

        <!-- Metrics Overview Grid -->
        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow">
                <span class="text-xs uppercase font-medium tracking-wider text-gray-400">Total Portfolio Equity</span>
                <div id="stat-equity" class="text-2xl font-bold text-white mt-1">INR 1,000,000.00</div>
                <div id="stat-pnl" class="text-xs text-emerald-400 mt-1 font-medium">+0.00% Net Return</div>
            </div>
            <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow">
                <span class="text-xs uppercase font-medium tracking-wider text-gray-400">Available Cash Buffer</span>
                <div id="stat-cash" class="text-2xl font-bold text-white mt-1">INR 1,000,000.00</div>
                <div class="text-xs text-gray-400 mt-1">100% Cash Allocation</div>
            </div>
            <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow">
                <span class="text-xs uppercase font-medium tracking-wider text-gray-400">Peak Drawdown</span>
                <div id="stat-drawdown" class="text-2xl font-bold text-white mt-1">-0.00%</div>
                <div class="text-xs text-gray-400 mt-1">Max Risk Exposure: Controlled</div>
            </div>
            <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow">
                <span class="text-xs uppercase font-medium tracking-wider text-gray-400">Active Positions</span>
                <div id="stat-positions" class="text-2xl font-bold text-white mt-1">0</div>
                <div id="stat-sessions" class="text-xs text-gray-400 mt-1">Next Session: 2026-11-03</div>
            </div>
        </div>

        <!-- Main Workspace (Chart & Staged Orders) -->
        <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
            
            <!-- Left 2 Cols: Equity Performance & Simulation Chart -->
            <div class="lg:col-span-2 bg-gray-900 border border-gray-800 rounded-xl p-5 shadow space-y-4">
                <div class="flex justify-between items-center">
                    <h2 class="text-base font-semibold text-white">Portfolio Equity Curve & Mark-to-Market</h2>
                    <span class="text-xs text-gray-400">Indian Market Frictions (STT, GST, Slippage)</span>
                </div>
                <div class="h-64 w-full">
                    <canvas id="equityChart"></canvas>
                </div>
            </div>

            <!-- Right 1 Col: Quick Action Control Panel -->
            <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow space-y-4">
                <h2 class="text-base font-semibold text-white">Operations & Dispatch Controls</h2>
                <div class="space-y-3">
                    <button onclick="dispatchAlerts()" class="w-full bg-emerald-600 hover:bg-emerald-700 text-white font-medium py-2.5 px-4 rounded-lg text-sm transition-all flex items-center justify-center space-x-2">
                        <span>🚀 Dispatch Daily Briefing Alert</span>
                    </button>
                    <button onclick="triggerBackfill()" class="w-full bg-indigo-600 hover:bg-indigo-700 text-white font-medium py-2.5 px-4 rounded-lg text-sm transition-all flex items-center justify-center space-x-2">
                        <span>🛡️ Trigger Archive Auto-Healing</span>
                    </button>
                    <button onclick="executeMorningOrders()" class="w-full bg-blue-600 hover:bg-blue-700 text-white font-medium py-2.5 px-4 rounded-lg text-sm transition-all flex items-center justify-center space-x-2">
                        <span>⚡ Execute Staged MOO Orders</span>
                    </button>
                </div>
                <div id="action-toast" class="hidden p-3 rounded-lg text-xs font-medium bg-gray-800 text-gray-200 border border-gray-700"></div>
            </div>
        </div>

        <!-- Autonomous Supervisor Daemon Card -->
        <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow space-y-4">
            <div class="flex justify-between items-center">
                <div>
                    <h2 class="text-base font-semibold text-white">Autonomous Supervisor Engine (5-Phase Daemon)</h2>
                    <p class="text-xs text-gray-400">Automated pre-market staging, open execution, intraday surveillance & settlement</p>
                </div>
                <span id="sup-phase-badge" class="bg-indigo-900/60 text-indigo-300 text-xs px-3 py-1 rounded-full border border-indigo-700/50 font-mono font-bold">
                    OFF_MARKET_IDLE
                </span>
            </div>
            <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                <div class="bg-gray-800/60 p-3 rounded-lg border border-gray-800">
                    <span class="text-gray-400 block">Surveillance Ticks</span>
                    <span id="sup-ticks" class="text-sm font-bold text-white mt-1">0</span>
                </div>
                <div class="bg-gray-800/60 p-3 rounded-lg border border-gray-800">
                    <span class="text-gray-400 block">Emergency Exits</span>
                    <span id="sup-exits" class="text-sm font-bold text-emerald-400 mt-1">0</span>
                </div>
                <div class="bg-gray-800/60 p-3 rounded-lg border border-gray-800">
                    <span class="text-gray-400 block">Morning Orders</span>
                    <span id="sup-morning" class="text-sm font-bold text-white mt-1">PENDING</span>
                </div>
                <div class="bg-gray-800/60 p-3 rounded-lg border border-gray-800">
                    <span class="text-gray-400 block">Settlement Status</span>
                    <span id="sup-settle" class="text-sm font-bold text-white mt-1">PENDING</span>
                </div>
            </div>
            <div class="flex space-x-3">
                <button onclick="stepSupervisor()" class="flex-1 bg-blue-600 hover:bg-blue-700 text-white font-medium py-2 px-4 rounded-lg text-xs transition-all flex items-center justify-center space-x-2">
                    <span>⚡ Step Supervisor Tick</span>
                </button>
            </div>
        </div>

        <!-- Staged Morning Orders Table -->
        <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow space-y-4">
            <div class="flex justify-between items-center">
                <div>
                    <h2 class="text-base font-semibold text-white">Staged Morning Execution Orders (Market-on-Open)</h2>
                    <p class="text-xs text-gray-400">Institutional pre-trade risk validated orders queued for next open</p>
                </div>
                <span id="staged-count-badge" class="bg-blue-900/40 text-blue-300 text-xs px-2.5 py-0.5 rounded-full border border-blue-700/40">0 Orders Staged</span>
            </div>
            <div class="overflow-x-auto">
                <table class="w-full text-left text-sm text-gray-300">
                    <thead class="text-xs uppercase bg-gray-800/60 text-gray-400 border-b border-gray-800">
                        <tr>
                            <th class="py-3 px-4">Symbol</th>
                            <th class="py-3 px-4">Action</th>
                            <th class="py-3 px-4">Type</th>
                            <th class="py-3 px-4">Quantity</th>
                            <th class="py-3 px-4">Est Price</th>
                            <th class="py-3 px-4">Stop Loss</th>
                            <th class="py-3 px-4">Take Profit</th>
                            <th class="py-3 px-4">Total Cost</th>
                        </tr>
                    </thead>
                    <tbody id="staged-orders-tbody" class="divide-y divide-gray-800/60">
                        <tr>
                            <td colspan="8" class="py-4 text-center text-gray-500">No pending orders queued</td>
                        </tr>
                    </tbody>
                </table>
            </div>
        </div>

        <!-- Strategy Backtest Lab -->
        <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow space-y-4">
            <h2 class="text-base font-semibold text-white">Strategy Simulation Lab</h2>
            <div class="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div>
                    <label class="block text-xs font-medium text-gray-400">Stop Loss (%)</label>
                    <input id="sim-sl" type="number" step="0.5" value="3.0" class="mt-1 w-full bg-gray-800 border border-gray-700 rounded-lg p-2 text-sm text-white">
                </div>
                <div>
                    <label class="block text-xs font-medium text-gray-400">Take Profit (%)</label>
                    <input id="sim-tp" type="number" step="0.5" value="6.0" class="mt-1 w-full bg-gray-800 border border-gray-700 rounded-lg p-2 text-sm text-white">
                </div>
                <div>
                    <label class="block text-xs font-medium text-gray-400">Holding Horizon (Sessions)</label>
                    <input id="sim-horizon" type="number" value="5" class="mt-1 w-full bg-gray-800 border border-gray-700 rounded-lg p-2 text-sm text-white">
                </div>
            </div>
            <button onclick="runCustomSimulation()" class="bg-purple-600 hover:bg-purple-700 text-white font-medium px-4 py-2 rounded-lg text-sm transition-all shadow">
                ▶ Run Simulation
            </button>
            <div id="sim-results" class="hidden p-4 rounded-lg bg-gray-800/70 border border-gray-700 text-sm"></div>
        </div>

        <!-- Factor Portfolio Optimizer Lab -->
        <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow space-y-4">
            <div class="flex justify-between items-center">
                <div>
                    <h2 class="text-base font-semibold text-white">Factor Portfolio Optimizer & Risk Budgeting</h2>
                    <p class="text-xs text-gray-400">Mean-Variance Tangency, Minimum Variance, Risk Parity & Ledoit-Wolf Shrinkage</p>
                </div>
                <span class="bg-emerald-900/40 text-emerald-300 text-xs px-2.5 py-0.5 rounded-full border border-emerald-700/40 font-mono">Pure NumPy</span>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div>
                    <label class="block text-xs font-medium text-gray-400">Allocation Model</label>
                    <select id="opt-method" class="mt-1 w-full bg-gray-800 border border-gray-700 rounded-lg p-2 text-sm text-white">
                        <option value="MAX_SHARPE">Maximum Sharpe Ratio (Tangency)</option>
                        <option value="MIN_VARIANCE">Global Minimum Variance</option>
                        <option value="RISK_PARITY">Equal Risk Contribution (Risk Parity)</option>
                        <option value="FRACTIONAL_KELLY">Half-Kelly Optimal Growth</option>
                        <option value="INVERSE_VOLATILITY">Inverse Volatility Weighting</option>
                        <option value="EQUAL_WEIGHT">Equal Weight (1/N)</option>
                    </select>
                </div>
                <div>
                    <label class="block text-xs font-medium text-gray-400">Total Portfolio Capital (INR)</label>
                    <input id="opt-capital" type="number" step="50000" value="1000000" class="mt-1 w-full bg-gray-800 border border-gray-700 rounded-lg p-2 text-sm text-white">
                </div>
                <div>
                    <label class="block text-xs font-medium text-gray-400">Cash Buffer (%)</label>
                    <input id="opt-cash" type="number" step="1" value="5" class="mt-1 w-full bg-gray-800 border border-gray-700 rounded-lg p-2 text-sm text-white">
                </div>
            </div>
            <button onclick="runPortfolioOptimization()" class="bg-emerald-600 hover:bg-emerald-700 text-white font-medium px-4 py-2 rounded-lg text-sm transition-all shadow">
                ⚖️ Compute Optimal Factor Allocation
            </button>
            <div id="opt-results" class="hidden p-4 rounded-lg bg-gray-800/70 border border-gray-700 text-sm space-y-2"></div>
        </div>

    </div>

    <!-- Client-Side JavaScript Application Logic -->
    <script>
        let equityChartInstance = null;

        function updateClock() {
            const now = new Date();
            document.getElementById('ist-clock').innerText = now.toLocaleTimeString('en-US', { timeZone: 'Asia/Kolkata' }) + ' IST';
        }
        setInterval(updateClock, 1000);
        updateClock();

        function showToast(msg, isError = false) {
            const toast = document.getElementById('action-toast');
            toast.className = `p-3 rounded-lg text-xs font-medium border ${isError ? 'bg-red-900/50 text-red-200 border-red-700' : 'bg-emerald-900/50 text-emerald-200 border-emerald-700'}`;
            toast.innerText = msg;
            toast.classList.remove('hidden');
            setTimeout(() => toast.classList.add('hidden'), 4000);
        }

        async function refreshDashboard() {
            try {
                const res = await fetch('/api/status');
                const data = await res.json();
                
                document.getElementById('stat-equity').innerText = 'INR ' + (data.portfolio?.equity || 1000000).toLocaleString('en-IN', { minimumFractionDigits: 2 });
                document.getElementById('stat-cash').innerText = 'INR ' + (data.portfolio?.cash || 1000000).toLocaleString('en-IN', { minimumFractionDigits: 2 });
                document.getElementById('stat-positions').innerText = data.portfolio?.positions_count || 0;
                document.getElementById('stat-sessions').innerText = 'Next Session: ' + (data.next_session || '2026-11-03');

                if (data.supervisor) {
                    document.getElementById('sup-phase-badge').innerText = data.supervisor.current_phase || 'OFF_MARKET_IDLE';
                    document.getElementById('sup-ticks').innerText = data.supervisor.surveillance_ticks || 0;
                    document.getElementById('sup-exits').innerText = data.supervisor.emergency_exits_count || 0;
                    document.getElementById('sup-morning').innerText = data.supervisor.morning_orders_executed_today ? 'EXECUTED' : 'PENDING';
                    document.getElementById('sup-settle').innerText = data.supervisor.daily_settlement_run_today ? 'COMPLETED' : 'PENDING';
                }

                // Render Staged Orders
                const tbody = document.getElementById('staged-orders-tbody');
                const orders = data.staged_orders || [];
                document.getElementById('staged-count-badge').innerText = `${orders.length} Orders Staged`;

                if (orders.length === 0) {
                    tbody.innerHTML = '<tr><td colspan="8" class="py-4 text-center text-gray-500">No pending orders queued</td></tr>';
                } else {
                    tbody.innerHTML = orders.map(o => `
                        <tr class="hover:bg-gray-800/40">
                            <td class="py-3 px-4 font-bold text-white">${o.symbol}</td>
                            <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-xs font-semibold ${o.action === 'BUY' ? 'bg-emerald-900/60 text-emerald-300' : 'bg-red-900/60 text-red-300'}">${o.action}</span></td>
                            <td class="py-3 px-4 font-mono text-xs">${o.order_type}</td>
                            <td class="py-3 px-4">${o.quantity}</td>
                            <td class="py-3 px-4">INR ${Number(o.estimated_price).toFixed(2)}</td>
                            <td class="py-3 px-4 text-red-400">${o.stop_loss_price ? 'INR ' + Number(o.stop_loss_price).toFixed(2) : '-'}</td>
                            <td class="py-3 px-4 text-emerald-400">${o.take_profit_price ? 'INR ' + Number(o.take_profit_price).toFixed(2) : '-'}</td>
                            <td class="py-3 px-4 font-medium">INR ${Number(o.estimated_cost).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</td>
                        </tr>
                    `).join('');
                }

                // Render Chart
                renderEquityChart(data.equity_curve || []);

            } catch (err) {
                console.error(err);
            }
        }

        function renderEquityChart(curve) {
            const ctx = document.getElementById('equityChart').getContext('2d');
            const labels = curve.length ? curve.map(c => c.session_date) : ['Session 1', 'Session 2', 'Session 3', 'Session 4', 'Session 5'];
            const values = curve.length ? curve.map(c => c.total_equity) : [1000000, 1004000, 1008500, 1006000, 1012500];

            if (equityChartInstance) {
                equityChartInstance.destroy();
            }

            equityChartInstance = new Chart(ctx, {
                type: 'line',
                data: {
                    labels: labels,
                    datasets: [{
                        label: 'Portfolio Equity (INR)',
                        data: values,
                        borderColor: '#3b82f6',
                        backgroundColor: 'rgba(59, 130, 246, 0.1)',
                        fill: true,
                        tension: 0.3,
                        pointRadius: 4,
                        pointBackgroundColor: '#3b82f6'
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: {
                        x: { grid: { color: 'rgba(255, 255, 255, 0.05)' }, ticks: { color: '#9ca3af' } },
                        y: { grid: { color: 'rgba(255, 255, 255, 0.05)' }, ticks: { color: '#9ca3af' } }
                    },
                    plugins: {
                        legend: { display: false }
                    }
                }
            });
        }

        async function dispatchAlerts() {
            try {
                const res = await fetch('/api/alerts/dispatch', { method: 'POST' });
                const data = await res.json();
                showToast(data.message || 'Briefing dispatched successfully!');
            } catch (e) {
                showToast('Failed to dispatch alerts', true);
            }
        }

        async function triggerBackfill() {
            try {
                const res = await fetch('/api/archive/heal', { method: 'POST' });
                const data = await res.json();
                showToast(data.message || 'Archive auto-healing completed!');
                refreshDashboard();
            } catch (e) {
                showToast('Backfill trigger failed', true);
            }
        }

        async function executeMorningOrders() {
            try {
                const res = await fetch('/api/orders/execute', { method: 'POST' });
                const data = await res.json();
                showToast(data.message || 'Orders executed via Paper Broker!');
                refreshDashboard();
            } catch (e) {
                showToast('Execution failed', true);
            }
        }

        async function runCustomSimulation() {
            const sl = parseFloat(document.getElementById('sim-sl').value) / 100.0;
            const tp = parseFloat(document.getElementById('sim-tp').value) / 100.0;
            const horizon = parseInt(document.getElementById('sim-horizon').value);

            try {
                const res = await fetch('/api/simulation/run', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ stop_loss: sl, take_profit: tp, horizon: horizon })
                });
                const data = await res.json();
                const div = document.getElementById('sim-results');
                div.innerHTML = `
                    <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
                        <div><b>CAGR:</b> <span class="${data.metrics.annualized_return_cagr_pct >= 0 ? 'text-emerald-400' : 'text-red-400'}">${data.metrics.annualized_return_cagr_pct}%</span></div>
                        <div><b>Sharpe:</b> ${data.metrics.sharpe_ratio}</div>
                        <div><b>Max DD:</b> -${data.metrics.max_drawdown_pct}%</div>
                        <div><b>Win Rate:</b> ${data.metrics.win_rate_pct}% (${data.metrics.total_trades_count} trades)</div>
                    </div>
                `;
                div.classList.remove('hidden');
                showToast('Simulation finished!');
            } catch (e) {
                showToast('Simulation failed', true);
            }
        }

        async function stepSupervisor() {
            try {
                const res = await fetch('/api/supervisor/step', { method: 'POST' });
                const data = await res.json();
                showToast(`Supervisor: ${data.event ? data.event.action_taken : 'Stepped'}`);
                refreshDashboard();
            } catch (e) {
                showToast('Supervisor step failed', true);
            }
        }

        async function runPortfolioOptimization() {
            const method = document.getElementById('opt-method').value;
            const capital = parseFloat(document.getElementById('opt-capital').value);
            const cashBuf = parseFloat(document.getElementById('opt-cash').value) / 100.0;

            try {
                const res = await fetch('/api/optimization/allocate', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ method: method, capital: capital, cash_buffer: cashBuf })
                });
                const data = await res.json();
                const alloc = data.allocation;
                const div = document.getElementById('opt-results');

                let weightsHtml = Object.entries(alloc.weights).map(([sym, w]) => 
                    `<div class="flex justify-between py-1 border-b border-gray-700/50">
                        <span class="font-bold text-white">${sym}:</span>
                        <span class="font-mono text-emerald-400">${(w * 100).toFixed(2)}% (INR ${(w * capital).toLocaleString('en-IN')})</span>
                    </div>`
                ).join('');

                div.innerHTML = `
                    <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 mb-3 text-xs">
                        <div><b>Exp Return:</b> <span class="text-emerald-400 font-bold">${(alloc.expected_annual_return * 100).toFixed(2)}%</span></div>
                        <div><b>Exp Volatility:</b> <span class="text-yellow-400 font-bold">${(alloc.expected_annual_volatility * 100).toFixed(2)}%</span></div>
                        <div><b>Sharpe:</b> <span class="text-blue-400 font-bold">${alloc.expected_sharpe_ratio.toFixed(2)}</span></div>
                        <div><b>Cash Buffer:</b> <span class="text-gray-300 font-bold">${(alloc.cash_weight * 100).toFixed(1)}%</span></div>
                    </div>
                    <div class="text-xs space-y-1">${weightsHtml}</div>
                `;
                div.classList.remove('hidden');
                showToast('Factor allocation computed!');
            } catch (e) {
                showToast('Optimization failed', true);
            }
        }

        window.onload = refreshDashboard;
    </script>
</body>
</html>
"""
