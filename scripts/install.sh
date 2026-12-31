#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

MODE="wheel"
ACTION="install"
PYTHON_CMD="python3"
BIN_DIR="${HOME}/.local/bin"
DATA_DIR="${XDG_DATA_HOME:-${HOME}/.local/share}/clfly"
BIN_DIR_SET=0
DATA_DIR_SET=0

usage() {
  cat <<'EOF'
Usage: ./scripts/install.sh [OPTIONS]

Install the `clfly` command into a user-local bin directory without modifying
system Python packages (PEP 668 safe).

Options:
  -e, --editable       Point the installed launcher directly at this repo's src/
                       (edits take effect immediately without reinstalling).
      --bin-dir DIR    Directory for the `clfly` executable (default: ~/.local/bin).
      --data-dir DIR   Directory for unpacked package files in wheel mode
                       (default: $XDG_DATA_HOME/clfly or ~/.local/share/clfly).
      --prefix DIR     Set --bin-dir DIR/bin and --data-dir DIR/share/clfly
                       (e.g. --prefix /usr/local with sudo).
      --python BIN     Python 3.11+ executable to use (default: python3).
      --uninstall      Remove the installed `clfly` executable and unpacked wheel.
                       Preserves ~/.config/clfly/.env and ~/.cache/clfly/.
  -h, --help           Show this help message and exit.
EOF
}

require_arg() {
  if [[ $# -lt 2 || -z "${2}" ]]; then
    echo "Error: $1 requires a value." >&2
    exit 1
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -e|--editable)
      MODE="editable"
      shift
      ;;
    --bin-dir)
      require_arg "$@"
      BIN_DIR="$2"
      BIN_DIR_SET=1
      shift 2
      ;;
    --data-dir)
      require_arg "$@"
      DATA_DIR="$2"
      DATA_DIR_SET=1
      shift 2
      ;;
    --prefix)
      require_arg "$@"
      prefix="${2%/}"
      if [[ "${BIN_DIR_SET}" -eq 0 ]]; then
        BIN_DIR="${prefix}/bin"
      fi
      if [[ "${DATA_DIR_SET}" -eq 0 ]]; then
        DATA_DIR="${prefix}/share/clfly"
      fi
      shift 2
      ;;
    --python)
      require_arg "$@"
      PYTHON_CMD="$2"
      shift 2
      ;;
    --uninstall)
      ACTION="uninstall"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

BIN_DIR="${BIN_DIR%/}"
DATA_DIR="${DATA_DIR%/}"
TARGET_BIN="${BIN_DIR}/clfly"
SITE_DIR="${DATA_DIR}/site-packages"

if [[ "${ACTION}" == "uninstall" ]]; then
  removed=0
  if [[ -e "${TARGET_BIN}" || -L "${TARGET_BIN}" ]]; then
    rm -f "${TARGET_BIN}"
    echo "Removed ${TARGET_BIN}"
    removed=1
  fi
  if [[ -d "${SITE_DIR}" ]]; then
    rm -rf "${SITE_DIR}"
    echo "Removed ${SITE_DIR}"
    removed=1
  fi
  if [[ -d "${DATA_DIR}" ]]; then
    rmdir "${DATA_DIR}" 2>/dev/null || true
  fi
  if [[ "${removed}" -eq 0 ]]; then
    echo "Nothing to uninstall in ${BIN_DIR} or ${DATA_DIR}."
  fi
  echo "Kept user config/cache (e.g. ~/.config/clfly/.env and ~/.cache/clfly/)."
  exit 0
fi

PYTHON_ABS="$(command -v "${PYTHON_CMD}" || true)"
if [[ -z "${PYTHON_ABS}" ]]; then
  echo "Error: Could not find Python executable '${PYTHON_CMD}'." >&2
  echo "Install Python 3.11+ or pass --python /path/to/python3." >&2
  exit 1
fi

"${PYTHON_ABS}" - "${MODE}" <<'PY'
import importlib.util
import sys

mode = sys.argv[1]
if sys.version_info < (3, 11):
    ver = ".".join(str(x) for x in sys.version_info[:3])
    print(f"Error: Python 3.11+ is required (found {ver} at {sys.executable}).", file=sys.stderr)
    sys.exit(1)

required = ["click", "requests", "rich"]
if mode == "wheel":
    required.append("setuptools")

missing = [name for name in required if importlib.util.find_spec(name) is None]
if missing:
    joined = ", ".join(missing)
    print(
        f"Error: Missing required Python package(s) for {sys.executable}: {joined}",
        file=sys.stderr,
    )
    print(
        "Install them via your OS package manager (e.g. apt install python3-click "
        "python3-requests python3-rich python3-setuptools) or use `pipx install .` / "
        "`uv tool install .` instead.",
        file=sys.stderr,
    )
    sys.exit(1)
