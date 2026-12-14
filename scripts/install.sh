#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BIN_DIR="${AGENT_BIN_DIR:-$HOME/.local/bin}"

if ! command -v cargo >/dev/null 2>&1; then
  echo "Error: cargo (Rust toolchain) is required to build from source."
  echo "Install via Homebrew instead: brew tap quangkhaidam93/tap && brew install agskills"
  exit 1
fi

echo "Building agskills (release)..."
cargo build --release --manifest-path "$REPO_DIR/cli/Cargo.toml"

mkdir -p "$BIN_DIR"
ln -sfn "$REPO_DIR/cli/target/release/agskills" "$BIN_DIR/agskills"
echo "Installed agskills -> $BIN_DIR/agskills"

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    echo ""
    echo "Note: $BIN_DIR is not in your PATH. Add it to your shell profile:"
    echo "  export PATH=\"$BIN_DIR:\$PATH\""
    ;;
esac

echo ""
echo "Run 'agskills' to open the TUI, or 'agskills --help' for CLI usage."
