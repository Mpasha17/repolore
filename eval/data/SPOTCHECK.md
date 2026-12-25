# Manual spot-check of the eval set

20 items (spread across both repos and all four categories) were checked by hand against
GitHub on 2026-12-25, using the GitHub API responses for each source URL and, for the
blame items, an independent local `git blame` of the same commit.

Problems found and fixed while building (before this final set was frozen):

- Changelog headings for pre-releases (`## 0.13.0.dev1`) were parsed as `0.13.0`. Fixed the
  heading parser and excluded bullets that first shipped in a pre-release.
- A bullet citing another repository (`Pull encode/httpcore#81`) was turned into gold `pr:81`
  of httpx. Cross-repo references are now ignored.
- Leftover `(Pull ).` / `. ,.` fragments in release questions after stripping references. Fixed.

| item | gold | what was checked | result |
|---|---|---|---|
| click-why-000 | pr:3896, issue:2110 | PR merged; touches src/click/testing.py; PR/commits reference issue 2110 | ok |
| click-why-006 | pr:2796, issue:605 | PR merged; touches src/click/types.py; body mentions #605 | ok |
| click-why-013 | pr:2084, issue:2072 | PR merged; touches src/click/core.py; body mentions #2072 | ok |
| click-why-019 | pr:1549, issue:1548 | PR merged; touches src/click/core.py; body mentions #1548 | ok |
| httpx-why-055 | pr:3412, issue:3411 | PR merged; touches httpx/_decoders.py; body mentions #3411 | ok |
| httpx-why-061 | pr:1469, issue:1468 | PR merged; touches httpx/_transports/wsgi.py; body mentions #1468 | ok |
| httpx-why-067 | pr:1099, issue:1043 | PR merged; touches httpx/_client.py; body mentions #1043 | ok |
| httpx-why-073 | pr:573, issue:571 | PR merged; touches httpx/utils.py; body mentions #571 | ok |
| click-release-040 | release:8.5.1, pr:3805 | bullet is under `## Version 8.5.1`; #3805 is a PR | ok |
| click-release-045 | release:8.1.7, pr:2581 | bullet is under `## Version 8.1.7`; #2581 is a PR | ok |
| click-release-050 | release:8.0.0, issue:1271 | bullet is under `## Version 8.0.0` | ok |
| httpx-release-090 | release:0.29.0, pr:3699 | bullet is under `## 0.29.0` | ok |
| httpx-release-094 | release:0.18.1, pr:1607 | bullet is under `## 0.18.1` | ok |
| click-owner-031 | person:davidism | GitHub blame 415 lines; local git blame 415 lines by davidism | ok |
| click-owner-035 | person:davidism | GitHub blame 338 lines; local git blame 338 lines by davidism | ok |
| httpx-owner-082 | person:lovelydinosaur | GitHub blame 1375 lines; local git blame 1375 lines by tom@tomchristie.com | ok |
| click-revert-026 | commit d0368817, commit e2bddbc8 | revert message says "This reverts commit e2bddbc8..." | ok |
| click-revert-028 | commit bb7be1f6, commit 6c4a77ba | revert message says "This reverts commit 6c4a77ba..." | ok |
| httpx-revert-079 | commit bddd774c, commit 4cbf13ec, pr:2539 | revert message matches; PR 2539 merged | ok |
| click-revert-027 | commit 8ee83ddb, commit fbdd4340 | revert message says "This reverts commit fbdd4340..." | ok |

No item in this sample had to be dropped. In addition, every item in the set was checked
mechanically (`/workspace` scratch script): merged state and touched file for why-items,
changelog heading for release-items, `This reverts commit` SHA for revert-items, and all 17
blame items were recomputed with local `git blame` (all top authors and line counts matched).

## Second, independent hand-check (eval/app worker, 2026-12-25)

A different sample of 20 items was checked against the live GitHub API (PR merged state, files
touched by the PR, PR body / closing commit referencing the issue, issue title), the changelog
headings in the real clones, the revert commit messages, and GitHub's own blame (GraphQL
`blame` with the author login) for the ownership items.

| item | gold | what was checked | result |
|---|---|---|---|
| click-why-002 | pr:3404, issue:3403 | PR merged, touches src/click/core.py, body links issue 3403, issue timeline shows it connected | ok |
| click-why-008 | pr:2729, issue:2705 | PR merged, touches src/click/testing.py, body "fixes #2705" | ok |
| click-why-016 | pr:1830, issue:1096 | PR merged, touches src/click/utils.py, body "fixes #1096" | ok |
| click-why-022 | pr:1136, issue:495 | PR merged, touches click/_winconsole.py, body "Fixes #495" | ok |
| click-why-025 | pr:874, issue:873 | PR merged, touches click/core.py, body "Fixes: #873" | ok |
| httpx-why-057 | pr:2535, issue:2532 | PR merged, touches httpx/_utils.py, body "Closes #2532" | ok |
| httpx-why-063 | pr:1266, issue:1210 | PR merged, touches httpx/_content_streams.py, body "Closes #1210" | ok |
| httpx-why-069 | pr:826, issue:824 | PR merged, touches httpx/_client.py, body "Closes #824" | ok |
| httpx-why-075 | pr:377, issue:376 | PR merged, touches httpx/client.py, body "Closes #376" | ok |
| httpx-why-078 | pr:162, issue:141 | PR merged, touches httpx/exceptions.py, timeline cross-references 162 | ok |
| click-release-043 | release:8.2.2, issue:2952, pr:2956 | bullet under `## Version 8.2.2`; refs exist | ok |
| click-release-048 | release:8.0.0, pr:1100 | bullet cites `{issue}`1100``, but pallets/click#1100 is the PR "use pallets-sphinx-themes"; the open-interval work is issue #1110 / PR #1303 | **bad gold reference, dropped** |
| click-release-053 | release:7.0, pr:684 | bullet under `## Version 7.0`; tag 7.0 exists (no GitHub release object, the tag page loads) | ok |
| httpx-release-092 | release:0.23.2, pr:2463 | bullet under `## 0.23.2`; PR merged | ok |
| httpx-release-099 | release:0.13.0, pr:804, pr:963 | bullet under `## 0.13.0`; both PRs merged | ok |
| click-owner-033 | person:amy-lei | GitHub blame at 433aba86a6: amy-lei 364 of 803 lines | ok |
| click-owner-038 | person:kdeldycke | GitHub blame at 433aba86a6: kdeldycke 70 of 102 lines | ok |
| httpx-owner-086 | person:lovelydinosaur | GitHub blame at e347fb5e93: lovelydinosaur 191 of 300 lines | ok |
| click-revert-029 | commit 0d1b8eab4d, commit e798f64ffd | revert message "This reverts commit e798f64f..." plus the recorded reason | ok |
| httpx-revert-081 | commit 86a0eb0268, commit 71cbde8ba4, pr:423 | revert message matches; PR 423 "Revert PR #369" merged as 86a0eb0268 | ok |

In addition, all 17 ownership items were recomputed from GitHub's blame API and every top author
matched the gold login, every release bullet was confirmed to sit under the gold version heading,
and every why item was checked for a merged PR touching the named file (click-why-001 links its
issue through the commit message "Closes #2877" of PR #3642).

Changes after this check:

- Dropped `click-release-048` (wrong gold reference, see above). The set now has 103 items.
- The 17 ownership items had a blame URL for the file but no source URL for the gold `person:` id.
  Added `{"id": "person:<login>", "url": "https://github.com/<login>"}` to each, so every gold id
  now has a source id and URL.
