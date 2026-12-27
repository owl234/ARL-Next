from aiohttp import web
import asyncio
import inspect
import logging
import re

logger = logging.getLogger(__name__)

background_tasks = set()

async def watchdog_task(app):
    """异步看门狗：定时轮询 MongoDB 获取最新并发配置并热更新双轨独立信号量"""
    task_manager = app.get('task_manager')
    # 快轨 (TYC) 与慢轨 (ICP / ICP双轨查重 / 详情补全) 独立并发池，互不阻塞
    tyc_sem = task_manager.get_semaphore("tyc_task", 1, dynamic=True)
    icp_sem = task_manager.get_semaphore("icp_task", 1, dynamic=True)
    # 保持旧名称别名同步，兼容外部测试或引用
    legacy_sem = task_manager.get_semaphore("recon_task", 1, dynamic=True)
    try:
        from clients.job_runner import db
        while True:
            try:
                db_config = await db.system_config.find_one({"_id": "performance"})
                limit = db_config.get("osint_concurrency", 1) if db_config else 1
                for sem in (tyc_sem, icp_sem, legacy_sem):
                    if hasattr(sem, "set_limit"):
                        await sem.set_limit(limit)
            except Exception as e:
                logger.error(f"Watchdog failed to fetch config: {e}")
            await asyncio.sleep(10)
    except asyncio.CancelledError:
        pass


def _resolve_lane_semaphore_name(data):
    """按任务类型隔离并发通道：天眼查走快轨 tyc_task，工信部/双轨补全/详情补全走慢轨 icp_task。"""
    if not isinstance(data, dict):
        return "icp_task"
    if data.get("action") == "backfill_details":
        return "icp_task"
    if data.get("type") == "tyc":
        return "tyc_task"
    return "icp_task"


def submit_recon_job(task_manager, data):
    """将 Recon 任务提交至对应轨道（快轨 tyc_task / 慢轨 icp_task）的独立动态信号量协程池"""
    task_id = data.get("task_id")
    existing = task_manager.get_task(task_id)
    if existing is not None and not existing.done():
        logger.info(f"Task {task_id} already in flight, skip duplicate submit.")
        _schedule_syslog(
            task_id, "warning", "任务派发",
            "本次派发被忽略：该任务已在协程池中运行，未重复启动。"
        )
        return existing
    sem_name = _resolve_lane_semaphore_name(data)
    semaphore = task_manager.get_semaphore(sem_name, 1, dynamic=True)
    from clients.job_runner import run_recon_job

    async def bounded_recon_job():
        async with semaphore:
            await run_recon_job(data)

    task = asyncio.create_task(bounded_recon_job())
    background_tasks.add(task)
    task_manager.add_task(task_id, task)

    def handle_task_result(t):
        background_tasks.discard(t)
        # 取消是正常控制流：任务是被 stop 主动终止的，不作为异常上报。
        if t.cancelled():
            logger.info(f"Background task {task_id} cancelled.")
            return
        try:
            t.result()
        except Exception as e:
            logger.error(f"Background task {task_id} crashed: {e}", exc_info=True)
            _schedule_syslog(
                task_id, "error", "任务异常",
                f"测绘协程异常终止，任务未能正常收尾：{e}"
            )
            _schedule_abort(task_id, f"测绘协程异常终止：{e}")

    task.add_done_callback(handle_task_result)
    return task


def _schedule_syslog(task_id, level, title, message):
    """
    在后台协程崩溃的回调中补写运行日志。

    回调运行在事件循环上且可能处于异常收尾路径，统一以独立 Task 异步投递，
    避免阻塞或二次抛出；写库失败仅落 logger。
    """
    if not task_id:
        return

    async def _write():
        try:
            from clients.job_runner import db, curr_date
            await db['syslog'].insert_one({
                "task_id": str(task_id),
                "level": level,
                "title": title,
                "message": message,
                "create_time": curr_date()
            })
        except Exception as log_err:
            logger.error(f"Failed to write syslog for crashed task {task_id}: {log_err}")

    try:
        asyncio.create_task(_write())
    except Exception as e:
        logger.error(f"Failed to schedule syslog write for task {task_id}: {e}")


