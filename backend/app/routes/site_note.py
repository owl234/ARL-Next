"""站点时间线笔记路由：提供单站点时间线查询、追加、编辑、删除与批量追加接口。"""
from flask_restx import Namespace, fields

from app import utils
from app.modules import ErrorMsg
from app.services import site_note_service
from app.utils import auth, get_logger
from . import ARLResource, get_arl_parser

ns = Namespace("site_note", description="站点时间线笔记")

logger = get_logger()

list_site_note_fields = {
    "site": fields.String(required=True, description="站点 URL"),
    "page": fields.Integer(required=False, description="当前页码（默认 1）", example=1),
    "size": fields.Integer(required=False, description="每页条数（默认 50，最大 200）", example=50),
}

add_site_note_fields = ns.model(
    "AddSiteNoteFields",
    {
        "site": fields.String(required=True, description="站点 URL"),
        "content": fields.String(required=True, description="笔记内容（1-2000 字符）"),
        "source_type": fields.String(required=False, description="来源标识：asset_site | site | chain | batch"),
        "scope_id": fields.String(required=False, description="可选来源资产组 ID"),
        "task_id": fields.String(required=False, description="可选来源任务 ID"),
    },
)

update_site_note_fields = ns.model(
    "UpdateSiteNoteFields",
    {
        "_id": fields.String(required=True, description="笔记记录 _id"),
        "content": fields.String(required=True, description="更新后的笔记内容（1-2000 字符）"),
    },
)

delete_site_note_fields = ns.model(
    "DeleteSiteNoteFields",
    {
        "_id": fields.String(required=True, description="笔记记录 _id"),
    },
)

batch_add_site_note_fields = ns.model(
    "BatchAddSiteNoteFields",
    {
        "sites": fields.List(fields.String(required=True), required=True, description="站点 URL 列表（单次最多 500 个去重站点）"),
        "content": fields.String(required=True, description="批量追加的笔记内容（1-2000 字符）"),
        "source_type": fields.String(required=False, description="来源标识（默认 batch）"),
        "scope_id": fields.String(required=False, description="可选来源资产组 ID"),
        "task_id": fields.String(required=False, description="可选来源任务 ID"),
    },
)


@ns.route("/")
class ARLSiteNote(ARLResource):
    parser = get_arl_parser(list_site_note_fields, location="args")

    @auth
    @ns.expect(parser)
    def get(self):
        """查询单站点完整跟进笔记时间线（按时间倒序分页）"""
        args = self.parser.parse_args()
        try:
            res = site_note_service.list_site_notes(
                site=args.get("site") or "",
                page=args.get("page") or 1,
                size=args.get("size") or site_note_service.DEFAULT_PAGE_SIZE,
            )
            return {
                "code": 200,
                "message": "success",
                "site_key": res["site_key"],
                "page": res["page"],
                "size": res["size"],
                "total": res["total"],
                "items": res["items"],
                "summary": res["summary"],
            }
        except ValueError as exc:
            return {"code": 400, "message": str(exc), "data": {}}, 400
        except Exception as exc:
            logger.exception("list site_note error: %s", exc)
            return utils.build_ret(ErrorMsg.Error, {"error": str(exc)})

    @auth
    @ns.expect(add_site_note_fields)
    def post(self):
        """向单站点追加一条时间线笔记"""
        args = self.parse_args(add_site_note_fields)
        try:
            data = site_note_service.add_site_note(
                site=args.get("site") or "",
                content=args.get("content") or "",
                source_type=args.get("source_type") or "",
                scope_id=args.get("scope_id") or "",
                task_id=args.get("task_id") or "",
            )
            return utils.build_ret(ErrorMsg.Success, data)
        except ValueError as exc:
            return {"code": 400, "message": str(exc), "data": {}}, 400
        except Exception as exc:
            logger.exception("add site_note error: %s", exc)
            return utils.build_ret(ErrorMsg.Error, {"error": str(exc)})


@ns.route("/update/")
class UpdateARLSiteNote(ARLResource):
    @auth
    @ns.expect(update_site_note_fields)
    def post(self):
        """编辑单条站点笔记"""
        args = self.parse_args(update_site_note_fields)
        try:
            data = site_note_service.update_site_note(
                note_id=args.get("_id") or "",
                content=args.get("content") or "",
            )
            if data is None:
                return {"code": 404, "message": "未找到对应的站点笔记", "data": {}}, 404
            return utils.build_ret(ErrorMsg.Success, data)
        except ValueError as exc:
            return {"code": 400, "message": str(exc), "data": {}}, 400
        except Exception as exc:
            logger.exception("update site_note error: %s", exc)
            return utils.build_ret(ErrorMsg.Error, {"error": str(exc)})


@ns.route("/delete/")
class DeleteARLSiteNote(ARLResource):
    @auth
    @ns.expect(delete_site_note_fields)
    def post(self):
        """删除单条站点笔记"""
        args = self.parse_args(delete_site_note_fields)
        try:
            data = site_note_service.delete_site_note(note_id=args.get("_id") or "")
            if data is None:
                return {"code": 404, "message": "未找到对应的站点笔记", "data": {}}, 404
            return utils.build_ret(ErrorMsg.Success, data)
        except ValueError as exc:
            return {"code": 400, "message": str(exc), "data": {}}, 400
        except Exception as exc:
            logger.exception("delete site_note error: %s", exc)
            return utils.build_ret(ErrorMsg.Error, {"error": str(exc)})


@ns.route("/batch_add/")
class BatchAddARLSiteNote(ARLResource):
    @auth
    @ns.expect(batch_add_site_note_fields)
    def post(self):
        """批量向多个站点追加同一条笔记"""
        args = self.parse_args(batch_add_site_note_fields)
        try:
            data = site_note_service.batch_add_site_notes(
                sites=args.get("sites"),
                content=args.get("content") or "",
                source_type=args.get("source_type") or "batch",
                scope_id=args.get("scope_id") or "",
                task_id=args.get("task_id") or "",
            )
            return utils.build_ret(ErrorMsg.Success, data)
        except ValueError as exc:
            return {"code": 400, "message": str(exc), "data": {}}, 400
        except Exception as exc:
            logger.exception("batch_add site_note error: %s", exc)
            return utils.build_ret(ErrorMsg.Error, {"error": str(exc)})
