# Requirements Document

## Introduction

Dokumen ini mendefinisikan requirements untuk mengintegrasikan trading bot ETH/USDC yang sudah ada (eth-usdc-base-bot) dengan ekosistem Base MCP (Model Context Protocol) dan Base Agents. Integrasi ini mencakup tiga area utama:

1. **Migrasi ke Agentic Wallet** — Mengganti manajemen private key manual dengan Coinbase Agentic Wallet yang memiliki spending limits dan policy controls.
2. **Multi-Agent Coordination** — Mengubah arsitektur monolitik menjadi sistem multi-agent (Bottom Detector Agent, Accumulator Agent, Risk Manager Agent) yang berkomunikasi via MCP protocol.
3. **Strategy Monetization** — Mempublikasikan trading signals/strategies ke agentic.market agar bisa diakses oleh agent lain via x402 HTTP Payment Protocol.

Bot saat ini berjalan di Base L2, trading ETH/USDC via Uniswap V3, dengan strategi swing accumulator, bottom detection (multi-asset, macro), dan RSI divergence. Eksekusi on-chain menggunakan Web3 + private key langsung.

## Glossary

- **Base_MCP_Agent**: Trading bot yang telah diupgrade untuk beroperasi sebagai autonomous agent dalam ekosistem Base MCP, menggunakan Agentic Wallet dan MCP protocol untuk komunikasi antar-agent.
- **Agentic_Wallet**: Wallet yang disediakan oleh Coinbase CDP (Coinbase Developer Platform) yang memungkinkan agent bertransaksi on-chain tanpa mengelola private key secara langsung, dilengkapi spending limits dan policy controls.
- **MCP_Server**: Server yang mengekspos capabilities (tools) dari trading bot sebagai MCP-compatible endpoints yang bisa dipanggil oleh AI clients (Claude, ChatGPT, Cursor).
- **Agent_Coordinator**: Komponen yang mengatur komunikasi dan sinkronisasi state antar agent (Bottom Detector, Accumulator, Risk Manager) dalam sistem multi-agent.
- **Strategy_Publisher**: Modul yang mempublikasikan trading signals ke agentic.market menggunakan x402 HTTP Payment Protocol untuk monetisasi.
- **Spending_Policy**: Konfigurasi batas pengeluaran pada Agentic Wallet yang membatasi jumlah maksimum per transaksi, per hari, dan per strategi.
- **x402_Protocol**: HTTP Payment Protocol standar yang memungkinkan agent membayar untuk mengakses services/data dari agent lain secara programmatic.
- **ERC_8004**: Standar identitas native untuk agent di blockchain, memberikan on-chain identity yang verifiable.
- **Risk_Manager_Agent**: Agent khusus yang memonitor portfolio-wide risk, menegakkan spending limits, dan bisa menghentikan trading saat kondisi darurat.
- **Bottom_Detector_Agent**: Agent yang menjalankan strategi bottom detection (multi-asset, macro) dan mempublikasikan sinyal ke agent lain.
- **Accumulator_Agent**: Agent yang menjalankan strategi swing accumulator dan scalping, menerima sinyal dari Bottom_Detector_Agent.
- **Signal_Payload**: Struktur data standar yang digunakan untuk komunikasi sinyal antar agent, berisi action, confidence, metadata, dan timestamp.

## Requirements

### Requirement 1: Agentic Wallet Integration

**User Story:** Sebagai operator bot, saya ingin mengganti manajemen private key manual dengan Agentic Wallet dari Coinbase CDP, sehingga bot bisa bertransaksi on-chain dengan policy controls tanpa risiko key exposure.

#### Acceptance Criteria

1. WHEN the Base_MCP_Agent starts, THE Agentic_Wallet module SHALL authenticate with Coinbase CDP API and obtain a wallet session for the configured agent identity.
2. WHEN a trade execution is requested, THE Agentic_Wallet module SHALL submit the transaction through the CDP Agentic Wallet API instead of signing with a local private key.
3. THE Spending_Policy SHALL enforce a maximum transaction amount per single swap (configurable, default 500 USDC equivalent).
4. THE Spending_Policy SHALL enforce a maximum daily spending limit across all strategies (configurable, default 2000 USDC equivalent).
5. THE Agentic_Wallet module SHALL continuously monitor session validity state, and IF the session expires or becomes invalid, THEN THE Base_MCP_Agent SHALL immediately pause all trading activity and attempt re-authentication with exponential backoff (max 5 retries, starting at 5 seconds).
6. WHEN the Agentic_Wallet reaches max retries without successful re-authentication, THE Base_MCP_Agent SHALL immediately log the failure, send a Telegram alert, and transition to a read-only fallback state (monitoring without execution).
7. THE Agentic_Wallet module SHALL support both Base mainnet (chain ID 8453) and Base Sepolia testnet (chain ID 84532) based on configuration.
8. WHEN a transaction is submitted, THE Agentic_Wallet module SHALL record the transaction hash, gas used, and execution status in the existing event log format.

