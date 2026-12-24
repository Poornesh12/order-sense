# Toolset changelog

`TOOLSET_VERSION` (in `app/agent/tools/versioning.py`) is a hash of every tool's name, kind, description
and argument schema. It is stored on each assistant turn and in eval reports so results can be compared
across versions.

When you change a tool's description or schema, or add or remove a tool, the unit test
`test_toolset_version_is_in_changelog` fails. Add an entry at the top of the list below with the new hash
(printed by the failing test) and say what changed and why. Then re-run the eval suite against the baseline.

## Versions

- `24a6a48e791b` (2026-12-24): baseline: the 15 tools from spec 03.