def _schedule_abort(task_id, message):
    """协程崩溃后显式将任务收敛到终态并清理 detail_backfill_running / 资产组更新锁，避免长期滞留 running。"""
    if not task_id:
        return

    async def _abort():
        try:
            import sys
            from clients.job_runner import db, curr_date
            from bson import ObjectId
            job_runner_mod = sys.modules.get("clients.job_runner")
            sync_scope_fn = getattr(job_runner_mod, "_sync_scope_after_task_completion", None)
            obj_id = ObjectId(str(task_id))
            doc = await db['icp_task'].find_one({"_id": obj_id})
            if doc and doc.get("detail_backfill_running"):
                restore_status = doc.get("detail_backfill_prev_status") or "done"
                if restore_status not in ("done", "stop", "error"):
                    restore_status = "done"
                await db['icp_task'].update_one(
                    {"_id": obj_id},
                    {
                        "$set": {"status": restore_status, "error_msg": message},
                        "$unset": {"detail_backfill_running": "", "detail_backfill_prev_status": ""},
                    },
                )
            else:
                await db['icp_task'].update_one(
                    {"_id": obj_id, "status": {"$in": ["waiting", "running"]}},
                    {
                        "$set": {"status": "error", "end_time": curr_date(), "error_msg": message},
                        "$unset": {
                            "detail_backfill_running": "",
                            "detail_backfill_prev_status": "",
                            "egress_wait_state": "",
                        },
                    },
                )
                if inspect.iscoroutinefunction(sync_scope_fn):
                    await sync_scope_fn(str(task_id), "error", message)
        except Exception as abort_err:
            logger.error(f"Failed to abort crashed task {task_id}: {abort_err}")

    try:
        asyncio.create_task(_abort())
    except Exception as e:
        logger.error(f"Failed to schedule abort for task {task_id}: {e}")


def _validate_recon_start_payload(data):
    task_id = data.get("task_id") if isinstance(data, dict) else None
    if not isinstance(task_id, str) or not re.fullmatch(r"[0-9a-fA-F]{24}", task_id):
        return None, web.json_response({"code": 400, "msg": "Invalid task_id"}, status=400)
    task_type = data.get("type")
    if task_type not in ("icp", "tyc", "icp_enrich"):
        return None, web.json_response({"code": 400, "msg": "Invalid task type"}, status=400)
    # ICP 任务以 target 为查询目标；TYC 任务由 gid 指定主体；ICP 双轨查重子任务由 parent_task_id 关联主任务
    if task_type == "icp" and (not isinstance(data.get("target"), str) or not data["target"].strip()):
        return None, web.json_response({"code": 400, "msg": "Invalid target"}, status=400)
    if task_type == "tyc" and not str(data.get("gid") or "").strip():
        return None, web.json_response({"code": 400, "msg": "Invalid gid"}, status=400)
    if task_type == "icp_enrich":
        parent_id = data.get("parent_task_id")
        if not isinstance(parent_id, str) or not re.fullmatch(r"[0-9a-fA-F]{24}", parent_id):
            return None, web.json_response({"code": 400, "msg": "Invalid parent_task_id"}, status=400)
    return task_id, None


async def start_recon(request):
    try:
        data = await request.json()
        task_id, err_resp = _validate_recon_start_payload(data)
        if err_resp is not None:
            return err_resp

        task_manager = request.app.get('task_manager')
        submit_recon_job(task_manager, data)
        return web.json_response({"code": 200, "msg": "Task accepted", "task_id": task_id})
    except Exception as e:
        return web.json_response({"code": 500, "msg": str(e)}, status=500)


async def resume_recon(request):
    try:
        data = await request.json()
        task_id, err_resp = _validate_recon_start_payload(data)
        if err_resp is not None:
            return err_resp

        payload = dict(data)
        payload["resume"] = True
        payload["action"] = "resume"
        task_manager = request.app.get('task_manager')
        submit_recon_job(task_manager, payload)
        return web.json_response({"code": 200, "msg": "Resume accepted", "task_id": task_id})
    except Exception as e:
        return web.json_response({"code": 500, "msg": str(e)}, status=500)


