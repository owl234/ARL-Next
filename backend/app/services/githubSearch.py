import base64
from collections import deque
import re
import time
from urllib.parse import quote_plus

from app.config import Config
from app.utils import gen_md5, get_logger, http_req
from app.utils.time import parse_datetime
from app.services.github_client import (
    ACCEPT_JSON,
    ACCEPT_TEXT_MATCH,
    BUCKET_CODE_SEARCH,
    BUCKET_CORE,
    BUCKET_SEARCH,
    GITHUB_API_VERSION,
    MAX_RATE_LIMIT_SLEEP_SEC,
    GithubApiResponse,
    GithubAuthError,
    GithubQuerySyntaxError,
    GithubRateLimitError,
    GithubSearchError,
    GithubTransientError,
    compute_rate_limit_sleep as _compute_rate_limit_sleep,
    format_api_error_detail as _format_api_error_detail,
    get_github_token_pool,
    get_header_ci as _get_header_ci,
    is_rate_limit_response as _is_rate_limit_response,
    parse_github_tokens,
    reset_github_token_pool,
)

logger = get_logger()

MAX_CODE_SEARCH_TERM_LEN = 256
MAX_CODE_SEARCH_BOOL_OPS = 5
SIZE_SHARD_RANGES = ("size:0..2000", "size:2001..15000", "size:>15000")

_QUOTED_LITERAL_RE = re.compile(r'"(?:\\.|[^"\\])*"')
_KNOWN_QUALIFIER_AT_POS_RE = re.compile(
    r'-?(?:org|repo|user|language|extension|filename|path|in|fork|size):(?:"(?:\\.|[^"\\])*"|[^\s()]+)',
    re.IGNORECASE,
)
_EXPLICIT_FILE_OR_LANG_QUALIFIER_RE = re.compile(
    r'(?<!\S)-?(?:language|extension|filename|path):',
    re.IGNORECASE,
)
_EXPLICIT_SIZE_QUALIFIER_RE = re.compile(
    r'(?<!\S)-?size:',
    re.IGNORECASE,
)
_SCOPE_QUALIFIER_RE = re.compile(
    r'(?<!\S)(?:org|repo|user):(?:"(?:\\.|[^"\\])*"|[^\s()]+)',
    re.IGNORECASE,
)
_FILE_TARGET_QUALIFIER_RE = re.compile(
    r'(?<!\S)(?:filename|path|extension):(?:"(?:\\.|[^"\\])*"|[^\s()]+)',
    re.IGNORECASE,
)
_UNSUPPORTED_BLACKBIRD_QUALIFIER_RE = re.compile(
    r'(?<!\S)-?(content|symbol|is|stars|pushed|created|archived|forks|topic|owner):',
    re.IGNORECASE,
)
# Matches unquoted /pattern/ or /pattern/i containing actual regex metacharacters
# without false-matching Unix paths like /etc/passwd or /api/v1/admin.
_REGEX_LITERAL_RE = re.compile(r'(?<!\S)/((?:\\.|[^/\s])+)/(?=[gimsuy]{0,4}(?:\s|$))')
_REGEX_META_RE = re.compile(r'[\[\]()*+?^${}|\\]')
_BARE_OR_RE = re.compile(r'(?<!\S)OR(?!\S)')
_BOOL_OP_RE = re.compile(r'\b(?:AND|OR|NOT)\b')


def _strip_quoted_literals(query: str) -> str:
    """Replace balanced double-quoted segments with spaces while preserving length."""
    if not query:
        return ""
    return _QUOTED_LITERAL_RE.sub(lambda m: " " * len(m.group(0)), query)


def _remove_known_qualifiers(query: str) -> str:
    """Remove unquoted GitHub code search qualifiers without touching URLs or quoted literals."""
    if not query:
        return ""
    out = []
    i = 0
    n = len(query)
    while i < n:
        ch = query[i]
        if ch == '"':
            m = _QUOTED_LITERAL_RE.match(query, i)
            if m:
                out.append(m.group(0))
                i = m.end()
                continue
            out.append(ch)
            i += 1
            continue
        if i == 0 or query[i - 1].isspace() or query[i - 1] in "()":
            m = _KNOWN_QUALIFIER_AT_POS_RE.match(query, i)
            if m:
                out.append(" ")
                i = m.end()
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def has_explicit_file_or_lang_qualifier(query: str) -> bool:
    """Return True if the query contains an unquoted language/extension/filename/path qualifier."""
    if not query or not isinstance(query, str):
        return False
    unquoted = _strip_quoted_literals(query)
    return bool(_EXPLICIT_FILE_OR_LANG_QUALIFIER_RE.search(unquoted))


