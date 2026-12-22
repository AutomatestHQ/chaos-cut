# ROLLBACK log - <task> (started <date time zone>)
Code, venvs, and git checkouts live under `~/<workdir>/` (ext4); large models, caches, and outputs live under `<large-data-root>/<path-relative-to-home>/`. Full rollback of task-exclusive dirs: `rm -rf ~/<workdir> <large-data-root>/<path-relative-to-home>` (never `rm -rf` shared cache roots such as `.cache/huggingface` or `.cache/uv`; remove only task-exclusive subdirs).
No sudo, no system packages, no config outside those directories. Resident services are only stopped and started at user level, never disabled or edited.

| # | Time | Change | Rollback |
|---|------|--------|----------|
| 1 | <hh:mm> | Created `~/<workdir>/{logs,venvs,scripts}` and task-exclusive `<large-data-root>/<path-relative-to-home>/{models,caches,outputs}` | rm -rf ~/<workdir> <large-data-root>/<path-relative-to-home> (task-exclusive dirs only) |
| 2 | <hh:mm> | venv venvs/<name> + pip <packages> | rm -rf ~/<workdir>/venvs/<name> |
| 3 | <hh:mm> | Downloaded <model> (<licence>, <size>) to <large-data-root>/<path-relative-to-home>/models/ | rm -rf <large-data-root>/<path-relative-to-home>/models/<model> |

## Resident service pause (approved by the owner on <date>)
- STOP: `systemctl --user stop <service>`  RESTORE: `systemctl --user reset-failed <service>; systemctl --user start <service>`, then `curl -s <health url>`.
- Downtime per session: logs/service_downtime.log. Total today: <s>.

## Final state (<time>)
- <service>: running, health OK on <address>.
- Nothing changed outside `~/<workdir>` and `<large-data-root>/<path-relative-to-home>`.
