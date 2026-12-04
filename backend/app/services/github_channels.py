import re
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from app.services.githubSearch import (
    ACCEPT_JSON,
    ACCEPT_TEXT_MATCH,
    GithubAuthError,
    GithubQuerySyntaxError,
    github_client,
)
from app.services.github_client import BUCKET_CORE, BUCKET_SEARCH
from app.utils import gen_md5, get_logger
from app.utils.time import parse_datetime

logger = get_logger()

CHANNEL_CODE = "code"
CHANNEL_COMMIT = "commit"
CHANNEL_ISSUE = "issue"
CHANNEL_REPO = "repo"
CHANNEL_GIST = "gist"

VALID_CHANNELS = (
    CHANNEL_CODE,
    CHANNEL_COMMIT,
    CHANNEL_ISSUE,
    CHANNEL_REPO,
    CHANNEL_GIST,
)
VALID_CHANNEL_SET = set(VALID_CHANNELS)

MAX_COMMIT_DIFF_FETCHES = 15
MAX_COMMIT_DIFF_CHARS = 32768
MAX_GIST_USERS = 10
MAX_GIST_DETAIL_FETCHES = 15
MAX_GIST_FILE_BYTES = 128 * 1024

_DOMAIN_TOKEN_RE = re.compile(
    r"\b([a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?\.(?:[a-zA-Z0-9\-]{1,61}\.)*"
    r"(?:com|cn|org|net|edu|gov|io|co|cc|me|top|xyz|vip|ltd|site|tech|online|store|pro|club|app|dev|cloud|ai|tv|hk|tw|jp|uk|us|de|fr|info|biz|xin|example|corp|internal|local))\b",
    re.IGNORECASE,
)
_ORG_QUAL_RE = re.compile(r"(?:^|\s)org:([A-Za-z0-9._-]+)", re.IGNORECASE)
_USER_QUAL_RE = re.compile(r"(?:^|\s)user:([A-Za-z0-9._-]+)", re.IGNORECASE)
_COMMIT_QUAL_RE = re.compile(
    r"(?:^|\s)(?:author-email|committer-email|author|committer|author-name|committer-name|merge|hash|tree|parent):",
    re.IGNORECASE,
)
_STRIP_CODE_ONLY_QUALS_RE = re.compile(
    r"(?:^|\s)-?(?:language|extension|filename|path|in|size|fork):(?:\"[^\"]*\"|\S+)",
    re.IGNORECASE,
)


def normalize_channels(raw_channels: Any) -> List[str]:
    """Normalize channel list against VALID_CHANNELS, defaulting to ['code']."""
    if not raw_channels:
        return [CHANNEL_CODE]
    if isinstance(raw_channels, str):
        raw_list = [part.strip().lower() for part in re.split(r"[,;\s]+", raw_channels) if part.strip()]
    elif isinstance(raw_channels, (list, tuple, set)):
        raw_list = [str(item or "").strip().lower() for item in raw_channels]
    else:
        return [CHANNEL_CODE]

    cleaned: List[str] = []
    for ch in raw_list:
        if ch in VALID_CHANNEL_SET and ch not in cleaned:
            cleaned.append(ch)
    return cleaned or [CHANNEL_CODE]


def extract_domain_hint(text: str) -> str:
    """Extract a clean domain token from a target expression or keyword (if any)."""
    raw = (text or "").strip()
    if not raw:
        return ""
    m = _DOMAIN_TOKEN_RE.search(raw)
    return m.group(1).lower() if m else ""


def extract_org_and_users(text: str) -> Tuple[List[str], List[str]]:
    raw = text or ""
    orgs = list(dict.fromkeys(m.group(1) for m in _ORG_QUAL_RE.finditer(raw)))
    users = list(dict.fromkeys(m.group(1) for m in _USER_QUAL_RE.finditer(raw)))
    return orgs, users


