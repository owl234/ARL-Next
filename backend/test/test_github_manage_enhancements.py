"""Tests for GitHub monitor backend triage, threat radar, scheduler & dashboard fixes."""

import json
import sys
import types
from unittest.mock import Mock, patch

from bson import ObjectId

from security_support import ROOT, app_env, load_source, make_client


def _setup_github_env(app_env):
    """Load real modules needed for GitHub triage, routes, and dashboard tests."""
    app_env.cfg.Config.DOMAIN_DICT_2W = ""
    app_env.cfg.Config.GITHUB_TOKEN = ""
    utils = app_env.utils
    utils.http_req = Mock()
    utils.build_ret = lambda msg, data=None: {
        "code": msg["code"],
        "message": msg["message"],
        "data": {} if data is None else data,
    }
    utils.check_cron_interval = lambda cron: (True, "")
    utils.check_cron = lambda cron: (0, 1800, 0)
    utils.time2date = lambda ts: "2026-11-16 12:30:00"
    utils.curr_date_obj = lambda: "2026-11-16 12:00:00"
    utils.gen_md5 = lambda s: f"md5-{abs(hash(s))}"

    time_mod = types.ModuleType("app.utils.time")
    time_mod.parse_datetime = lambda s: s
    app_env.monkeypatch.setitem(sys.modules, "app.utils.time", time_mod)

    # Load real ErrorMsg / TaskStatus / SchedulerStatus
    modules_mod = load_source(app_env.monkeypatch, "app.modules", "app/modules/__init__.py")
    app_env.monkeypatch.setitem(sys.modules, "app.modules", modules_mod)

    celery_mod = types.ModuleType("app.celerytask")
    celery_mod.CeleryAction = modules_mod.CeleryAction
    celery_mod.celery = types.SimpleNamespace(control=types.SimpleNamespace(revoke=Mock()))
    celery_mod.arl_github = types.SimpleNamespace(delay=Mock(return_value="celery-gh-1"))
    app_env.monkeypatch.setitem(sys.modules, "app.celerytask", celery_mod)

    gh_client_mod = load_source(app_env.monkeypatch, "app.services.github_client", "app/services/github_client.py")
    gh_client_mod.reset_github_token_pool()
    gh_search_mod = load_source(app_env.monkeypatch, "app.services.githubSearch", "app/services/githubSearch.py")
    gh_scanner_mod = load_source(
        app_env.monkeypatch, "app.services.github_secret_scanner", "app/services/github_secret_scanner.py"
    )
    gh_templates_mod = load_source(
        app_env.monkeypatch, "app.services.github_templates", "app/services/github_templates.py"
    )
    gh_channels_mod = load_source(
        app_env.monkeypatch, "app.services.github_channels", "app/services/github_channels.py"
    )
    triage_mod = load_source(app_env.monkeypatch, "app.services.github_triage", "app/services/github_triage.py")
    gh_task_util = load_source(app_env.monkeypatch, "app.utils.github_task", "app/utils/github_task.py")
    gh_tasks_mod = load_source(app_env.monkeypatch, "app.tasks.github", "app/tasks/github.py")
    utils.github_task = gh_task_util

    gh_result_route = load_source(app_env.monkeypatch, "app.routes.github_result", "app/routes/github_result.py")
    gh_mon_result_route = load_source(
        app_env.monkeypatch, "app.routes.github_monitor_result", "app/routes/github_monitor_result.py"
    )
    gh_scheduler_route = load_source(
        app_env.monkeypatch, "app.routes.github_scheduler", "app/routes/github_scheduler.py"
    )
    gh_task_route = load_source(app_env.monkeypatch, "app.routes.github_task", "app/routes/github_task.py")
    gh_threat_route = load_source(app_env.monkeypatch, "app.routes.github_threat", "app/routes/github_threat.py")
    dash_route = load_source(app_env.monkeypatch, "app.routes.dashboard", "app/routes/dashboard.py")

    return types.SimpleNamespace(
        gh_client=gh_client_mod,
        gh_search=gh_search_mod,
        gh_scanner=gh_scanner_mod,
        gh_templates=gh_templates_mod,
        gh_channels=gh_channels_mod,
        gh_tasks=gh_tasks_mod,
        triage=triage_mod,
        gh_task_util=gh_task_util,
        gh_result_route=gh_result_route,
        gh_mon_result_route=gh_mon_result_route,
        gh_scheduler_route=gh_scheduler_route,
        gh_task_route=gh_task_route,
        gh_threat_route=gh_threat_route,
        dash_route=dash_route,
        celery_mod=celery_mod,
    )


def _auth_headers():
    return {"Token": "fixture-api-key"}


def test_triage_overview_dedup_repo_group_ignore_and_export(app_env):
    mods = _setup_github_env(app_env)
    client = make_client(
        app_env,
        mods.gh_result_route.ns,
        mods.gh_mon_result_route.ns,
    )

    sched_id = str(ObjectId())
    task_cron_id = str(ObjectId())
    task_manual_id = str(ObjectId())
    app_env.db.github_scheduler.insert_one({"_id": ObjectId(sched_id), "name": "核心域名监控", "keyword": "example.com"})
    app_env.db.github_task.insert_many([
        {"_id": ObjectId(task_cron_id), "name": "GitHub监控-核心域名监控", "github_scheduler_id": sched_id},
        {"_id": ObjectId(task_manual_id), "name": "单次泄露排查", "keyword": "example.com secret"},
    ])

    h_same = "hash-same-file"
    h_other = "hash-other-file"
    h_noisy = "hash-noisy-repo"

    # Same finding appears in both github_result (via cron task) and github_monitor_result
    app_env.db.github_result.insert_many([
        {
            "repo_full_name": "acme/backend-api",
            "path": "config/.env",
            "hash_md5": h_same,
            "human_content": "DB_PASS=supersecret123",
            "keyword": "example.com",
            "commit_date": "2026-11-16 10:00:00",
            "github_task_id": task_cron_id,
            "html_url": "https://github.com/acme/backend-api/blob/main/config/.env",
        },
        {
            "repo_full_name": "acme/backend-api",
            "path": "src/settings.py",
            "hash_md5": h_other,
            "human_content": "API_KEY = 'AKIA1234567890'",
            "keyword": "example.com secret",
            "commit_date": "2026-11-16 09:00:00",
            "github_task_id": task_manual_id,
            "html_url": "https://github.com/acme/backend-api/blob/main/src/settings.py",
        },
        {
            "repo_full_name": "=cmd|' /C calc'!A0/mirror",
            "path": "list.txt",
            "hash_md5": h_noisy,
            "human_content": "=1+1",
            "keyword": "example.com",
            "commit_date": "2026-11-15 08:00:00",
            "github_task_id": task_manual_id,
        },
    ])
    app_env.db.github_monitor_result.insert_one({
        "repo_full_name": "acme/backend-api",
        "path": "config/.env",
        "hash_md5": h_same,
        "human_content": "DB_PASS=supersecret123",
        "keyword": "example.com",
        "commit_date": "2026-11-16 10:00:00",
        "github_scheduler_id": sched_id,
        "html_url": "https://github.com/acme/backend-api/blob/main/config/.env",
    })

    # 1. Overview deduplicates h_same across both collections -> 3 unique files
    res = client.get("/api/github_result/overview/?page=1&size=10", headers=_auth_headers())
    assert res.status_code == 200
    data = res.json["data"]
    assert data["total"] == 3
    hashes = [item["hash_md5"] for item in data["items"]]
    assert len(set(hashes)) == 3

    # 2. Triage status propagation across both collections + persistence table
    triage_res = client.post(
        "/api/github_result/triage/",
        headers=_auth_headers(),
        json={"hash_md5s": [h_same], "triage_status": "confirmed", "note": "真实库密码"},
    )
    assert triage_res.status_code == 200
    assert triage_res.json["code"] == 200
    assert app_env.db.github_triage.find_one({"hash_md5": h_same})["triage_status"] == "confirmed"
    assert app_env.db.github_monitor_result.find_one({"hash_md5": h_same})["triage_status"] == "confirmed"

    # 3. Repo-grouped mode collapses acme/backend-api into 1 group with 2 files
    grp_res = client.get("/api/github_result/overview/?group_by=repo", headers=_auth_headers())
    assert grp_res.status_code == 200
    groups = grp_res.json["data"]["items"]
    acme_group = next(g for g in groups if g["repo_full_name"] == "acme/backend-api")
    assert acme_group["file_count"] == 2
    assert acme_group["confirmed_count"] == 1
    assert acme_group["pending_count"] == 1

    # 4. Ignore repo hides it from default view & stats, and surfaces in only_ignored=true
    ign_res = client.post(
        "/api/github_result/ignored_repos/",
        headers=_auth_headers(),
        json={"action": "add", "repo_full_names": ["https://github.com/acme/backend-api"]},
    )
    assert ign_res.status_code == 200
    assert ign_res.json["data"]["repos"] == ["acme/backend-api"]

    after_ign = client.get("/api/github_result/overview/", headers=_auth_headers()).json["data"]
    assert after_ign["total"] == 1
    assert after_ign["items"][0]["hash_md5"] == h_noisy

    only_ign = client.get("/api/github_result/overview/?only_ignored=true", headers=_auth_headers()).json["data"]
    assert only_ign["total"] == 2

    stats = client.get("/api/github_result/stats/", headers=_auth_headers()).json["data"]
    assert stats["ignored_repos"] == 1
    assert stats["pending"] == 1  # only h_noisy is non-ignored

    # 5. CSV export escapes formula prefixes safely
    csv_res = client.get("/api/github_result/export/?format=csv", headers=_auth_headers())
    assert csv_res.status_code == 200
    csv_text = csv_res.data.decode("utf-8")
    assert "'=cmd|" in csv_text
    assert "'=1+1" in csv_text

    # 6. JSON export returns structured JSON
    json_res = client.get("/api/github_result/export/?format=json", headers=_auth_headers())
    assert json_res.status_code == 200
    exported = json.loads(json_res.data.decode("utf-8"))
    assert len(exported) == 1
    assert exported[0]["hash_md5"] == h_noisy


def test_scheduler_run_now_counts_and_task_source_type(app_env):
    mods = _setup_github_env(app_env)
    client = make_client(app_env, mods.gh_scheduler_route.ns, mods.gh_task_route.ns)

    sid = str(ObjectId())
    app_env.db.github_scheduler.insert_one({
        "_id": ObjectId(sid),
        "name": "域名周期监控",
        "keyword": "corp.example",
        "cron": "*/30 * * * *",
        "run_number": 0,
        "last_run_date": "-",
        "last_run_time": 0,
        "next_run_date": "2026-11-16 12:30:00",
        "status": "running",
    })
    app_env.db.github_monitor_result.insert_one({"github_scheduler_id": sid, "hash_md5": "h1"})

    # Trigger immediate run
    run_res = client.post("/api/github_scheduler/run/", headers=_auth_headers(), json={"_id": [sid]})
    assert run_res.status_code == 200
    assert run_res.json["code"] == 200
    assert len(run_res.json["data"]["task_id_list"]) == 1
    assert app_env.db.github_scheduler.find_one({"_id": ObjectId(sid)})["run_number"] == 1

    # Scheduler GET includes result_count
    sched_list = client.get("/api/github_scheduler/", headers=_auth_headers()).json["items"]
    assert sched_list[0]["result_count"] == 1

    # Insert one manual task and test source_type filtering
    app_env.db.github_task.insert_one({
        "name": "手动单次任务",
        "keyword": "manual.example",
        "status": "done",
        "start_time": "2026-11-16 11:00:00",
        "end_time": "2026-11-16 11:05:00",
    })
    all_tasks = client.get("/api/github_task/", headers=_auth_headers()).json["items"]
    assert len(all_tasks) == 2
    assert {t["source_type"] for t in all_tasks} == {"task", "scheduler"}

    manual_only = client.get("/api/github_task/?source_type=task", headers=_auth_headers()).json["items"]
    assert len(manual_only) == 1
    assert manual_only[0]["source_type"] == "task"

    sched_only = client.get("/api/github_task/?source_type=scheduler", headers=_auth_headers()).json["items"]
    assert len(sched_only) == 1
    assert sched_only[0]["source_type"] == "scheduler"