async def backfill_details_recon(request):
    try:
        data = await request.json()
        task_id = data.get("task_id") if isinstance(data, dict) else None
        if not isinstance(task_id, str) or not re.fullmatch(r"[0-9a-fA-F]{24}", task_id):
            return web.json_response({"code": 400, "msg": "Invalid task_id"}, status=400)

        payload = dict(data)
        payload["action"] = "backfill_details"
        task_manager = request.app.get('task_manager')
        submit_recon_job(task_manager, payload)
        return web.json_response({"code": 200, "msg": "Backfill accepted", "task_id": task_id})
    except Exception as e:
        return web.json_response({"code": 500, "msg": str(e)}, status=500)

async def stop_recon(request):
    try:
        data = await request.json()
        task_id = data.get("task_id") if isinstance(data, dict) else None
        if not isinstance(task_id, str) or not re.fullmatch(r"[0-9a-fA-F]{24}", task_id):
            return web.json_response({"code": 400, "msg": "Invalid task_id"}, status=400)
        
        task_manager = request.app.get('task_manager')
        await task_manager.cancel_task(task_id)
        logger.info(f"Task {task_id} cancellation completed via API.")
        return web.json_response({"code": 200, "msg": "Task stopped", "task_id": task_id})
    except Exception as e:
        return web.json_response({"code": 500, "msg": str(e)}, status=500)