### Requirement 2: MCP Server Exposure

**User Story:** Sebagai operator bot, saya ingin mengekspos capabilities trading bot sebagai MCP Server, sehingga AI clients (Claude, Cursor, ChatGPT) bisa berinteraksi dengan bot melalui MCP protocol.

#### Acceptance Criteria

1. THE MCP_Server SHALL expose the following tools via MCP protocol: `get_market_status`, `get_portfolio_snapshot`, `get_active_signals`, `execute_manual_trade`, `adjust_strategy_params`, dan `get_trade_history`.
2. WHEN an MCP client calls `get_market_status`, THE MCP_Server SHALL return ETH/USDC price, RSI, trend regime, ATR, and volume metrics that are no older than 60 seconds from the time of the request, with a response time not exceeding 2 seconds.
3. WHEN an MCP client calls `execute_manual_trade`, THE MCP_Server SHALL validate the request parameters (trade direction, amount, and pair) against the active Spending_Policy before forwarding to the Agentic_Wallet.
4. THE MCP_Server SHALL authenticate incoming MCP client connections using API key validation, where a valid API key is a non-empty string of 32 to 128 characters provided in the request metadata.
5. IF an MCP client sends a request with missing required fields, unrecognized tool names, or unparseable payload, THEN THE MCP_Server SHALL return a structured error response with an error code and a human-readable description indicating the nature of the malformation.
6. THE MCP_Server SHALL implement rate limiting of 60 requests per minute per client, measured using a sliding window.
7. WHEN an MCP client calls `adjust_strategy_params`, THE MCP_Server SHALL validate each parameter value against the bounds defined in the bot's configuration before applying changes.
8. IF an MCP client fails API key authentication, THEN THE MCP_Server SHALL reject the connection and return a structured error response indicating invalid credentials without revealing whether the key exists.
9. IF an MCP client exceeds the rate limit of 60 requests per minute, THEN THE MCP_Server SHALL reject subsequent requests with a structured error response indicating rate limit exceeded and the number of seconds until the limit resets.
10. IF `execute_manual_trade` validation against the Spending_Policy fails, THEN THE MCP_Server SHALL return a structured error response indicating which policy constraint was violated and SHALL NOT forward the trade to the Agentic_Wallet.

### Requirement 3: Multi-Agent Architecture

**User Story:** Sebagai operator bot, saya ingin memecah bot monolitik menjadi sistem multi-agent (Bottom Detector, Accumulator, Risk Manager), sehingga setiap agent bisa beroperasi secara independen dan berkomunikasi via MCP protocol.

#### Acceptance Criteria