def test_github_threat_routes_proxy_quota_batch_and_filtering(app_env):
    mods = _setup_github_env(app_env)
    from flask import Flask
    web = Flask("threat-test")
    web.config["TESTING"] = True
    web.register_blueprint(mods.gh_threat_route.github_threat_bp, url_prefix="/api/github_threat")
    client = web.test_client()

    # 1. Token status uses intel proxy and returns both core and search quotas
    app_env.cfg.Config.GITHUB_TOKEN = "ghp_fixture"
    mods.gh_threat_route.utils.http_req.return_value = types.SimpleNamespace(
        status_code=200,
        json=lambda: {
            "resources": {
                "core": {"remaining": 4800, "limit": 5000, "reset": 1700000000},
                "search": {"remaining": 0, "limit": 30, "reset": 1700000060},
            }
        },
    )
    tok_res = client.get("/api/github_threat/token_status", headers=_auth_headers())
    assert tok_res.status_code == 200
    tok_data = tok_res.json["data"]
    assert tok_data["status"] == "rate_limited"
    assert tok_data["core"]["remaining"] == 4800
    assert tok_data["search"]["remaining"] == 0
    assert mods.gh_threat_route.utils.http_req.call_args.kwargs["proxy_domain"] == "intel"

    # 2. Batch add tools with flexible normalization
    tools_res = client.post(
        "/api/github_threat/tools_target",
        headers=_auth_headers(),
        json={"repo_urls": [
            "https://github.com/chaitin/xray/releases",
            "projectdiscovery/nuclei",
            "https://github.com/chaitin/xray.git",
            "invalid-input",
        ]},
    )
    assert tools_res.status_code == 200
    assert tools_res.json["data"]["added"] == 2
    assert tools_res.json["data"]["skipped"] == 1
    assert tools_res.json["data"]["invalid"] == 1

    # 3. Hackers batch add + history filtering by github_id and q
    hackers_res = client.post(
        "/api/github_threat/hackers_target",
        headers=_auth_headers(),
        json={"github_ids": ["https://github.com/knownsec", "@projectdiscovery"]},
    )
    assert hackers_res.json["data"]["added"] == 2

    app_env.db.github_hackers_history.insert_many([
        {"full_name": "knownsec/pocsuite3", "description": "PoC framework", "language": "Python", "insert_time": "2026-11-16 10:00:00"},
        {"full_name": "projectdiscovery/nuclei", "description": "YAML scanner", "language": "Go", "insert_time": "2026-11-16 11:00:00"},
    ])
    filtered = client.get("/api/github_threat/hackers_history?github_id=knownsec", headers=_auth_headers()).json["data"]
    assert len(filtered) == 1
    assert filtered[0]["full_name"] == "knownsec/pocsuite3"

    q_filtered = client.get("/api/github_threat/hackers_history?q=YAML", headers=_auth_headers()).json["data"]
    assert len(q_filtered) == 1
    assert q_filtered[0]["full_name"] == "projectdiscovery/nuclei"


def test_github_threat_monitors_persist_release_notes_and_repo_metadata(app_env):
    _setup_github_env(app_env)
    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=Mock()))
    monitor_mod = load_source(app_env.monkeypatch, "app.tasks.github_threat_monitor", "app/tasks/github_threat_monitor.py")

    app_env.db.github_tools_target.insert_one({
        "repo_url": "https://api.github.com/repos/projectdiscovery/nuclei",
        "last_tag": "v3.3.0",
        "last_commit_time": "2026-11-01",
    })
    app_env.db.github_hackers_target.insert_one({"github_id": "knownsec"})

    from datetime import datetime, timezone
    recent_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def fake_http_req(url, **kwargs):
        if url.endswith("/releases"):
            return types.SimpleNamespace(
                status_code=200,
                json=lambda: [{
                    "tag_name": "v3.3.0",
                    "published_at": "2026-11-01T00:00:00Z",
                    "html_url": "https://github.com/projectdiscovery/nuclei/releases/tag/v3.3.0",
                    "name": "Nuclei v3.3.0",
                    "body": "### What's Changed\n- Added templates",
                }],
            )
        if "/users/knownsec/repos" in url:
            return types.SimpleNamespace(
                status_code=200,
                json=lambda: [{
                    "full_name": "knownsec/new-tool",
                    "name": "new-tool",
                    "fork": False,
                    "created_at": recent_iso,
                    "html_url": "https://github.com/knownsec/new-tool",
                    "description": "Recon utility",
                    "language": "Python",
                    "stargazers_count": 42,
                }],
            )
        return None

    with patch.object(monitor_mod.utils, "http_req", side_effect=fake_http_req):
        monitor_mod.GithubToolsMonitorTask().run()
        monitor_mod.GithubHackersMonitorTask().run()

    tool_doc = app_env.db.github_tools_target.find_one({"repo_url": "https://api.github.com/repos/projectdiscovery/nuclei"})
    assert "Added templates" in tool_doc["release_notes"]
    assert tool_doc["release_url"].endswith("/v3.3.0")

    hist_doc = app_env.db.github_hackers_history.find_one({"full_name": "knownsec/new-tool"})
    assert hist_doc["description"] == "Recon utility"
    assert hist_doc["language"] == "Python"
    assert hist_doc["stargazers_count"] == 42


def test_dashboard_stats_counts_github_scheduler(app_env):
    mods = _setup_github_env(app_env)
    client = make_client(app_env, mods.dash_route.ns)
    app_env.db.github_scheduler.insert_many([{"name": "p1"}, {"name": "p2"}])

    res = client.get("/api/dashboard/stats", headers=_auth_headers())
    assert res.status_code == 200
    assert res.json["data"]["github_monitors"] == 2


def test_github_query_validation_qualifier_detection_and_human_content(app_env):
    mods = _setup_github_env(app_env)
    gs = mods.gh_search

    # 1. Unquoted parentheses / bare OR / qualifier-only / overlong rejected
    assert gs.validate_github_code_query('"example.com" (password OR secret)')[0] is False
    assert gs.validate_github_code_query('"example.com" password OR secret')[0] is False
    assert gs.validate_github_code_query('org:acme language:python')[0] is False
    assert gs.validate_github_code_query('a' * 257)[0] is False

    # 2. Quoted literals, URLs, and clean REST queries accepted
    assert gs.validate_github_code_query('"getPassword()" secret')[0] is True
    assert gs.validate_github_code_query('"a OR b" org:acme')[0] is True
    assert gs.validate_github_code_query('"example.com" filename:.env')[0] is True
    assert gs.validate_github_code_query('https://corp.example.com jdbc:mysql')[0] is True
    assert gs.validate_github_code_query('"org:acme"')[0] is True
    assert gs.validate_github_code_query('org:acme filename:.env')[0] is True
    assert gs.validate_github_code_query('repo:acme/app extension:tfvars')[0] is True
    assert gs.validate_github_code_query('filename:.env')[0] is False
    # Scoped repo:/org: target combined with sensitive_files template must compile cleanly
    scoped_compiled, _, scoped_err = mods.gh_templates.compile_github_queries(
        query_mode="template",
        target_expr="repo:acme/app",
        intent_templates=["creds", "sensitive_files"],
    )
    assert scoped_err == "" and len(scoped_compiled) == 7

    # 3. Explicit file/language qualifier detection respects quotes
    assert gs.has_explicit_file_or_lang_qualifier('"example.com" filename:.env') is True
    assert gs.has_explicit_file_or_lang_qualifier('language:"Java Properties" secret') is True
    assert gs.has_explicit_file_or_lang_qualifier('-path:tests/ password') is True
    assert gs.has_explicit_file_or_lang_qualifier('"language:python" secret') is False
    assert gs.has_explicit_file_or_lang_qualifier('org:acme secret') is False

    # 4. human_content preserves URLs/jdbc and avoids false matching on "or" inside "import"
    item = {
        "git_url": "https://api.github.com/repos/acme/app/git/blobs/1",
        "html_url": "https://github.com/acme/app/blob/main/app.py",
        "repository": {"full_name": "acme/app"},
        "path": "app.py",
    }
    res_obj = gs.GithubResult(item)
    assert isinstance(hash(res_obj), int)
    assert len({res_obj, gs.GithubResult(item)}) == 1

    lines = [f"import mod_{i}" for i in range(15)] + [
        'DB_URL = "jdbc:mysql://internal.corp.example:3306/prod"',
        "tail_line = True",
    ]
    res_obj._content = "\n".join(lines)
    snippet = res_obj.human_content('org:acme jdbc:mysql://internal.corp.example')
    assert "jdbc:mysql://internal.corp.example" in snippet
    assert "import mod_0" not in snippet

    # Legacy OR query should not match "import" via "or"
    lines_or = [f"import pkg_{i}" for i in range(15)] + [
        'API_SECRET = "corp.example-token"',
    ]
    res_obj._content = "\n".join(lines_or)
    snippet_or = res_obj.human_content('"corp.example-token" (password OR secret)')
    assert "corp.example-token" in snippet_or
    assert "import pkg_0" not in snippet_or


def test_github_search_smart_skip_fast_fail_rate_limit_and_partial_warning(app_env):
    mods = _setup_github_env(app_env)
    gs = mods.gh_search
    gt = mods.gh_tasks
    app_env.cfg.Config.GITHUB_TOKEN = "ghp_valid_fixture"

    def _make_item(repo, path):
        return {
            "git_url": f"https://api.github.com/repos/{repo}/git/blobs/{path}",
            "html_url": f"https://github.com/{repo}/blob/main/{path}",
            "repository": {"full_name": repo},
            "path": path,
        }

    # 1. Explicit qualifier auto-skips built-in buckets (1 request instead of 4)
    seen_queries = []
    def fake_ok(url, params=None, **kwargs):
        seen_queries.append(params["q"])
        return types.SimpleNamespace(
            status_code=200,
            headers={},
            json=lambda: {"total_count": 1, "items": [_make_item("acme/cfg", ".env")]},
        )

    with patch.object(gs, "http_req", side_effect=fake_ok), patch.object(gs.time, "sleep"):
        search = gs.GithubSearch('"corp.example" filename:.env', use_builtin_rules=True)
        found = search.search()
        assert len(found) == 1
        assert seen_queries == ['"corp.example" filename:.env']
        assert search.builtin_rules_skipped_reason == "explicit_qualifier"

        # Disabled switch also skips built-in buckets
        seen_queries.clear()
        search_raw = gs.GithubSearch('"corp.example"', use_builtin_rules=False)
        search_raw.search()
        assert seen_queries == ['"corp.example"']
        assert search_raw.builtin_rules_skipped_reason == "disabled_by_user"

    # 2. 422 / 401 fail fast without retrying or calling remaining buckets
    call_counter = {"n": 0}
    def fake_422(url, params=None, **kwargs):
        call_counter["n"] += 1
        return types.SimpleNamespace(
            status_code=422,
            headers={},
            json=lambda: {"message": "Validation Failed", "errors": [{"message": "unable to parse query"}]},
        )

    tid_422 = str(ObjectId())
    app_env.db.github_task.insert_one({"_id": ObjectId(tid_422), "name": "bad-query", "keyword": "(a OR b)", "status": "waiting"})
    with patch.object(gs, "http_req", side_effect=fake_422), patch.object(gs.time, "sleep"):
        gt.github_task_task(tid_422, "(a OR b)", use_builtin_rules=True)
    assert call_counter["n"] == 1
    doc_422 = app_env.db.github_task.find_one({"_id": ObjectId(tid_422)})
    assert doc_422["status"] == "error"
    assert "422" in doc_422["error_msg"]

    # 3. Rate limit honors Retry-After header (capped <= 65s) and succeeds on retry
    sleep_calls = []
    rl_attempts = {"n": 0}
    def fake_rate_limit(url, params=None, **kwargs):
        rl_attempts["n"] += 1
        if rl_attempts["n"] == 1:
            return types.SimpleNamespace(
                status_code=429,
                headers={"Retry-After": "120"},
                json=lambda: {"message": "You have exceeded a secondary rate limit"},
            )
        return types.SimpleNamespace(
            status_code=200,
            headers={},
            json=lambda: {"total_count": 0, "items": []},
        )

    with patch.object(gs, "http_req", side_effect=fake_rate_limit), \
         patch.object(gs.time, "sleep", side_effect=lambda s: sleep_calls.append(s)):
        search_rl = gs.GithubSearch('"corp.example"', use_builtin_rules=False)
        search_rl.search()
    assert rl_attempts["n"] == 2
    assert 65 in sleep_calls  # 120s Retry-After clamped to MAX_RATE_LIMIT_SLEEP_SEC=65

    # 4. Partial bucket failure keeps hits, marks done, and records warning_msg
    def fake_partial(url, params=None, **kwargs):
        if "/search/code" in url:
            q = (params or {}).get("q", "")
            if "language:Dockerfile" in q:
                raise ConnectionError("proxy timeout")
            if "language:Python" in q:
                return types.SimpleNamespace(
                    status_code=200,
                    headers={},
                    json=lambda: {"total_count": 1, "items": [_make_item("acme/app", "config.py")]},
                )
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: {"total_count": 0, "items": []})
        if "/git/blobs/" in url:
            import base64
            encoded = base64.b64encode(b'HOST = "corp.example"\n').decode()
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: {"content": encoded})
        return types.SimpleNamespace(
            status_code=200,
            headers={},
            json=lambda: [{"commit": {"author": {"date": "2026-11-16T08:00:00Z"}}}],
        )

    tid_partial = str(ObjectId())
    app_env.db.github_task.insert_one({"_id": ObjectId(tid_partial), "name": "partial", "keyword": '"corp.example"', "status": "waiting"})
    with patch.object(gs, "http_req", side_effect=fake_partial), patch.object(gs.time, "sleep"):
        gt.github_task_task(tid_partial, '"corp.example"', use_builtin_rules=True)
    doc_partial = app_env.db.github_task.find_one({"_id": ObjectId(tid_partial)})
    assert doc_partial["status"] == "done"
    assert doc_partial["statistic"]["github_result_cnt"] == 1
    assert "部分检索分组异常" in doc_partial["warning_msg"]
    assert "3/4" in doc_partial["warning_msg"]

    # 5. All buckets fail -> task marked error with error_msg
    tid_all_fail = str(ObjectId())
    app_env.db.github_task.insert_one({"_id": ObjectId(tid_all_fail), "name": "all-fail", "keyword": '"corp.example"', "status": "waiting"})
    with patch.object(gs, "http_req", side_effect=ConnectionError("upstream down")), patch.object(gs.time, "sleep"):
        gt.github_task_task(tid_all_fail, '"corp.example"', use_builtin_rules=False)
    doc_all_fail = app_env.db.github_task.find_one({"_id": ObjectId(tid_all_fail)})
    assert doc_all_fail["status"] == "error"
    assert "upstream down" in doc_all_fail["error_msg"]

    # 6. github_task_monitor checks empty GITHUB_TOKEN and persists error_msg
    app_env.cfg.Config.GITHUB_TOKEN = ""
    tid_mon = str(ObjectId())
    app_env.db.github_task.insert_one({"_id": ObjectId(tid_mon), "name": "mon-no-tok", "keyword": "corp.example", "status": "waiting"})
    gt.github_task_monitor(tid_mon, "corp.example", str(ObjectId()))
    doc_mon = app_env.db.github_task.find_one({"_id": ObjectId(tid_mon)})
    assert doc_mon["status"] == "error"
    assert "GITHUB_TOKEN" in doc_mon["error_msg"]