async def reconcile_orphan_tasks(app):
    """
    服务启动自愈机制：
    1. 将服务异常重启导致中断的 running 任务置为已停止 (stop)，附注说明供按需手动重启。
    2. 扫描 MongoDB 中残留的 waiting 任务（按创建时间 FIFO 排序），自动重新构建参数并入队排队。
    """
    await asyncio.sleep(1)
    task_manager = app.get('task_manager')
    try:
        import sys
        from clients.job_runner import db, curr_date
        job_runner_mod = sys.modules.get("clients.job_runner")

        # 1. 处置服务异常重启前中断的 running 任务（含详情补全中断任务），同步清理资产组更新锁与 detail_backfill_running 标记
        interrupted_tasks = await db['icp_task'].find({"status": "running"}).to_list(length=200)
        sync_scope_fn = getattr(job_runner_mod, "_sync_scope_after_task_completion", None)
        for it in interrupted_tasks:
            try:
                it_id = str(it["_id"])
                was_backfill = bool(it.get("detail_backfill_running"))
                prev_st = it.get("detail_backfill_prev_status")
                if was_backfill and prev_st in ("done", "stop", "error"):
                    target_status = prev_st
                elif was_backfill and it.get("status") in ("done", "stop", "error"):
                    target_status = it.get("status")
                else:
                    target_status = "stop"
                logger.warning(f"Reconciling interrupted task {it_id} (backfill={was_backfill}) -> {target_status}")
                if was_backfill:
                    await db['icp_task'].update_one(
                        {"_id": it["_id"]},
                        {
                            "$set": {"status": target_status},
                            "$unset": {"detail_backfill_running": "", "detail_backfill_prev_status": ""},
                        }
                    )
                else:
                    await db['icp_task'].update_one(
                        {"_id": it["_id"]},
                        {
                            "$set": {
                                "status": "stop",
                                "end_time": curr_date(),
                                "error_msg": "服务异常重启中断，已自动置为已停止，可按需手动重启"
                            },
                            "$unset": {"egress_wait_state": ""},
                        }
                    )
                    # 若被中断的是天眼查父任务，封口子任务种子流避免子任务无限空等
                    child_tid = it.get("icp_child_task_id")
                    if child_tid and re.fullmatch(r"[0-9a-fA-F]{24}", str(child_tid)):
                        try:
                            from bson import ObjectId
                            await db['icp_task'].update_one(
                                {"_id": ObjectId(str(child_tid))},
                                {"$set": {"seed_stream_open": False}},
                            )
                        except Exception:
                            pass
                if not was_backfill and inspect.iscoroutinefunction(sync_scope_fn):
                    await sync_scope_fn(it_id, "stop")
                _schedule_syslog(
                    it_id, "warning", "任务中断",
                    "osint-service 异常重启导致原位详情补全中断，已自动释放补全锁，可再次点击补全详情。"
                    if was_backfill
                    else "osint-service 异常重启导致本次测绘中断，任务已自动置为已停止，可按需手动重启。"
                )
            except Exception as it_err:
                logger.error(f"Failed to reconcile interrupted task {it.get('_id')}: {it_err}")
                _schedule_syslog(
                    str(it.get("_id")), "error", "任务自愈",
                    f"处理服务重启前中断的任务时发生异常：{it_err}"
                )

        # 2. 扫描残留的 waiting 任务并重新入队排队 (按 FIFO 启动时间正序)
        waiting_tasks = await db['icp_task'].find({"status": "waiting"}).sort("start_time", 1).to_list(length=500)
        if not waiting_tasks:
            logger.info("Startup reconciliation completed: no waiting tasks found.")
            return

        logger.info(f"Startup reconciliation: found {len(waiting_tasks)} waiting tasks to re-enqueue.")

        # 查询天眼查全局配置备用
        general_config = await db['system_config'].find_one({"_id": "general_config"})
        tyc_id = general_config.get("tyc_id", "") if general_config else ""
        tyc_token = general_config.get("tyc_token", "") if general_config else ""

        for wt in waiting_tasks:
            try:
                tid = str(wt["_id"])
                if task_manager.get_task(tid):
                    continue

                query_type = wt.get("query_type", [])
                if isinstance(query_type, str):
                    query_type = [q.strip() for q in query_type.split(',') if q.strip()]

                task_type_val = wt.get("task_type")
                is_icp_enrich = task_type_val == "icp_enrich" or bool(wt.get("parent_task_id"))
                is_tyc = (not is_icp_enrich) and (task_type_val == "tyc" or "gid" in wt)

                if is_icp_enrich:
                    parent_tid = str(wt.get("parent_task_id") or "")
                    if not re.fullmatch(r"[0-9a-fA-F]{24}", parent_tid):
                        await db['icp_task'].update_one(
                            {"_id": wt["_id"]},
                            {"$set": {"status": "error", "error_msg": "ICP 查重子任务缺少关联父任务 ID，自愈恢复失败"}}
                        )
                        continue
                    options = {
                        "task_id": tid,
                        "parent_task_id": parent_tid,
                        "target": wt.get("target") or wt.get("name") or "",
                        "query_type": query_type or ["web", "app", "mapp", "kapp"],
                        "type": "icp_enrich",
                        "resume": bool(wt.get("is_resumed") or wt.get("recon_checkpoint") or wt.get("seed_companies")),
                    }
                elif is_tyc:
                    if not tyc_id or not tyc_token:
                        logger.warning(f"Task {tid} requires TYC credentials but none configured. Marking as error.")
                        await db['icp_task'].update_one(
                            {"_id": wt["_id"]},
                            {"$set": {"status": "error", "error_msg": "系统未配置天眼查凭据，自愈恢复失败"}}
                        )
                        _schedule_syslog(
                            tid, "error", "任务自愈",
                            "服务重启后自动恢复失败：系统未配置天眼查凭据，任务已置为异常失败，"
                            "请前往系统设置补充凭据后手动重启。"
                        )
                        continue

                    options = {
                        "task_id": tid,
                        "target": wt.get("target") or f"TYC_{wt.get('gid')}",
                        "gid": wt.get("gid"),
                        "depth": wt.get("depth", 1),
                        "invest_ratio": wt.get("invest_ratio", 0),
                        "query_type": query_type,
                        "enable_icp": wt.get("enable_icp", True),
                        "icp_child_task_id": str(wt.get("icp_child_task_id") or ""),
                        "company_name": wt.get("company_name", ""),
                        "name": wt.get("name", ""),
                        "type": "tyc",
                        "tyc_id": tyc_id,
                        "tyc_token": tyc_token,
                        "resume": bool(wt.get("is_resumed") and wt.get("recon_checkpoint")),
                    }
                else:
                    options = {
                        "task_id": tid,
                        "target": wt.get("target"),
                        "query_type": query_type,
                        "type": "icp",
                        "resume": bool(wt.get("is_resumed") and wt.get("recon_checkpoint")),
                    }

                submit_recon_job(task_manager, options)
                logger.info(f"Re-enqueued waiting task {tid} ({wt.get('name')}) successfully.")
                _schedule_syslog(
                    tid, "info", "任务自愈",
                    "服务重启后已自动将该排队任务重新入队，等待调度执行。"
                )
            except Exception as wt_err:
                logger.error(f"Failed to re-enqueue waiting task {wt.get('_id')}: {wt_err}")
                _schedule_syslog(
                    str(wt.get("_id")), "error", "任务自愈",
                    f"服务重启后自动恢复该排队任务失败：{wt_err}"
                )

        # 3. 兜底清理已处于非 running 态但仍残留 detail_backfill_running=True 的孤儿锁
        try:
            stray_update = db['icp_task'].update_many(
                {"detail_backfill_running": True, "status": {"$ne": "running"}},
                {"$unset": {"detail_backfill_running": "", "detail_backfill_prev_status": ""}},
            )
            if inspect.isawaitable(stray_update):
                await stray_update
        except Exception:
            pass

    except Exception as e:
        logger.error(f"Failed to reconcile orphan tasks: {e}", exc_info=True)


