# Implementation Plan: Base MCP Agent Integration

## Overview

Transform the existing monolithic ETH/USDC trading bot into a multi-agent system integrated with the Base MCP ecosystem. Implementation proceeds in layers: data models and core interfaces first, then individual modules (wallet, MCP server, agents, identity, publisher, migration), followed by wiring via the Agent Coordinator, and finally observability and risk controls.

## Tasks

- [x] 1. Set up project structure and core data models
  - [x] 1.1 Create `src/mcp_agent/` package with `__init__.py` and module stubs
    - Create directory `src/mcp_agent/`
    - Create `__init__.py` exporting package version
    - Create empty module files: `wallet.py`, `mcp_server.py`, `coordinator.py`, `risk_agent.py`, `bottom_agent.py`, `accumulator_agent.py`, `identity.py`, `publisher.py`, `migration.py`, `observability.py`, `models.py`
    - _Requirements: 1.1, 2.1, 3.1, 4.1, 5.1, 6.1_

  - [x] 1.2 Implement Pydantic data models in `src/mcp_agent/models.py`
    - Implement `SignalPayload`, `SpendingPolicy`, `AgentState`, `CoordinatorState`, `AgentMetadata`, `RiskDecision`, `AuditEntry`, `WalletSession`, `TransactionRequest`, `TransactionResult`, `MonetizationEvent`, `SubscriptionTier`, `AgentStatus`, `HealthResponse`, `LatencyMetrics`, `StateTransitionEvent`
    - Include all field constraints (max_length, ge/le, Literal types) as specified in design
    - _Requirements: 3.3, 4.2, 7.6, 8.1_

  - [x]* 1.3 Write property test for Signal Payload validation
    - **Property 6: Signal Payload Validation**
    - **Validates: Requirements 3.3**

  - [x]* 1.4 Write property test for ERC-8004 Metadata validation
    - **Property 9: ERC-8004 Metadata Validation**
    - **Validates: Requirements 4.2**

  - [x] 1.5 Add new dependencies to project
    - Add `coinbase-agentkit>=0.1.0`, `fastmcp>=2.0.0`, `hypothesis>=6.100.0` to requirements or pyproject.toml
    - _Requirements: 1.1, 2.1_

- [x] 2. Implement Agentic Wallet module
  - [x] 2.1 Implement `AgenticWallet` class in `src/mcp_agent/wallet.py`
    - Implement `authenticate()` method connecting to Coinbase CDP API
    - Implement `submit_transaction()` routing through CDP Agentic Wallet API
    - Implement `check_spending_policy()` with per-transaction and daily limits
    - Implement `refresh_session()` with exponential backoff (max 5 retries, starting 5s)
    - Implement `is_session_valid` property for continuous session monitoring
    - Implement `get_balance()` returning ETH and USDC balances
    - Support both Base mainnet (8453) and Base Sepolia (84532) via config
    - Record tx_hash, gas_used, and execution status in event log format
    - Transition to read-only fallback on max retry exhaustion with Telegram alert
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8_

  - [x]* 2.2 Write property test for Spending Policy enforcement
    - **Property 1: Spending Policy Enforcement**
    - **Validates: Requirements 1.3, 1.4, 2.3, 2.10**

  - [x]* 2.3 Write unit tests for wallet session lifecycle
    - Test authentication success/failure
    - Test session expiry detection and re-auth
    - Test max retries exhaustion → read-only mode transition
    - _Requirements: 1.5, 1.6_

- [x] 3. Implement MCP Server
  - [x] 3.1 Implement MCP Server with FastMCP in `src/mcp_agent/mcp_server.py`
    - Register 6 tools: `get_market_status`, `get_portfolio_snapshot`, `get_active_signals`, `execute_manual_trade`, `adjust_strategy_params`, `get_trade_history`
    - Implement `AuthMiddleware` for API key validation (32-128 chars)
    - Implement `RateLimitMiddleware` with 60 req/min sliding window per client
    - Implement `LoggingMiddleware` for tool invocation logging
    - Implement `ERC8004Middleware` for agent identity verification
    - `get_market_status` returns data no older than 60s, response < 2s
    - `execute_manual_trade` validates against SpendingPolicy before forwarding
    - `adjust_strategy_params` validates parameter values against configured bounds
    - Return structured error responses for malformed requests, auth failures, rate limit exceeded, and policy violations
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 2.10_

  - [x]* 3.2 Write property test for API Key validation
    - **Property 2: API Key Validation**
    - **Validates: Requirements 2.4**

  - [x]* 3.3 Write property test for Rate Limiting sliding window
    - **Property 3: Rate Limiting Sliding Window**
    - **Validates: Requirements 2.6, 2.9**

  - [x]* 3.4 Write property test for Malformed Request error handling
    - **Property 4: Malformed Request Error Handling**
    - **Validates: Requirements 2.5**

  - [x]* 3.5 Write property test for Strategy Parameter Bounds validation
    - **Property 5: Strategy Parameter Bounds Validation**
    - **Validates: Requirements 2.7**