def test_github_routes_syntax_validation_builtin_toggle_and_stage_overlap(app_env):
    mods = _setup_github_env(app_env)
    client = make_client(app_env, mods.gh_scheduler_route.ns, mods.gh_task_route.ns)

    # 1. Invalid syntax rejected on task & scheduler creation (code 1502)
    bad_task = client.post(
        "/api/github_task/",
        headers=_auth_headers(),
        json={"name": "bad", "keyword": '"example.com" (password OR secret)'},
    )
    assert bad_task.status_code == 200
    assert bad_task.json["code"] == 1502

    bad_sched = client.post(
        "/api/github_scheduler/",
        headers=_auth_headers(),
        json={"name": "bad-sched", "keyword": "org:acme language:python", "cron": "0 */6 * * *"},
    )
    assert bad_sched.status_code == 200
    assert bad_sched.json["code"] == 1502

    # 2. Legacy task restart bypasses create validation when skip_syntax_check=True
    restart_res = client.post(
        "/api/github_task/",
        headers=_auth_headers(),
        json={
            "name": "legacy-restart",
            "keyword": '"example.com" (password OR secret)',
            "use_builtin_rules": False,
            "skip_syntax_check": True,
        },
    )
    assert restart_res.status_code == 200
    assert restart_res.json["code"] == 200
    assert restart_res.json["data"]["use_builtin_rules"] is False

    # 3. Scheduler persists use_builtin_rules and update validates syntax
    ok_sched = client.post(
        "/api/github_scheduler/",
        headers=_auth_headers(),
        json={
            "name": "raw-policy",
            "keyword": '"corp.example" password',
            "cron": "0 */6 * * *",
            "use_builtin_rules": False,
        },
    )
    assert ok_sched.json["code"] == 200
    sid = ok_sched.json["data"]["_id"]
    assert ok_sched.json["data"]["use_builtin_rules"] is False

    bad_upd = client.post(
        "/api/github_scheduler/update/",
        headers=_auth_headers(),
        json={"_id": sid, "keyword": '"corp.example" password OR secret'},
    )
    assert bad_upd.json["code"] == 1502

    # 4. Stage statuses ("search" / "fetch content-5") block scheduler overlap re-dispatch
    app_env.db.github_task.insert_one({
        "name": "GitHub监控-raw-policy",
        "keyword": '"corp.example" password',
        "github_scheduler_id": sid,
        "status": "search",
    })
    overlap_res = client.post("/api/github_scheduler/run/", headers=_auth_headers(), json={"_id": [sid]})
    assert overlap_res.json["code"] != 200

    # Once marked done, scheduler run propagates use_builtin_rules=False
    app_env.db.github_task.update_many({"github_scheduler_id": sid}, {"$set": {"status": "done"}})
    run_ok = client.post("/api/github_scheduler/run/", headers=_auth_headers(), json={"_id": [sid]})
    assert run_ok.json["code"] == 200
    new_tid = run_ok.json["data"]["task_id_list"][0]
    new_task_doc = app_env.db.github_task.find_one({"_id": ObjectId(new_tid)})
    assert new_task_doc["use_builtin_rules"] is False


def test_github_phase1_token_pool_masking_failover_etag_and_bucket_pacing(app_env):
    mods = _setup_github_env(app_env)
    gc = mods.gh_client
    gs = mods.gh_search

    # 1. Token pool parsing, masking, and masked-line merge without overwriting stored tokens
    t1 = "ghp_1111111111111111111111111111aaaa"
    t2 = "github_pat_222222222222222222222222bbbb"
    t3 = "ghp_3333333333333333333333333333cccc"
    raw_stored = f"{t1}\n{t2}"
    masked = gc.mask_github_token_pool(raw_stored)
    assert t1 not in masked and t2 not in masked
    assert "****" in masked

    # Keep t1 masked, drop t2, add plaintext t3 -> merges cleanly into t1 + t3
    masked_lines = masked.splitlines()
    merged = gc.merge_masked_github_tokens(f"{masked_lines[0]}\n{t3}\nfake_****_line", raw_stored)
    assert gc.parse_github_tokens(merged) == [t1, t3]

    # 2. Bucket classification
    assert gc.classify_github_bucket("https://api.github.com/search/code") == gc.BUCKET_CODE_SEARCH
    assert gc.classify_github_bucket("https://api.github.com/search/commits") == gc.BUCKET_SEARCH
    assert gc.classify_github_bucket("https://api.github.com/repos/acme/app/git/blobs/abc") == gc.BUCKET_CORE

    # 3. Failover on 401 and 429 across multi-token pool + ETag 304 + API version header
    app_env.cfg.Config.GITHUB_TOKEN = f"{t1}\n{t2}"
    gc.reset_github_token_pool()
    seen_auths = []
    seen_headers = []

    def fake_failover(url, params=None, headers=None, **kwargs):
        seen_auths.append(headers.get("Authorization"))
        seen_headers.append(dict(headers or {}))
        if headers.get("Authorization") == f"Bearer {t1}":
            return types.SimpleNamespace(
                status_code=429,
                headers={"Retry-After": "60"},
                json=lambda: {"message": "secondary rate limit"},
            )
        if headers.get("If-None-Match") == '"etag-v1"':
            return types.SimpleNamespace(status_code=304, headers={"ETag": '"etag-v1"'}, json=lambda: {})
        return types.SimpleNamespace(
            status_code=200,
            headers={"ETag": '"etag-v1"', "X-RateLimit-Remaining": "9", "X-RateLimit-Limit": "10"},
            json=lambda: {"total_count": 0, "items": []},
        )

    sleep_calls = []
    with patch.object(gs, "http_req", side_effect=fake_failover), \
         patch.object(gs.time, "sleep", side_effect=lambda s: sleep_calls.append(s)):
        results, total = gs.github_search_code(query='"corp.example"')
        assert total == 0
        assert results == []
        # Switched directly from rate-limited t1 to ready t2 without 60s sleep
        assert seen_auths == [f"Bearer {t1}", f"Bearer {t2}"]
        assert sleep_calls == []
        assert seen_headers[0]["X-GitHub-Api-Version"] == "2022-11-28"
        assert seen_headers[0]["Accept"] == "application/vnd.github.text-match+json"

    # ETag 304 returns not_modified=True without raising
    resp_304 = gc.github_request(
        "https://api.github.com/repos/acme/app/releases",
        etag='"etag-v1"',
        http_fn=fake_failover,
        sleep_fn=lambda _: None,
    )
    assert resp_304.not_modified is True
    assert resp_304.status_code == 304
    assert resp_304.etag == '"etag-v1"'


def test_github_phase1_blackbird_validation_text_match_sharding_pruning_and_blob_sha(app_env):
    mods = _setup_github_env(app_env)
    gs = mods.gh_search
    gt = mods.gh_tasks
    app_env.cfg.Config.GITHUB_TOKEN = "ghp_phase1_valid_token_000000001"
    mods.gh_client.reset_github_token_pool()

    # 1. Blackbird syntax validation (regex, unsupported qualifiers, >5 bool ops) without breaking Unix paths
    assert gs.validate_github_code_query('/AKIA[0-9A-Z]{16}/ org:acme')[0] is False
    assert gs.validate_github_code_query('content:secret "corp.example"')[0] is False
    assert gs.validate_github_code_query('symbol:getPassword "corp.example"')[0] is False
    assert gs.validate_github_code_query('is:archived "corp.example"')[0] is False
    assert gs.validate_github_code_query('a AND b AND c AND d AND e AND f AND g')[0] is False
    assert gs.validate_github_code_query('/etc/passwd corp.example')[0] is True
    assert gs.validate_github_code_query('"/AKIA[0-9A-Z]{16}/" corp.example')[0] is True
    assert "type=code" in gs.build_github_web_search_url('"corp.example" /AKIA/')

    # 2. Deprecated sort=indexed omitted by default + text_match fallback when blob fetch fails
    captured_params = []

    def fake_text_match(url, params=None, headers=None, **kwargs):
        if "/search/code" in url:
            captured_params.append(dict(params or {}))
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "total_count": 1,
                    "items": [{
                        "git_url": "https://api.github.com/repos/acme/app/git/blobs/1111111111111111111111111111111111111111",
                        "html_url": "https://github.com/acme/app/blob/main/.env",
                        "repository": {"full_name": "acme/app"},
                        "path": ".env",
                        "sha": "1111111111111111111111111111111111111111",
                        "text_matches": [{"fragment": "DB_HOST=corp.example\nDB_PASS=secret1"}],
                    }],
                },
            )
        raise ConnectionError("blob endpoint down")

    with patch.object(gs, "http_req", side_effect=fake_text_match), patch.object(gs.time, "sleep"):
        res_list, _ = gs.github_search_code('"corp.example"')
        assert "sort" not in captured_params[0]
        assert "order" not in captured_params[0]
        assert res_list[0].blob_sha == "1111111111111111111111111111111111111111"
        assert "DB_PASS=secret1" in res_list[0].human_content('"corp.example"')

    # 3. Size sharding triggers when total_count > 300 and enable_size_sharding=True
    sharded_queries = []

    def fake_large_search(url, params=None, headers=None, **kwargs):
        q = (params or {}).get("q", "")
        sharded_queries.append(q)
        if "size:" in q:
            idx = len(sharded_queries)
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "total_count": 1,
                    "items": [{
                        "git_url": f"https://api.github.com/repos/acme/s{idx}/git/blobs/sha{idx}",
                        "html_url": f"https://github.com/acme/s{idx}/blob/main/a.env",
                        "repository": {"full_name": f"acme/s{idx}"},
                        "path": "a.env",
                        "sha": f"{idx:040d}",
                    }],
                },
            )
        return types.SimpleNamespace(
            status_code=200,
            headers={},
            json=lambda: {"total_count": 450, "items": []},
        )

    with patch.object(gs, "http_req", side_effect=fake_large_search), patch.object(gs.time, "sleep"):
        s_obj = gs.GithubSearch('"corp.example"', use_builtin_rules=False, enable_size_sharding=True)
        found_sharded = s_obj.search()
        assert s_obj.api_total_count == 450
        assert s_obj.sharded_buckets == 1
        assert any("size:0..2000" in q for q in sharded_queries)
        assert any("size:2001..15000" in q for q in sharded_queries)
        assert any("size:>15000" in q for q in sharded_queries)
        assert len(found_sharded) == 3

    # 4. Pre-fetch pruning skips Core API for ignored repos & noisy paths; blob_sha detects content mutation
    import base64
    app_env.db.github_ignored_repo.insert_one({"repo_full_name": "noisy/mirror", "reason": "noise"})
    sched_id = str(ObjectId())
    legacy_hash = app_env.utils.gen_md5("acme/legacy/config.yml")
    mutated_hash = app_env.utils.gen_md5("acme/app/.env")
    app_env.db.github_hash.insert_many([
        {"hash_md5": legacy_hash, "github_scheduler_id": sched_id},  # legacy record without blob_sha
        {"hash_md5": mutated_hash, "github_scheduler_id": sched_id, "blob_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
    ])
    app_env.db.github_triage.insert_one({"hash_md5": mutated_hash, "triage_status": "false_positive", "note": "old placeholder"})

    core_calls = []

    def fake_monitor_http(url, params=None, headers=None, **kwargs):
        if "/search/code" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "total_count": 4,
                    "items": [
                        {
                            "git_url": "https://api.github.com/repos/noisy/mirror/git/blobs/1",
                            "html_url": "https://github.com/noisy/mirror/blob/main/a.env",
                            "repository": {"full_name": "noisy/mirror"},
                            "path": "a.env",
                            "sha": "1111111111111111111111111111111111111111",
                        },
                        {
                            "git_url": "https://api.github.com/repos/acme/noise/git/blobs/2",
                            "html_url": "https://github.com/acme/noise/blob/main/open-app-filter/rules.conf",
                            "repository": {"full_name": "acme/noise"},
                            "path": "open-app-filter/rules.conf",
                            "sha": "2222222222222222222222222222222222222222",
                        },
                        {
                            "git_url": "https://api.github.com/repos/acme/legacy/git/blobs/3",
                            "html_url": "https://github.com/acme/legacy/blob/main/config.yml",
                            "repository": {"full_name": "acme/legacy"},
                            "path": "config.yml",
                            "sha": "3333333333333333333333333333333333333333",
                        },
                        {
                            "git_url": "https://api.github.com/repos/acme/app/git/blobs/4",
                            "html_url": "https://github.com/acme/app/blob/main/.env",
                            "repository": {"full_name": "acme/app"},
                            "path": ".env",
                            "sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                        },
                    ],
                },
            )
        core_calls.append(url)
        if "/git/blobs/" in url:
            b64 = base64.b64encode(b"HOST=corp.example\nPASS=real_prod_pass\n").decode()
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: {"content": b64})
        return types.SimpleNamespace(
            status_code=200,
            headers={},
            json=lambda: [{"commit": {"author": {"date": "2026-11-26T10:00:00Z"}}}],
        )

    push_mock = Mock()
    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=push_mock))
    tid_mon = str(ObjectId())
    app_env.db.github_task.insert_one({"_id": ObjectId(tid_mon), "name": "mon", "keyword": '"corp.example"', "status": "waiting"})
    with patch.object(gs, "http_req", side_effect=fake_monitor_http), patch.object(gs.time, "sleep"):
        gt.github_task_monitor(tid_mon, '"corp.example"', sched_id, use_builtin_rules=False)

    # Core API only called for acme/app/.env (blob + commits); ignored/noisy/legacy-backfill made 0 Core calls
    assert len(core_calls) == 2
    assert all("acme/app" in u for u in core_calls)
    # Legacy hash silently backfilled blob_sha without generating alert/result
    assert app_env.db.github_hash.find_one({"hash_md5": legacy_hash})["blob_sha"] == "3333333333333333333333333333333333333333"
    # Mutated file re-saved with content_updated=True, reopened to pending (keeping old note), and pushed alert
    mon_doc = app_env.db.github_monitor_result.find_one({"hash_md5": mutated_hash})
    assert mon_doc["content_updated"] is True
    assert mon_doc["triage_status"] == "pending"
    assert mon_doc["triage_note"] == "old placeholder"
    assert app_env.db.github_triage.find_one({"hash_md5": mutated_hash})["triage_status"] == "pending"
    assert push_mock.call_count == 1
    assert "内容已更新" in push_mock.call_args.kwargs["content"]


