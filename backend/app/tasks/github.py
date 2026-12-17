from bson import ObjectId
from app.services.githubSearch import GithubAuthError, GithubQuerySyntaxError, GithubResult, GithubSearch
from app.services.github_channels import (
    CHANNEL_CODE,
    CHANNEL_COMMIT,
    CHANNEL_GIST,
    CHANNEL_ISSUE,
    CHANNEL_REPO,
    GithubChannelFinding,
    extract_domain_hint,
    normalize_channels,
    search_github_commits,
    search_github_issues,
    search_github_repos,
    search_org_member_gists,
)
from app.services.github_client import parse_github_tokens
from app.services.github_secret_scanner import (
    RISK_HIGH,
    RISK_LOW,
    RISK_MEDIUM,
    RISK_RANK,
    mask_text_secrets,
    meets_push_threshold,
    scan_github_content,
)
from app.services.github_templates import (
    QUERY_MODE_RAW,
    compile_github_queries,
    parse_exclude_keywords,
)
from app.modules import TaskStatus
from app.services.commonTask import TaskHeartbeat
from app import utils
from app.config import Config

logger = utils.get_logger()

PATH_NOISE_KEYWORDS = (
    "open-app-filter/",
    "/adbyby",
    "/adblock",
    "luci-app-dnsfilter/",
    "Spider/",
    "/spider",
    "_files/",
    "alexa_10k.json",
    "/WeWorkProviderTest.php",
)

CONTENT_NOISE_KEYWORDS = (
    "DOMAIN-SUFFIX",
    "HOST-SUFFIX",
    "name:[proto;sport;dport;host",
    '  "websites": [',
    "import android.app.Application;",
    "import android.app.Activity;",
)

_RISK_BADGE_ZH = {
    RISK_HIGH: "[高危]",
    RISK_MEDIUM: "[中危]",
    RISK_LOW: "[低危]",
}

_CHANNEL_BADGE_ZH = {
    CHANNEL_CODE: "",
    CHANNEL_COMMIT: "[Commit] ",
    CHANNEL_ISSUE: "[Issue/PR] ",
    CHANNEL_REPO: "[影子仓库] ",
    CHANNEL_GIST: "[Gist] ",
}