async def proxy_status(request):
    try:
        from clients.job_runner import db
        from proxy_router import OsintProxyRouter
        router = OsintProxyRouter(db=db)
        await router.sync_from_db(db)
        return web.json_response({
            "code": 200,
            "data": {
                "mode": router.get_mode(),
                "active_exit_id": router.active_exit_id,
                "blocked_exits": router.blocked_exits,
                "earliest_unblock_delay": round(router.earliest_unblock_delay(), 2),
                "node_count": len(router.nodes),
            },
        })
    except Exception as e:
        return web.json_response({"code": 500, "msg": str(e)}, status=500)


async def proxy_reset_cooldown(request):
    try:
        from clients.job_runner import db
        from proxy_router import DIRECT_EXIT_ID, PROXY_RUNTIME_DOC_ID, bump_global_reset_epoch
        import time as _time
        bump_global_reset_epoch()
        await db["system_config"].update_one(
            {"_id": PROXY_RUNTIME_DOC_ID},
            {"$set": {
                "blocked_exits": {},
                "active_exit_id": DIRECT_EXIT_ID,
                "last_switch_reason": "管理员手动重置冷却状态",
                "last_switch_at": int(_time.time()),
                "updated_at": int(_time.time()),
            }},
            upsert=True,
        )
        return web.json_response({"code": 200, "msg": "Cooldown reset"})
    except Exception as e:
        return web.json_response({"code": 500, "msg": str(e)}, status=500)


def setup_recon_routes(app):
    app.router.add_post("/api/v1/recon/start", start_recon)
    app.router.add_post("/api/v1/recon/resume", resume_recon)
    app.router.add_post("/api/v1/recon/backfill_details", backfill_details_recon)
    app.router.add_post("/api/v1/recon/stop", stop_recon)
    app.router.add_get("/api/v1/recon/proxy_status", proxy_status)
    app.router.add_post("/api/v1/recon/proxy_reset_cooldown", proxy_reset_cooldown)

    async def start_watchdog(app):
        app["watchdog_task"] = asyncio.create_task(watchdog_task(app))

    async def cleanup_watchdog(app):
        if "watchdog_task" in app:
            app["watchdog_task"].cancel()
            try:
                await app["watchdog_task"]
            except asyncio.CancelledError:
                pass

    async def start_reconciliation(app):
        app["reconciliation_task"] = asyncio.create_task(reconcile_orphan_tasks(app))

    async def cleanup_reconciliation(app):
        if "reconciliation_task" in app:
            app["reconciliation_task"].cancel()
            try:
                await app["reconciliation_task"]
            except asyncio.CancelledError:
                pass

    app.on_startup.append(start_watchdog)
    app.on_startup.append(start_reconciliation)
    app.on_cleanup.append(cleanup_watchdog)
    app.on_cleanup.append(cleanup_reconciliation)
