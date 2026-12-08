## 7. Merge conflicts: resolve in place
- A `dirty` PR: the merger / reviewer merges `origin/dev` into the PR branch (or `update-branch`), resolves conflicts keeping both sides' intent, re-runs the tests and pushes. Close + redo only when the resolution would touch > 50 lines or change the other PR's behaviour.
- A `dirty` fork PR is never closed and redone: resolve in place when the contributor allows maintainer edits, otherwise ask the contributor on the PR to merge `dev` (`rules_patrol.md` section 14).
