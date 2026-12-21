---
name: test-engineering
description: Use for every new feature or bug fix in PyVaultP2P to add a fast deterministic test, an integration case and a failure case.
---
1. Write a fast unit test (no network), an integration test (loopback service, real transports) and at least one failure case.
2. Use tmp_path, port 0, asyncio timeouts and a cleanup assertion (no rooms or relay sessions left).
3. Mark large or long tests `@pytest.mark.slow`, and anything needing a tunnel or second device `@pytest.mark.external`.
4. Run the affected file, then `uv run pytest -q -m "not slow and not external"`.
5. Record the results in docs/test_results.md with date, OS and command.
