Vendored Codex app-server JSON schemas for the offline tests.

CLI version: codex-cli 0.166.0

Generation command (run offline, with an empty CODEX_HOME so that no user
configuration is read; no network request and no model turn):

  CODEX_HOME=<empty-temporary-directory> codex app-server generate-json-schema --out <bundle-directory> --experimental

Only the files that the tests load are vendored, at the same relative paths
as in the generated bundle. The other generated files are not stored here.

Consumers:
- tests/unit/test_codex_app_server_client.py: response schemas for the
  decline/fallback payloads.
- tests/unit/test_codex_method_policy.py: request params schemas for the
  allowed parameter keys.

AGENT_HARNESS_CODEX_SCHEMA_DIR, when set, replaces this directory with another
generated bundle.