def test_github_phase1_multi_token_status_and_raw_content_route(app_env):
    mods = _setup_github_env(app_env)
    from flask import Flask
    import base64

    # 1. Multi-token /token_status aggregates code_search + search + core across pool
    web = Flask("phase1-threat-test")
    web.config["TESTING"] = True
    web.register_blueprint(mods.gh_threat_route.github_threat_bp, url_prefix="/api/github_threat")
    threat_client = web.test_client()

    t1 = "ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1111"
    t2 = "ghp_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb2222"
    app_env.cfg.Config.GITHUB_TOKEN = f"{t1}\n{t2}"

    def fake_rate_limit(url, headers=None, **kwargs):
        auth_hdr = (headers or {}).get("Authorization", "")
        if t1 in auth_hdr:
            return types.SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "resources": {
                        "core": {"remaining": 4500, "limit": 5000, "reset": 1700000100},
                        "search": {"remaining": 28, "limit": 30, "reset": 1700000060},
                        "code_search": {"remaining": 0, "limit": 10, "reset": 1700000040},
                    }
                },
            )
        return types.SimpleNamespace(
            status_code=200,
            json=lambda: {
                "resources": {
                    "core": {"remaining": 4900, "limit": 5000, "reset": 1700000200},
                    "search": {"remaining": 30, "limit": 30, "reset": 1700000090},
                    "code_search": {"remaining": 9, "limit": 10, "reset": 1700000080},
                }
            },
        )

    with patch.object(mods.gh_threat_route.utils, "http_req", side_effect=fake_rate_limit):
        res = threat_client.get("/api/github_threat/token_status", headers=_auth_headers())
        assert res.status_code == 200
        d = res.json["data"]
        assert d["status"] == "valid"
        assert d["pool_size"] == 2
        assert d["healthy_count"] == 1
        assert d["code_search"]["remaining"] == 9
        assert d["code_search"]["limit"] == 20
        assert len(d["tokens"]) == 2
        assert d["tokens"][0]["status"] == "rate_limited"
        assert d["tokens"][1]["status"] == "valid"

    # 2. /api/github_result/raw_content/ rejects unsafe paths and loads blob + recent commits on demand
    res_client = make_client(app_env, mods.gh_result_route.ns)
    bad_raw = res_client.get("/api/github_result/raw_content/?repo_full_name=acme/app&path=../etc/passwd", headers=_auth_headers())
    assert bad_raw.json["code"] != 200

    sha_hex = "c" * 40
    app_env.db.github_result.insert_one({
        "hash_md5": "hash-raw-1",
        "repo_full_name": "acme/app",
        "path": "config/.env",
        "blob_sha": sha_hex,
    })

    def fake_raw_fetch(url, params=None, headers=None, **kwargs):
        if f"/git/blobs/{sha_hex}" in url:
            b64 = base64.b64encode(b"SECRET_KEY=demo_value_123\n").decode()
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: {"content": b64, "size": 26})
        if "/commits" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: [{
                    "sha": "1234567890abcdef",
                    "html_url": "https://github.com/acme/app/commit/1234567",
                    "commit": {"message": "update env\nbody", "author": {"name": "alice", "date": "2026-11-26T08:00:00Z"}},
                }],
            )
        raise AssertionError(f"Unexpected url: {url}")

    with patch.object(mods.gh_search, "http_req", side_effect=fake_raw_fetch), patch.object(mods.gh_search.time, "sleep"):
        ok_raw = res_client.get("/api/github_result/raw_content/?hash_md5=hash-raw-1", headers=_auth_headers())
        assert ok_raw.status_code == 200
        assert ok_raw.json["code"] == 200
        rd = ok_raw.json["data"]
        assert "SECRET_KEY=demo_value_123" in rd["content"]
        assert rd["truncated"] is False
        assert len(rd["commits"]) == 1
        assert rd["commits"][0]["short_sha"] == "1234567"
        assert rd["commits"][0]["message"] == "update env"

    # 3. /api/system_config/general masks github_token on GET and merges masked lines on POST
    app_env.cfg.Config.CELERY_BROKER_URL = ""
    app_env.cfg.Config.GEOIP_CITY = ""
    app_env.cfg.Config.GEOIP_ASN = ""
    app_env.cfg.Config.FOFA_KEY = ""
    app_env.cfg.Config.FOFA_URL = ""
    app_env.cfg.Config.FOFA_MAX_PAGE = 5
    app_env.cfg.Config.FOFA_PAGE_SIZE = 2000
    app_env.cfg.Config.SO_SEARCH_COOKIE = ""
    app_env.cfg.Config.BING_SEARCH_COOKIE = ""
    app_env.cfg.Config.TYC_ID = ""
    app_env.cfg.Config.TYC_TOKEN = ""
    app_env.cfg.Config.DOMAIN_BRUTE_CONCURRENT = 300
    app_env.cfg.Config.ALT_DNS_CONCURRENT = 1500
    app_env.cfg.Config.FILE_LEAK_TOP_2k = ""
    app_env.cfg.Config.WEB_HOOK_URL = ""
    app_env.cfg.Config.WEB_HOOK_TOKEN = ""
    app_env.cfg.Config.DINGDING_SECRET = ""
    app_env.cfg.Config.DINGDING_ACCESS_TOKEN = ""
    app_env.cfg.Config.FEISHU_WEBHOOK = ""
    app_env.cfg.Config.FEISHU_SECRET = ""
    app_env.cfg.Config.WX_WORK_WEBHOOK = ""
    app_env.cfg.Config.TG_BOT_TOKEN = ""
    app_env.cfg.Config.TG_CHAT_ID = ""
    app_env.cfg.Config.EMAIL_HOST = ""
    app_env.cfg.Config.EMAIL_PORT = 465
    app_env.cfg.Config.EMAIL_USERNAME = ""
    app_env.cfg.Config.EMAIL_PASSWORD = ""
    app_env.cfg.Config.EMAIL_TO = ""
    app_env.cfg.Config.QUERY_PLUGIN_CONFIG = {}
    app_env.cfg.Config.PUSH_OPTIONS = []
    app_env.cfg.Config.NUCLEI_PUSH_SEVERITIES = []
    app_env.db.system_config.insert_one({"_id": "general_config", "github_token": f"{t1}\n{t2}"})

    app_env.monkeypatch.setitem(
        sys.modules,
        "app.utils.security_policy",
        types.SimpleNamespace(get_security_policy=Mock(), update_security_policy=Mock()),
    )
    app_env.monkeypatch.setitem(
        sys.modules,
        "app.utils.performance_config",
        types.SimpleNamespace(get_performance_config=Mock(), update_performance_config=Mock()),
    )
    app_env.monkeypatch.setitem(
        sys.modules,
        "app.services.system_config_service",
        types.SimpleNamespace(
            dispatch_test_push=Mock(),
            _UPDATE_CACHE={},
            get_local_version_str=Mock(return_value="1.0.0"),
            get_local_changelog_section=Mock(return_value=""),
            is_version_greater=Mock(return_value=False),
            check_system_update_info=Mock(return_value={}),
        ),
    )
    sys_cfg_route = load_source(app_env.monkeypatch, "app.routes.system_config", "app/routes/system_config.py")
    sys_client = make_client(app_env, sys_cfg_route.ns)
    get_res = sys_client.get("/api/system_config/general", headers=_auth_headers())
    assert get_res.status_code == 200
    echoed = get_res.json["data"]["github_token"]
    assert t1 not in echoed and t2 not in echoed
    assert get_res.json["data"]["github_token_count"] == 2

    t3 = "ghp_cccccccccccccccccccccccccccccccc3333"
    keep_first_masked = echoed.splitlines()[0]
    post_res = sys_client.post(
        "/api/system_config/general",
        headers=_auth_headers(),
        json={"github_token": f"{keep_first_masked}\n{t3}"},
    )
    assert post_res.status_code == 200
    saved_doc = app_env.db.system_config.find_one({"_id": "general_config"})
    assert mods.gh_client.parse_github_tokens(saved_doc["github_token"]) == [t1, t3]


