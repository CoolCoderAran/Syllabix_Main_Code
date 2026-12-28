-- 0019_todo_imports: which tasks came from Microsoft To Do (todo_import.py), so that the next import only brings what is new, and the
-- Microsoft account that was used last, so that nobody has to pick it again. No key to that account is stored. Additive only.
CREATE TABLE IF NOT EXISTS todo_imports (
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    todo_id TEXT NOT NULL,                                                  -- its number at Microsoft
    task_id BIGINT REFERENCES planner_tasks(id) ON DELETE SET NULL,         -- NULL: cleared for good here. It doesn't come again
    PRIMARY KEY (user_id, todo_id)
);
CREATE INDEX IF NOT EXISTS idx_todo_imports_task ON todo_imports (task_id);
ALTER TABLE users ADD COLUMN IF NOT EXISTS todo_account TEXT;