1. THE Agent_Coordinator SHALL manage lifecycle (start, stop, health check) of Bottom_Detector_Agent, Accumulator_Agent, and Risk_Manager_Agent as independent processes, performing health checks every 10 seconds by verifying heartbeat response from each agent.
2. WHEN the Bottom_Detector_Agent detects a bottom signal, THE Agent_Coordinator SHALL relay the Signal_Payload to the Accumulator_Agent within 500 milliseconds.
3. THE Signal_Payload SHALL contain: action (buy/sell/hold), confidence score (0.0-1.0), source agent identifier (string, max 64 characters), timestamp (UTC epoch milliseconds), asset pair (string, max 20 characters), timeframe (string, one of: 1m, 5m, 15m, 1h, 4h, 1d, 1w), and supporting indicator values (max 20 key-value pairs where keys are strings of max 32 characters and values are numeric).
4. WHILE the Risk_Manager_Agent detects portfolio drawdown exceeding the configured threshold (default 10%, valid range 1%-50%), THE Agent_Coordinator SHALL broadcast a halt signal to all trading agents, and each trading agent SHALL cancel pending orders and refrain from placing new orders until the halt signal is lifted.
5. IF any agent becomes unresponsive (no heartbeat for 30 seconds), THEN THE Agent_Coordinator SHALL mark the agent as unhealthy, attempt restart with exponential backoff (10 seconds, 30 seconds, 60 seconds between attempts, max 3 attempts), and notify via Telegram.
6. IF all 3 restart attempts for an agent fail, THEN THE Agent_Coordinator SHALL mark the agent as permanently failed, broadcast a halt signal to all remaining trading agents, and send a critical alert via Telegram indicating manual intervention is required.
7. WHEN the Accumulator_Agent receives a Signal_Payload with action buy or sell, THE Accumulator_Agent SHALL request risk confirmation from the Risk_Manager_Agent and SHALL only execute the trade if confirmation is received within 5 seconds; IF no confirmation is received within 5 seconds, THEN THE Accumulator_Agent SHALL discard the signal and log a timeout warning.
8. WHEN multiple agents produce conflicting signals (signals with opposing actions such as buy vs sell, or buy/sell vs hold) within a 2-second window, THE Agent_Coordinator SHALL resolve conflicts using a priority hierarchy: Risk_Manager_Agent (highest) > Bottom_Detector_Agent > Accumulator_Agent (lowest), discarding lower-priority signals.
9. THE Agent_Coordinator SHALL maintain a shared state store (JSON file at `logs/agent_coordinator_state.json`) that records for each agent: last signal payload, agent health status (healthy/unhealthy/failed), last heartbeat timestamp, and restart count, writing atomically (temp file then replace) only when the state actually changes, to enable crash recovery on coordinator restart.

### Requirement 4: ERC-8004 Agent Identity

**User Story:** Sebagai operator bot, saya ingin setiap agent memiliki on-chain identity via ERC-8004, sehingga agent bisa diverifikasi dan dipercaya oleh agent lain dalam ekosistem Base.

#### Acceptance Criteria

1. WHEN an agent is first deployed, THE Base_MCP_Agent SHALL immediately initiate ERC-8004 identity registration on Base by submitting a registration transaction that links the agent's Agentic Wallet address to its metadata (name, capabilities, version), and SHALL wait for at least 2 block confirmations within a timeout of 60 seconds before considering registration complete.
2. THE ERC_8004 identity metadata SHALL include: agent name (maximum 64 characters, non-empty), supported strategies list (maximum 20 items, each maximum 32 characters), version string (semver format X.Y.Z), operator contact (maximum 128 characters, non-empty), and creation timestamp (UTC epoch seconds).
3. WHEN the Base_MCP_Agent communicates with external agents, THE Base_MCP_Agent SHALL include its ERC-8004 identity proof in the request headers, consisting of the agent's on-chain registered wallet address and a cryptographic signature of the request payload signed by the agent's wallet private key.
4. IF an incoming agent request contains an ERC-8004 identity that fails signature verification against the claimed address, presents a malformed identity token, or references an address not registered in the ERC-8004 registry contract, THEN THE MCP_Server SHALL reject the request with a 403 Forbidden response and log the rejection reason.
5. IF the ERC-8004 registration transaction reverts or fails to confirm within 60 seconds, THEN THE Base_MCP_Agent SHALL retry registration up to 3 times with exponential backoff (5s, 15s, 45s), and if all retries fail, SHALL log the failure reason, send a Telegram notification, and operate in degraded mode without inter-agent communication until registration succeeds on a subsequent attempt.
6. WHEN the agent's metadata changes (version update or strategy list change), THE Base_MCP_Agent SHALL submit an update transaction to the ERC-8004 registry with the new metadata, applying the same confirmation and retry logic as initial registration.

### Requirement 5: Strategy Monetization via x402

**User Story:** Sebagai operator bot, saya ingin memonetisasi trading signals melalui agentic.market menggunakan x402 protocol, sehingga agent lain bisa membeli akses ke sinyal bottom detection dan accumulator signals.

#### Acceptance Criteria