def has_explicit_size_qualifier(query: str) -> bool:
    """Return True if the query contains an unquoted size: qualifier."""
    if not query or not isinstance(query, str):
        return False
    unquoted = _strip_quoted_literals(query)
    return bool(_EXPLICIT_SIZE_QUALIFIER_RE.search(unquoted))


def _contains_unquoted_regex_literal(unquoted: str) -> bool:
    for match in _REGEX_LITERAL_RE.finditer(unquoted):
        inner = match.group(1) or ""
        if _REGEX_META_RE.search(inner):
            return True
    return False


def build_github_web_search_url(keyword: str) -> str:
    """Build a GitHub Web (Blackbird) code search URL for manual deep verification."""
    raw = (keyword or "").strip()
    if not raw:
        return "https://github.com/search?type=code"
    return f"https://github.com/search?type=code&q={quote_plus(raw)}"


def validate_github_code_query(keyword: str):
    """
    Validate a keyword against GitHub REST /search/code (legacy engine) constraints.
    Checks only unquoted syntax so quoted literals like `"getPassword()"` remain valid.

    Returns: (is_valid: bool, error_message: str)
    """
    raw = (keyword or "").strip()
    if not raw:
        return False, "关键字不能为空"

    unquoted = _strip_quoted_literals(raw)
    if _contains_unquoted_regex_literal(unquoted):
        return (
            False,
            "GitHub REST /search/code 接口不支持正则检索 /.../，请改用字面关键词或点击“在 GitHub Web 复核”（如需匹配字面斜杠请用双引号包裹）",
        )

    if "(" in unquoted or ")" in unquoted:
        return (
            False,
            "GitHub REST /search/code 接口不支持引号外的括号分组 ()，请去掉括号或改用单组合词（如需匹配字面括号请用双引号包裹）",
        )

    if _BARE_OR_RE.search(unquoted):
        return (
            False,
            "GitHub REST /search/code 接口不支持布尔 OR 语法，请拆分为单组合词分别检索（如需匹配字面 OR 请用双引号包裹）",
        )

    bad_qual = _UNSUPPORTED_BLACKBIRD_QUALIFIER_RE.search(unquoted)
    if bad_qual:
        qual_name = bad_qual.group(1).lower()
        return (
            False,
            f"GitHub REST /search/code 不支持 Web 专属限定符 {qual_name}:，请改用 repo:/org:/user:/language:/extension:/filename:/path:/size: 或在 GitHub Web 中复核",
        )

    bool_op_count = len(_BOOL_OP_RE.findall(unquoted))
    if bool_op_count > MAX_CODE_SEARCH_BOOL_OPS:
        return (
            False,
            f"布尔运算符（AND/NOT）数量超过 GitHub REST API 上限 {MAX_CODE_SEARCH_BOOL_OPS} 个（当前 {bool_op_count} 个）",
        )

    terms_part = _remove_known_qualifiers(raw).strip()
    effective_text = terms_part.replace('"', "").strip()
    has_scoped_file_filter = bool(
        _SCOPE_QUALIFIER_RE.search(unquoted) and _FILE_TARGET_QUALIFIER_RE.search(unquoted)
    )
    if not effective_text and not has_scoped_file_filter:
        return False, "关键字缺少实际检索词（不能仅包含 org:/repo:/language: 等限定符）"

    if len(terms_part) > MAX_CODE_SEARCH_TERM_LEN:
        return False, f"检索词长度超出 GitHub REST API {MAX_CODE_SEARCH_TERM_LEN} 字符上限（当前 {len(terms_part)} 字符）"

    return True, ""


def extract_highlight_terms(keyword: str):
    """
    Extract searchable literal terms from a GitHub query for snippet centering & highlighting.
    Preserves URLs / connection strings (e.g. https://, jdbc:mysql) and drops boolean operators.
    """
    if not keyword or not isinstance(keyword, str):
        return []
    without_qualifiers = _remove_known_qualifiers(keyword)
    tokens = []
    i = 0
    n = len(without_qualifiers)
    while i < n:
        if without_qualifiers[i] == '"':
            m = _QUOTED_LITERAL_RE.match(without_qualifiers, i)
            if m:
                inner = m.group(0)[1:-1].strip().lower()
                if inner:
                    tokens.append(inner)
                i = m.end()
                continue
        next_quote = without_qualifiers.find('"', i)
        seg = without_qualifiers[i:] if next_quote == -1 else without_qualifiers[i:next_quote]
        seg = _BOOL_OP_RE.sub(" ", seg)
        seg = seg.replace("(", " ").replace(")", " ").replace("'", " ").replace('"', " ")
        for piece in seg.split():
            term = piece.strip().lower()
            if term:
                tokens.append(term)
        if next_quote == -1:
            break
        i = next_quote

    deduped = list(dict.fromkeys(tokens))
    if not deduped:
        fallback = keyword.replace('"', "").replace("'", "").strip().lower()
        return [fallback] if fallback else []
    deduped.sort(key=len, reverse=True)
    return deduped