class GithubTaskTask(object):
    def __init__(
        self,
        task_id,
        keyword,
        use_builtin_rules=True,
        enable_size_sharding=False,
        query_mode=QUERY_MODE_RAW,
        target_expr="",
        intent_templates=None,
        exclude_keywords=None,
        push_min_risk="all",
        scope_id="",
        channels=None,
    ):
        self.task_id = task_id
        self.keyword = keyword
        self.use_builtin_rules = True if use_builtin_rules is None else bool(use_builtin_rules)
        self.enable_size_sharding = bool(enable_size_sharding)
        self.query_mode = (query_mode or QUERY_MODE_RAW).strip().lower()
        self.target_expr = (target_expr or "").strip()
        self.intent_templates = list(intent_templates) if isinstance(intent_templates, list) else []
        self.exclude_keywords = parse_exclude_keywords(exclude_keywords)
        self.push_min_risk = (push_min_risk or "all").strip().lower()
        self.scope_id = (scope_id or "").strip()
        self.channels = normalize_channels(channels)
        self.collection = "github_task"
        self.results = []
        self.warning_msg = ""
        self.api_total_count = 0
        self.truncated = False

    def _effective_channel_target(self) -> str:
        return self.target_expr if self.target_expr else (self.keyword or "").strip()

    def search_result(self):
        self.update_status("search")
        from app.services.github_triage import get_ignored_repo_names

        ignored_set = set(get_ignored_repo_names())
        known_hashes = set(getattr(self, "hash_sha_map", {}).keys())
        channel_warnings = []
        succeeded_channels = 0
        seen_hashes = set()

        def _append_unique(items):
            for it in items:
                if it.hash_md5 not in seen_hashes:
                    seen_hashes.add(it.hash_md5)
                    self.results.append(it)

        if CHANNEL_CODE in self.channels:
            compiled_queries, display_kw, err_msg = compile_github_queries(
                keyword=self.keyword,
                query_mode=self.query_mode,
                target_expr=self.target_expr,
                intent_templates=self.intent_templates,
                skip_syntax_check=True,
            )
            if err_msg:
                raise ValueError(err_msg)
            if not self.keyword and display_kw:
                self.keyword = display_kw

            try:
                search = GithubSearch(
                    self.keyword,
                    use_builtin_rules=self.use_builtin_rules,
                    enable_size_sharding=self.enable_size_sharding,
                    queries=compiled_queries,
                )
                code_results = search.search()
                self.api_total_count = int(getattr(search, "api_total_count", 0) or 0)
                self.truncated = bool(getattr(search, "truncated", False))
                self.set_search_meta(self.api_total_count, self.truncated)
                if search.warning_msg:
                    channel_warnings.append(search.warning_msg)
                _append_unique(code_results)
                succeeded_channels += 1
            except (GithubAuthError, GithubQuerySyntaxError):
                raise
            except Exception as code_err:
                if len(self.channels) == 1:
                    raise
                logger.warning("code channel failed for %s: %s", self.keyword, code_err)
                channel_warnings.append(f"Code 通道失败: {code_err}")

        base_target = self._effective_channel_target()
        discovered_users = []

        if CHANNEL_COMMIT in self.channels and base_target:
            try:
                commit_hits, commit_users = search_github_commits(
                    base_target,
                    ignored_repos=ignored_set,
                    skip_hashes=known_hashes,
                )
                discovered_users.extend(commit_users)
                _append_unique(commit_hits)
                succeeded_channels += 1
            except (GithubAuthError, GithubQuerySyntaxError):
                raise
            except Exception as err:
                logger.warning("commit channel failed for %s: %s", base_target, err)
                channel_warnings.append(f"Commit 通道失败: {err}")

        if CHANNEL_ISSUE in self.channels and base_target:
            try:
                issue_hits = search_github_issues(base_target, ignored_repos=ignored_set)
                _append_unique(issue_hits)
                succeeded_channels += 1
            except (GithubAuthError, GithubQuerySyntaxError):
                raise
            except Exception as err:
                logger.warning("issue channel failed for %s: %s", base_target, err)
                channel_warnings.append(f"Issue/PR 通道失败: {err}")

        if CHANNEL_REPO in self.channels and base_target:
            try:
                repo_hits = search_github_repos(base_target, ignored_repos=ignored_set)
                _append_unique(repo_hits)
                succeeded_channels += 1
            except (GithubAuthError, GithubQuerySyntaxError):
                raise
            except Exception as err:
                logger.warning("repo channel failed for %s: %s", base_target, err)
                channel_warnings.append(f"影子仓库通道失败: {err}")

        if CHANNEL_GIST in self.channels and (base_target or discovered_users):
            try:
                raw_gists = search_org_member_gists(
                    base_target,
                    seed_users=discovered_users,
                    ignored_repos=ignored_set,
                )
                domain_hint = extract_domain_hint(base_target)
                filtered_gists = []
                for g_item in raw_gists:
                    scan_info = self._scan_result(g_item)
                    mentions_target = bool(domain_hint and domain_hint in (g_item.content or "").lower())
                    if mentions_target or scan_info["risk_level"] in (RISK_HIGH, RISK_MEDIUM):
                        filtered_gists.append(g_item)
                _append_unique(filtered_gists)
                succeeded_channels += 1
            except (GithubAuthError, GithubQuerySyntaxError):
                raise
            except Exception as err:
                logger.warning("gist channel failed for %s: %s", base_target, err)
                channel_warnings.append(f"Gist 通道失败: {err}")

        if succeeded_channels == 0 and channel_warnings:
            raise ValueError("；".join(channel_warnings))
        if channel_warnings:
            merged_warn = "；".join(channel_warnings)
            self.warning_msg = merged_warn
            self.set_warning_msg(merged_warn)

    def _scan_result(self, result: GithubResult):
        cached = getattr(result, "_scan_info", None)
        if cached is not None:
            return cached
        scan_text = result.content or result.text_match_snippet
        info = scan_github_content(
            scan_text,
            path=result.path,
            keyword=result.matched_query or self.keyword,
        )
        result._scan_info = info
        return info

    def save_content(self):
        self.update_status("fetch content-{}".format(len(self.results)))
        from app.services.github_triage import (
            get_ignored_repo_names,
            get_triage_status_map,
            TRIAGE_PENDING,
        )
        triage_map = get_triage_status_map([
            r.hash_md5 for r in self.results if isinstance(r, (GithubResult, GithubChannelFinding))
        ])
        ignored_set = set(get_ignored_repo_names())
        for result in self.results:
            if not isinstance(result, (GithubResult, GithubChannelFinding)):
                continue

            # Pre-fetch pruning: skip ignored repos and noisy paths/custom excludes before hitting Core API
            if result.repo_full_name in ignored_set:
                continue
            if self.filter_by_path(result):
                continue
            if self.filter_by_content(result.content):
                continue

            item = self.result_to_dict(result)
            persisted = triage_map.get(result.hash_md5)
            if getattr(result, "_content_updated", False):
                item["content_updated"] = True
                item["triage_status"] = TRIAGE_PENDING
            else:
                item["triage_status"] = persisted["triage_status"] if persisted else TRIAGE_PENDING
            if persisted and persisted.get("note"):
                item["triage_note"] = persisted["note"]

            utils.conn_db("github_result").insert_one(item)

    def result_to_dict(self, result):
        item = result.to_dict()
        highlight_kw = result.matched_query or self.keyword
        item["human_content"] = result.human_content(highlight_kw)
        item["keyword"] = self.keyword
        item["github_task_id"] = self.task_id
        item["channel"] = getattr(result, "channel", CHANNEL_CODE) or CHANNEL_CODE
        scan_info = self._scan_result(result)
        item["risk_level"] = scan_info["risk_level"]
        item["matched_rules"] = scan_info["matched_rules"]
        item["secret_previews"] = scan_info["secret_previews"]
        item["extracted_assets"] = scan_info["extracted_assets"]
        return item

    def filter_by_path(self, result: GithubResult) -> bool:
        for path in PATH_NOISE_KEYWORDS:
            if path in result.path:
                return True
        if self.exclude_keywords:
            repo_path_lower = f"{result.repo_full_name}/{result.path}".lower()
            for kw in self.exclude_keywords:
                if kw.lower() in repo_path_lower:
                    return True
        return False

    def filter_by_content(self, content: str) -> bool:
        if not content:
            return False
        for keyword in CONTENT_NOISE_KEYWORDS:
            if keyword in content:
                return True
        if self.exclude_keywords:
            content_lower = content.lower()
            for kw in self.exclude_keywords:
                if kw.lower() in content_lower:
                    return True
        return False

    def filter_result(self, result: GithubResult):
        if self.filter_by_path(result):
            return True
        if self.filter_by_content(result.content):
            return True
        return False

    def update_status(self, value):
        query = {"_id": ObjectId(self.task_id)}
        update = {"$set": {"status": value}}
        utils.conn_db(self.collection).update_one(query, update)

    def set_search_meta(self, api_total_count: int, truncated: bool):
        query = {"_id": ObjectId(self.task_id)}
        update = {"$set": {"api_total_count": int(api_total_count or 0), "truncated": bool(truncated)}}
        utils.conn_db(self.collection).update_one(query, update)

    def set_error_msg(self, message):
        query = {"_id": ObjectId(self.task_id)}
        update = {"$set": {"error_msg": str(message or "")[:1000]}}
        utils.conn_db(self.collection).update_one(query, update)

    def set_warning_msg(self, message):
        query = {"_id": ObjectId(self.task_id)}
        update = {"$set": {"warning_msg": str(message or "")[:1000]}}
        utils.conn_db(self.collection).update_one(query, update)

    def set_start_time(self):
        query = {"_id": ObjectId(self.task_id)}
        update = {"$set": {"start_time": utils.curr_date()}}
        utils.conn_db(self.collection).update_one(query, update)

    def set_end_time(self):
        query = {"_id": ObjectId(self.task_id)}
        update = {"$set": {"end_time": utils.curr_date()}}
        utils.conn_db(self.collection).update_one(query, update)

    def statistic(self):
        query = {"_id": ObjectId(self.task_id)}
        table_list = ['github_result']
        result = {}
        for table in table_list:
            cnt = utils.conn_db(table).count_documents({"github_task_id": self.task_id})
            stat_key = table + "_cnt"
            result[stat_key] = cnt

        logger.info("insert task stat")
        update = {"$set": {"statistic": result}}
        utils.conn_db(self.collection).update_one(query, update)

    def run(self):
        self.set_start_time()

        self.search_result()
        self.save_content()

        self.update_status(TaskStatus.DONE)
        self.statistic()
        self.set_end_time()


