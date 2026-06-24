"""Base MCP Agent Integration package.

Transforms the monolithic ETH/USDC trading bot into a multi-agent system
integrated with the Base MCP ecosystem. Key components:

- ``wallet``              : Agentic Wallet via Coinbase CDP (replaces private key signing)
- ``mcp_server``          : FastMCP server exposing bot capabilities as tools
- ``coordinator``         : Agent Coordinator managing lifecycle and signal routing
- ``risk_agent``          : Risk Manager Agent enforcing portfolio-wide risk controls
- ``bottom_agent``        : Bottom Detector Agent wrapping existing detection logic
- ``accumulator_agent``   : Accumulator Agent wrapping swing/scalp strategies
- ``identity``            : ERC-8004 on-chain identity registration and verification
- ``publisher``           : x402 payment-gated signal publisher
- ``migration``           : Dual-mode operation and state migration manager
- ``observability``       : Health endpoints, latency metrics, and monitoring
- ``models``              : Pydantic data models shared across all modules
"""

__version__ = "0.1.0"
