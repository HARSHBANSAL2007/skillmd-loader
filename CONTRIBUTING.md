# Contributing

Use Python 3.11 or later in a virtual environment:

~~~sh
python -m pip install -e ".[test]"
python -m pytest --cov=skillmd_loader --cov-report=term-missing
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
~~~

Use small original fixtures that run from a temporary directory. Avoid fixtures
that depend on user-installed tools, local credentials, or an installed skills
collection. Document changes to supported inputs, diagnostics, or filesystem
assumptions. Prefer targeted regressions for boundary and failure cases.

Use the CI matrix to confirm Windows, Linux, and macOS behavior. Some symlink
tests require privileges or filesystem features that are unavailable on certain
hosts. Follow the private reporting guidance in [SECURITY.md](SECURITY.md) for
security issues.

Document the source and license of any third-party material in your contribution
and preserve its required notices.
