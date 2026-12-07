#!/bin/zsh
cd -- "${0:A:h}"
for py in "$PWD/.venv/bin/python3" /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3 "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"; do
  if [[ -x "$py" ]] && "$py" -c 'import openpyxl' 2>/dev/null; then
    "$py" local_launcher.py "$@"
    exit $?
  fi
done
echo 'Не найден Python с openpyxl. См. инструкцию Локальная работа.md.'
read '?Нажмите Enter для выхода.'
