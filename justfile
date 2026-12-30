set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

lint:
    uv run ruff format
    uv run ruff check --fix
    uv run python -m ziglang fmt native/build.zig
    uv run pyrefly check

test *args:
    uv run pytest tests {{args}}