class GithubResult(object):
    def __init__(self, item):
        self.raw_data = item
        self.git_url = item["git_url"]
        self.html_url = item["html_url"]
        repo_info = item.get("repository") or {}
        self.repo_full_name = repo_info["full_name"]
        self.path = item["path"]
        self.blob_sha = str(item.get("sha") or "").strip()
        self.text_matches = item.get("text_matches") or []
        self.repo_meta = {
            "fork": bool(repo_info.get("fork")),
            "private": bool(repo_info.get("private")),
            "description": str(repo_info.get("description") or "")[:300],
        }
        self.hash_md5 = gen_md5(self.repo_full_name + "/" + item["path"])
        self.matched_intent = ""
        self.matched_query = ""
        self._commit_date = None  # 记录文件最后一次 Commit 时间
        self._content = None
        self._scan_info = None

    def __str__(self):
        return "{} {}".format(self.repo_full_name, self.path)

    def __hash__(self):
        return hash(self.hash_md5)

    def __eq__(self, other):
        if not isinstance(other, GithubResult):
            return False
        return self.hash_md5 == other.hash_md5

    def __repr__(self):
        return "<GithubResult>{} {}".format(self.hash_md5, str(self))

    @property
    def text_match_snippet(self) -> str:
        """Extract merged snippet fragments returned directly by GitHub text-match API."""
        if not isinstance(self.text_matches, list) or not self.text_matches:
            return ""
        fragments = []
        seen = set()
        for entry in self.text_matches:
            if not isinstance(entry, dict):
                continue
            frag = str(entry.get("fragment") or "").strip()
            if frag and frag not in seen:
                seen.add(frag)
                fragments.append(frag)
        return "\n...\n".join(fragments)

    @property
    def content(self):
        if self._content is None:
            try:
                content_base64 = github_client(self.git_url)["content"]
                decode_bytes = base64.decodebytes(content_base64.encode("utf-8"))
                self._content = decode_bytes.decode("utf-8", errors="replace")
            except Exception as e:
                logger.info("error on {}".format(self.git_url))
                logger.exception(e)
                self._content = ""

            return self._content
        else:
            return self._content

    @property
    def commit_date(self):
        if self._commit_date is None:
            commit_url = "https://api.github.com/repos/{}/commits".format(
                self.repo_full_name
            )
            params = {
                "per_page": 1,
                "path": self.path,
            }
            try:
                commit_info = github_client(commit_url, params=params)
                assert commit_info

                self._commit_date = str(parse_datetime(commit_info[0]["commit"]["author"]["date"]))
            except Exception as e:
                logger.info("error on {}, {}".format(commit_url, self.path))
                logger.exception(e)
                self._commit_date = ""

        return self._commit_date

    def human_content(self, keyword, fetch_full=True):
        if not fetch_full and self._content is None:
            return self.text_match_snippet

        full_text = self.content
        if not full_text:
            return self.text_match_snippet

        lines = full_text.split("\n")
        max_len = 8

        terms = extract_highlight_terms(keyword)

        before_lines = deque(maxlen=max_len)
        index = 0
        match_found = False

        for line in lines:
            line_lower = line.lower()
            if terms and any(term in line_lower for term in terms):
                match_found = True
                break
            before_lines.append(line)
            index += 1

        if not match_found:
            if self.text_match_snippet:
                return self.text_match_snippet
            # 如果没找到，说明是跨行、特殊编码或正则没命中，直接返回文件的前 16 行
            return "\n".join(lines[:max_len * 2])

        after_lines = lines[index:index + max_len]
        if before_lines:
            return "{}\n{}".format("\n".join(before_lines), "\n".join(after_lines))
        return "\n".join(after_lines)

    def to_dict(self, include_commit_date=True):
        item = {
            "git_url": self.git_url,
            "html_url": self.html_url,
            "repo_full_name": self.repo_full_name,
            "path": self.path,
            "hash_md5": self.hash_md5,
            "blob_sha": self.blob_sha,
            "commit_date": self.commit_date if include_commit_date else "",
        }
        if self.matched_intent:
            item["matched_intent"] = self.matched_intent
        if self.matched_query:
            item["matched_query"] = self.matched_query
        return item