- [x] 4. Checkpoint - Core modules verification
  - Ensure all tests pass, ask the user if questions arise.

- [x] 5. Implement Risk Manager Agent
  - [x] 5.1 Implement `RiskManagerAgent` class in `src/mcp_agent/risk_agent.py`
    - Implement `confirm_trade()` returning RiskDecision
    - Implement `check_allocation_limits()` enforcing per-strategy maximums (Accumulator: 60%, Bottom Detector: 30%, RSI Divergence: 10%)
    - Implement `check_daily_loss_limit()` halting on threshold breach (default 5%)
    - Implement `check_gas_cost()` skipping when gas > max (default 5 USDC)
    - Implement `check_trade_frequency()` detecting anomalies (>3x 7-day avg)
    - Implement `check_eth_reserve()` halting when below minimum (default 0.01 ETH)
    - Implement `halt_trading()` and `resume_trading()` with audit trail
    - Implement `generate_daily_summary()` at 23:59 UTC
    - Implement `append_audit_entry()` as append-only JSONL writes
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8_

  - [x]* 5.2 Write property test for Strategy Allocation Limit enforcement
    - **Property 18: Strategy Allocation Limit Enforcement**
    - **Validates: Requirements 7.1**

  - [x]* 5.3 Write property test for Daily Loss Halt trigger
    - **Property 19: Daily Loss Halt Trigger**
    - **Validates: Requirements 7.2**

  - [x]* 5.4 Write property test for Gas Cost Skip decision
    - **Property 20: Gas Cost Skip Decision**
    - **Validates: Requirements 7.3**

  - [x]* 5.5 Write property test for Trade Frequency Anomaly detection
    - **Property 21: Trade Frequency Anomaly Detection**
    - **Validates: Requirements 7.5**

  - [x]* 5.6 Write property test for Audit Trail append-only integrity
    - **Property 22: Audit Trail Append-Only Integrity**
    - **Validates: Requirements 7.6**

  - [x]* 5.7 Write property test for Halt Enforcement
    - **Property 23: Halt Enforcement**
    - **Validates: Requirements 7.8**

- [x] 6. Implement Agent Coordinator and Trading Agents
  - [x] 6.1 Implement `AgentCoordinator` class in `src/mcp_agent/coordinator.py`
    - Implement `start_all_agents()` spawning independent asyncio processes
    - Implement `stop_all_agents()` with graceful shutdown
    - Implement `health_check_loop()` pinging every 10 seconds
    - Implement `route_signal()` relaying SignalPayload within 500ms
    - Implement `resolve_conflict()` using priority hierarchy (Risk > Bottom > Accumulator)
    - Implement `broadcast_halt()` sending halt to all trading agents
    - Implement `restart_agent()` with exponential backoff (10s, 30s, 60s, max 3 attempts)
    - Implement `save_state()` with atomic write (temp file then replace)
    - Implement `load_state()` for crash recovery
    - Mark agent as permanently failed after 3 failed restarts, broadcast halt, send critical Telegram alert
    - _Requirements: 3.1, 3.2, 3.4, 3.5, 3.6, 3.8, 3.9_

  - [x] 6.2 Implement `BottomDetectorAgent` class in `src/mcp_agent/bottom_agent.py`
    - Wrap existing `src/bottom_detector` and `src/macro_bottom_detector` logic
    - Implement `run_detection_cycle()` producing SignalPayload
    - Implement `heartbeat()` responding to coordinator pings
    - Implement `get_current_state()` returning detector state
    - _Requirements: 3.1, 3.2_

  - [x] 6.3 Implement `AccumulatorAgent` class in `src/mcp_agent/accumulator_agent.py`
    - Wrap existing `src/accumulator_swing` and `src/accumulator_scalp` logic
    - Implement `handle_signal()` requesting risk confirmation with 5s timeout
    - Implement `heartbeat()` responding to coordinator pings
    - Implement `get_current_state()` returning accumulator state
    - Discard signal and log timeout warning if no risk confirmation within 5s
    - _Requirements: 3.1, 3.7_

  - [x]* 6.4 Write property test for Conflict Resolution priority
    - **Property 7: Conflict Resolution Priority**
    - **Validates: Requirements 3.8**

  - [x]* 6.5 Write property test for Coordinator State round-trip
    - **Property 8: Coordinator State Round-Trip**
    - **Validates: Requirements 3.9**

  - [x]* 6.6 Write property test for Heartbeat Timeout detection
    - **Property 25: Heartbeat Timeout Detection**
    - **Validates: Requirements 8.7**