class GithubTaskMonitor(GithubTaskTask):
    def __init__(
        self,
        task_id,
        keyword,
        scheduler_id,
        use_builtin_rules=True,
        enable_size_sharding=False,
        query_mode=QUERY_MODE_RAW,
        target_expr="",
        intent_templates=None,
        exclude_keywords=None,
        push_min_risk="all",
        scope_id="",
        channels=None,
    ):
        super().__init__(
            task_id,
            keyword,
            use_builtin_rules=use_builtin_rules,
            enable_size_sharding=enable_size_sharding,
            query_mode=query_mode,
            target_expr=target_expr,
            intent_templates=intent_templates,
            exclude_keywords=exclude_keywords,
            push_min_risk=push_min_risk,
            scope_id=scope_id,
            channels=channels,
        )
        self.scheduler_id = scheduler_id
        self.hash_md5_list = []
        self.hash_sha_map = {}  # hash_md5 -> latest known blob_sha
        self.hash_sigs_map = {}  # hash_md5 -> list of previously seen secret_sigs
        self.new_results = []  # 保存过滤后的新增或内容变更结果

    def init_md5_list(self):
        query = {"github_scheduler_id": self.scheduler_id}
        results = list(
            utils.conn_db("github_hash").find(query, {"hash_md5": 1, "blob_sha": 1, "last_secret_sigs": 1})
        )
        self.hash_sha_map = {}
        self.hash_sigs_map = {}
        self.hash_md5_list = []
        for result in results:
            h = result.get("hash_md5")
            if not h:
                continue
            sha = str(result.get("blob_sha") or "").strip()
            sigs = result.get("last_secret_sigs") or []
            if h not in self.hash_sha_map:
                self.hash_md5_list.append(h)
                self.hash_sha_map[h] = sha
                self.hash_sigs_map[h] = list(sigs) if isinstance(sigs, list) else []
            elif sha and not self.hash_sha_map[h]:
                self.hash_sha_map[h] = sha

    def save_mongo(self):
        cnt = 0
        self.update_status("fetch content")
        from app.services.github_triage import (
            get_ignored_repo_names,
            get_triage_status_map,
            set_triage_status,
            TRIAGE_FALSE_POSITIVE,
            TRIAGE_PENDING,
        )
        triage_map = get_triage_status_map([
            r.hash_md5 for r in self.results if isinstance(r, (GithubResult, GithubChannelFinding))
        ])
        ignored_set = set(get_ignored_repo_names())
        self.alert_results = []
        hash_col = utils.conn_db("github_hash")
        now_str = utils.curr_date()

        for result in self.results:
            if not isinstance(result, (GithubResult, GithubChannelFinding)):
                continue

            curr_sha = (result.blob_sha or "").strip()
            is_content_updated = False
            prev_sigs = self.hash_sigs_map.get(result.hash_md5, [])

            if result.hash_md5 in self.hash_sha_map:
                prev_sha = self.hash_sha_map[result.hash_md5]
                if not curr_sha or prev_sha == curr_sha:
                    continue
                if not prev_sha:
                    # Legacy github_hash doc had no blob_sha: silently backfill to prevent upgrade alert storm
                    self.hash_sha_map[result.hash_md5] = curr_sha
                    hash_col.update_one(
                        {"hash_md5": result.hash_md5, "github_scheduler_id": self.scheduler_id},
                        {"$set": {"blob_sha": curr_sha, "updated_at": now_str}},
                    )
                    continue
                is_content_updated = True
                self.hash_sha_map[result.hash_md5] = curr_sha
                hash_col.update_one(
                    {"hash_md5": result.hash_md5, "github_scheduler_id": self.scheduler_id},
                    {"$set": {"blob_sha": curr_sha, "updated_at": now_str}},
                )
            else:
                self.hash_md5_list.append(result.hash_md5)
                self.hash_sha_map[result.hash_md5] = curr_sha
                hash_data = {
                    "hash_md5": result.hash_md5,
                    "github_scheduler_id": self.scheduler_id,
                    "blob_sha": curr_sha,
                    "updated_at": now_str,
                }
                hash_col.insert_one(hash_data)

            # Pre-fetch pruning: avoid Core API calls for ignored repos & noise paths
            if result.repo_full_name in ignored_set:
                continue
            if self.filter_by_path(result):
                continue
            if self.filter_by_content(result.content):
                continue

            item = self.result_to_dict(result)
            scan_info = self._scan_result(result)
            risk_level = scan_info["risk_level"]
            curr_sigs = scan_info["secret_sigs"]

            # Persist risk/secret fingerprint on github_hash for subsequent delta detection
            self.hash_sigs_map[result.hash_md5] = curr_sigs
            hash_col.update_one(
                {"hash_md5": result.hash_md5, "github_scheduler_id": self.scheduler_id},
                {"$set": {"last_risk_level": risk_level, "last_secret_sigs": curr_sigs, "updated_at": now_str}},
            )

            has_material_secret_change = (
                risk_level in (RISK_HIGH, RISK_MEDIUM)
                or bool(set(curr_sigs) - set(prev_sigs))
            )

            result._content_updated = is_content_updated
            item["github_scheduler_id"] = self.scheduler_id
            item["update_date"] = utils.curr_date_obj()
            if is_content_updated:
                item["content_updated"] = True

            persisted = triage_map.get(result.hash_md5)
            if is_content_updated and has_material_secret_change:
                triage_status = TRIAGE_PENDING
                if persisted and persisted.get("triage_status") != TRIAGE_PENDING:
                    set_triage_status([result.hash_md5], TRIAGE_PENDING)
            else:
                triage_status = persisted["triage_status"] if persisted else TRIAGE_PENDING

            item["triage_status"] = triage_status
            if persisted and persisted.get("note"):
                item["triage_note"] = persisted["note"]

            cnt += 1
            self.new_results.append(result)

            # Alert gate: respect push_min_risk threshold & avoid noisy low-risk re-alerts on benign edits
            if meets_push_threshold(risk_level, self.push_min_risk):
                if is_content_updated:
                    if has_material_secret_change:
                        self.alert_results.append(result)
                elif triage_status != TRIAGE_FALSE_POSITIVE:
                    self.alert_results.append(result)

            utils.conn_db("github_monitor_result").insert_one(item)

        logger.info("github_monitor save {} {}".format(self.keyword, cnt))

    def build_repo_map(self, results=None):
        repo_map = dict()
        target_results = self.new_results if results is None else results
        for result in target_results:
            repo_name = result.repo_full_name
            if repo_map.get(repo_name) is None:
                repo_map[repo_name] = [result]
            else:
                repo_map[repo_name].append(result)

        return repo_map

    def build_html_report(self):
        repo_map = self.build_repo_map()
        repo_cnt = 0
        html = "<br/><br/> <div> 搜索: {}  仓库数：{}  结果数： {} </div>".format(self.keyword,
                                                                        len(repo_map.keys()), len(self.new_results))
        for repo_name in repo_map:
            repo_cnt += 1
            if repo_cnt > 5:
                break

            start_div = '<br/><br/><br/><div>#{} <a href="https://github.com/{}"> {} </a> 结果数：{}</div><br/>\n'.format(
                repo_cnt, repo_name, repo_name, len(repo_map[repo_name]))
            table_start = '''<table style="border-collapse: collapse;">
            <thead>
                <tr>
                    <th style="border: 0.5pt solid; padding:14px;">编号</th>
                    <th style="border: 0.5pt solid; padding:14px;">文件名</th>
                    <th style="border: 0.5pt solid; padding:14px;">代码</th>
                    <th style="border: 0.5pt solid; padding:14px;">Commit 时间</th>
                </tr>
            </thead>
            <tbody>\n'''
            html += start_div
            html += table_start

            style = 'style="border: 0.5pt solid; font-size: 14px; padding:14px"'
            tr_cnt = 0
            for item in repo_map[repo_name]:
                tr_cnt += 1
                code_content = item.human_content(self.keyword).replace('>', "&#x3e;").replace('<', "&#x3c;")
                code_content = code_content[:2000]
                tr_tag = '<tr>' \
                         '<td {}> {} </td>' \
                         '<td {}> <div style="width: 300px"> <a href="{}"> {} </a> </div> </td>' \
                         '<td {}> <pre style="max-width: 600px; overflow: auto; max-height: 600px;">{}</pre></td>' \
                         '<td {}> {} </td>' \
                         '</tr>\n'.format(
                    style, tr_cnt, style, item.html_url, item.path,
                    style, code_content,
                    style, item.commit_date)

                html += tr_tag
                if tr_cnt > 10:
                    break

            table_end = '</tbody></table>'
            end_div = "</div>"

            html += table_end
            html += end_div

        return html

    def build_markdown_report(self, results=None):
        target_results = list(self.new_results if results is None else results)
        # Prioritize high -> medium -> low risk hits so critical leaks are never truncated out
        target_results.sort(
            key=lambda r: RISK_RANK.get((getattr(r, "_scan_info", None) or {}).get("risk_level", RISK_LOW), 1),
            reverse=True,
        )
        repo_map = self.build_repo_map(target_results)
        high_cnt = sum(
            1 for r in target_results
            if (getattr(r, "_scan_info", None) or {}).get("risk_level") == RISK_HIGH
        )
        med_cnt = sum(
            1 for r in target_results
            if (getattr(r, "_scan_info", None) or {}).get("risk_level") == RISK_MEDIUM
        )

        markdown = (
            f"[监控-Github-{self.keyword}] \n"
            f"仓库数:{len(repo_map)}  命中数:{len(target_results)}  "
            f"(高危:{high_cnt} / 中危:{med_cnt}) \n --- \n"
        )

        global_cnt = 0
        for item in target_results[:15]:
            global_cnt += 1
            scan_info = getattr(item, "_scan_info", None) or {}
            risk_level = scan_info.get("risk_level", RISK_LOW)
            risk_badge = _RISK_BADGE_ZH.get(risk_level, "[低危]")
            ch_badge = _CHANNEL_BADGE_ZH.get(getattr(item, "channel", CHANNEL_CODE) or CHANNEL_CODE, "")
            updated_tag = " [内容已更新]" if getattr(item, "_content_updated", False) else ""
            rules = scan_info.get("matched_rules") or []
            rule_str = f" | 特征: {', '.join(rules[:4])}" if rules else ""
            url_text = f"{item.repo_full_name} {item.path}{updated_tag}"
            markdown += f"{global_cnt}. {risk_badge} {ch_badge}[{url_text}]({item.html_url}){rule_str}  \n"

            previews = scan_info.get("secret_previews") or []
            if previews:
                masked_items = " ; ".join(p.get("masked", "") for p in previews[:2] if p.get("masked"))
                if masked_items:
                    markdown += f"   > 脱敏预览: `{masked_items[:180]}`  \n"
            else:
                snippet_raw = item.human_content(item.matched_query or self.keyword) or ""
                snippet_masked = mask_text_secrets(snippet_raw, scan_info.get("raw_secrets") or [])
                first_lines = " / ".join(ln.strip() for ln in snippet_masked.splitlines() if ln.strip())[:160]
                if first_lines:
                    markdown += f"   > 片段: `{first_lines}`  \n"

        if len(target_results) > 15:
            markdown += f"\n...其余 {len(target_results) - 15} 条请在 ARL-Next 控制台查看。\n"

        return markdown

    # 消息推送
    def push_msg(self):
        alert_items = getattr(self, "alert_results", None)
        target_results = self.new_results if alert_items is None else alert_items
        if not target_results:
            return

        logger.info("found new result {} {}".format(self.keyword, len(target_results)))

        from app.utils.push import unified_push
        unified_push(
            push_type="github_leak",
            title=f"GitHub 关键字特征监控告警 [{self.keyword}]",
            content=self.build_markdown_report(target_results)
        )

    def run(self):
        self.set_start_time()

        # 初始化MD5与blob_sha映射
        self.init_md5_list()

        # 根据关键字搜索出结果
        self.search_result()

        # 保存到监控结果
        self.save_mongo()

        # 保存到任务结果
        self.results = self.new_results
        self.save_content()

        self.push_msg()

        # 保存统计结果
        self.statistic()
        self.update_status(TaskStatus.DONE)
        self.set_end_time()


