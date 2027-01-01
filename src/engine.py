from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

UA = "Mozilla/5.0 DefiStableYieldMCP/1.0"
DEFILLAMA_POOLS_URL = "https://yields.llama.fi/pools"
HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"
HLP_VAULT_ADDRESS = "0xdfc24b077bc1425ad1dea75bcb6f8158e10df303"
PENDLE_CHAINS: tuple[tuple[int, str], ...] = (
    (1, "Ethereum"),
    (42161, "Arbitrum"),
    (8453, "Base"),
    (56, "BSC"),
    (999, "HyperEVM"),
)

TIER1_PROJECTS = frozenset({
    "aave-v3",
    "kamino-lend",
    "sky-lending",
    "spark-savings",
    "fluid-lending",
    "jupiter-lend",
    "compound-v3",
})
TIER2_PROJECTS = frozenset({
    "morpho-v1",
    "morpho-blue",
    "euler-v2",
    "sparklend",
    "maple",
    "silo-v2",
    "pendle",
})
STABLE_MARKERS = ("USDC", "USDT", "USDS", "PYUSD", "DAI", "USDE", "FDUSD", "FRAX", "GHO", "CRVUSD", "USD")


def _resolve_proxy(explicit_proxy: str | None = None) -> str | None:
    px = explicit_proxy
    if px is None:
        px = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or ""
    px = (px or "").strip()
    if ":7907" in px:
        raise ValueError("Refusing to route DeFi/crypto traffic through :7907")
    return px or None


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    proxy: str | None = None,
    timeout: float = 20.0,
) -> Any:
    px = _resolve_proxy(proxy)
    handler = urllib.request.ProxyHandler({"http": px, "https": px}) if px else urllib.request.ProxyHandler({})
    opener = urllib.request.build_opener(handler)
    hdrs = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def classify_stable_pool(proj: str, sym: str, apy: float, apy_rew: float) -> tuple[str, str]:
    p = (proj or "").lower()
    s = (sym or "").upper()
    if p == "sky-lending" and "STUSDS" in s:
        return "tier2_credit_curated", "Junior/backstop tranche absorbing lending bad debt"
    if p in TIER1_PROJECTS and apy_rew <= 0.30 * max(apy, 0.01):
        return "tier1_bluechip", "Major lending/savings protocol, organic yield dominant"
    if p in TIER2_PROJECTS:
        return "tier2_credit_curated", "Curated vault or credit pool; verify collateral and curator"
    return "tier3_incentive_other", "Higher reward-token share or smaller protocol; check emissions and audit"


def scan_stablecoin_yields(
    *,
    min_tvl_usd: float = 5_000_000.0,
    min_apy_pct: float = 1.0,
    max_apy_pct: float = 80.0,
    chains: list[str] | None = None,
    max_results: int = 20,
    proxy: str | None = None,
) -> dict[str, Any]:
    max_n = max(1, min(100, int(max_results)))
    chain_filter = {str(c).strip().lower() for c in (chains or []) if str(c).strip()}
    payload = _http_json(DEFILLAMA_POOLS_URL, proxy=proxy, timeout=25.0)
    pools = (payload.get("data") if isinstance(payload, dict) else []) or []

    tiers: dict[str, list[dict[str, Any]]] = {
        "tier1_bluechip": [],
        "tier2_credit_curated": [],
        "tier3_incentive_other": [],
    }
    for row in pools:
        if not isinstance(row, dict):
            continue
        chain = str(row.get("chain") or "")
        if chain_filter and chain.lower() not in chain_filter:
            continue
        sym = str(row.get("symbol") or "").upper()
        is_stable = bool(row.get("stablecoin")) or any(tok in sym for tok in ("USDC", "USDT", "USDS", "PYUSD", "DAI", "USDE"))
        if not is_stable:
            continue
        tvl = _to_float(row.get("tvlUsd"))
        apy = _to_float(row.get("apy"))
        if tvl < min_tvl_usd or apy < min_apy_pct or apy > max_apy_pct:
            continue
        apy_base = _to_float(row.get("apyBase"))
        apy_rew = _to_float(row.get("apyReward"))
        proj = str(row.get("project") or "")
        tier, note = classify_stable_pool(proj, sym, apy, apy_rew)
        base_share = round(max(0.0, min(100.0, (apy_base / max(apy, 1e-6)) * 100.0)), 1)
        tiers[tier].append({
            "pool_id": str(row.get("pool") or ""),
            "project": proj,
            "chain": chain,
            "symbol": sym,
            "tvl_usd": round(tvl, 0),
            "apy_pct": round(apy, 2),
            "apy_base_pct": round(apy_base, 2),
            "apy_reward_pct": round(apy_rew, 2),
            "base_share_pct": base_share,
            "risk_note": note,
        })

    for lst in tiers.values():
        lst.sort(key=lambda x: (-x["apy_pct"], -x["tvl_usd"]))
    return {
        "ok": True,
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "pools_scanned": len(pools),
        "counts": {k: len(v) for k, v in tiers.items()},
        "tier1_bluechip": tiers["tier1_bluechip"][:max_n],
        "tier2_credit_curated": tiers["tier2_credit_curated"][:max_n],
        "tier3_incentive_other": tiers["tier3_incentive_other"][:max_n],
    }