- [x] 7. Implement ERC-8004 Identity Module
  - [x] 7.1 Implement `AgentIdentity` class in `src/mcp_agent/identity.py`
    - Implement `register()` submitting registration tx with metadata, waiting for 2 block confirmations within 60s timeout
    - Implement `update_metadata()` for version/strategy changes with same confirmation logic
    - Implement `verify_peer()` checking signature against registered address in ERC-8004 registry
    - Implement `sign_request()` producing cryptographic signature of request payload
    - Implement `identity_proof_headers` property for outgoing requests
    - Retry registration up to 3 times with exponential backoff (5s, 15s, 45s) on failure
    - Operate in degraded mode (no inter-agent communication) if all retries fail
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6_

  - [x]* 7.2 Write property test for ERC-8004 Signature Integrity
    - **Property 10: ERC-8004 Signature Integrity**
    - **Validates: Requirements 4.3, 4.4**

- [x] 8. Checkpoint - Multi-agent system verification
  - Ensure all tests pass, ask the user if questions arise.

- [x] 9. Implement Strategy Publisher (x402)
  - [x] 9.1 Implement `StrategyPublisher` class in `src/mcp_agent/publisher.py`
    - Implement `handle_signal_request()` with HTTP 402 payment gate
    - Implement `verify_payment()` checking on-chain within 30s timeout
    - Implement `check_subscription()` supporting three tiers (single, hourly, daily)
    - Implement `log_monetization_event()` recording all payment/delivery events
    - Deliver SignalPayload within 1s of payment verification
    - Respond with HTTP 204 when no signal above threshold available in last 60 minutes
    - Filter signals by configurable confidence threshold (default 0.7)
    - Handle payment failures (insufficient funds, invalid signature, timeout) with appropriate HTTP 402 error reasons
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8_

  - [x]* 9.2 Write property test for x402 Payment Gate
    - **Property 11: x402 Payment Gate**
    - **Validates: Requirements 5.1, 5.2**

  - [x]* 9.3 Write property test for Subscription Tier Access Control
    - **Property 12: Subscription Tier Access Control**
    - **Validates: Requirements 5.4**

  - [x]* 9.4 Write property test for Confidence Threshold Signal Filtering
    - **Property 13: Confidence Threshold Signal Filtering**
    - **Validates: Requirements 5.6**