def test_github_phase2_secret_scoring_templates_push_threshold_and_risk_filtering(app_env):
    mods = _setup_github_env(app_env)
    sc = mods.gh_scanner
    tpl = mods.gh_templates
    gs = mods.gh_search
    gt = mods.gh_tasks
    import base64

    # 1. High-risk real secrets vs placeholder downgrade & asset extraction
    real_ak = "LTAI5tAbCdEfGhIjKlMn1234"
    real_dsn = "mysql://prod_user:Sup3rS3cret!99@192.0.2.55:3306/orders"
    sample_high = (
        f"ALIYUN_AK={real_ak}\n"
        f"DB_URL={real_dsn}\n"
        "API_HOST=https://internal-api.acme-corp.example/v2/admin\n"
    )
    res_high = sc.scan_github_content(sample_high, path="deploy/.env")
    assert res_high["risk_level"] == "high"
    assert "Aliyun_AK_ID" in res_high["matched_rules"]
    assert "db_dsn_cred" in res_high["matched_rules"]
    # Previews must be masked (never echo raw secret verbatim)
    joined_previews = " ".join(p["masked"] for p in res_high["secret_previews"])
    assert real_ak not in joined_previews
    assert "Sup3rS3cret!99" not in joined_previews
    assert "192.0.2.55" in res_high["extracted_assets"]["ips"]
    assert "internal-api.acme-corp.example" in res_high["extracted_assets"]["domains"]

    sample_placeholder = (
        'password = "your_password_here"\n'
        'secret_key = "${APP_SECRET_KEY}"\n'
        'api_key = "example_dummy_value"\n'
    )
    res_low = sc.scan_github_content(sample_placeholder, path="docs/README.md")
    assert res_low["risk_level"] == "low"
    assert res_low["secret_previews"] == []

    # 2. Template pack compiler expands target x intents into REST-compliant queries
    compiled, display_kw, err = tpl.compile_github_queries(
        query_mode="template",
        target_expr="acme-corp.example",
        intent_templates=["creds", "sensitive_files"],
    )
    assert err == ""
    assert '"acme-corp.example"' in display_kw
    assert len(compiled) == 7  # 2 (creds) + 5 (sensitive_files)
    assert any(c["query"] == '"acme-corp.example" filename:.env' and c["intent"] == "sensitive_files" for c in compiled)
    for c in compiled:
        assert gs.validate_github_code_query(c["query"])[0] is True

    # 3. Monitor push_min_risk="high" filters low-risk alerts, masks secret in push, and enforces exclude_keywords
    app_env.cfg.Config.GITHUB_TOKEN = "ghp_phase2_token_fixture_00000001"
    mods.gh_client.reset_github_token_pool()
    sched_id = str(ObjectId())
    tid = str(ObjectId())
    app_env.db.github_task.insert_one({"_id": ObjectId(tid), "name": "tpl-mon", "keyword": "acme-corp.example", "status": "waiting"})

    def fake_phase2_http(url, params=None, headers=None, **kwargs):
        if "/search/code" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "total_count": 3,
                    "items": [
                        {
                            "git_url": "https://api.github.com/repos/acme/prod/git/blobs/a1",
                            "html_url": "https://github.com/acme/prod/blob/main/.env",
                            "repository": {"full_name": "acme/prod"},
                            "path": ".env",
                            "sha": "1" * 40,
                        },
                        {
                            "git_url": "https://api.github.com/repos/acme/docs/git/blobs/a2",
                            "html_url": "https://github.com/acme/docs/blob/main/guide.md",
                            "repository": {"full_name": "acme/docs"},
                            "path": "guide.md",
                            "sha": "2" * 40,
                        },
                        {
                            "git_url": "https://api.github.com/repos/acme/mock/git/blobs/a3",
                            "html_url": "https://github.com/acme/mock/blob/main/mock_fixture/a.env",
                            "repository": {"full_name": "acme/mock"},
                            "path": "mock_fixture/a.env",
                            "sha": "3" * 40,
                        },
                    ],
                },
            )
        if url.endswith("/a1"):
            b64 = base64.b64encode(sample_high.encode()).decode()
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: {"content": b64})
        if url.endswith("/a2"):
            b64 = base64.b64encode(b"See https://acme-corp.example for docs\n").decode()
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: {"content": b64})
        if "/commits" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: [{"commit": {"author": {"date": "2026-11-26T11:00:00Z"}}}],
            )
        raise AssertionError(f"Unexpected url (mock_fixture should be pruned before blob fetch): {url}")

    push_mock = Mock()
    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=push_mock))
    with patch.object(gs, "http_req", side_effect=fake_phase2_http), patch.object(gs.time, "sleep"):
        gt.github_task_monitor(
            tid,
            '"acme-corp.example"',
            sched_id,
            use_builtin_rules=False,
            exclude_keywords=["mock_fixture"],
            push_min_risk="high",
        )

    # 2 findings saved (mock_fixture pruned before blob fetch), only 1 high-risk pushed with masked secret
    saved_mon = list(app_env.db.github_monitor_result.find({"github_scheduler_id": sched_id}))
    assert len(saved_mon) == 2
    risk_by_path = {d["path"]: d["risk_level"] for d in saved_mon}
    assert risk_by_path == {".env": "high", "guide.md": "low"}
    assert push_mock.call_count == 1
    pushed_md = push_mock.call_args.kwargs["content"]
    assert "[高危]" in pushed_md
    assert "guide.md" not in pushed_md
    assert real_ak not in pushed_md  # masked in push alert

    # 4. Overview risk filter/sort, stats high_risk count, intent_templates & template-mode routes
    client = make_client(
        app_env,
        mods.gh_result_route.ns,
        mods.gh_task_route.ns,
        mods.gh_scheduler_route.ns,
    )
    high_only = client.get("/api/github_result/overview/?risk_level=high", headers=_auth_headers()).json["data"]
    assert high_only["total"] == 1
    assert high_only["items"][0]["risk_level"] == "high"

    sorted_risk = client.get("/api/github_result/overview/?sort_by=risk", headers=_auth_headers()).json["data"]
    assert sorted_risk["items"][0]["risk_level"] == "high"

    stats = client.get("/api/github_result/stats/", headers=_auth_headers()).json["data"]
    assert stats["high_risk"] == 1

    tpl_list = client.get("/api/github_result/intent_templates/", headers=_auth_headers()).json["data"]
    assert tpl_list["total"] == 5

    tpl_sched = client.post(
        "/api/github_scheduler/",
        headers=_auth_headers(),
        json={
            "name": "资产组模板策略",
            "query_mode": "template",
            "target_expr": "acme-corp.example",
            "intent_templates": ["creds", "cloud_aksk"],
            "push_min_risk": "high",
            "exclude_keywords": ["mock/"],
            "scope_id": "scope-1",
            "cron": "0 */6 * * *",
        },
    )
    assert tpl_sched.status_code == 200
    assert tpl_sched.json["code"] == 200
    assert tpl_sched.json["data"]["query_mode"] == "template"
    assert tpl_sched.json["data"]["push_min_risk"] == "high"
    assert tpl_sched.json["data"]["scope_id"] == "scope-1"


def test_github_phase3_multichannel_commits_issues_repos_gists_and_channel_filter(app_env):
    mods = _setup_github_env(app_env)
    gs = mods.gh_search
    gt = mods.gh_tasks

    app_env.cfg.Config.GITHUB_TOKEN = "ghp_phase3_token_fixture_00000001"
    mods.gh_client.reset_github_token_pool()
    app_env.db.github_ignored_repo.insert_one({"repo_full_name": "noisy/ignored", "reason": "noise"})

    tid = str(ObjectId())
    app_env.db.github_task.insert_one({
        "_id": ObjectId(tid),
        "name": "multi-channel-scan",
        "keyword": "org:acme acme-corp.example",
        "channels": ["commit", "issue", "repo", "gist"],
        "status": "waiting",
    })

    leaked_ak = "LTAI5tXyZaBcDeFgHiJk9876"
    seen_urls = []
    commit_queries = []

    def fake_phase3_http(url, params=None, headers=None, **kwargs):
        seen_urls.append(url)
        if "/search/commits" in url:
            q = (params or {}).get("q", "")
            commit_queries.append(q)
            if "author-email:@acme-corp.example" in q:
                return types.SimpleNamespace(
                    status_code=200,
                    headers={},
                    json=lambda: {
                        "total_count": 2,
                        "items": [
                            {
                                "sha": "abc1234567890abcdef1234567890abcdef12345",
                                "url": "https://api.github.com/repos/alice-dev/personal-tool/commits/abc1234",
                                "html_url": "https://github.com/alice-dev/personal-tool/commit/abc1234",
                                "repository": {"full_name": "alice-dev/personal-tool"},
                                "author": {"login": "alice-dev"},
                                "commit": {
                                    "message": "remove prod key",
                                    "author": {"name": "Alice", "email": "alice@acme-corp.example", "date": "2026-11-26T09:00:00Z"},
                                    "committer": {"date": "2026-11-26T09:00:00Z"},
                                },
                            },
                            {
                                "sha": "9999999999999999999999999999999999999999",
                                "url": "https://api.github.com/repos/noisy/ignored/commits/9999999",
                                "html_url": "https://github.com/noisy/ignored/commit/9999999",
                                "repository": {"full_name": "noisy/ignored"},
                                "author": {"login": "bot"},
                                "commit": {
                                    "message": "noise",
                                    "author": {"name": "Bot", "email": "bot@acme-corp.example", "date": "2026-11-26T08:00:00Z"},
                                },
                            },
                        ],
                    },
                )
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: {"total_count": 0, "items": []})

        if "/repos/alice-dev/personal-tool/commits/" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "files": [{
                        "filename": "deploy/.env",
                        "status": "modified",
                        "patch": f"@@ -1,2 +1,1 @@\n-ALIYUN_AK={leaked_ak}\n+ALIYUN_AK=REDACTED",
                    }]
                },
            )

        if "/search/issues" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "total_count": 1,
                    "items": [{
                        "number": 42,
                        "repository_url": "https://api.github.com/repos/acme/support-tracker",
                        "html_url": "https://github.com/acme/support-tracker/issues/42",
                        "url": "https://api.github.com/repos/acme/support-tracker/issues/42",
                        "title": "Auth failure on staging.acme-corp.example",
                        "body": "Debug curl failed with mysql://admin:ProdP@ss2026!@192.0.2.88:3306/app",
                        "state": "open",
                        "comments": 2,
                        "updated_at": "2026-11-26T10:00:00Z",
                        "user": {"login": "qa-user"},
                        "text_matches": [{"fragment": "mysql://admin:ProdP@ss2026!@192.0.2.88:3306/app"}],
                    }],
                },
            )

        if "/search/repositories" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "total_count": 1,
                    "items": [{
                        "full_name": "alice-dev/acme-internal-portal",
                        "html_url": "https://github.com/alice-dev/acme-internal-portal",
                        "url": "https://api.github.com/repos/alice-dev/acme-internal-portal",
                        "description": "Internal admin portal mirror for acme-corp.example",
                        "language": "Vue",
                        "stargazers_count": 3,
                        "forks_count": 1,
                        "topics": ["internal", "admin"],
                        "pushed_at": "2026-11-26T07:00:00Z",
                        "owner": {"login": "alice-dev"},
                    }],
                },
            )

        if "/orgs/acme/public_members" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: [{"login": "bob-ops"}],
            )

        if "/users/alice-dev/gists" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: [{
                    "id": "gist_alice_001",
                    "description": "backup env",
                    "html_url": "https://gist.github.com/alice-dev/gist_alice_001",
                    "updated_at": "2026-11-26T06:00:00Z",
                    "files": {"prod.env": {"size": 64}},
                }],
            )

        if "/users/bob-ops/gists" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: [{
                    "id": "gist_bob_benign",
                    "description": "notes",
                    "html_url": "https://gist.github.com/bob-ops/gist_bob_benign",
                    "updated_at": "2026-11-26T05:00:00Z",
                    "files": {"hello.txt": {"size": 12}},
                }],
            )

        if "/gists/gist_alice_001" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "id": "gist_alice_001",
                    "description": "backup env",
                    "html_url": "https://gist.github.com/alice-dev/gist_alice_001",
                    "updated_at": "2026-11-26T06:00:00Z",
                    "files": {"prod.env": {"size": 64, "content": f"AK={leaked_ak}\nHOST=db.acme-corp.example"}},
                },
            )

        if "/gists/gist_bob_benign" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "id": "gist_bob_benign",
                    "description": "notes",
                    "html_url": "https://gist.github.com/bob-ops/gist_bob_benign",
                    "updated_at": "2026-11-26T05:00:00Z",
                    "files": {"hello.txt": {"size": 12, "content": "hello world\n"}},
                },
            )

        raise AssertionError(f"Unexpected URL: {url}")

    with patch.object(gs, "http_req", side_effect=fake_phase3_http), patch.object(gs.time, "sleep"):
        gt.github_task_task(
            tid,
            "org:acme acme-corp.example",
            use_builtin_rules=False,
            channels=["commit", "issue", "repo", "gist"],
        )

    assert any("author-email:@acme-corp.example" in q for q in commit_queries)
    # Ignored repo must never trigger Core commit diff fetch or leak its author into Gist enumeration
    assert not any("noisy/ignored" in u for u in seen_urls)
    assert not any("/users/bot/gists" in u for u in seen_urls)

    saved = list(app_env.db.github_result.find({"github_task_id": tid}))
    by_channel = {d["channel"]: d for d in saved}
    # Benign unrelated gist from bob-ops filtered out -> exactly 4 findings (commit/issue/repo/gist)
    assert len(saved) == 4
    assert set(by_channel.keys()) == {"commit", "issue", "repo", "gist"}
    assert by_channel["commit"]["risk_level"] == "high"
    assert by_channel["commit"]["channel_meta"]["author_email"] == "alice@acme-corp.example"
    assert by_channel["issue"]["repo_full_name"] == "acme/support-tracker"
    assert by_channel["issue"]["risk_level"] == "high"
    assert by_channel["repo"]["repo_full_name"] == "alice-dev/acme-internal-portal"
    assert by_channel["repo"]["channel_meta"]["stars"] == 3
    assert by_channel["gist"]["risk_level"] == "high"
    assert by_channel["gist"]["channel_meta"]["owner_login"] == "alice-dev"

    # Overview channel filter, CSV channel column, and non-code channel syntax relaxation on routes
    client = make_client(
        app_env,
        mods.gh_result_route.ns,
        mods.gh_task_route.ns,
        mods.gh_scheduler_route.ns,
    )
    commit_ov = client.get("/api/github_result/overview/?channel=commit", headers=_auth_headers()).json["data"]
    assert commit_ov["total"] == 1
    assert commit_ov["items"][0]["channel"] == "commit"

    repo_ov = client.get("/api/github_result/overview/?channel=repo", headers=_auth_headers()).json["data"]
    assert repo_ov["total"] == 1
    assert repo_ov["items"][0]["repo_full_name"] == "alice-dev/acme-internal-portal"

    csv_export = client.get("/api/github_result/export/?format=csv", headers=_auth_headers()).data.decode("utf-8")
    assert "channel" in csv_export.splitlines()[0]
    assert "\ncommit," in csv_export and "\nrepo," in csv_export and "\nissue," in csv_export and "\ngist," in csv_export

    # Non-code channel task accepts commit-specific qualifiers like author-email:@domain
    ok_commit_task = client.post(
        "/api/github_task/",
        headers=_auth_headers(),
        json={
            "name": "员工邮箱提交排查",
            "keyword": "author-email:@acme-corp.example",
            "channels": ["commit"],
        },
    )
    assert ok_commit_task.status_code == 200
    assert ok_commit_task.json["code"] == 200
    assert ok_commit_task.json["data"]["channels"] == ["commit"]

    # Code-only channel still rejects unsupported /search/code qualifier
    bad_code_task = client.post(
        "/api/github_task/",
        headers=_auth_headers(),
        json={
            "name": "非法代码检索语法",
            "keyword": "is:archived acme-corp.example",
            "channels": ["code"],
        },
    )
    assert bad_code_task.json["code"] != 200

    ok_multi_sched = client.post(
        "/api/github_scheduler/",
        headers=_auth_headers(),
        json={
            "name": "多通道策略",
            "keyword": "acme-corp.example",
            "channels": ["code", "commit", "issue", "repo"],
            "cron": "0 */6 * * *",
        },
    )
    assert ok_multi_sched.status_code == 200
    assert ok_multi_sched.json["code"] == 200
    assert ok_multi_sched.json["data"]["channels"] == ["code", "commit", "issue", "repo"]


