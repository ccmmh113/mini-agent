# Contributing

## CLI UI Guidelines

- Put reusable terminal rendering in `mini_agent/ui/`.
- Use `Panel`, `Table`, badges, and renderer classes instead of direct ANSI strings in `cli.py`.
- Keep `console.py` as a compatibility entrypoint for `AgentConsoleRenderer`.
- Add or update tests for new terminal output in `tests/test_ui_components.py`, `tests/test_console.py`, or `tests/test_cli_ui_refactor.py`.
- Do not reintroduce `Colors`, `print_panel`, `label`, or other legacy UI helpers in `cli.py`.
