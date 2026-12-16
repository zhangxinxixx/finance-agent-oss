from pathlib import Path


def build_macro_liquidity_prompt_template() -> str:
    return (Path(__file__).resolve().parents[1] / "prompts/macro_liquidity.md").read_text(encoding="utf-8").strip()