- [x] 10. Implement Migration Manager and Dual-Mode Operation
  - [x] 10.1 Implement `MigrationManager` class in `src/mcp_agent/migration.py`
    - Implement `migrate_to_mcp()` copying JSON state files and CSV trade logs to MCP-compatible store
    - Implement `verify_migration_integrity()` comparing field counts and critical values
    - Implement `rollback_to_legacy()` restoring from backup, reverting EXECUTION_MODE
    - Implement `sync_dual_mode_state()` synchronizing portfolio state at each evaluation cycle
    - Implement `execution_mode` property reading EXECUTION_MODE env var (legacy/mcp/dual)
    - Defer mode switch if swap transaction is pending
    - Halt execution in dual-mode if balance differs by >1%
    - Log migration confirmation with duration, file count, and balance summary
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8_

  - [x] 10.2 Implement backward-compatible batch file entry points
    - Ensure `accumulator_run.bat`, `bottom_detector_macro.bat`, `bottom_detector_multi.bat`, `accumulator_tick.bat`, `accumulator_status.bat` continue to work with same CLI args and exit codes
    - Preserve `/api/bots` endpoint response structure
    - Add new MCP-specific endpoints under `/api/mcp/` path prefix
    - _Requirements: 6.4, 6.7_

  - [x]* 10.3 Write property test for Execution Mode validation
    - **Property 14: Execution Mode Validation**
    - **Validates: Requirements 6.1**

  - [x]* 10.4 Write property test for Migration Integrity verification
    - **Property 15: Migration Integrity Verification**
    - **Validates: Requirements 6.2**

  - [x]* 10.5 Write property test for Migration Rollback on failure
    - **Property 16: Migration Rollback on Failure**
    - **Validates: Requirements 6.6**

  - [x]* 10.6 Write property test for Dual-Mode Balance Synchronization
    - **Property 17: Dual-Mode Balance Synchronization**
    - **Validates: Requirements 6.5**

- [x] 11. Implement Observability Module
  - [x] 11.1 Implement observability in `src/mcp_agent/observability.py`
    - Implement `/api/agents/health` endpoint returning per-agent status, uptime, last heartbeat, error count
    - Implement state transition event emission (agent_id, previous_state, new_state, timestamp, reason)
    - Implement latency metrics tracking (p50, p95, p99 over rolling 5-minute window) for signal propagation, trade execution, MCP response, and wallet API response
    - Update `/api/bots` response with agent metrics at ≤10s interval
    - Log latency violation warning when inter-agent communication >2s
    - Log all MCP tool invocations (tool name, caller, params truncated to 1024 chars, response time, status)
    - Mark agent as "unresponsive" when heartbeat >30s old
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7_

  - [x]* 11.2 Write property test for Latency Percentile calculation
    - **Property 24: Latency Percentile Calculation**
    - **Validates: Requirements 8.3**

- [x] 12. Integration wiring and end-to-end flow
  - [x] 12.1 Wire all components together in main entry point
    - Create `src/mcp_agent/main.py` as the MCP-mode entry point
    - Initialize AgenticWallet, register ERC-8004 identity on startup
    - Start AgentCoordinator which spawns all three agents
    - Start MCP Server with all middleware
    - Start StrategyPublisher endpoint
    - Start observability endpoints
    - Connect signal flow: BottomDetector → Coordinator → Accumulator → RiskManager → Wallet
    - Integrate MigrationManager for mode selection on startup
    - _Requirements: 1.1, 2.1, 3.1, 4.1, 5.1, 6.1, 8.1_

  - [x]* 12.2 Write integration tests for end-to-end signal flow
    - Test signal from BottomDetector through Coordinator to Accumulator with risk confirmation
    - Test halt broadcast stops all trading
    - Test MCP client calling tools through full stack
    - _Requirements: 3.2, 3.4, 3.7_

- [x] 13. Final checkpoint - Full system verification
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document
- Unit tests validate specific examples and edge cases
- All code is Python, using `coinbase-agentkit`, `fastmcp`, `hypothesis`, and `pydantic`
- Existing bot logic in `src/bottom_detector`, `src/macro_bottom_detector`, `src/accumulator_swing`, and `src/accumulator_scalp` is wrapped rather than rewritten

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.5"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3", "1.4", "2.1", "3.1"] },
    { "id": 3, "tasks": ["2.2", "2.3", "3.2", "3.3", "3.4", "3.5", "5.1"] },
    { "id": 4, "tasks": ["5.2", "5.3", "5.4", "5.5", "5.6", "5.7", "6.1"] },
    { "id": 5, "tasks": ["6.2", "6.3", "6.4", "6.5", "6.6", "7.1"] },
    { "id": 6, "tasks": ["7.2", "9.1", "10.1"] },
    { "id": 7, "tasks": ["9.2", "9.3", "9.4", "10.2", "10.3", "10.4", "10.5", "10.6"] },
    { "id": 8, "tasks": ["11.1"] },
    { "id": 9, "tasks": ["11.2", "12.1"] },
    { "id": 10, "tasks": ["12.2"] }
  ]
}
```
