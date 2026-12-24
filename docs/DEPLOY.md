# Deploying

A tag `vX.Y.Z` runs `.github/workflows/release.yml`:

1. **verify**: the tag must equal the `version` in `pyproject.toml`; lint and the unit and leakage tests run.
2. **publish**: the API image (`Dockerfile`) is pushed to `ghcr.io/<owner>/<repo>-api` tagged `X.Y.Z` and `sha-<short>`, with a provenance attestation.
3. **deploy**: the workflow calls the host's deploy hook with the image digest, then polls `/health` until it reports the released commit.

Nothing is built or pushed by hand.

## One-time setup (Render free tier)

1. Make the package public after the first publish (GitHub profile, Packages, `<repo>-api`, Package settings), so the host can pull without credentials.
2. In Render, create a **Web Service from an existing image** pointing at `ghcr.io/<owner>/<repo>-api`. The container listens on `PORT`, 8000 by default. Set `PITWALL_ENV=production`, `PITWALL_LIVE_API_KEY` and `PITWALL_ALLOWED_ORIGINS` on the service.
3. Copy the service's deploy hook URL into a repository secret `RENDER_DEPLOY_HOOK_URL`, in an environment named `production`.
4. Set the repository variable `PITWALL_API_URL` to the service URL.
5. Bump `version` in `pyproject.toml`, commit, then `git tag vX.Y.Z && git push --tags`.

## Trade-offs of this target

- Free web services sleep after idle time and need about a minute to wake. The health poll waits for that, and the demo's first request will too.
- The host pulls the image on request (the hook), so the running container always matches a published digest. Rolling back means pushing a new patch tag, or redeploying an older digest from the Render dashboard.
- A promotion changes the champion but not the published numbers or the hosted demo. After one, run `python scripts/reproduce.py` and `python scripts/export_demo.py`, and commit the result.
- The image bundles `artifacts/champion`. Promote a new champion through the retrain workflow before tagging if the served model should change.
- A self-hosted alternative is the same image with `docker compose` and a pull-based updater such as Watchtower. It is free and needs a machine that stays on.

## Not yet tested

The workflow has not run. The `imgURL` query parameter on the deploy hook, and the package visibility step, should be confirmed on the first tag, ideally against a throwaway service first.