def test_github_phase4_cve_radar_cross_year_multipoc_antifake_enrichment_and_linkage(app_env):
    mods = _setup_github_env(app_env)
    from datetime import datetime, timezone
    from flask import Flask

    push_mock = Mock()
    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=push_mock))
    monitor_mod = load_source(app_env.monkeypatch, "app.tasks.github_threat_monitor", "app/tasks/github_threat_monitor.py")

    app_env.db.nuclei_template.insert_one({"template_id": "CVE-2024-88888", "tags": ["cve", "nginx"]})
    app_env.db.stat_finger.insert_one({"task_id": "t1", "name": "Nginx"})
    app_env.db.system_config.insert_one({
        "_id": "cve_radar_config",
        "enabled": True,
        "interval": 6,
        "min_severity": "high",
        "watch_keywords": [],
        "only_asset_matched": False,
    })

    recent_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pass_num = {"val": 1}
    seen_queries = []

    def fake_http(url, params=None, headers=None, **kwargs):
        if "/search/repositories" in url:
            q = (params or {}).get("q", "")
            seen_queries.append(q)
            if pass_num["val"] == 1:
                return types.SimpleNamespace(
                    status_code=200,
                    headers={},
                    json=lambda: {
                        "items": [
                            # Noise 1: empty repo (size=0) -> dropped
                            {"name": "CVE-2024-88888", "full_name": "empty-squat/CVE-2024-88888", "html_url": "https://github.com/empty-squat/CVE-2024-88888", "size": 0, "fork": False, "pushed_at": recent_iso, "owner": {"login": "empty-squat"}},
                            # Noise 2: fork -> dropped
                            {"name": "CVE-2024-88888", "full_name": "forker/CVE-2024-88888", "html_url": "https://github.com/forker/CVE-2024-88888", "size": 20, "fork": True, "pushed_at": recent_iso, "owner": {"login": "forker"}},
                            # Noise 3: known mirror bot -> dropped
                            {"name": "CVE-2024-88888", "full_name": "nomi-sec/CVE-2024-88888", "html_url": "https://github.com/nomi-sec/CVE-2024-88888", "size": 20, "fork": False, "pushed_at": recent_iso, "owner": {"login": "nomi-sec"}},
                            # Low-trust commercial bait PoC -> stored with commercial_lure flag, must NOT push
                            {"name": "CVE-2024-88888-buy", "full_name": "scam/CVE-2024-88888-buy", "html_url": "https://github.com/scam/CVE-2024-88888-buy", "description": "DM to buy full exploit on t.me/scam", "size": 5, "fork": False, "stargazers_count": 0, "language": None, "pushed_at": recent_iso, "created_at": recent_iso, "owner": {"login": "scam"}},
                            # Medium CVE -> stored, filtered out of push by min_severity="high"
                            {"name": "CVE-2026-11111", "full_name": "dev/CVE-2026-11111", "html_url": "https://github.com/dev/CVE-2026-11111", "description": "PoC for minor widget bug", "size": 30, "fork": False, "stargazers_count": 3, "language": "Python", "pushed_at": recent_iso, "owner": {"login": "dev"}},
                        ]
                    },
                )
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "items": [
                        {
                            "name": "CVE-2024-88888-poc",
                            "full_name": "sec-researcher/CVE-2024-88888-poc",
                            "html_url": "https://github.com/sec-researcher/CVE-2024-88888-poc",
                            "description": "Working Python PoC for Nginx HTTP/3 parser RCE vulnerability",
                            "size": 120,
                            "fork": False,
                            "stargazers_count": 45,
                            "forks_count": 10,
                            "language": "Python",
                            "pushed_at": recent_iso,
                            "owner": {"login": "sec-researcher"},
                        }
                    ]
                },
            )

        if "/advisories" in url:
            cve_q = (params or {}).get("cve_id", "")
            if cve_q == "CVE-2026-11111":
                return types.SimpleNamespace(
                    status_code=200,
                    headers={},
                    json=lambda: [{
                        "ghsa_id": "GHSA-1111-2222-3333",
                        "summary": "Moderate XSS in Widget",
                        "severity": "moderate",
                        "cvss": {"score": 5.3},
                        "cwes": [{"cwe_id": "CWE-79"}],
                        "vulnerabilities": [{"package": {"name": "demo-widget"}}],
                    }],
                )
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: [])

        if "cveawg.mitre.org/api/cve/CVE-2024-88888" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: {
                    "containers": {
                        "cna": {
                            "descriptions": [{"lang": "en", "value": "Remote code execution in Nginx HTTP/3 module"}],
                            "metrics": [{"cvssV3_1": {"baseScore": 9.8, "baseSeverity": "CRITICAL"}}],
                            "problemTypes": [{"descriptions": [{"cweId": "CWE-78"}]}],
                            "affected": [{"vendor": "F5", "product": "Nginx"}],
                        }
                    }
                },
            )

        return types.SimpleNamespace(status_code=404, headers={}, json=lambda: {})

    with patch.object(monitor_mod.utils, "http_req", side_effect=fake_http):
        # Pass 1: scam PoC & medium CVE -> 0 push alerts
        monitor_mod.GithubCveMonitorTask().run()
        assert any("CVE-20 pushed:>=" in q for q in seen_queries)
        assert push_mock.call_count == 0
        doc_med = app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-11111"})
        assert doc_med["severity"] == "medium"
        assert doc_med["cvss_score"] == 5.3
        doc_888_p1 = app_env.db.github_cve_history.find_one({"cve_name": "CVE-2024-88888"})
        assert doc_888_p1["poc_count"] == 1
        assert "commercial_lure" in doc_888_p1["risk_flags"]
        assert doc_888_p1["pushed_notified"] is False

        # Pass 2: genuine high-quality PoC arrives -> promoted to #1, aggregated, pushed ONCE
        pass_num["val"] = 2
        monitor_mod.GithubCveMonitorTask().run()
        doc_888_p2 = app_env.db.github_cve_history.find_one({"cve_name": "CVE-2024-88888"})
        assert doc_888_p2["poc_count"] == 2
        assert doc_888_p2["cve_url"] == "https://github.com/sec-researcher/CVE-2024-88888-poc"
        assert doc_888_p2["severity"] == "critical"
        assert doc_888_p2["cvss_score"] == 9.8
        assert doc_888_p2["nuclei_matched"] is True
        assert "Nginx" in doc_888_p2["asset_matched_tags"]
        assert doc_888_p2["pushed_notified"] is True
        assert push_mock.call_count == 1

        # Pass 3: repeat run does not duplicate push
        monitor_mod.GithubCveMonitorTask().run()
        assert push_mock.call_count == 1

    # Route tests: /cve_history filtering + /cve_config push filter persistence
    web = Flask("phase4-cve-test")
    web.config["TESTING"] = True
    web.register_blueprint(mods.gh_threat_route.github_threat_bp, url_prefix="/api/github_threat")
    tclient = web.test_client()

    crit = tclient.get(
        "/api/github_threat/cve_history?severity=critical&asset_matched=true&nuclei_matched=true",
        headers=_auth_headers(),
    ).json["data"]
    assert len(crit) == 1
    assert crit[0]["cve_name"] == "CVE-2024-88888"

    cfg_save = tclient.post(
        "/api/github_threat/cve_config",
        headers=_auth_headers(),
        json={"enabled": True, "interval": 6, "min_severity": "high", "watch_keywords": ["nginx", "spring"], "only_asset_matched": True},
    )
    assert cfg_save.json["code"] == 200
    cfg_get = tclient.get("/api/github_threat/cve_config", headers=_auth_headers()).json["data"]
    assert cfg_get["min_severity"] == "high"
    assert cfg_get["watch_keywords"] == ["nginx", "spring"]
    assert cfg_get["only_asset_matched"] is True


def test_github_phase4_tools_radar_3tier_fallback_prerelease_assets_and_etag304(app_env):
    mods = _setup_github_env(app_env)
    from flask import Flask

    push_mock = Mock()
    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=push_mock))
    monitor_mod = load_source(app_env.monkeypatch, "app.tasks.github_threat_monitor", "app/tasks/github_threat_monitor.py")

    app_env.db.github_tools_target.insert_many([
        {"repo_url": "https://api.github.com/repos/acme/rel-tool", "last_tag": "v1.4.0", "include_prerelease": False},
        {"repo_url": "https://api.github.com/repos/acme/tag-tool", "last_tag": ""},
        {"repo_url": "https://api.github.com/repos/sqlmapproject/sqlmap", "last_tag": ""},
    ])

    received_etags = []

    def fake_tools_http(url, params=None, headers=None, **kwargs):
        inm = (headers or {}).get("If-None-Match", "")
        if inm:
            received_etags.append((url, inm))
        if "acme/rel-tool/releases" in url:
            if inm == '"etag-rel-1"':
                return types.SimpleNamespace(status_code=304, headers={"ETag": '"etag-rel-1"'}, json=lambda: None)
            return types.SimpleNamespace(
                status_code=200,
                headers={"ETag": '"etag-rel-1"'},
                json=lambda: [
                    {"tag_name": "v2.0-draft", "draft": True, "prerelease": False, "html_url": "https://github.com/acme/rel-tool/releases/tag/v2.0-draft"},
                    {"tag_name": "v2.0-rc1", "draft": False, "prerelease": True, "published_at": "2026-11-26T10:00:00Z", "html_url": "https://github.com/acme/rel-tool/releases/tag/v2.0-rc1", "name": "RC1", "body": "rc notes", "assets": [{"name": "rel-rc.tgz", "size": 2048, "browser_download_url": "https://github.com/acme/rel-tool/releases/download/v2.0-rc1/rel-rc.tgz"}]},
                    {"tag_name": "v1.5.0", "draft": False, "prerelease": False, "published_at": "2026-11-25T10:00:00Z", "html_url": "https://github.com/acme/rel-tool/releases/tag/v1.5.0", "name": "Stable 1.5", "body": "stable notes", "assets": [{"name": "rel-linux.tgz", "size": 4096, "browser_download_url": "https://github.com/acme/rel-tool/releases/download/v1.5.0/rel-linux.tgz"}]},
                ],
            )
        if "acme/tag-tool/releases" in url:
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: [])
        if "acme/tag-tool/tags" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={"ETag": '"etag-tag-1"'},
                json=lambda: [{"name": "v0.9.1", "commit": {"sha": "1122334455667788"}}],
            )
        if "sqlmapproject/sqlmap/releases" in url or "sqlmapproject/sqlmap/tags" in url:
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: [])
        if "sqlmapproject/sqlmap/commits" in url:
            return types.SimpleNamespace(
                status_code=200,
                headers={"ETag": '"etag-commit-1"'},
                json=lambda: [{
                    "sha": "abcdef1234567890abcdef1234567890abcdef12",
                    "html_url": "https://github.com/sqlmapproject/sqlmap/commit/abcdef1",
                    "commit": {"message": "Fix tamper script\nDetails", "committer": {"date": "2026-11-26T08:00:00Z"}},
                }],
            )
        return types.SimpleNamespace(status_code=404, headers={}, json=lambda: {})

    with patch.object(monitor_mod.utils, "http_req", side_effect=fake_tools_http):
        # Run 1: Release (skipping draft & prerelease) + Tag fallback + Commit fallback
        monitor_mod.GithubToolsMonitorTask().run()

        rel_doc = app_env.db.github_tools_target.find_one({"repo_url": "https://api.github.com/repos/acme/rel-tool"})
        assert rel_doc["last_tag"] == "v1.5.0"
        assert rel_doc["track_mode"] == "release"
        assert rel_doc["etag"] == '"etag-rel-1"'
        assert len(rel_doc["release_assets"]) == 1
        assert rel_doc["release_assets"][0]["name"] == "rel-linux.tgz"
        assert push_mock.call_count == 1  # bumped from v1.4.0 -> v1.5.0

        tag_doc = app_env.db.github_tools_target.find_one({"repo_url": "https://api.github.com/repos/acme/tag-tool"})
        assert tag_doc["track_mode"] == "tag"
        assert tag_doc["last_tag"] == "v0.9.1"

        sqlmap_doc = app_env.db.github_tools_target.find_one({"repo_url": "https://api.github.com/repos/sqlmapproject/sqlmap"})
        assert sqlmap_doc["track_mode"] == "commit"
        assert sqlmap_doc["last_tag"] == "commit@abcdef1"

        # Run 2: ETag 304 avoids reprocessing rel-tool
        monitor_mod.GithubToolsMonitorTask().run()
        assert any("acme/rel-tool/releases" in u and et == '"etag-rel-1"' for u, et in received_etags)
        assert push_mock.call_count == 1

        # Toggle include_prerelease=True via route -> clears ETag and picks v2.0-rc1 on Run 3
        web = Flask("phase4-tools-test")
        web.config["TESTING"] = True
        web.register_blueprint(mods.gh_threat_route.github_threat_bp, url_prefix="/api/github_threat")
        tclient = web.test_client()
        upd = tclient.post(
            "/api/github_threat/tools_target/update",
            headers=_auth_headers(),
            json={"repo_url": "https://api.github.com/repos/acme/rel-tool", "include_prerelease": True},
        )
        assert upd.json["code"] == 200
        assert app_env.db.github_tools_target.find_one({"repo_url": "https://api.github.com/repos/acme/rel-tool"})["etag"] == ""

        monitor_mod.GithubToolsMonitorTask().run()
        rel_doc_after = app_env.db.github_tools_target.find_one({"repo_url": "https://api.github.com/repos/acme/rel-tool"})
        assert rel_doc_after["last_tag"] == "v2.0-rc1"
        assert push_mock.call_count == 2