def _extract_pendle_row(m: dict[str, Any], cname: str, now_ts: float) -> dict[str, Any] | None:
    if not isinstance(m, dict):
        return None
    det = m.get("details") if isinstance(m.get("details"), dict) else {}
    liq_obj = m.get("liquidity")
    liq = _to_float(liq_obj.get("usd")) if isinstance(liq_obj, dict) else _to_float(det.get("liquidity"))
    imp_raw = m.get("impliedApy") if m.get("impliedApy") is not None else det.get("impliedApy")
    und_raw = m.get("underlyingApy") if m.get("underlyingApy") is not None else det.get("underlyingApy")
    implied_pct = round(_to_float(imp_raw) * 100.0, 2)
    underlying_pct = round(_to_float(und_raw) * 100.0, 2)
    name = str(m.get("name") or "")
    exp = str(m.get("expiry") or "")
    days_left = 0.0
    if exp:
        try:
            dt = datetime.fromisoformat(exp.replace("Z", "+00:00"))
            days_left = round((dt.timestamp() - now_ts) / 86400.0, 1)
        except Exception:
            days_left = 0.0
    return {
        "chain": cname,
        "name": name,
        "maturity": exp[:10],
        "days_left": days_left,
        "implied_apy_pct": implied_pct,
        "underlying_apy_pct": underlying_pct,
        "fixed_vs_floating_spread_pct": round(implied_pct - underlying_pct, 2),
        "liquidity_usd": round(liq, 0),
        "market_address": str(m.get("address") or ""),
    }


def scan_pendle_fixed_yields(
    *,
    min_liquidity_usd: float = 500_000.0,
    stablecoins_only: bool = True,
    min_days_left: float = 5.0,
    max_results: int = 20,
    proxy: str | None = None,
) -> dict[str, Any]:
    max_n = max(1, min(100, int(max_results)))
    now_ts = time.time()
    markets: list[dict[str, Any]] = []
    chain_errors: dict[str, str] = {}
    chain_sources: dict[str, str] = {}

    for cid, cname in PENDLE_CHAINS:
        raw_rows: list[dict[str, Any]] = []
        used = ""
        try:
            for page in range(3):
                qs = urllib.parse.urlencode({"limit": "100", "skip": str(page * 100), "is_active": "true"})
                d = _http_json(f"https://api-v2.pendle.finance/core/v1/{cid}/markets?{qs}", proxy=proxy, timeout=12.0)
                batch = (d.get("results") if isinstance(d, dict) else []) or []
                if not batch:
                    break
                raw_rows.extend(batch)
                if len(batch) < 100:
                    break
            if raw_rows:
                used = "v2_paginated"
        except Exception as exc:
            chain_errors[cname] = f"{type(exc).__name__}: {str(exc)[:100]}"
        if not raw_rows:
            try:
                d_act = _http_json(f"https://api-v2.pendle.finance/core/v1/{cid}/markets/active", proxy=proxy, timeout=12.0)
                batch = (d_act.get("markets") if isinstance(d_act, dict) else []) or []
                if batch:
                    raw_rows = batch
                    used = "v1_active_fallback"
                    chain_errors.pop(cname, None)
            except Exception as exc:
                chain_errors[cname] = f"{type(exc).__name__}: {str(exc)[:100]}"
        if used:
            chain_sources[cname] = used
        for m in raw_rows:
            rec = _extract_pendle_row(m, cname, now_ts)
            if not rec:
                continue
            if rec["liquidity_usd"] < min_liquidity_usd or rec["days_left"] < min_days_left:
                continue
            if rec["implied_apy_pct"] <= 0 or rec["implied_apy_pct"] > 120.0:
                continue
            if stablecoins_only and not any(tok in rec["name"].upper() for tok in STABLE_MARKERS):
                continue
            markets.append(rec)

    markets.sort(key=lambda x: (-x["implied_apy_pct"], -x["liquidity_usd"]))
    return {
        "ok": True,
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "chain_sources": chain_sources,
        "chain_errors": chain_errors,
        "matched_count": len(markets),
        "markets": markets[:max_n],
    }


