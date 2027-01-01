# DeFi Stablecoin Yield & Pendle PT Fixed-Rate MCP Server

Zero-proxy Model Context Protocol (MCP) server and Apify Actor written in pure Python 3.12 standard library (zero external dependencies, zero residential proxies).

- **Apify Store (Pay-Per-Event)**: [breathtaking_tourist/defi-stable-yield-mcp](https://apify.com/breathtaking_tourist/defi-stable-yield-mcp)
- **Hosted Standby MCP Endpoint**: `https://breathtaking-tourist--defi-stable-yield-mcp.apify.actor/mcp`
- **Companion Calculators**: [FundingEdge Tools](https://fundingedgetools.com/) · [PolyEdge Tools](https://polyedgelab.com/)

## Tools & Pay-Per-Event Pricing

| MCP Tool | Price / Call | What It Does |
| :--- | :--- | :--- |
| `scan_stablecoin_yields` | `$0.002` | Scans DeFiLlama stablecoin pools stratified into blue-chip, curated credit, and incentive tiers with organic base share. |
| `scan_pendle_fixed_yields` | `$0.003` | Lists active Pendle v2 fixed-rate PT markets across Ethereum, Arbitrum, Base, BSC, and HyperEVM. |
| `compare_yield_risk_adjusted` | `$0.001` | Deterministic capital allocator combining risk profiles with live Hyperliquid HLP vault APR and gas drag. |

## Quick MCP Client Config (HTTP JSON-RPC 2.0)

```json
{
  "mcpServers": {
    "defi-stable-yield": {
      "url": "https://breathtaking-tourist--defi-stable-yield-mcp.apify.actor/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_APIFY_TOKEN>"
      }
    }
  }
}
```

## Local Run & Tests

```bash
python -m unittest discover -s tests -v
MCP_STANDBY_MODE=1 PORT=8080 python -m src.main
```

Research and risk-modeling software only. Not financial advice.
