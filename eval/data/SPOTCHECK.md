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