PY

if [[ "${MODE}" == "editable" ]]; then
  IMPORT_PATH="${REPO_ROOT}/src"
  if [[ ! -d "${IMPORT_PATH}/clfly" ]]; then
    echo "Error: Expected package directory at ${IMPORT_PATH}/clfly" >&2
    exit 1
  fi
else
  TMP_WORK="$(mktemp -d "${TMPDIR:-/tmp}/clfly-install.XXXXXX")"
  cleanup() {
    rm -rf "${TMP_WORK}"
  }
  trap cleanup EXIT

  mkdir -p "${DATA_DIR}"
  STAGING_DIR="$(mktemp -d "${DATA_DIR}/.site-packages.XXXXXX")"
  cleanup() {
    rm -rf "${TMP_WORK}"
    rm -rf "${STAGING_DIR}"
  }
  trap cleanup EXIT

  "${PYTHON_ABS}" - "${REPO_ROOT}" "${TMP_WORK}" "${STAGING_DIR}" <<'PY'
import pathlib
import shutil
import subprocess
import sys
import zipfile

repo_root = pathlib.Path(sys.argv[1])
work_dir = pathlib.Path(sys.argv[2])
staging_dir = pathlib.Path(sys.argv[3])

build_src = work_dir / "pkg"
build_src.mkdir(parents=True, exist_ok=True)
shutil.copy2(repo_root / "pyproject.toml", build_src / "pyproject.toml")
shutil.copy2(repo_root / "README.md", build_src / "README.md")
if (repo_root / "LICENSE").is_file():
    shutil.copy2(repo_root / "LICENSE", build_src / "LICENSE")
shutil.copytree(
    repo_root / "src",
    build_src / "src",
    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.egg-info"),
)

wheel_dir = work_dir / "wheels"
wheel_dir.mkdir(parents=True, exist_ok=True)

res = subprocess.run(
    [
        sys.executable,
        "-c",
        (
            "from setuptools import build_meta; "
            "import sys; "
            "print(build_meta.build_wheel(sys.argv[1]))"
        ),
        str(wheel_dir),
    ],
    cwd=build_src,
    capture_output=True,
    text=True,
)
if res.returncode != 0:
    print("Error: Failed to build clfly wheel.", file=sys.stderr)
    if res.stdout:
        print(res.stdout, file=sys.stderr)
    if res.stderr:
        print(res.stderr, file=sys.stderr)
    sys.exit(res.returncode)

wheels = sorted(wheel_dir.glob("*.whl"))
if not wheels:
    print("Error: Wheel build completed without producing a .whl file.", file=sys.stderr)
    sys.exit(1)

with zipfile.ZipFile(wheels[0]) as zf:
    zf.extractall(staging_dir)
PY

  chmod 0755 "${STAGING_DIR}"
  rm -rf "${SITE_DIR}"
  mv "${STAGING_DIR}" "${SITE_DIR}"
  IMPORT_PATH="${SITE_DIR}"
fi

mkdir -p "${BIN_DIR}"
TMP_BIN="$(mktemp "${BIN_DIR}/.clfly.XXXXXX")"
"${PYTHON_ABS}" - "${TMP_BIN}" "${PYTHON_ABS}" "${IMPORT_PATH}" <<'PY'
import os
import pathlib
import sys

out_path = pathlib.Path(sys.argv[1])
python_abs = sys.argv[2]
import_path = sys.argv[3]

shebang = "#!/usr/bin/env python3" if any(ch.isspace() for ch in python_abs) else f"#!{python_abs}"
script = (
    f"{shebang}\n"
    '"""Console script launcher for clfly."""\n'
    "\n"
    "import sys\n"
    "\n"
    f"sys.path.insert(0, {import_path!r})\n"
    "\n"
    "from clfly.cli import main\n"
    "\n"
    'if __name__ == "__main__":\n'
    "    main()\n"
)
out_path.write_text(script, encoding="utf-8")
os.chmod(out_path, 0o755)
PY
mv "${TMP_BIN}" "${TARGET_BIN}"

echo "Installed clfly (${MODE} mode) to ${TARGET_BIN}"
if [[ "${MODE}" == "wheel" ]]; then
  echo "Package files: ${SITE_DIR}"
else
  echo "Source path: ${IMPORT_PATH}"
fi

case ":${PATH}:" in
  *":${BIN_DIR}:"*)
    ;;
  *)
    echo ""
    echo "Warning: ${BIN_DIR} is not currently on your PATH."
    echo "Add it to your shell profile:"
    echo "  bash/zsh: export PATH=\"${BIN_DIR}:\$PATH\""
    echo "  fish:     fish_add_path ${BIN_DIR}"
    ;;
esac

echo ""
echo "Try: clfly --demo"
