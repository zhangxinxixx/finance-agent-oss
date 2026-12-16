"""Public-source registry entries shared by collection and ingestion status."""

SOURCES = {
    "binance": ("binance_xauusdt", "Binance XAUUSDT 黄金永续", "api", "public_rest"),
    "bybit": ("bybit_xauusdt", "Bybit XAUUSDT 黄金永续", "websocket", "public_websocket"),
    "coinglass": ("coinglass_xau_futures", "CoinGlass XAU 合约对照", "web", "manual_reference"),
    "gate": ("gate_xau_usdt_24h", "Gate XAU_USDT 24 小时订单流", "api", "public_rest"),
}


def source_definition(source):
    key, label, kind, method = SOURCES[source]
    return {
        "source_key": key, "source_name": label, "source_group": "gold_perp", "source_type": kind,
        "access_method": method, "metadata": {
            "frontend_label": label, "provider_role": "reference" if source == "coinglass" else "official_primary",
            "required_for": ["gold_perp_research"], "fallback_policy": "independent_source",
            "read_model": "/api/market/gold-perp/gate-flow" if source == "gate" else "/api/market/gold-perp/latest",
        },
    }