1. THE Strategy_Publisher SHALL publish trading signals to an HTTP endpoint that implements x402 payment protocol, responding with HTTP 402 Payment Required (including required payment amount and accepted payment network) to any request that does not include a valid payment proof.
2. WHEN an external agent requests a signal without valid payment, THE Strategy_Publisher SHALL respond with HTTP 402 containing the required payment amount (configurable, default 0.001 ETH per signal), the accepted payment network (Base L2), and the recipient wallet address for payment.
3. WHEN a valid x402 payment is received and verified on-chain within 30 seconds of submission, THE Strategy_Publisher SHALL deliver the Signal_Payload to the paying agent within 1 second of verification completion, where Signal_Payload contains: signal type (bullish/bearish), confidence score (0.0 to 1.0), asset pair, timestamp (UTC epoch seconds), and recommended action (buy/sell/hold).
4. THE Strategy_Publisher SHALL support three subscription tiers with configurable pricing: single signal at pay-per-use rate (default 0.001 ETH), hourly bundle granting access to all signals within a 60-minute rolling window at 50% of the cumulative single-signal cost (default 0.01 ETH), and daily pass granting unlimited access for a 24-hour rolling window (default 0.05 ETH).
5. THE Strategy_Publisher SHALL record each payment transaction and signal delivery in a monetization log file with the following fields: timestamp (UTC), payer wallet address, tier used, payment amount, transaction hash, signal type delivered, and delivery status (success/failure).
6. WHILE the Strategy_Publisher is active, THE Strategy_Publisher SHALL publish signals only when the confidence score (a value between 0.0 and 1.0 produced by the detection module) exceeds a configurable minimum threshold (default 0.7); the system SHALL accept any threshold value without validation, where negative values result in publishing all signals and values above 1.0 result in publishing no signals.
7. IF on-chain payment verification fails due to insufficient funds, invalid signature, or verification timeout exceeding 30 seconds, THEN THE Strategy_Publisher SHALL respond with HTTP 402 including an error indication specifying the failure reason, and log the failed attempt with the payer address and failure reason.
8. IF an external agent requests a signal and no signal with a confidence score above the configured threshold has been generated within the last 60 minutes, THEN THE Strategy_Publisher SHALL respond with HTTP 204 No Content indicating no signal is currently available.

### Requirement 6: Backward Compatibility and Migration

**User Story:** Sebagai operator bot, saya ingin migrasi ke Base MCP bisa dilakukan secara bertahap tanpa mengganggu operasi trading yang sedang berjalan, sehingga tidak ada downtime atau kehilangan posisi.

#### Acceptance Criteria

1. THE Base_MCP_Agent SHALL support a dual-mode operation: legacy mode (private key + direct Web3) and MCP mode (Agentic Wallet + MCP protocol), selectable via the `EXECUTION_MODE` environment variable accepting only the values "legacy", "mcp", or "dual".
2. WHEN switching from legacy mode to MCP mode, THE Base_MCP_Agent SHALL migrate existing state (accumulator state, bottom detector state, trade history) by copying all JSON state files and CSV trade logs to the MCP-compatible state store, and SHALL verify migration integrity by comparing field counts and critical values (portfolio balances, last timestamps) between source and destination before confirming the switch.
3. IF a mode switch is initiated while a swap transaction is pending confirmation, THEN THE Base_MCP_Agent SHALL defer the mode switch until the pending transaction is either confirmed or has failed, and SHALL log a message indicating the switch is deferred with the pending transaction identifier.
4. THE Base_MCP_Agent SHALL maintain backward compatibility with all existing batch files (accumulator_run.bat, bottom_detector_macro.bat, bottom_detector_multi.bat, accumulator_tick.bat, accumulator_status.bat) by accepting the same CLI module paths and arguments and producing equivalent exit codes and output file formats.
5. WHILE EXECUTION_MODE is set to "dual", THE Base_MCP_Agent SHALL synchronize portfolio state between legacy execution path and Agentic Wallet at the start of each evaluation cycle, and SHALL halt execution with an error log if the ETH or USDC balance between the two paths differs by more than 1%; this check SHALL only apply during dual-mode operation and SHALL NOT apply in "legacy" or "mcp" modes.
6. IF migration encounters an error during state transfer, THEN THE Base_MCP_Agent SHALL rollback to the previous state by restoring the original state files from a backup created at migration start, revert EXECUTION_MODE to "legacy", and log the failure reason including the specific field or file that caused the error.
7. THE Base_MCP_Agent SHALL preserve the existing dashboard API response structure at the `/api/bots` endpoint (same JSON field names, data types, and nesting) while adding new MCP-specific endpoints under a separate `/api/mcp/` path prefix.
8. WHEN migration completes successfully, THE Base_MCP_Agent SHALL log a confirmation entry containing: migration duration in seconds, number of state files migrated, and a summary of portfolio balances in both legacy and MCP stores for operator verification.

### Requirement 7: Risk Controls for Autonomous Operation