def _fetch_hlp_vault_apr(proxy: str | None) -> tuple[float, float, str | None]:
    try:
        d = _http_json(
            HYPERLIQUID_INFO_URL,
            method="POST",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"type": "vaultDetails", "vaultAddress": HLP_VAULT_ADDRESS}).encode("utf-8"),
            proxy=proxy,
            timeout=10.0,
        )
        if not isinstance(d, dict):
            return 8.0, 0.0, "invalid_payload"
        apr_pct = round(_to_float(d.get("apr")) * 100.0, 2)
        tvl = 0.0
        for pname, pobj in d.get("portfolio") or []:
            if pname == "day" and isinstance(pobj, dict):
                av = pobj.get("accountValueHistory") or []
                if av:
                    tvl = _to_float(av[-1][1])
        return apr_pct, round(tvl, 0), None
    except Exception as exc:
        return 8.0, 0.0, f"{type(exc).__name__}: {str(exc)[:100]}"


def compare_yield_risk_adjusted(
    *,
    capital_usd: float = 10_000.0,
    horizon_days: float = 90.0,
    risk_profile: str = "balanced",
    proxy: str | None = None,
) -> dict[str, Any]:
    if capital_usd <= 0 or horizon_days <= 0:
        raise ValueError("capitalUsd and horizonDays must be positive")
    prof = str(risk_profile or "balanced").strip().lower()
    if prof not in ("conservative", "balanced", "aggressive"):
        raise ValueError("riskProfile must be conservative, balanced, or aggressive")

    hlp_apr, hlp_tvl, hlp_err = _fetch_hlp_vault_apr(proxy)
    benchmarks = {
        "conservative": [
            {"bucket": "tier1_bluechip_lending", "weight": 0.70, "est_apy_pct": 4.5, "roundtrip_cost_usd": 8.0, "note": "Aave/Sky/Spark organic liquidity"},
            {"bucket": "pendle_fixed_pt", "weight": 0.30, "est_apy_pct": 7.5, "roundtrip_cost_usd": 14.0, "note": "Locked USD PT held to maturity"},
        ],
        "balanced": [
            {"bucket": "tier1_bluechip_lending", "weight": 0.45, "est_apy_pct": 4.5, "roundtrip_cost_usd": 8.0, "note": "Core liquid reserve"},
            {"bucket": "pendle_fixed_pt", "weight": 0.35, "est_apy_pct": 8.5, "roundtrip_cost_usd": 14.0, "note": "Curated stablecoin fixed PT"},
            {"bucket": "hyperliquid_hlp", "weight": 0.20, "est_apy_pct": max(0.0, min(40.0, hlp_apr)), "roundtrip_cost_usd": 6.0, "note": "Live HLP vault (tail-drawdown risk)"},
        ],
        "aggressive": [
            {"bucket": "pendle_fixed_pt", "weight": 0.45, "est_apy_pct": 10.5, "roundtrip_cost_usd": 14.0, "note": "Higher-yield synthetic/RWA PT"},
            {"bucket": "hyperliquid_hlp", "weight": 0.35, "est_apy_pct": max(0.0, min(40.0, hlp_apr)), "roundtrip_cost_usd": 6.0, "note": "Live HLP market-making vault"},
            {"bucket": "tier2_credit_curated", "weight": 0.20, "est_apy_pct": 9.0, "roundtrip_cost_usd": 10.0, "note": "Curated credit/Morpho vault"},
        ],
    }
    plan_rows = []
    tot_gross = 0.0
    tot_cost = 0.0
    for item in benchmarks[prof]:
        alloc = round(capital_usd * item["weight"], 2)
        gross_usd = alloc * (item["est_apy_pct"] / 100.0) * (horizon_days / 365.0)
        net_usd = gross_usd - item["roundtrip_cost_usd"]
        tot_gross += gross_usd
        tot_cost += item["roundtrip_cost_usd"]
        plan_rows.append({
            **item,
            "allocated_usd": alloc,
            "gross_yield_usd": round(gross_usd, 2),
            "net_yield_usd": round(net_usd, 2),
            "net_apy_pct": round((net_usd / max(alloc, 1.0)) * (365.0 / horizon_days) * 100.0, 2),
        })

    tot_net = tot_gross - tot_cost
    blended_net_apy = (tot_net / capital_usd) * (365.0 / horizon_days) * 100.0
    return {
        "ok": True,
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "capital_usd": round(capital_usd, 2),
        "horizon_days": horizon_days,
        "risk_profile": prof,
        "hlp_live": {"apr_pct": hlp_apr, "tvl_usd": hlp_tvl, "source": "live" if hlp_err is None else "fallback", "error": hlp_err},
        "summary": {
            "gross_yield_usd": round(tot_gross, 2),
            "total_fee_gas_drag_usd": round(tot_cost, 2),
            "net_yield_usd": round(tot_net, 2),
            "blended_net_apy_pct": round(blended_net_apy, 2),
        },
        "allocations": plan_rows,
    }