def test_github_phase4_hackers_radar_baseline_diff_stars_gists_and_event_filter(app_env):
    mods = _setup_github_env(app_env)
    from flask import Flask

    push_mock = Mock()
    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=push_mock))
    monitor_mod = load_source(app_env.monkeypatch, "app.tasks.github_threat_monitor", "app/tasks/github_threat_monitor.py")

    app_env.db.system_config.insert_one({
        "_id": "hackers_radar_config",
        "enabled": True,
        "interval": 6,
        "track_repos": True,
        "track_stars": True,
        "track_gists": True,
    })
    app_env.db.github_hackers_target.insert_one({"github_id": "researcher1"})

    phase = {"step": 1}
    star_accept_seen = []

    def fake_hacker_http(url, params=None, headers=None, **kwargs):
        inm = (headers or {}).get("If-None-Match", "")
        if "/users/researcher1/repos" in url:
            if phase["step"] == 3 and inm == '"r-etag-2"':
                return types.SimpleNamespace(status_code=304, headers={"ETag": '"r-etag-2"'}, json=lambda: None)
            repos = [{
                "full_name": "researcher1/old-repo",
                "name": "old-repo",
                "fork": False,
                "created_at": "2023-01-01T00:00:00Z",
                "pushed_at": "2023-01-02T00:00:00Z",
                "html_url": "https://github.com/researcher1/old-repo",
                "description": "Old repo",
                "language": "Go",
                "stargazers_count": 10,
            }]
            if phase["step"] >= 2:
                # 2022 private repo flipped public today (would have been missed by old 24h created_at check!)
                repos.insert(0, {
                    "full_name": "researcher1/secret-turned-public",
                    "name": "secret-turned-public",
                    "fork": False,
                    "created_at": "2022-05-01T00:00:00Z",
                    "pushed_at": "2026-11-26T10:00:00Z",
                    "html_url": "https://github.com/researcher1/secret-turned-public",
                    "description": "Private PoC released publicly",
                    "language": "Python",
                    "stargazers_count": 5,
                })
            return types.SimpleNamespace(status_code=200, headers={"ETag": f'"r-etag-{phase["step"]}"'}, json=lambda: repos)

        if "/users/researcher1/starred" in url:
            star_accept_seen.append((headers or {}).get("Accept", ""))
            if phase["step"] == 3 and inm == '"s-etag-2"':
                return types.SimpleNamespace(status_code=304, headers={"ETag": '"s-etag-2"'}, json=lambda: None)
            stars = [{
                "starred_at": "2025-01-01T00:00:00Z",
                "repo": {"full_name": "other/old-star", "html_url": "https://github.com/other/old-star", "description": "old", "language": "C", "stargazers_count": 100},
            }]
            if phase["step"] >= 2:
                stars.insert(0, {
                    "starred_at": "2026-11-26T11:00:00Z",
                    "repo": {"full_name": "vendor/new-0day-poc", "html_url": "https://github.com/vendor/new-0day-poc", "description": "Fresh 0day PoC", "language": "Rust", "stargazers_count": 88},
                })
            return types.SimpleNamespace(status_code=200, headers={"ETag": f'"s-etag-{phase["step"]}"'}, json=lambda: stars)

        if "/users/researcher1/gists" in url:
            if phase["step"] == 3 and inm == '"g-etag-2"':
                return types.SimpleNamespace(status_code=304, headers={"ETag": '"g-etag-2"'}, json=lambda: None)
            gists = [{"id": "gist-old-1", "description": "old snippet", "html_url": "https://gist.github.com/researcher1/gist-old-1", "created_at": "2024-01-01T00:00:00Z", "files": {"a.py": {"language": "Python"}}}]
            if phase["step"] >= 2:
                gists.insert(0, {"id": "gist-new-2", "description": "bypass payload", "html_url": "https://gist.github.com/researcher1/gist-new-2", "created_at": "2026-11-26T12:00:00Z", "files": {"bypass.sh": {"language": "Shell"}}})
            return types.SimpleNamespace(status_code=200, headers={"ETag": f'"g-etag-{phase["step"]}"'}, json=lambda: gists)

        return types.SimpleNamespace(status_code=404, headers={}, json=lambda: {})

    with patch.object(monitor_mod.utils, "http_req", side_effect=fake_hacker_http):
        # Step 1: silent baseline initialization (0 pushes, 0 historical flood)
        monitor_mod.GithubHackersMonitorTask().run()
        assert push_mock.call_count == 0
        assert app_env.db.github_hackers_history.count_documents({}) == 0
        t_doc = app_env.db.github_hackers_target.find_one({"github_id": "researcher1"})
        assert t_doc["repos_baseline_ready"] is True
        assert t_doc["stars_baseline_ready"] is True
        assert t_doc["gists_baseline_ready"] is True
        assert any("star+json" in a for a in star_accept_seen)

        # Step 2: incremental diff catches old private->public repo, new Star, and new Gist
        phase["step"] = 2
        monitor_mod.GithubHackersMonitorTask().run()
        assert push_mock.call_count == 3
        events = list(app_env.db.github_hackers_history.find({"owner": "researcher1"}))
        assert {e["event_type"] for e in events} == {"repo", "star", "gist"}

        # Step 3: ETag 304 produces 0 new inserts & 0 pushes
        phase["step"] = 3
        monitor_mod.GithubHackersMonitorTask().run()
        assert push_mock.call_count == 3

    # Route tests: found_count includes star/gist via owner, event_type filter & hackers_config
    web = Flask("phase4-hackers-test")
    web.config["TESTING"] = True
    web.register_blueprint(mods.gh_threat_route.github_threat_bp, url_prefix="/api/github_threat")
    tclient = web.test_client()

    targets_resp = tclient.get("/api/github_threat/hackers_target", headers=_auth_headers()).json["data"]
    assert targets_resp[0]["found_count"] == 3
    assert "baseline_repos" not in targets_resp[0]

    stars_only = tclient.get("/api/github_threat/hackers_history?github_id=researcher1&event_type=star", headers=_auth_headers()).json["data"]
    assert len(stars_only) == 1
    assert stars_only[0]["full_name"] == "vendor/new-0day-poc"

    gists_only = tclient.get("/api/github_threat/hackers_history?github_id=researcher1&event_type=gist", headers=_auth_headers()).json["data"]
    assert len(gists_only) == 1
    assert gists_only[0]["gist_id"] == "gist-new-2"

    hcfg_save = tclient.post(
        "/api/github_threat/hackers_config",
        headers=_auth_headers(),
        json={"enabled": True, "interval": 6, "track_repos": True, "track_stars": True, "track_gists": False},
    )
    assert hcfg_save.json["code"] == 200
    hcfg_get = tclient.get("/api/github_threat/hackers_config", headers=_auth_headers()).json["data"]
    assert hcfg_get["track_stars"] is True
    assert hcfg_get["track_gists"] is False


def test_cve_history_server_pagination_sorting_and_filters(app_env):
    mods = _setup_github_env(app_env)
    from datetime import datetime, timedelta
    from app import utils as app_utils
    from flask import Flask

    base_dt = datetime.strptime(str(app_utils.curr_date())[:10], "%Y-%m-%d")
    today = base_dt.strftime("%Y-%m-%d")
    d_minus_1 = (base_dt - timedelta(days=1)).strftime("%Y-%m-%d")
    d_minus_5 = (base_dt - timedelta(days=5)).strftime("%Y-%m-%d")
    d_minus_6 = (base_dt - timedelta(days=6)).strftime("%Y-%m-%d")
    d_minus_9 = (base_dt - timedelta(days=9)).strftime("%Y-%m-%d")
    app_env.db.github_cve_history.insert_many([
        {
            "cve_name": "CVE-2026-142748",
            "cve_url": "https://github.com/dinosn/CVE-2026-142748",
            "desc": "Code injection in .NET Framework",
            "affected_products": ["Microsoft .NET Framework 4.8"],
            "severity": "critical",
            "pushed_at": today,
            "last_pushed_at": f"{today} 10:25:39",
            "insert_time": f"{d_minus_9} 02:48:57",
            "poc_count": 15,
            "asset_matched_tags": ["IIS"],
        },
        {
            "cve_name": "CVE-2026-200001",
            "cve_url": "https://github.com/org/poc-a",
            "desc": "Newer insert but older push",
            "affected_products": ["DemoApp"],
            "severity": "medium",
            "pushed_at": d_minus_5,
            "last_pushed_at": f"{d_minus_5} 09:00:00",
            "insert_time": f"{d_minus_1} 20:00:00",
            "poc_count": 1,
        },
        {
            "cve_name": "CVE-2026-200002",
            "cve_url": "https://github.com/org/poc-b",
            "desc": "Inserted today with moderate PoC count",
            "affected_products": ["Gateway"],
            "severity": "high",
            "pushed_at": d_minus_6,
            "last_pushed_at": f"{d_minus_6} 08:00:00",
            "insert_time": f"{today} 08:15:00",
            "poc_count": 4,
        },
    ])

    web = Flask("cve-pagination-test")
    web.config["TESTING"] = True
    web.register_blueprint(mods.gh_threat_route.github_threat_bp, url_prefix="/api/github_threat")
    tclient = web.test_client()

    # Default sort_by=active brings CVE-2026-142748 to the top despite older insert_time
    page1 = tclient.get("/api/github_threat/cve_history?page=1&size=2", headers=_auth_headers()).json
    assert page1["code"] == 200
    assert isinstance(page1["data"], list)
    assert [r["cve_name"] for r in page1["data"]] == ["CVE-2026-142748", "CVE-2026-200001"]
    assert page1["total"] == 3
    assert page1["all_total"] == 3
    assert page1["page"] == 1
    assert page1["size"] == 2
    assert page1["sort_by"] == "active"

    page2 = tclient.get("/api/github_threat/cve_history?page=2&size=2", headers=_auth_headers()).json
    assert [r["cve_name"] for r in page2["data"]] == ["CVE-2026-200002"]

    # Sort by insert_time and poc_count
    by_insert = tclient.get("/api/github_threat/cve_history?sort_by=insert_time", headers=_auth_headers()).json
    assert by_insert["data"][0]["cve_name"] == "CVE-2026-200002"
    assert by_insert["data"][-1]["cve_name"] == "CVE-2026-142748"

    by_poc = tclient.get("/api/github_threat/cve_history?sort_by=poc_count", headers=_auth_headers()).json
    assert [r["cve_name"] for r in by_poc["data"]] == ["CVE-2026-142748", "CVE-2026-200002", "CVE-2026-200001"]

    # Dedicated server filters keep total=filtered and all_total=collection size
    by_id = tclient.get("/api/github_threat/cve_history?cve_name=142748", headers=_auth_headers()).json
    assert [r["cve_name"] for r in by_id["data"]] == ["CVE-2026-142748"]
    assert by_id["total"] == 1
    assert by_id["all_total"] == 3

    by_desc = tclient.get("/api/github_threat/cve_history?desc=.NET%20Framework%204.8", headers=_auth_headers()).json
    assert [r["cve_name"] for r in by_desc["data"]] == ["CVE-2026-142748"]

    # today_only matches either insert_time or last_pushed_at/pushed_at on today's date
    today_active = tclient.get("/api/github_threat/cve_history?today_only=true", headers=_auth_headers()).json
    assert {r["cve_name"] for r in today_active["data"]} == {"CVE-2026-142748", "CVE-2026-200002"}
    assert today_active["total"] == 2
    assert today_active["all_total"] == 3


