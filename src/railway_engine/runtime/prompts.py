"""Load active runtime prompts; archived instructions must stay out of requests."""
from pathlib import Path


def load_prompt(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if text.startswith("# UNUSED:"):
        raise ValueError(f"Unused prompt cannot be loaded: {path.name}")
    return text
