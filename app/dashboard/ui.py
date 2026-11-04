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
        
        <!-- Emergency Kill-Switch Active Banner (hidden by default) -->
        <div id="kill-switch-banner" class="hidden bg-red-950/90 border-2 border-red-600 rounded-xl p-4 shadow-2xl flex flex-col sm:flex-row justify-between items-center space-y-3 sm:space-y-0 animate-pulse">
            <div class="flex items-center space-x-3">
                <span class="text-3xl">🚨</span>
                <div>
                    <h3 class="text-sm font-bold text-red-200 uppercase tracking-wider">CRITICAL RISK HALT ENGAGED — SYSTEM TRADING FROZEN</h3>
                    <p id="kill-switch-banner-reason" class="text-xs text-red-300 mt-0.5">All automated execution frozen. All staged orders cancelled.</p>
                </div>
            </div>
            <button onclick="resetKillSwitch()" class="bg-red-800 hover:bg-red-700 text-white font-bold px-4 py-2 rounded-lg text-xs uppercase tracking-wider border border-red-500 shadow transition-all">
                🔓 Reset Emergency Lock
            </button>
        </div>

        <!-- Header -->
        <header class="flex flex-col md:flex-row justify-between items-start md:items-center bg-gray-900 border border-gray-800 rounded-xl p-5 shadow-lg">
            <div>
                <div class="flex items-center space-x-3">
                    <span id="system-heartbeat" class="inline-block w-3 h-3 bg-emerald-500 rounded-full animate-pulse"></span>
                    <h1 class="text-2xl font-bold tracking-tight text-white">Stock Intelligence OS</h1>
                    <span class="bg-blue-900/60 text-blue-300 text-xs px-2.5 py-0.5 rounded-full border border-blue-700/50 font-mono">Production V2</span>
                </div>
                <p class="text-sm text-gray-400 mt-1">Autonomous Indian Equities Quantitative Alpha, Ledoit-Wolf Optimization & Risk Gateway</p>
            </div>
            <div class="mt-4 md:mt-0 flex flex-wrap items-center gap-3 text-sm">
                <div class="text-right mr-2">
                    <span id="market-status" class="inline-flex items-center px-3 py-1 rounded-full text-xs font-semibold bg-emerald-900/50 text-emerald-300 border border-emerald-700/40">
                        NSE ACTIVE
                    </span>
                    <div id="ist-clock" class="text-gray-400 text-xs mt-1">--:--:-- IST</div>
                </div>
                <button onclick="openDoctorModal()" class="bg-indigo-600 hover:bg-indigo-700 text-white font-medium px-3.5 py-2 rounded-lg text-xs transition-all shadow flex items-center space-x-1.5">
                    <span>🩺 System Doctor</span>
                </button>
                <button onclick="openKillSwitchModal()" class="bg-red-600 hover:bg-red-700 text-white font-bold px-3.5 py-2 rounded-lg text-xs transition-all shadow flex items-center space-x-1.5 border border-red-500 hover:scale-105">
                    <span>🚨 Kill-Switch</span>
                </button>
                <button onclick="refreshDashboard()" class="bg-blue-600 hover:bg-blue-700 text-white font-medium px-3.5 py-2 rounded-lg text-xs transition-all shadow">
                    ↻ Refresh
                </button>
            </div>
        </header>

        <!-- Metrics Overview Grid (6 Cards) -->
        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow">
                <span class="text-xs uppercase font-medium tracking-wider text-gray-400">Total Portfolio Equity</span>
                <div id="stat-equity" class="text-2xl font-bold text-white mt-1">INR 1,000,000.00</div>
                <div id="stat-pnl" class="text-xs text-emerald-400 mt-1 font-medium">+0.00% Net Return</div>
            </div>
            <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow">
                <span class="text-xs uppercase font-medium tracking-wider text-gray-400">Available Cash Buffer</span>
                <div id="stat-cash" class="text-2xl font-bold text-white mt-1">INR 1,000,000.00</div>
                <div id="stat-cash-pct" class="text-xs text-gray-400 mt-1">100% Cash Allocation</div>
            </div>
            <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow">
                <div class="flex justify-between items-center">
                    <span class="text-xs uppercase font-medium tracking-wider text-gray-400">Broker Gateway</span>
                    <span id="gateway-badge" class="px-2 py-0.5 rounded text-[10px] font-bold bg-blue-900/50 text-blue-300 border border-blue-700/40">SANDBOX</span>
                </div>
                <div id="stat-broker-client" class="text-xl font-bold text-white mt-1">P570****</div>
                <div id="stat-broker-margin" class="text-xs text-gray-400 mt-1">Avail Margin: INR 1,000,000.00</div>
            </div>
            <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow">
                <div class="flex justify-between items-center">
                    <span class="text-xs uppercase font-medium tracking-wider text-gray-400">System Doctor</span>
                    <span id="doctor-badge" class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-900/50 text-emerald-300 border border-emerald-700/40">8/8 PASS</span>
                </div>
                <div id="stat-doctor-health" class="text-xl font-bold text-emerald-400 mt-1">HEALTHY</div>
                <div id="stat-sessions" class="text-xs text-gray-400 mt-1">Next Session: 2026-11-05</div>
            </div>
        </div>

        <!-- Market Regime & Alpha Factor Attribution Panel -->
        <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow space-y-4">
            <div class="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-2">
                <div>
                    <h2 class="text-base font-semibold text-white flex items-center space-x-2">
                        <span>Market Regime & Factor Attribution</span>
                        <span id="regime-badge" class="px-2.5 py-0.5 rounded-full text-xs font-mono font-bold bg-emerald-900/60 text-emerald-300 border border-emerald-700/50">
                            BULL_TRENDING
                        </span>
                    </h2>
                    <p class="text-xs text-gray-400 mt-0.5">Dynamic Bayesian multi-horizon factor weighting across orthogonal alpha signals</p>
                </div>
                <button onclick="evaluateAlphaEnsemble()" class="bg-indigo-600 hover:bg-indigo-700 text-white font-medium px-3 py-1.5 rounded-lg text-xs transition-all shadow flex items-center space-x-1">
                    <span>⚡ Re-evaluate Alpha Ensemble</span>
                </button>
            </div>
            
            <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 pt-2">
                <!-- Technical Momentum -->
                <div class="bg-gray-800/60 p-3.5 rounded-xl border border-gray-800 space-y-2">
                    <div class="flex justify-between text-xs">
                        <span class="text-gray-300 font-medium">Technical Momentum</span>
                        <span id="weight-technical" class="font-bold text-blue-400">35.0%</span>
                    </div>
                    <div class="w-full bg-gray-700/50 rounded-full h-2">
                        <div id="bar-technical" class="bg-blue-500 h-2 rounded-full transition-all duration-500" style="width: 35%"></div>
                    </div>
                    <div class="text-[11px] text-gray-400">Trend & breakout velocity</div>
                </div>

                <!-- Multi-Horizon Forecast -->
                <div class="bg-gray-800/60 p-3.5 rounded-xl border border-gray-800 space-y-2">
                    <div class="flex justify-between text-xs">
                        <span class="text-gray-300 font-medium">Multi-Horizon Forecast</span>
                        <span id="weight-forecast" class="font-bold text-purple-400">30.0%</span>
                    </div>
                    <div class="w-full bg-gray-700/50 rounded-full h-2">
                        <div id="bar-forecast" class="bg-purple-500 h-2 rounded-full transition-all duration-500" style="width: 30%"></div>
                    </div>
                    <div class="text-[11px] text-gray-400">Statistical probabilistic calibration</div>
                </div>

                <!-- Fundamental Valuation -->
                <div class="bg-gray-800/60 p-3.5 rounded-xl border border-gray-800 space-y-2">
                    <div class="flex justify-between text-xs">
                        <span class="text-gray-300 font-medium">Fundamental Valuation</span>
                        <span id="weight-valuation" class="font-bold text-emerald-400">20.0%</span>
                    </div>
                    <div class="w-full bg-gray-700/50 rounded-full h-2">
                        <div id="bar-valuation" class="bg-emerald-500 h-2 rounded-full transition-all duration-500" style="width: 20%"></div>
                    </div>
                    <div class="text-[11px] text-gray-400">DCF & intrinsic margin of safety</div>
                </div>

                <!-- Catalyst Event -->
                <div class="bg-gray-800/60 p-3.5 rounded-xl border border-gray-800 space-y-2">
                    <div class="flex justify-between text-xs">
                        <span class="text-gray-300 font-medium">Catalyst Event</span>
                        <span id="weight-catalyst" class="font-bold text-amber-400">15.0%</span>
                    </div>
                    <div class="w-full bg-gray-700/50 rounded-full h-2">
                        <div id="bar-catalyst" class="bg-amber-500 h-2 rounded-full transition-all duration-500" style="width: 15%"></div>
                    </div>
                    <div class="text-[11px] text-gray-400">Corporate & regulatory disclosures</div>
                </div>
            </div>
        </div>

        <!-- Main Workspace (Chart & Operations Controls) -->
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
                <div class="space-y-2.5">
                    <button onclick="dispatchAlerts()" class="w-full bg-emerald-600 hover:bg-emerald-700 text-white font-medium py-2 px-3 rounded-lg text-xs transition-all flex items-center justify-center space-x-2">
                        <span>🚀 Dispatch Daily Briefing Alert</span>
                    </button>
                    <button onclick="triggerBackfill()" class="w-full bg-indigo-600 hover:bg-indigo-700 text-white font-medium py-2 px-3 rounded-lg text-xs transition-all flex items-center justify-center space-x-2">
                        <span>🛡️ Trigger Archive Auto-Healing</span>
                    </button>
                    <button onclick="executeMorningOrders()" class="w-full bg-blue-600 hover:bg-blue-700 text-white font-medium py-2 px-3 rounded-lg text-xs transition-all flex items-center justify-center space-x-2">
                        <span>⚡ Execute Staged MOO Orders</span>
                    </button>
                    <button onclick="openDoctorModal()" class="w-full bg-purple-600 hover:bg-purple-700 text-white font-medium py-2 px-3 rounded-lg text-xs transition-all flex items-center justify-center space-x-2">
                        <span>🩺 Run Full System Doctor Diagnostics</span>
                    </button>
                    <button onclick="openKillSwitchModal()" class="w-full bg-red-700 hover:bg-red-800 text-white font-bold py-2 px-3 rounded-lg text-xs transition-all flex items-center justify-center space-x-2 border border-red-500">
                        <span>🚨 Panic Emergency Kill-Switch</span>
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

        <!-- Factor Portfolio Optimizer Lab -->
        <div class="bg-gray-900 border border-gray-800 rounded-xl p-5 shadow space-y-4">
            <div class="flex justify-between items-center">
                <div>
                    <h2 class="text-base font-semibold text-white">Factor Portfolio Optimizer & Risk Budgeting</h2>
                    <p class="text-xs text-gray-400">Ledoit-Wolf Covariance Shrinkage, Mean-Variance Tangency, Risk Parity & Half-Kelly</p>
                </div>
                <span class="bg-emerald-900/40 text-emerald-300 text-xs px-2.5 py-0.5 rounded-full border border-emerald-700/40 font-mono">Pure NumPy</span>
            </div>
            
            <!-- Quick Preset Buttons -->
            <div class="flex flex-wrap items-center gap-2 text-xs">
                <span class="text-gray-400 font-medium">Quick Presets:</span>
                <button onclick="setOptimizerPreset('MAX_SHARPE')" class="bg-gray-800 hover:bg-gray-700 text-gray-200 px-3 py-1 rounded-md border border-gray-700 transition-all">Max Sharpe</button>
                <button onclick="setOptimizerPreset('RISK_PARITY')" class="bg-gray-800 hover:bg-gray-700 text-gray-200 px-3 py-1 rounded-md border border-gray-700 transition-all">Risk Parity</button>
                <button onclick="setOptimizerPreset('MIN_VARIANCE')" class="bg-gray-800 hover:bg-gray-700 text-gray-200 px-3 py-1 rounded-md border border-gray-700 transition-all">Min Variance</button>
                <button onclick="setOptimizerPreset('FRACTIONAL_KELLY')" class="bg-gray-800 hover:bg-gray-700 text-gray-200 px-3 py-1 rounded-md border border-gray-700 transition-all">Fractional Kelly</button>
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
            <div id="opt-results" class="hidden p-4 rounded-lg bg-gray-800/70 border border-gray-700 text-sm space-y-3"></div>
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

    </div>

    <!-- Kill-Switch Confirmation Modal -->
    <div id="kill-modal" class="hidden fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
        <div class="bg-gray-900 border-2 border-red-600 rounded-2xl max-w-md w-full p-6 shadow-2xl space-y-4">
            <div class="flex items-center space-x-3 text-red-500">
                <span class="text-3xl">⚠️</span>
                <h3 class="text-lg font-bold text-white">Emergency Risk Kill-Switch</h3>
            </div>
            <p class="text-xs text-gray-300 leading-relaxed">
                Engaging the Emergency Kill-Switch will instantaneously halt all autonomous operations, cancel all staged market orders, and optionally liquidate open positions at market price.
            </p>
            <div class="space-y-3 text-xs">
                <div>
                    <label class="block font-medium text-gray-400 mb-1">Emergency Halt Reason</label>
                    <input id="ks-reason" type="text" value="MANUAL_PANIC_KILL_SWITCH" class="w-full bg-gray-800 border border-gray-700 rounded-lg p-2.5 text-white text-xs">
                </div>
                <div class="flex items-center space-x-2 pt-2">
                    <input id="ks-liquidate" type="checkbox" checked class="w-4 h-4 rounded text-red-600 focus:ring-red-500 bg-gray-800 border-gray-700">
                    <label for="ks-liquidate" class="text-gray-300 font-medium">Liquidate all open portfolio positions immediately</label>
                </div>
            </div>
            <div class="flex space-x-3 pt-3">
                <button onclick="closeKillSwitchModal()" class="flex-1 bg-gray-800 hover:bg-gray-700 text-gray-300 font-medium py-2.5 px-4 rounded-lg text-xs transition-all">
                    Cancel
                </button>
                <button onclick="confirmKillSwitch()" class="flex-1 bg-red-600 hover:bg-red-700 text-white font-bold py-2.5 px-4 rounded-lg text-xs transition-all shadow-lg border border-red-500">
                    🚨 EXECUTE EMERGENCY HALT
                </button>
            </div>
        </div>
    </div>

    <!-- Doctor Diagnostics Modal -->
    <div id="doctor-modal" class="hidden fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
        <div class="bg-gray-900 border border-gray-700 rounded-2xl max-w-2xl w-full p-6 shadow-2xl space-y-4 max-h-[90vh] overflow-y-auto">
            <div class="flex justify-between items-center">
                <div class="flex items-center space-x-2">
                    <span class="text-2xl">🩺</span>
                    <h3 class="text-lg font-bold text-white">System Doctor Diagnostics Scorecard</h3>
                </div>
                <button onclick="closeDoctorModal()" class="text-gray-400 hover:text-white text-lg font-bold">✕</button>
            </div>
            <div id="doctor-summary-banner" class="p-3 rounded-lg text-xs font-semibold bg-gray-800 border border-gray-700 text-gray-300">
                Checking institutional system state...
            </div>
            <div id="doctor-checks-list" class="space-y-2 text-xs divide-y divide-gray-800">
                <div class="py-2 text-gray-400">Loading diagnostic health checks...</div>
            </div>
            <div class="flex justify-end pt-3">
                <button onclick="runDoctorDiagnostics()" class="bg-blue-600 hover:bg-blue-700 text-white font-medium py-2 px-4 rounded-lg text-xs transition-all">
                    ↻ Re-run Diagnostics
                </button>
            </div>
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

        function openKillSwitchModal() {
            document.getElementById('kill-modal').classList.remove('hidden');
        }

        function closeKillSwitchModal() {
            document.getElementById('kill-modal').classList.add('hidden');
        }

        async function confirmKillSwitch() {
            const reason = document.getElementById('ks-reason').value || 'MANUAL_PANIC_KILL_SWITCH';
            const liquidate = document.getElementById('ks-liquidate').checked;

            try {
                const res = await fetch('/api/kill-switch/execute', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ reason: reason, liquidate: liquidate })
                });
                const data = await res.json();
                closeKillSwitchModal();
                showToast(`🚨 Kill-Switch Executed! Cancelled: ${data.kill_switch?.cancelled_orders_count || 0}, Liquidated: ${data.kill_switch?.liquidated_positions_count || 0}`, true);
                refreshDashboard();
            } catch (e) {
                showToast('Failed to execute kill-switch', true);
            }
        }

        async function resetKillSwitch() {
            try {
                const res = await fetch('/api/kill-switch/reset', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ reason: 'DASHBOARD_MANUAL_RESET' })
                });
                const data = await res.json();
                showToast('Emergency Lock cleared. System returning to normal operations.');
                refreshDashboard();
            } catch (e) {
                showToast('Failed to clear emergency halt', true);
            }
        }

        function openDoctorModal() {
            document.getElementById('doctor-modal').classList.remove('hidden');
            runDoctorDiagnostics();
        }

        function closeDoctorModal() {
            document.getElementById('doctor-modal').classList.add('hidden');
        }

        async function runDoctorDiagnostics() {
            const banner = document.getElementById('doctor-summary-banner');
            const list = document.getElementById('doctor-checks-list');
            banner.innerText = 'Executing 8-point institutional diagnostic audit...';
            banner.className = 'p-3 rounded-lg text-xs font-semibold bg-gray-800 border border-gray-700 text-gray-300';

            try {
                const res = await fetch('/api/doctor');
                const data = await res.json();

                if (data.is_healthy) {
                    banner.innerText = `HEALTHY: ${data.passed_count}/${data.total_checks} Checks Passed (0 Failures) - System ready for autonomous operations.`;
                    banner.className = 'p-3 rounded-lg text-xs font-semibold bg-emerald-950/80 border border-emerald-600 text-emerald-200';
                    document.getElementById('stat-doctor-health').innerText = 'HEALTHY';
                    document.getElementById('stat-doctor-health').className = 'text-xl font-bold text-emerald-400 mt-1';
                    document.getElementById('doctor-badge').innerText = `${data.passed_count}/${data.total_checks} PASS`;
                } else {
                    banner.innerText = `UNHEALTHY: ${data.failed_count} Check(s) Failed, ${data.warn_count} Warning(s) - Operational attention required.`;
                    banner.className = 'p-3 rounded-lg text-xs font-semibold bg-red-950/80 border border-red-600 text-red-200';
                    document.getElementById('stat-doctor-health').innerText = 'ATTENTION';
                    document.getElementById('stat-doctor-health').className = 'text-xl font-bold text-red-400 mt-1';
                    document.getElementById('doctor-badge').innerText = `${data.failed_count} FAIL`;
                }

                list.innerHTML = data.checks.map(c => `
                    <div class="py-2.5 flex items-start justify-between">
                        <div class="space-y-0.5">
                            <div class="font-bold text-white text-xs">${c.name}</div>
                            <div class="text-gray-400 text-[11px]">${c.message}</div>
                        </div>
                        <span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold ${
                            c.status === 'PASS' ? 'bg-emerald-900/60 text-emerald-300 border border-emerald-700/50' :
                            c.status === 'WARN' ? 'bg-amber-900/60 text-amber-300 border border-amber-700/50' :
                            'bg-red-900/60 text-red-300 border border-red-700/50'
                        }">
                            ${c.status}
                        </span>
                    </div>
                `).join('');

            } catch (e) {
                banner.innerText = 'Diagnostic check execution failed.';
                banner.className = 'p-3 rounded-lg text-xs font-semibold bg-red-950 border border-red-700 text-red-300';
            }
        }

        async function refreshGatewayStatus() {
            try {
                const res = await fetch('/api/gateway/status');
                const data = await res.json();
                const badge = document.getElementById('gateway-badge');
                if (data.is_live) {
                    badge.innerText = 'LIVE AUTHENTICATED';
                    badge.className = 'px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-900/60 text-emerald-300 border border-emerald-700/40';
                } else {
                    badge.innerText = 'SANDBOX';
                    badge.className = 'px-2 py-0.5 rounded text-[10px] font-bold bg-blue-900/50 text-blue-300 border border-blue-700/40';
                }
                document.getElementById('stat-broker-client').innerText = data.client_id || 'P570****';
                document.getElementById('stat-broker-margin').innerText = `Avail Margin: INR ${(data.available_margin || 1000000).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`;
            } catch (e) {
                console.error(e);
            }
        }

        async function evaluateAlphaEnsemble() {
            try {
                const res = await fetch('/api/ensemble/evaluate', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ symbols: ['INFY', 'RELIANCE', 'TCS'] })
                });
                const data = await res.json();
                if (data.decisions && data.decisions.length > 0) {
                    const dec = data.decisions[0];
                    const reg = dec.detected_regime || 'BULL_TRENDING';
                    document.getElementById('regime-badge').innerText = reg;
                    
                    const fw = dec.factor_weights || {};
                    const tech = Math.round((fw['TECHNICAL_MOMENTUM'] || 0.35) * 100);
                    const fore = Math.round((fw['MULTI_HORIZON_FORECAST'] || 0.30) * 100);
                    const val = Math.round((fw['FUNDAMENTAL_VALUATION'] || 0.20) * 100);
                    const cat = Math.round((fw['CATALYST_EVENT'] || 0.15) * 100);

                    document.getElementById('weight-technical').innerText = tech + '%';
                    document.getElementById('bar-technical').style.width = tech + '%';
                    document.getElementById('weight-forecast').innerText = fore + '%';
                    document.getElementById('bar-forecast').style.width = fore + '%';
                    document.getElementById('weight-valuation').innerText = val + '%';
                    document.getElementById('bar-valuation').style.width = val + '%';
                    document.getElementById('weight-catalyst').innerText = cat + '%';
                    document.getElementById('bar-catalyst').style.width = cat + '%';

                    showToast('Alpha Ensemble weights updated dynamically!');
                }
            } catch (e) {
                showToast('Ensemble evaluation failed', true);
            }
        }

        function setOptimizerPreset(preset) {
            document.getElementById('opt-method').value = preset;
            runPortfolioOptimization();
        }

        async function refreshDashboard() {
            try {
                const res = await fetch('/api/status');
                const data = await res.json();
                
                // Emergency Kill-Switch State
                const banner = document.getElementById('kill-switch-banner');
                const heartbeat = document.getElementById('system-heartbeat');
                if (data.is_emergency_halted) {
                    banner.classList.remove('hidden');
                    const reason = data.kill_switch_info?.reason || 'PROTECTIVE EMERGENCY HALT ENGAGED';
                    document.getElementById('kill-switch-banner-reason').innerText = `Halt Reason: ${reason}. Execution frozen.`;
                    heartbeat.className = 'inline-block w-3 h-3 bg-red-500 rounded-full animate-ping';
                } else {
                    banner.classList.add('hidden');
                    heartbeat.className = 'inline-block w-3 h-3 bg-emerald-500 rounded-full animate-pulse';
                }

                // Portfolio metrics
                const equity = data.portfolio?.equity || 1000000;
                const cash = data.portfolio?.cash || 1000000;
                document.getElementById('stat-equity').innerText = 'INR ' + equity.toLocaleString('en-IN', { minimumFractionDigits: 2 });
                document.getElementById('stat-cash').innerText = 'INR ' + cash.toLocaleString('en-IN', { minimumFractionDigits: 2 });
                const cashPct = Math.min(100, Math.round((cash / equity) * 100));
                document.getElementById('stat-cash-pct').innerText = `${cashPct}% Cash Allocation`;
                document.getElementById('stat-sessions').innerText = 'Next Session: ' + (data.next_session || '2026-11-05');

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

                // Refresh broker standing
                refreshGatewayStatus();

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

                const colors = ['bg-blue-500', 'bg-emerald-500', 'bg-purple-500', 'bg-amber-500', 'bg-pink-500'];
                let idx = 0;
                let weightsHtml = Object.entries(alloc.weights).map(([sym, w]) => {
                    const pct = (w * 100).toFixed(1);
                    const inr = (w * capital).toLocaleString('en-IN', { maximumFractionDigits: 0 });
                    const c = colors[idx++ % colors.length];
                    return `
                        <div class="space-y-1">
                            <div class="flex justify-between text-xs">
                                <span class="font-bold text-white">${sym}</span>
                                <span class="font-mono text-emerald-400 font-semibold">${pct}% (INR ${inr})</span>
                            </div>
                            <div class="w-full bg-gray-700/50 rounded-full h-2">
                                <div class="${c} h-2 rounded-full" style="width: ${pct}%"></div>
                            </div>
                        </div>
                    `;
                }).join('');

                div.innerHTML = `
                    <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 mb-3 text-xs bg-gray-900/60 p-3 rounded-lg border border-gray-800">
                        <div><b>Exp Return:</b> <span class="text-emerald-400 font-bold">${(alloc.expected_annual_return * 100).toFixed(2)}%</span></div>
                        <div><b>Exp Volatility:</b> <span class="text-yellow-400 font-bold">${(alloc.expected_annual_volatility * 100).toFixed(2)}%</span></div>
                        <div><b>Sharpe:</b> <span class="text-blue-400 font-bold">${alloc.expected_sharpe_ratio.toFixed(2)}</span></div>
                        <div><b>Cash Buffer:</b> <span class="text-gray-300 font-bold">${(alloc.cash_weight * 100).toFixed(1)}%</span></div>
                    </div>
                    <div class="space-y-2.5 pt-1">${weightsHtml}</div>
                `;
                div.classList.remove('hidden');
                showToast(`Factor allocation computed via ${method}!`);
            } catch (e) {
                showToast('Optimization failed', true);
            }
        }

        window.onload = refreshDashboard;
    </script>
</body>
</html>
"""
