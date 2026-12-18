## Server bootstrap script and deploy docs

**What changes for a customer:** nothing directly. It makes standing up the production server repeatable and safe, on a new dedicated VPS.

### Changes
- `omniflow-deploy/bootstrap-server.sh` (new): fresh Ubuntu 24.04+ root bootstrap. Idempotent, `--dry-run`, refuses (exit 1, changes nothing) if nginx/apache2/mysql/mariadb is active or anything listens on 80/443/3306. apt upgrade, 4 GB swap only if none, Docker Engine + Compose v2 from Docker's apt repo, git, fail2ban, ufw (22/80/443 only), unattended security upgrades, summary at the end. No secrets. Does not touch SSH config.
- `omniflow-deploy/update.sh` (reviewed, fixed): stops if `git merge --ff-only` fails (explicit message, nothing rebuilt); seeds only with `--seed`; rejects unknown options; prints the commit before and after; checks `.env.prod` exists; whole body is in a function and the script exits after it, because bash reads scripts incrementally and the merge can rewrite `update.sh` mid-run.
- `tests/validate_deploy_files.sh`: syntax check of both scripts, shellcheck (if installed), static assertions (ports checked, refuse list, ufw only 22/80/443, ff-only, seed gate, no secret-like strings, unknown option exit 2).
- `docs/deploy/HOSTINGER_DEPLOY_PLAN.md`: target is a new dedicated VPS, KVM 2 minimum / KVM 4 recommended, step 0.5 = bootstrap, "changing things after the first upload" table kept, shared-server IP removed.
- `MANUAL_STEPS.md`, `RUNBOOK.md`: aligned (bootstrap step, `update.sh` section).

### Not done
- Neither script has run on a real VPS. `bootstrap-server.sh` real (non dry-run) path is untested.
- Hostinger plan specs (KVM 2/4 = 2 vCPU 8 GB / 4 vCPU 16 GB) are from memory: unverified, confirm in hPanel.
- Container count is 17 long-running (+2 one-shot), not "about 12" as the brief said; doc states the real number.
- Docker-published ports bypass ufw; compose publishes only 80/443 (monitoring is bound to 127.0.0.1). Documented in the script summary.

### Tests run
- `bash -n` and `shellcheck 0.12.0` on both scripts: pass.
- `bootstrap-server.sh --dry-run` inside a throwaway `ubuntu:24.04` container: prints the full plan, rc 0; with a listener on :80 it refuses, rc 1.
- `tests/validate_deploy_files.sh`: the new sections pass. The later YAML section could not run on this Windows machine (python cp1252 decode error reading a monitoring file, unrelated to this change); compose checks not re-verified here, CI/Linux should.

### Deploy notes
Run `./bootstrap-server.sh --dry-run` first on the new VPS.

### Open questions
- Which VPS plan will actually be ordered (KVM 2 vs 4)?
- Off-host backup destination is still undecided (MANUAL_STEPS section A).

Generated with Claude Code