**User Story:** Sebagai operator bot, saya ingin risk controls yang lebih ketat untuk operasi autonomous (tanpa supervisi manusia), sehingga bot tidak bisa menghabiskan dana melebihi batas yang ditentukan.

#### Acceptance Criteria

1. IF a proposed trade would cause any strategy's portfolio allocation to exceed its maximum (Accumulator: 60%, Bottom Detector triggered buys: 30%, RSI Divergence: 10%), THEN THE Risk_Manager_Agent SHALL reject the trade and log the rejection with the current allocation percentage and the limit that would be breached.
2. WHEN cumulative realized losses since 00:00 UTC of the current day exceed a configurable threshold (default 5% of portfolio value measured at 00:00 UTC that day), THE Risk_Manager_Agent SHALL halt all trading for the remainder of the UTC day and send a Telegram alert to the operator indicating the loss amount and threshold.
3. IF the estimated gas cost for a pending transaction exceeds a configurable maximum (default 5 USDC equivalent, calculated using the current ETH/USDC price), THEN THE Risk_Manager_Agent SHALL skip the transaction, log a warning including the estimated gas cost, and re-evaluate on the next cycle.
4. WHILE the Base_MCP_Agent operates in autonomous mode, THE Risk_Manager_Agent SHALL generate a daily summary report at 23:59 UTC containing: total number of trades executed, net P&L in USDC, total gas spent in ETH and USDC equivalent, number of signals received, number of signals acted upon, and current portfolio allocation percentages per strategy.
5. IF the trade frequency exceeds 3 times the rolling 7-day average hourly trade count within any 1-hour window, THEN THE Risk_Manager_Agent SHALL set an internal anomaly tracking flag, record an audit entry, pause all trading, and send an immediate Telegram alert requiring manual acknowledgment (operator reply or CLI command) to resume.
6. THE Risk_Manager_Agent SHALL maintain an append-only audit trail of all risk decisions (approvals and rejections) with UTC timestamps, decision type, triggering signal, and reasoning, writing each entry atomically so that previously written entries cannot be modified or deleted.
7. WHEN the Agentic_Wallet ETH balance drops below a configurable minimum reserve (default 0.01 ETH for gas), THE Risk_Manager_Agent SHALL halt all trading and send a Telegram alert to the operator indicating the current balance and the minimum reserve threshold.
8. WHEN a trading halt is triggered by any risk control (daily loss limit, gas cost, low balance, or anomaly detection), THE Risk_Manager_Agent SHALL record the halt reason and timestamp in the audit trail and reject all subsequent trade requests until the halt condition is resolved or the operator manually resumes trading via CLI command.

### Requirement 8: Observability and Monitoring

**User Story:** Sebagai operator bot, saya ingin monitoring yang komprehensif untuk sistem multi-agent, sehingga saya bisa memantau kesehatan dan performa setiap agent secara real-time.

#### Acceptance Criteria

1. THE Agent_Coordinator SHALL expose a health endpoint (`/api/agents/health`) that returns for each registered agent: status (one of: starting, running, paused, error, stopped), uptime in seconds, last heartbeat as a UTC ISO-8601 timestamp, and error count within the last 60 minutes.
2. WHEN any agent transitions between states (starting, running, paused, error, stopped), THE Agent_Coordinator SHALL emit a structured event to the event log containing: agent identifier, previous state, new state, transition timestamp (UTC ISO-8601), and reason string (up to 256 characters).
3. THE Base_MCP_Agent SHALL track and expose latency metrics (p50, p95, and p99 over a rolling 5-minute window) for: signal propagation between agents, trade execution time, MCP request response time, and Agentic Wallet API response time.
4. WHILE the system is running, THE Agent_Coordinator SHALL update the `/api/bots` response with agent metrics (per-agent status, latency summaries, and error counts) at an interval no greater than 10 seconds.
5. IF inter-agent communication latency is strictly greater than 2 seconds, THEN THE Agent_Coordinator SHALL log a warning and increment a latency violation counter.
6. THE Base_MCP_Agent SHALL log all MCP tool invocations with the following fields: tool name, caller identity, parameters (truncated to 1024 characters if longer), response time in milliseconds, and success/failure status.
7. IF an agent's last heartbeat is older than 30 seconds as observed by the Agent_Coordinator, THEN THE Agent_Coordinator SHALL mark that agent's status as "unresponsive" in the health endpoint response and emit a state transition event to "error" with reason "heartbeat timeout".
