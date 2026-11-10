# Reference-baseline transition — 2026-11-02

- User approved preserving the predecessor and investigating a separate DSH + MaiBot integration.
- Old autonomy run `8e034ff9-c74a-41b6-8d12-37400c34e4dd` stopped by the existing durable CLI. All three worker results returned; process exited 0. Its scheduler dispatched zero goals during that run. Old Dashboard process was stopped through its owned terminal session. Local llama-server is retained for possible reuse.
- Files changed for preservation: AGENTS.md, docs/project/STATUS.md, docs/project/REFERENCE_BASELINE_2026-11-02.md, this handoff. No old implementation is removed, reset, reorganized or overwritten.
- Git HEAD is 573460b460ed8aa2f0a5157a690129cb80085eb1; substantial modified/untracked implementation exists beyond it. The archive must capture working tree and .git, with a separate SQLite backup verified by integrity_check.
- Latest old integration evidence remains 115 focused tests for M18I. No new full regression run was performed for preservation. The pending real WPF gate and uncertain action remain unresolved; preservation is not completion.
- New active directory: E:\codexworkspace\desktop-assistant. DSH/MaiBot compatibility work is delegated there with separate upstream checkouts and no credential copying. No public/persistence interface of the predecessor changes in this transition.
- Next: verify snapshot hash, archive contents and database integrity, then build only the new integration adapter selected by actual upstream interfaces. Restore by extracting the reference archive into a separate directory and selecting the standalone consistent database backup; never restore over live work.