def github_search_code(query, order=None, sort=None, per_page=100, page=1, text_match=True):
    url = "https://api.github.com/search/code"
    params = {
        "q": query,
        "per_page": per_page,
        "page": page,
    }
    # GitHub deprecated sort=indexed on /search/code in 2023; only pass if caller explicitly requests
    if sort:
        params["sort"] = sort
    if order:
        params["order"] = order

    accept = ACCEPT_TEXT_MATCH if text_match else ACCEPT_JSON
    data = github_client(url, params=params, accept=accept)
    logger.info("search {} count {}".format(query, data["total_count"]))
    ret_list = []
    for item in data["items"]:
        result = GithubResult(item=item)
        ret_list.append(result)

    total_count = data["total_count"]
    if data["total_count"] > 0 and len(ret_list) == 0 and page == 1:
        logger.warning("Query items empty {},  {}".format(total_count, query))

    return ret_list, total_count


def github_client(url, params=None, cnt=0, accept=ACCEPT_JSON, etag=None, bucket=None):
    """
    Compatible wrapper delegating to GithubTokenPool while honoring local http_req
    and time.sleep bindings (preserving unit test monkeypatch compatibility).
    """
    resp = get_github_token_pool().request_with_meta(
        url=url,
        params=params,
        accept=accept,
        etag=etag,
        timeout=(20.1, 30.1),
        proxy_domain="intel",
        bucket=bucket,
        http_fn=http_req,
        sleep_fn=time.sleep,
    )
    return resp.data