def test_cve_push_notified_requires_delivery_and_respects_72h_retry_window(app_env):
    _setup_github_env(app_env)
    from datetime import datetime, timedelta, timezone

    deliver_flag = {"ok": False}
    push_calls = []

    def fake_unified_push(push_type, title, body):
        push_calls.append((push_type, title))
        return deliver_flag["ok"]

    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=fake_unified_push))
    monitor_mod = load_source(app_env.monkeypatch, "app.tasks.github_threat_monitor", "app/tasks/github_threat_monitor.py")

    now_utc = datetime.now(timezone.utc).replace(microsecond=0)
    first_push_iso = (now_utc - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    second_push_iso = (now_utc - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    curr_local = datetime.strptime(str(monitor_mod.utils.curr_date())[:19], "%Y-%m-%d %H:%M:%S")
    stale_insert = (curr_local - timedelta(hours=80)).strftime("%Y-%m-%d %H:%M:%S")

    app_env.db.github_cve_history.insert_one({
        "cve_name": "CVE-2026-990002",
        "cve_url": "https://github.com/org/stale-poc",
        "desc": "Stale unnotified CVE",
        "severity": "critical",
        "pushed_at": first_push_iso[:10],
        "last_pushed_at": monitor_mod._iso_to_bj_str(first_push_iso, include_time=True),
        "insert_time": stale_insert,
        "poc_repos": [],
        "poc_count": 1,
        "pushed_notified": False,
    })

    step = {"val": 1}

    def fake_http(url, params=None, headers=None, **kwargs):
        if "/search/repositories" in url:
            pushed_ts = first_push_iso if step["val"] == 1 else second_push_iso
            items = [
                {
                    "name": "CVE-2026-990001",
                    "full_name": "sec/CVE-2026-990001",
                    "html_url": "https://github.com/sec/CVE-2026-990001",
                    "description": "Valid Python proof of concept for remote issue",
                    "stargazers_count": 10,
                    "forks_count": 2,
                    "size": 30,
                    "language": "Python",
                    "fork": False,
                    "created_at": first_push_iso,
                    "pushed_at": pushed_ts,
                    "owner": {"login": "sec"},
                }
            ]
            if step["val"] == 2:
                items.append({
                    "name": "CVE-2026-990002",
                    "full_name": "sec/CVE-2026-990002",
                    "html_url": "https://github.com/sec/CVE-2026-990002",
                    "description": "Updated PoC for stale unnotified CVE record",
                    "stargazers_count": 12,
                    "forks_count": 1,
                    "size": 25,
                    "language": "Python",
                    "fork": False,
                    "created_at": first_push_iso,
                    "pushed_at": second_push_iso,
                    "owner": {"login": "sec"},
                })
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: {"items": items})
        if "/advisories" in url:
            return types.SimpleNamespace(status_code=200, headers={}, json=lambda: [])
        return types.SimpleNamespace(status_code=404, headers={}, text="", json=lambda: {})

    with patch.object(monitor_mod.utils, "http_req", side_effect=fake_http):
        # Step 1: delivery returns False (e.g. push_options disabled / channel failure) -> stays False
        monitor_mod.GithubCveMonitorTask().run()
        doc1 = app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-990001"})
        assert doc1 is not None
        assert doc1["pushed_notified"] is False
        assert doc1["last_pushed_at"] == monitor_mod._iso_to_bj_str(first_push_iso, include_time=True)

        # Step 2: delivery recovers -> fresh CVE retries & flips to True, stale (>72h) CVE is NOT re-pushed
        deliver_flag["ok"] = True
        step["val"] = 2
        push_calls.clear()
        monitor_mod.GithubCveMonitorTask().run()
        doc1_after = app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-990001"})
        doc2_after = app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-990002"})
        assert doc1_after["pushed_notified"] is True
        assert doc1_after["last_pushed_at"] == monitor_mod._iso_to_bj_str(second_push_iso, include_time=True)
        assert doc2_after["pushed_notified"] is False
        assert doc2_after["last_pushed_at"] == monitor_mod._iso_to_bj_str(second_push_iso, include_time=True)
        assert len(push_calls) == 1
        assert "CVE-2026-990001" in push_calls[0][1]


def test_unified_push_return_value_reflects_actual_delivery(app_env):
    _setup_github_env(app_env)
    push_mod = load_source(app_env.monkeypatch, "app.utils.push", "app/utils/push.py")

    def _reset_channels(push_options, feishu=False):
        app_env.monkeypatch.setattr(push_mod.Config, "PUSH_OPTIONS", push_options, raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "DINGDING_ACCESS_TOKEN", "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "DINGDING_SECRET", "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "FEISHU_WEBHOOK", "https://open.example.com/hook" if feishu else "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "FEISHU_SECRET", "sec" if feishu else "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "WX_WORK_WEBHOOK", "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "EMAIL_HOST", "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "EMAIL_USERNAME", "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "EMAIL_PASSWORD", "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "EMAIL_TO", "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "TG_BOT_TOKEN", "", raising=False)
        app_env.monkeypatch.setattr(push_mod.Config, "TG_CHAT_ID", "", raising=False)

    # Disabled event switch
    _reset_channels([], feishu=True)
    with patch.object(push_mod, "feishu_send", return_value={"code": 0}) as feishu_mock:
        assert push_mod.unified_push("github_cve", "title", "body") is False
        feishu_mock.assert_not_called()

    # Enabled switch but no channels configured
    _reset_channels(["github_cve"], feishu=False)
    assert push_mod.unified_push("github_cve", "title", "body") is False

    # Configured channel returns error payload
    _reset_channels(["github_cve"], feishu=True)
    with patch.object(push_mod, "feishu_send", return_value={"code": 19021, "msg": "sign fail"}):
        assert push_mod.unified_push("github_cve", "title", "body") is False

    # Configured channel succeeds (v2 code=0 and v1 StatusCode=0)
    with patch.object(push_mod, "feishu_send", return_value={"code": 0}):
        assert push_mod.unified_push("github_cve", "title", "body") is True
    with patch.object(push_mod, "feishu_send", return_value={"StatusCode": 0}):
        assert push_mod.unified_push("github_cve", "title", "body") is True


def test_backfill_cve_last_pushed_at_is_idempotent(app_env):
    _setup_github_env(app_env)
    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=Mock(return_value=True)))
    load_source(app_env.monkeypatch, "app.tasks.github_threat_monitor", "app/tasks/github_threat_monitor.py")
    arlupdate_mod = load_source(app_env.monkeypatch, "app.utils.arlupdate", "app/utils/arlupdate.py")

    app_env.db.github_cve_history.insert_many([
        {
            "cve_name": "CVE-2026-142748",
            "pushed_at": "2026-12-10",
            "insert_time": "2026-12-09 02:48:57",
        },
        {
            "cve_name": "CVE-2026-142749",
            "pushed_at": "2026-12-09",
            "insert_time": "2026-12-09 14:22:11",
        },
        {
            "cve_name": "CVE-2026-142750",
            "pushed_at": "2026-12-10",
            "last_pushed_at": "2026-12-10 09:30:00",
            "insert_time": "2026-12-09 01:00:00",
        },
    ])

    arlupdate_mod.backfill_cve_last_pushed_at()
    assert app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-142748"})["last_pushed_at"] == "2026-12-10 00:00:00"
    assert app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-142749"})["last_pushed_at"] == "2026-12-09 14:22:11"
    assert app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-142750"})["last_pushed_at"] == "2026-12-10 09:30:00"

    # Re-running keeps timestamps intact
    arlupdate_mod.backfill_cve_last_pushed_at()
    assert app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-142748"})["last_pushed_at"] == "2026-12-10 00:00:00"


def test_cve_search_pagination_watermark_anon_cap_and_rate_limit(app_env):
    _setup_github_env(app_env)
    from datetime import datetime, timedelta, timezone

    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=Mock(return_value=True)))
    monitor_mod = load_source(app_env.monkeypatch, "app.tasks.github_threat_monitor", "app/tasks/github_threat_monitor.py")
    monitor_mod.CVE_SEARCH_PER_PAGE = 2  # keep fixture compact while exercising exact page boundary

    now_utc = datetime(2026, 12, 10, 4, 0, 0, tzinfo=timezone.utc)
    recent_iso = (now_utc - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old_iso = (now_utc - timedelta(hours=10)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _make_item(slug, updated_iso):
        return {"full_name": slug, "name": slug.split("/")[-1], "updated_at": updated_iso, "pushed_at": updated_iso}

    # 1. Authenticated: stops early once updated_at crosses last_finish_time - 2h watermark
    app_env.cfg.Config.GITHUB_TOKEN = "placeholder-token-value"
    calls = []

    def fake_get_watermark(url, params=None, **kwargs):
        page = params["page"]
        q = params["q"]
        calls.append((q, page))
        ts = recent_iso if page == 1 else old_iso
        items = [_make_item(f"org/r-{q[:8]}-{page}-a", ts), _make_item(f"org/r-{q[:8]}-{page}-b", ts)]
        return types.SimpleNamespace(data={"items": items}, not_modified=False), False

    last_finish = (now_utc - timedelta(hours=6)).timestamp()  # cutoff = now - 8h
    with patch.object(monitor_mod, "_threat_github_get", side_effect=fake_get_watermark):
        res = monitor_mod.GithubCveMonitorTask()._search_cve_repos(now_utc, last_finish_time=last_finish)
    assert [p for _, p in calls] == [1, 2, 1, 2]
    assert len(res) == 8

    # 2. Unauthenticated without watermark: capped at CVE_SEARCH_MAX_PAGES_ANON (2 pages per query)
    app_env.cfg.Config.GITHUB_TOKEN = ""
    anon_calls = []

    def fake_get_anon(url, params=None, **kwargs):
        page = params["page"]
        q = params["q"]
        anon_calls.append((q, page))
        items = [_make_item(f"org/a-{q[:8]}-{page}-1", recent_iso), _make_item(f"org/a-{q[:8]}-{page}-2", recent_iso)]
        return types.SimpleNamespace(data={"items": items}, not_modified=False), False

    with patch.object(monitor_mod, "_threat_github_get", side_effect=fake_get_anon):
        monitor_mod.GithubCveMonitorTask()._search_cve_repos(now_utc, last_finish_time=0)
    assert [p for _, p in anon_calls] == [1, 2, 1, 2]

    # 3. Authenticated with no watermark hits max 5 pages, and rate limit preserves already fetched items
    app_env.cfg.Config.GITHUB_TOKEN = "placeholder-token-value"
    rl_calls = []

    def fake_get_rl(url, params=None, **kwargs):
        page = params["page"]
        rl_calls.append((params["q"], page))
        if page == 3:
            return None, True
        items = [_make_item(f"org/rl-{page}-1", recent_iso), _make_item(f"org/rl-{page}-2", recent_iso)]
        return types.SimpleNamespace(data={"items": items}, not_modified=False), False

    with patch.object(monitor_mod, "_threat_github_get", side_effect=fake_get_rl):
        partial = monitor_mod.GithubCveMonitorTask()._search_cve_repos(now_utc, last_finish_time=0)
    assert len(rl_calls) == 3
    assert len(partial) == 4


def test_cve_poc_retains_top_30_tracks_dedup_count_and_allows_size_500(app_env):
    mods = _setup_github_env(app_env)
    from datetime import datetime, timezone
    from flask import Flask

    app_env.monkeypatch.setitem(sys.modules, "app.utils.push", types.SimpleNamespace(unified_push=Mock(return_value=True)))
    monitor_mod = load_source(app_env.monkeypatch, "app.tasks.github_threat_monitor", "app/tasks/github_threat_monitor.py")

    recent_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    batch1 = [
        {
            "name": "CVE-2026-142748",
            "full_name": f"owner{i}/CVE-2026-142748",
            "html_url": f"https://github.com/owner{i}/CVE-2026-142748",
            "description": f"Valid proof of concept repository number {i}",
            "stargazers_count": i,
            "forks_count": 0,
            "size": 20,
            "language": "Python",
            "fork": False,
            "created_at": recent_iso,
            "updated_at": recent_iso,
            "pushed_at": recent_iso,
            "owner": {"login": f"owner{i}"},
        }
        for i in range(1, 36)
    ]
    # Second batch overlaps owner1..owner5 and introduces owner36..owner40
    batch2 = batch1[:5] + [
        {**batch1[0], "full_name": f"owner{i}/CVE-2026-142748", "html_url": f"https://github.com/owner{i}/CVE-2026-142748", "stargazers_count": i}
        for i in range(36, 41)
    ]
    current_batch = {"items": batch1}

    with patch.object(monitor_mod.GithubCveMonitorTask, "_search_cve_repos", side_effect=lambda *a, **kw: current_batch["items"]), \
         patch.object(monitor_mod.GithubCveMonitorTask, "enrich_cve_metadata", return_value={
             "desc": "Critical RCE", "severity": "critical", "cvss_score": 9.8,
             "cwes": ["CWE-94"], "affected_products": [".NET"], "ghsa_id": "GHSA-test", "intel_source": "ghsa",
         }):
        monitor_mod.GithubCveMonitorTask().run()
        doc_p1 = app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-142748"})
        assert len(doc_p1["poc_repos"]) == 30
        assert doc_p1["poc_count"] == 35
        assert len(doc_p1["seen_poc_keys"]) == 35

        current_batch["items"] = batch2
        monitor_mod.GithubCveMonitorTask().run()
        doc_p2 = app_env.db.github_cve_history.find_one({"cve_name": "CVE-2026-142748"})
        assert len(doc_p2["poc_repos"]) == 30
        assert doc_p2["poc_count"] == 40
        assert doc_p2["poc_repos"][0]["full_name"] == "owner40/CVE-2026-142748"

    # API hides internal seen_poc_keys and accepts size=500 (clamped at 500)
    web = Flask("cve-caps-test")
    web.config["TESTING"] = True
    web.register_blueprint(mods.gh_threat_route.github_threat_bp, url_prefix="/api/github_threat")
    tclient = web.test_client()

    resp = tclient.get("/api/github_threat/cve_history?page=1&size=500", headers=_auth_headers()).json
    assert resp["code"] == 200
    assert resp["size"] == 500
    assert len(resp["data"]) == 1
    assert "seen_poc_keys" not in resp["data"][0]
    assert resp["data"][0]["poc_count"] == 40
    assert len(resp["data"][0]["poc_repos"]) == 30

    resp_over = tclient.get("/api/github_threat/cve_history?page=1&size=999", headers=_auth_headers()).json
    assert resp_over["size"] == 500