def _strip_code_only_qualifiers(query: str) -> str:
    cleaned = _STRIP_CODE_ONLY_QUALS_RE.sub(" ", query or "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _format_iso_date(raw_date: str) -> str:
    if not raw_date:
        return ""
    try:
        return str(parse_datetime(raw_date))
    except Exception:
        return str(raw_date)


def _extract_repo_from_api_url(repo_url: str) -> str:
    if not repo_url:
        return ""
    path = urlparse(repo_url).path.strip("/")
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 3 and parts[0].lower() == "repos":
        return f"{parts[1]}/{parts[2]}"
    if len(parts) >= 2:
        return f"{parts[-2]}/{parts[-1]}"
    return path


def _join_text_matches(text_matches: Any) -> str:
    if not isinstance(text_matches, list) or not text_matches:
        return ""
    frags = []
    seen = set()
    for entry in text_matches:
        if not isinstance(entry, dict):
            continue
        frag = str(entry.get("fragment") or "").strip()
        if frag and frag not in seen:
            seen.add(frag)
            frags.append(frag)
    return "\n...\n".join(frags)


class GithubChannelFinding(object):
    """
    Unified finding object for non-code GitHub leak channels (commit / issue / repo / gist).
    Implements the same attribute/method contract as GithubResult for task & triage reuse.
    """

    def __init__(
        self,
        channel: str,
        repo_full_name: str,
        path: str,
        html_url: str,
        hash_md5: str,
        blob_sha: str = "",
        git_url: str = "",
        commit_date: str = "",
        content: str = "",
        snippet: str = "",
        matched_query: str = "",
        matched_intent: str = "",
        channel_meta: Optional[Dict[str, Any]] = None,
    ):
        self.channel = channel
        self.repo_full_name = repo_full_name
        self.path = path
        self.html_url = html_url
        self.git_url = git_url
        self.hash_md5 = hash_md5
        self.blob_sha = blob_sha
        self._commit_date = commit_date
        self._content = content
        self._snippet = snippet
        self.text_matches = []
        self.matched_query = matched_query
        self.matched_intent = matched_intent
        self.channel_meta = dict(channel_meta or {})
        self._scan_info = None

    @property
    def content(self) -> str:
        return self._content

    @property
    def text_match_snippet(self) -> str:
        return self._snippet

    @property
    def commit_date(self) -> str:
        return self._commit_date

    def human_content(self, keyword: str = "", fetch_full: bool = True) -> str:
        if self._snippet:
            return self._snippet
        lines = (self._content or "").splitlines()
        return "\n".join(lines[:20])

    def to_dict(self, include_commit_date: bool = True) -> Dict[str, Any]:
        item: Dict[str, Any] = {
            "channel": self.channel,
            "git_url": self.git_url,
            "html_url": self.html_url,
            "repo_full_name": self.repo_full_name,
            "path": self.path,
            "hash_md5": self.hash_md5,
            "blob_sha": self.blob_sha,
            "commit_date": self._commit_date if include_commit_date else "",
            "channel_meta": self.channel_meta,
        }
        if self.matched_intent:
            item["matched_intent"] = self.matched_intent
        if self.matched_query:
            item["matched_query"] = self.matched_query
        return item


def _fetch_commit_patch_diff(repo_full_name: str, sha: str) -> Tuple[str, List[str]]:
    """Fetch a commit's patch diff via Core API to expose deleted/added plaintext secrets."""
    if not repo_full_name or not sha:
        return "", []
    url = f"https://api.github.com/repos/{repo_full_name}/commits/{sha}"
    try:
        detail = github_client(url, bucket=BUCKET_CORE)
    except (GithubAuthError, GithubQuerySyntaxError):
        raise
    except Exception as exc:
        logger.warning("Failed to fetch commit diff %s@%s: %s", repo_full_name, sha[:7], exc)
        return "", []

    files = (detail or {}).get("files") or []
    patch_chunks: List[str] = []
    touched_files: List[str] = []
    total_len = 0
    for fobj in files:
        if not isinstance(fobj, dict):
            continue
        fname = str(fobj.get("filename") or "")
        status = str(fobj.get("status") or "")
        patch = str(fobj.get("patch") or "")
        if fname:
            touched_files.append(fname)
        if not patch:
            continue
        block = f"--- {fname} ({status}) ---\n{patch}"
        if total_len + len(block) > MAX_COMMIT_DIFF_CHARS:
            remaining = MAX_COMMIT_DIFF_CHARS - total_len
            if remaining > 64:
                patch_chunks.append(block[:remaining])
            break
        patch_chunks.append(block)
        total_len += len(block)
    return "\n".join(patch_chunks), touched_files[:15]


def search_github_commits(
    base_target: str,
    per_page: int = 30,
    ignored_repos: Optional[Set[str]] = None,
    skip_hashes: Optional[Set[str]] = None,
    fetch_diff: bool = True,
) -> Tuple[List[GithubChannelFinding], List[str]]:
    """
    Search GitHub commits via /search/commits (30 req/min search bucket):
    - Automatically derives `author-email:@domain` when target contains a domain,
      discovering employee personal repositories that may not mention the domain in code.
    - Also searches commit messages mentioning the target.
    - Fetches commit patch diffs for new non-ignored hits to catch deleted credentials.

    Returns: (findings, discovered_author_logins)
    """
    raw = _strip_code_only_qualifiers(base_target)
    if not raw:
        return [], []

    queries: List[Tuple[str, str]] = []
    if _COMMIT_QUAL_RE.search(raw):
        queries.append((raw, "commit_custom"))
    else:
        domain_hint = extract_domain_hint(raw)
        if domain_hint:
            queries.append((f"author-email:@{domain_hint}", "commit_author_email"))
        queries.append((raw, "commit_message"))

    ignored = ignored_repos or set()
    known_hashes = skip_hashes or set()
    findings: List[GithubChannelFinding] = []
    seen_hashes: Set[str] = set()
    discovered_users: List[str] = []
    diff_fetches = 0

    for q, intent in queries:
        data = github_client(
            "https://api.github.com/search/commits",
            params={"q": q, "sort": "committer-date", "order": "desc", "per_page": min(100, per_page), "page": 1},
            accept=ACCEPT_TEXT_MATCH,
            bucket=BUCKET_SEARCH,
        )
        for item in (data or {}).get("items") or []:
            if not isinstance(item, dict):
                continue
            sha = str(item.get("sha") or "").strip()
            repo_obj = item.get("repository") or {}
            repo_full_name = str(repo_obj.get("full_name") or "").strip()
            if not sha or not repo_full_name:
                continue

            h = gen_md5(f"commit:{repo_full_name}:{sha}")
            if h in seen_hashes:
                continue
            seen_hashes.add(h)

            if repo_full_name in ignored:
                continue

            author_user = (item.get("author") or {}).get("login") or ""
            if author_user and author_user not in discovered_users:
                discovered_users.append(author_user)

            if h in known_hashes:
                continue

            commit_obj = item.get("commit") or {}
            author_obj = commit_obj.get("author") or {}
            committer_obj = commit_obj.get("committer") or {}
            author_email = str(author_obj.get("email") or committer_obj.get("email") or "").strip()
            author_name = str(author_obj.get("name") or author_user or "").strip()
            message = str(commit_obj.get("message") or "").strip()
            commit_date = _format_iso_date(str(committer_obj.get("date") or author_obj.get("date") or ""))
            html_url = str(item.get("html_url") or f"https://github.com/{repo_full_name}/commit/{sha}")

            patch_text = ""
            touched_files: List[str] = []
            if fetch_diff and diff_fetches < MAX_COMMIT_DIFF_FETCHES:
                diff_fetches += 1
                patch_text, touched_files = _fetch_commit_patch_diff(repo_full_name, sha)

            header_lines = [
                f"Commit: {sha[:7]} | Author: {author_name} <{author_email}>",
                f"Message: {message}",
            ]
            if touched_files:
                header_lines.append(f"Files: {', '.join(touched_files[:6])}")

            full_content = "\n".join(header_lines)
            if patch_text:
                full_content += f"\n\n{patch_text}"

            # Concise display snippet prioritizing message + diff lines
            snippet_lines = list(header_lines)
            if patch_text:
                diff_preview = [
                    ln for ln in patch_text.splitlines()
                    if ln.startswith(("---", "+", "-")) and not ln.startswith(("+++", "--- a/"))
                ][:14]
                if diff_preview:
                    snippet_lines.append("")
                    snippet_lines.extend(diff_preview)
            snippet = "\n".join(snippet_lines)

            label_suffix = f" ({author_email})" if author_email else ""
            findings.append(
                GithubChannelFinding(
                    channel=CHANNEL_COMMIT,
                    repo_full_name=repo_full_name,
                    path=f"commit/{sha[:7]}{label_suffix}",
                    html_url=html_url,
                    git_url=str(item.get("url") or ""),
                    hash_md5=h,
                    blob_sha=sha,
                    commit_date=commit_date,
                    content=full_content,
                    snippet=snippet,
                    matched_query=q,
                    matched_intent=intent,
                    channel_meta={
                        "sha": sha,
                        "short_sha": sha[:7],
                        "author_login": author_user,
                        "author_name": author_name,
                        "author_email": author_email,
                        "files": touched_files,
                    },
                )
            )

    return findings, discovered_users


def search_github_issues(
    base_target: str,
    per_page: int = 30,
    ignored_repos: Optional[Set[str]] = None,
) -> List[GithubChannelFinding]:
    """Search public GitHub Issues & PRs via /search/issues (30 req/min search bucket)."""
    q = _strip_code_only_qualifiers(base_target)
    if not q:
        return []

    ignored = ignored_repos or set()
    data = github_client(
        "https://api.github.com/search/issues",
        params={"q": q, "sort": "updated", "order": "desc", "per_page": min(100, per_page), "page": 1},
        accept=ACCEPT_TEXT_MATCH,
        bucket=BUCKET_SEARCH,
    )

    findings: List[GithubChannelFinding] = []
    seen_hashes: Set[str] = set()
    for item in (data or {}).get("items") or []:
        if not isinstance(item, dict):
            continue
        number = item.get("number")
        repo_full_name = _extract_repo_from_api_url(str(item.get("repository_url") or ""))
        if not repo_full_name or number is None:
            continue
        if repo_full_name in ignored:
            continue

        h = gen_md5(f"issue:{repo_full_name}#{number}")
        if h in seen_hashes:
            continue
        seen_hashes.add(h)

        is_pr = "pull_request" in item
        kind_prefix = "pr" if is_pr else "issue"
        title = str(item.get("title") or "").strip()
        body = str(item.get("body") or "").strip()
        text_frag = _join_text_matches(item.get("text_matches"))
        updated_raw = str(item.get("updated_at") or item.get("created_at") or "")
        commit_date = _format_iso_date(updated_raw)
        author_login = str((item.get("user") or {}).get("login") or "")
        state = str(item.get("state") or "")
        html_url = str(item.get("html_url") or f"https://github.com/{repo_full_name}/issues/{number}")

        full_content = f"Title: {title}\nAuthor: {author_login} | State: {state}\n\n{body}"
        if text_frag and text_frag not in body:
            full_content += f"\n\n--- Matched Comments/Fragments ---\n{text_frag}"

        snippet_body = text_frag or "\n".join(body.splitlines()[:14])
        snippet = f"[{kind_prefix.upper()} #{number}] {title}\n{snippet_body}".strip()

        findings.append(
            GithubChannelFinding(
                channel=CHANNEL_ISSUE,
                repo_full_name=repo_full_name,
                path=f"{kind_prefix}#{number}",
                html_url=html_url,
                git_url=str(item.get("url") or ""),
                hash_md5=h,
                blob_sha=updated_raw,
                commit_date=commit_date,
                content=full_content,
                snippet=snippet,
                matched_query=q,
                matched_intent="issue_pr_leak",
                channel_meta={
                    "number": number,
                    "is_pr": is_pr,
                    "state": state,
                    "author_login": author_login,
                    "comments": int(item.get("comments") or 0),
                    "title": title[:200],
                },
            )
        )

    return findings


def search_github_repos(
    base_target: str,
    per_page: int = 30,
    ignored_repos: Optional[Set[str]] = None,
) -> List[GithubChannelFinding]:
    """Discover shadow / unofficial repositories via /search/repositories (30 req/min search bucket)."""
    q = _strip_code_only_qualifiers(base_target)
    if not q:
        return []

    ignored = ignored_repos or set()
    data = github_client(
        "https://api.github.com/search/repositories",
        params={"q": q, "sort": "updated", "order": "desc", "per_page": min(100, per_page), "page": 1},
        accept=ACCEPT_TEXT_MATCH,
        bucket=BUCKET_SEARCH,
    )

    findings: List[GithubChannelFinding] = []
    seen_hashes: Set[str] = set()
    for item in (data or {}).get("items") or []:
        if not isinstance(item, dict):
            continue
        repo_full_name = str(item.get("full_name") or "").strip()
        if not repo_full_name or repo_full_name in ignored:
            continue

        h = gen_md5(f"repo:{repo_full_name}")
        if h in seen_hashes:
            continue
        seen_hashes.add(h)

        desc = str(item.get("description") or "").strip()
        language = str(item.get("language") or "")
        stars = int(item.get("stargazers_count") or 0)
        forks = int(item.get("forks_count") or 0)
        topics = [str(t) for t in (item.get("topics") or []) if t][:10]
        pushed_raw = str(item.get("pushed_at") or item.get("updated_at") or "")
        commit_date = _format_iso_date(pushed_raw)
        homepage = str(item.get("homepage") or "").strip()
        html_url = str(item.get("html_url") or f"https://github.com/{repo_full_name}")
        owner_login = str((item.get("owner") or {}).get("login") or "")
        text_frag = _join_text_matches(item.get("text_matches"))

        lines = [
            f"Repository: {repo_full_name} (★ {stars} | Forks {forks} | Lang: {language or '-'})",
            f"Description: {desc or '-'}",
        ]
        if homepage:
            lines.append(f"Homepage: {homepage}")
        if topics:
            lines.append(f"Topics: {', '.join(topics)}")
        if text_frag:
            lines.append(f"Match: {text_frag}")
        snippet = "\n".join(lines)

        findings.append(
            GithubChannelFinding(
                channel=CHANNEL_REPO,
                repo_full_name=repo_full_name,
                path="<repository>",
                html_url=html_url,
                git_url=str(item.get("url") or ""),
                hash_md5=h,
                blob_sha=pushed_raw,
                commit_date=commit_date,
                content=snippet,
                snippet=snippet,
                matched_query=q,
                matched_intent="shadow_repo",
                channel_meta={
                    "stars": stars,
                    "forks": forks,
                    "language": language,
                    "archived": bool(item.get("archived")),
                    "fork": bool(item.get("fork")),
                    "topics": topics,
                    "homepage": homepage,
                    "owner_login": owner_login,
                },
            )
        )

    return findings


def search_org_member_gists(
    base_target: str,
    seed_users: Optional[List[str]] = None,
    ignored_repos: Optional[Set[str]] = None,
) -> List[GithubChannelFinding]:
    """
    Enumerate public Gists of GitHub organization public members or discovered employee accounts.
    GitHub Search API does not index Gists, so this uses Core API (5,000 req/hr).
    """
    orgs, explicit_users = extract_org_and_users(base_target)
    candidate_users: List[str] = []
    for u in list(explicit_users) + list(seed_users or []):
        cleaned = str(u or "").strip()
        if cleaned and cleaned not in candidate_users:
            candidate_users.append(cleaned)

    for org in orgs[:3]:
        try:
            members = github_client(
                f"https://api.github.com/orgs/{org}/public_members",
                params={"per_page": 30},
                accept=ACCEPT_JSON,
                bucket=BUCKET_CORE,
            )
            if isinstance(members, list):
                for m in members:
                    login = str((m or {}).get("login") or "").strip()
                    if login and login not in candidate_users:
                        candidate_users.append(login)
        except (GithubAuthError, GithubQuerySyntaxError):
            raise
        except Exception as exc:
            logger.warning("Failed to list public members for org %s: %s", org, exc)

    if not candidate_users:
        return []

    ignored = ignored_repos or set()
    findings: List[GithubChannelFinding] = []
    seen_hashes: Set[str] = set()
    detail_fetches = 0

    for login in candidate_users[:MAX_GIST_USERS]:
        try:
            gists = github_client(
                f"https://api.github.com/users/{login}/gists",
                params={"per_page": 10},
                accept=ACCEPT_JSON,
                bucket=BUCKET_CORE,
            )
        except (GithubAuthError, GithubQuerySyntaxError):
            raise
        except Exception as exc:
            logger.warning("Failed to list gists for user %s: %s", login, exc)
            continue

        if not isinstance(gists, list):
            continue

        for g in gists:
            if not isinstance(g, dict):
                continue
            gist_id = str(g.get("id") or "").strip()
            if not gist_id:
                continue
            repo_label = f"{login}/gist:{gist_id[:10]}"
            if repo_label in ignored:
                continue

            files_map = g.get("files") or {}
            if not isinstance(files_map, dict) or not files_map:
                continue

            # Fetch gist detail (via authenticated Core API) to obtain inline file contents
            if detail_fetches >= MAX_GIST_DETAIL_FETCHES:
                break
            detail_fetches += 1
            try:
                detail = github_client(
                    f"https://api.github.com/gists/{gist_id}",
                    accept=ACCEPT_JSON,
                    bucket=BUCKET_CORE,
                )
            except (GithubAuthError, GithubQuerySyntaxError):
                raise
            except Exception as exc:
                logger.warning("Failed to fetch gist detail %s: %s", gist_id, exc)
                continue

            desc = str((detail or g).get("description") or "").strip()
            updated_raw = str((detail or g).get("updated_at") or g.get("created_at") or "")
            commit_date = _format_iso_date(updated_raw)
            html_url = str((detail or g).get("html_url") or f"https://gist.github.com/{login}/{gist_id}")
            detail_files = (detail or {}).get("files") or files_map

            for fname, fmeta in detail_files.items():
                if not isinstance(fmeta, dict):
                    continue
                fsize = int(fmeta.get("size") or 0)
                if fsize > MAX_GIST_FILE_BYTES:
                    continue
                file_content = str(fmeta.get("content") or "")
                if not file_content:
                    continue
                h = gen_md5(f"gist:{gist_id}/{fname}")
                if h in seen_hashes:
                    continue
                seen_hashes.add(h)

                snippet_lines = [f"Gist: {desc or fname} (by @{login})"]
                snippet_lines.extend(file_content.splitlines()[:16])
                findings.append(
                    GithubChannelFinding(
                        channel=CHANNEL_GIST,
                        repo_full_name=repo_label,
                        path=f"gist/{fname}",
                        html_url=html_url,
                        git_url=f"https://api.github.com/gists/{gist_id}",
                        hash_md5=h,
                        blob_sha=updated_raw,
                        commit_date=commit_date,
                        content=f"{desc}\n{file_content}".strip(),
                        snippet="\n".join(snippet_lines),
                        matched_query=base_target,
                        matched_intent="org_member_gist",
                        channel_meta={
                            "gist_id": gist_id,
                            "owner_login": login,
                            "filename": fname,
                            "description": desc[:200],
                            "size": fsize,
                        },
                    )
                )

    return findings