# Github 普通任务
def github_task_task(
    task_id,
    keyword,
    use_builtin_rules=True,
    enable_size_sharding=False,
    query_mode=QUERY_MODE_RAW,
    target_expr="",
    intent_templates=None,
    exclude_keywords=None,
    scope_id="",
    channels=None,
):
    task = GithubTaskTask(
        task_id=task_id,
        keyword=keyword,
        use_builtin_rules=use_builtin_rules,
        enable_size_sharding=enable_size_sharding,
        query_mode=query_mode,
        target_expr=target_expr,
        intent_templates=intent_templates,
        exclude_keywords=exclude_keywords,
        scope_id=scope_id,
        channels=channels,
    )
    try:
        if not parse_github_tokens(getattr(Config, "GITHUB_TOKEN", "")):
            msg = "GITHUB_TOKEN 未配置，请在系统设置中配置有效的 GitHub Token"
            logger.error(msg)
            task.set_error_msg(msg)
            task.update_status(TaskStatus.ERROR)
            task.set_end_time()
            return

        with TaskHeartbeat(task_id, interval=60):
            task.run()
    except Exception as e:
        logger.exception(e)
        task.set_error_msg(str(e))
        task.update_status(TaskStatus.ERROR)
        task.set_end_time()


# Github 监控任务
def github_task_monitor(
    task_id,
    keyword,
    scheduler_id,
    use_builtin_rules=True,
    enable_size_sharding=False,
    query_mode=QUERY_MODE_RAW,
    target_expr="",
    intent_templates=None,
    exclude_keywords=None,
    push_min_risk="all",
    scope_id="",
    channels=None,
):
    task = GithubTaskMonitor(
        task_id=task_id,
        keyword=keyword,
        scheduler_id=scheduler_id,
        use_builtin_rules=use_builtin_rules,
        enable_size_sharding=enable_size_sharding,
        query_mode=query_mode,
        target_expr=target_expr,
        intent_templates=intent_templates,
        exclude_keywords=exclude_keywords,
        push_min_risk=push_min_risk,
        scope_id=scope_id,
        channels=channels,
    )
    try:
        if not parse_github_tokens(getattr(Config, "GITHUB_TOKEN", "")):
            msg = "GITHUB_TOKEN 未配置，请在系统设置中配置有效的 GitHub Token"
            logger.error(msg)
            task.set_error_msg(msg)
            task.update_status(TaskStatus.ERROR)
            task.set_end_time()
            return

        with TaskHeartbeat(task_id, interval=60):
            task.run()
    except Exception as e:
        logger.exception(e)
        task.set_error_msg(str(e))
        task.update_status(TaskStatus.ERROR)
        task.set_end_time()
