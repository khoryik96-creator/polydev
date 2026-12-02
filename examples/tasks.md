# Example tasks

```powershell
polydev scan "C:\\path\\to\\HiringPlug"
polydev plan "C:\\path\\to\\HiringPlug" "Review the auth flow, propose a migration-safe refactor, and identify missing tests"
polydev run "C:\\path\\to\\GQA" "Fix a failing Go API handler, add a regression test, and review TypeScript client types"
```

`plan` uses the model but explicitly forbids write/check tools. `run` has an approval gate for every write and only runs tests if `--allow-exec` is specified. Inspect `git status` and commit to a dedicated branch first.
