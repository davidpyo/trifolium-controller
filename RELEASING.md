# Releasing

Merging to `main` releases nothing. Pushing a version tag does. Every version goes out as a release candidate first, and the full release is the same commit as a candidate that passed.

| Tag | Makes | Console |
|---|---|---|
| `v2.4.0-rc.1` | a GitHub prerelease | [/prerelease/](https://davidpyo.github.io/trifolium-controller/prerelease/) |
| `v2.4.0` | the full release | [the site](https://davidpyo.github.io/trifolium-controller/), and the wiki |

Each console is built from its own tag, so a candidate never changes the released site.

## Steps

1. **Bump the version** in a PR: `trifolium/src/global.h` and `trifolium/src/CONFIGURATION.h`, both to `2.4.0`. The candidate number goes in the tag only.
2. **Tag the candidate** once that is on `main`:
   ```
   git switch main && git pull
   git tag v2.4.0-rc.1 && git push origin v2.4.0-rc.1
   ```
   The **Release and site** workflow tests it, builds it, makes the prerelease and updates `/prerelease/`.
3. **Test it.** Save a full backup, flash it from `/prerelease/`, and walk `trifolium/tests/bench/bench_acceptance.py`. The boot splash and **About** screen show `v2.4.0-rc.1`. The console shows `2.4.0`, since the number the firmware reports over USB carries no `-rc.N`.
4. **If it needs a fix**, merge the fix to `main` and tag `v2.4.0-rc.2`. If `main` has since gained work that should wait, branch from the candidate's tag, fix it there, tag that commit, and bring the fix to `main` as well.
5. **Release it** by tagging the last candidate's commit:
   ```
   git tag v2.4.0 v2.4.0-rc.2^{} && git push origin v2.4.0
   ```
   The site and wiki update, and `/prerelease/` says there is nothing to test until the next candidate.

## Good to know

- The workflow refuses a tag that does not match `global.h`, and a full release whose commit was not published as a candidate. That includes hotfixes.
- A console or wiki fix reaches users with the next release, so a fix that cannot wait needs a patch version of its own.
- Push tags rather than using **Draft a new release**, which makes a release with no firmware attached.
- Do not move a tag that has been released. Make the next candidate instead.
- If a tag's run fails for a reason outside the code, re-run it from the Actions tab.
- To redeploy the site and wiki alone: Actions > Release and site > Run workflow, on `main`.
