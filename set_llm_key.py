"""Securely set LLM_API_KEY in the project root .env file without echoing it."""

from __future__ import annotations

import getpass
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
ENV_PATH = PROJECT_ROOT / ".env"
BACKUP_PATH = PROJECT_ROOT / ".env.backup"


def main() -> int:
    if not ENV_PATH.exists():
        print(f"Error: '.env' file not found at {ENV_PATH}", file=sys.stderr)
        return 1

    try:
        api_key = getpass.getpass("Enter LLM_API_KEY (hidden): ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nAborted.", file=sys.stderr)
        return 1

    if not api_key:
        print("Error: Empty LLM_API_KEY rejected.", file=sys.stderr)
        return 1

    try:
        shutil.copy2(ENV_PATH, BACKUP_PATH)
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
        updated_lines: list[str] = []
        replaced = False

        for line in lines:
            if line.startswith("LLM_API_KEY="):
                updated_lines.append(f"LLM_API_KEY={api_key}")
                replaced = True
            else:
                updated_lines.append(line)

        if not replaced:
            updated_lines.append(f"LLM_API_KEY={api_key}")

        ENV_PATH.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"Error updating .env: {exc.__class__.__name__}", file=sys.stderr)
        return 1

    # Verify presence without exposing the secret value
    configured = False
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.startswith("LLM_API_KEY="):
            configured = bool(line.split("=", 1)[1].strip())
            break

    print(f"Backup created: {BACKUP_PATH.name}")
    print(f"Configured: {'Yes' if configured else 'No'}")
    return 0 if configured else 1


if __name__ == "__main__":
    raise SystemExit(main())
