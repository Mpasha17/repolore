"""Collect raw real history for eval generation (cached by eval.github)."""
from __future__ import annotations

from .github import GitHub

PR_QUERY = """
query($owner:String!,$name:String!,$cursor:String){
 repository(owner:$owner,name:$name){
  pullRequests(states:MERGED, first:50, after:$cursor, orderBy:{field:CREATED_AT, direction:DESC}){
   pageInfo{hasNextPage endCursor}
   nodes{ number title body mergedAt url
     author{login}
     mergeCommit{oid}
     closingIssuesReferences(first:10){nodes{number title url body}}
     files(first:30){nodes{path additions deletions}}
   }
  }
 }
}
"""

BLAME_QUERY = """
query($owner:String!,$name:String!,$expr:String!,$path:String!){
 repository(owner:$owner,name:$name){
  defaultBranchRef{name target{oid}}
  object(expression:$expr){
   ... on Commit {
    blame(path:$path){
     ranges{ startingLine endingLine commit{ oid author{ user{login} name } } }
    }
   }
  }
 }
}
"""


def merged_prs(gh: GitHub, repo: str, max_pages: int = 40) -> list[dict]:
    owner, name = repo.split("/")
    out, cursor = [], None
    for _ in range(max_pages):
        d = gh.graphql(PR_QUERY, {"owner": owner, "name": name, "cursor": cursor})
        prs = d["data"]["repository"]["pullRequests"]
        out.extend(prs["nodes"])
        if not prs["pageInfo"]["hasNextPage"]:
            break
        cursor = prs["pageInfo"]["endCursor"]
    return out


def blame(gh: GitHub, repo: str, path: str, ref: str = "main") -> dict:
    owner, name = repo.split("/")
    d = gh.graphql(BLAME_QUERY, {"owner": owner, "name": name, "expr": ref, "path": path})
    return d["data"]["repository"]