class GithubSearch(object):
    def __init__(self, query, use_builtin_rules=True, enable_size_sharding=False, queries=None):
        self.results = []
        self.query = query
        self.queries = list(queries) if queries else []
        self.use_builtin_rules = True if use_builtin_rules is None else bool(use_builtin_rules)
        self.enable_size_sharding = bool(enable_size_sharding)

        # Modern cloud-native & pentest focused 4-bucket suffix rules
        language_query = (
            'language:Dockerfile language:"Java Properties" '
            'language:HCL language:Gradle language:"Maven POM"'
        )
        language_query_2 = (
            'language:Python language:"Git Config" '
            'language:INI language:Shell language:"SSH Config" language:TOML'
        )
        extension_query = (
            "extension:java extension:js extension:json "
            "extension:sql extension:yaml extension:yml extension:conf extension:config "
            "extension:properties extension:xml"
        )
        extension_query_2 = (
            "extension:php extension:py extension:go extension:cfg "
            "extension:env extension:ini extension:tf extension:tfvars "
            "extension:pem extension:ovpn extension:cs"
        )

        self.built_in_rules = [language_query, language_query_2, extension_query, extension_query_2]

        self.max_page = 3  # 最大翻页数目
        self.per_page = 100  # 每页数目
        self.total_count = 0  # 保存搜索结果总数
        self.api_total_count = 0
        self.truncated = False
        self.sharded_buckets = 0
        self.bucket_errors = []
        self.succeeded_buckets = 0
        self.total_buckets = 0
        self.builtin_rules_skipped_reason = ""

    @property
    def warning_msg(self) -> str:
        if not self.bucket_errors:
            return ""
        summary = "；".join(self.bucket_errors[:2])
        if len(self.bucket_errors) > 2:
            summary += f"（共 {len(self.bucket_errors)} 处检索异常）"
        return f"部分检索分组异常（成功 {self.succeeded_buckets}/{self.total_buckets}）：{summary}"

    def _resolve_active_rules_for(self, base_query: str):
        if not self.use_builtin_rules:
            self.builtin_rules_skipped_reason = "disabled_by_user"
            logger.info("keyword:{} 已关闭内置后缀分组，按原样执行全文件检索".format(base_query))
            return [""]
        if has_explicit_file_or_lang_qualifier(base_query):
            self.builtin_rules_skipped_reason = "explicit_qualifier"
            logger.info("keyword:{} 检测到显式文件/语言限定符，自动跳过 4 组内置后缀分组".format(base_query))
            return [""]
        self.builtin_rules_skipped_reason = ""
        return [rule.strip() for rule in self.built_in_rules if rule.strip()]

    def _resolve_active_rules(self):
        return self._resolve_active_rules_for(self.query)

    def _build_execution_plan(self):
        """Expand query or template sub-queries with applicable built-in buckets."""
        entries = self.queries if self.queries else [{"query": self.query, "intent": ""}]
        plan = []
        for entry in entries:
            if isinstance(entry, dict):
                base_q = str(entry.get("query") or "").strip()
                intent = str(entry.get("intent") or "").strip()
            else:
                base_q = str(entry or "").strip()
                intent = ""
            if not base_q:
                continue
            for rule in self._resolve_active_rules_for(base_q):
                full_q = f"{base_q} {rule}".strip() if rule else base_q
                plan.append({"query": full_q, "base_query": base_q, "intent": intent})
        return plan

    def _fetch_paginated_query(self, query: str, label: str):
        curr_page = 1
        results, total_count = github_search_code(query=query, per_page=self.per_page, page=curr_page)
        logger.info("{} page:1 keyword:{} total:{}".format(label, self.query, total_count))

        # 对于根据文件来查的，只跑一页
        if "filename:" not in query.lower():
            while (total_count / self.per_page) > curr_page and curr_page < self.max_page:
                curr_page += 1
                try:
                    next_results, total_count = github_search_code(
                        query=query, per_page=self.per_page, page=curr_page
                    )
                    logger.info("{} page:{} keyword:{} total:{}".format(label, curr_page, self.query, total_count))
                    results.extend(next_results)
                except (GithubAuthError, GithubQuerySyntaxError):
                    raise
                except Exception as page_err:
                    msg = f"{label} 第 {curr_page} 页失败: {page_err}"
                    logger.warning("keyword:{} {}".format(self.query, msg))
                    self.bucket_errors.append(msg)
                    break

        return results, total_count

    def search(self):
        self.results = []
        self.total_count = 0
        self.api_total_count = 0
        self.truncated = False
        self.sharded_buckets = 0
        self.bucket_errors = []
        self.succeeded_buckets = 0

        plan = self._build_execution_plan()
        self.total_buckets = len(plan)
        seen_hashes = set()
        page_cap = self.max_page * self.per_page

        for search_cnt, step in enumerate(plan, 1):
            query = step["query"]
            intent = step["intent"]
            base_q = step["base_query"]
            bucket_label = f"分组 [{search_cnt}/{self.total_buckets}]"
            try:
                results, total_count = self._fetch_paginated_query(query=query, label=bucket_label)
                self.total_count += total_count
                self.api_total_count += total_count

                if total_count > page_cap:
                    can_shard = (
                        self.enable_size_sharding
                        and not has_explicit_size_qualifier(query)
                        and "filename:" not in query.lower()
                    )
                    if can_shard:
                        self.sharded_buckets += 1
                        shard_truncated = total_count > 1000
                        for shard_idx, size_expr in enumerate(SIZE_SHARD_RANGES, 1):
                            shard_query = f"{query} {size_expr}"
                            shard_label = f"{bucket_label} 分片[{shard_idx}/{len(SIZE_SHARD_RANGES)}]"
                            try:
                                shard_results, shard_total = self._fetch_paginated_query(
                                    query=shard_query, label=shard_label
                                )
                                results.extend(shard_results)
                                if shard_total > page_cap:
                                    shard_truncated = True
                            except (GithubAuthError, GithubQuerySyntaxError):
                                raise
                            except Exception as shard_err:
                                msg = f"{shard_label} 失败: {shard_err}"
                                logger.warning("keyword:{} {}".format(self.query, msg))
                                self.bucket_errors.append(msg)
                        if shard_truncated:
                            self.truncated = True
                    else:
                        self.truncated = True

                self.succeeded_buckets += 1
                for result in results:
                    if intent and not result.matched_intent:
                        result.matched_intent = intent
                    if not result.matched_query:
                        result.matched_query = base_q
                    if result.hash_md5 not in seen_hashes:
                        seen_hashes.add(result.hash_md5)
                        self.results.append(result)
            except (GithubAuthError, GithubQuerySyntaxError) as fatal_err:
                logger.error("[{}/{}] keyword:{} 致命检索错误，立即中止: {}".format(
                    search_cnt, self.total_buckets, self.query, fatal_err
                ))
                raise
            except Exception as bucket_err:
                msg = f"{bucket_label} 失败: {bucket_err}"
                logger.warning("keyword:{} {}".format(self.query, msg))
                self.bucket_errors.append(msg)

        if self.succeeded_buckets == 0 and self.bucket_errors:
            raise GithubSearchError("；".join(self.bucket_errors))

        logger.info("{} search result {} (api_total={}, truncated={})".format(
            self.query, len(self.results), self.api_total_count, self.truncated
        ))
        return self.results


def github_search(keyword, use_builtin_rules=True, enable_size_sharding=False, queries=None):
    search = GithubSearch(
        keyword,
        use_builtin_rules=use_builtin_rules,
        enable_size_sharding=enable_size_sharding,
        queries=queries,
    )
    return search.search()
