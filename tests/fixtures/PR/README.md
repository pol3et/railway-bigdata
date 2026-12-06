All PR test passages, identities, provider replies and reviewer returns are synthetic.
The real source is never copied into this directory. Tests use the N and AR
canonical-publication fixtures and the real gateway, ledger and review intake.
They do not count as an integrated authentic project or a completed real task.

Docker preparation (no image builds): `compose.project-real.yaml` reuses
`b-page-qual-runner:local`. PR_DATA must be on the mounted T9 and contain README.md.
The test and document services are disposable test runners, not added production services.

For contract TypeScript checks, reuse the compiler from `railway-engine-web:local`:

```sh
test -f "<data-root>/README.md"
mkdir -p "$PR_DATA/tools/bin" "$HOME/.cache/agents/project-real/home"
docker create --name b-project-real-tools --label com.docker.compose.project=b-project-real railway-engine-web:local
docker cp b-project-real-tools:/usr/local/bin/node "$PR_DATA/tools/bin/node"
docker cp b-project-real-tools:/app/node_modules/typescript "$PR_DATA/tools/typescript"
docker rm b-project-real-tools
ln -sf ../typescript/bin/tsc "$PR_DATA/tools/bin/tsc"
```

This is a lane-only reuse of existing tools on T9. No node_modules, package cache,
model weights or media are stored under .ship. Production image selection and
full-stack startup remain the platform owner's responsibility.
