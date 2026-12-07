# Trigger evals

`trigger_cases.json` lists prompts that must load this skill (`positive`) and prompts that must not (`negative`, each with the `owner` that should handle it instead). They check the `description` in `SKILL.md`: that is the only text Claude Code reads when it decides whether to load a skill.

Run them after changing the description:

```bash
python .github/scripts/trigger_eval.py                 # each prompt once, on haiku
python .github/scripts/trigger_eval.py --runs 3 --json # three runs per prompt, JSON result
```

Each prompt runs through `claude -p` in an empty temporary folder, with this repository loaded as a plugin (`--plugin-dir`), only the Skill tool available, no MCP servers and no user or project settings. A prompt counts as a hit when the model calls the Skill tool for this skill. The script prints the hit rate on positive prompts and the false-trigger rate on negative ones.

It calls the model, so it uses your Claude Code login and usage, and it is not part of CI. It needs a logged-in `claude` CLI (`--claude PATH` or `CLAUDE_BIN` when it is not on `PATH`). The offline tests in `tests/test_trigger_eval.py` check the parser and this file without calling anything.

## Rejected description changes

Append-only: a description change that lowered the hit rate or raised false triggers, with the date and the numbers, so it is not tried again.

| Date | Change | Hit rate | False triggers | Why rejected |
| --- | --- | --- | --- | --- |
