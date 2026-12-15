#coding: utf-8

from flask import make_response, request
from flask_restx import Resource, Namespace, fields
from openpyxl import Workbook
from bson import ObjectId
import re
from collections import Counter
try:
    from openpyxl.writer.excel import save_virtual_workbook
except ImportError:
    from io import BytesIO
    def save_virtual_workbook(workbook):
        buf = BytesIO()
        workbook.save(buf)
        return buf.getvalue()
from openpyxl.styles import Font
from app.utils import get_logger, auth
from app import utils
from app.utils.excel_export import append_literal_row, set_literal_cell
from app.services.task_excel_export import (
    DEFAULT_SHEETS,
    TaskExcelExportError,
    build_tasks_excel_report,
)
from . import ARLResource
from urllib.parse import quote

ns = Namespace('export', description="任务报告导出接口")

logger = get_logger()

batch_excel_export_fields = ns.model('BatchExcelExport', {
    'task_id': fields.List(fields.String(description="任务 ID"), required=True),
    'sheets': fields.List(
        fields.String(description="导出的工作表维度列表"),
        required=False,
        default=list(DEFAULT_SHEETS),
    ),
    'deduplicate': fields.Boolean(
        required=False,
        default=True,
        description="跨任务资产是否按各维度主键去重合并",
    ),
})


@ns.route('/batch/')
class ARLBatchExcelExport(ARLResource):
    @auth
    @ns.expect(batch_excel_export_fields)
    def post(self):
        """
        单任务/多任务合并 Excel 报告导出
        """
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            msg = "请求体必须为 JSON 对象"
            return utils.build_ret({"code": 400, "message": msg}, {"error": msg}), 400

        task_id_list = payload.get("task_id")
        sheets = payload.get("sheets")
        raw_dedup = payload.get("deduplicate", True)
        if raw_dedup is None:
            deduplicate = True
        elif isinstance(raw_dedup, bool):
            deduplicate = raw_dedup
        else:
            msg = "deduplicate 参数必须为布尔值"
            return utils.build_ret({"code": 400, "message": msg}, {"error": msg}), 400

        try:
            result = build_tasks_excel_report(
                task_id_list=task_id_list,
                sheets=sheets,
                deduplicate=deduplicate,
            )
        except TaskExcelExportError as exc:
            return utils.build_ret(
                {"code": exc.status_code, "message": exc.message},
                {"error": exc.message},
            ), exc.status_code
        except Exception as exc:
            logger.exception("Batch excel export failed: %s", exc)
            return utils.build_ret(
                {"code": 500, "message": "Excel 导出失败，请稍后重试"},
                {"error": str(exc)},
            ), 500

        encoded_name = quote(result.filename)
        response = make_response(result.content)
        response.headers['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        response.headers['Content-Disposition'] = f"attachment; filename=\"ARL_Export.xlsx\"; filename*=UTF-8''{encoded_name}"
        response.headers['X-Export-Truncated'] = '1' if result.truncated_sheets else '0'
        response.headers['X-Export-Truncated-Sheets'] = ','.join(result.truncated_sheets)
        response.headers['X-Export-Empty-Sheets'] = ','.join(result.empty_sheets)
        response.headers['X-Export-Included-Sheets'] = ','.join(result.included_sheets)
        response.headers['Access-Control-Expose-Headers'] = (
            'Content-Disposition, X-Export-Truncated, X-Export-Truncated-Sheets, '
            'X-Export-Empty-Sheets, X-Export-Included-Sheets'
        )
        return response


@ns.route('/<string:task_id>')
class ARLExport(Resource):
    @auth
    def get(self, task_id):
        """
        报告导出
        """
        task_data = get_task_data(task_id)
        if not task_data:
            return "not found"

        domain = task_data["target"].replace("/", "_")[:20]
        filename = "ARL资产导出报告_{}.xlsx".format(domain)

        excel_data = export_arl(task_id)
        response = make_response(excel_data)
        response.headers['Content-Type'] = 'application/octet-stream'
        response.headers["Content-Disposition"] = "attachment; filename={}".format(quote(filename))

        return response




def get_task_data(task_id):
    try:
        task_data = utils.conn_db('task').find_one({'_id': ObjectId(task_id)})
        return task_data
    except Exception:
        pass


def get_ip_data(task_id):
    data =  utils.conn_db('ip').find({'task_id': task_id})
    return data


def get_site_data(task_id):
    data = utils.conn_db('site').find({'task_id': task_id})
    return data


def get_site_notes_for_export(site_urls):
    if not site_urls:
        return {}
    try:
        from app.services import site_note_service
        keys = [site_note_service.normalize_site_key(u) for u in site_urls if u]
        notes_map = site_note_service.get_site_notes_map(keys)
        return {
            site_note_service.normalize_site_key(u): site_note_service.format_notes_for_excel(
                notes_map.get(site_note_service.normalize_site_key(u), [])
            )
            for u in site_urls if u
        }
    except Exception:
        return {}


def get_domain_data(task_id):
    data = utils.conn_db('domain').find({'task_id': task_id})
    return data


def port_service_product_statist(task_id):
    ip_data = get_ip_data(task_id)
    total = 0
    port_info_list = []
    for item in ip_data:
        if not item["port_info"]:
            continue
        port_info_list.extend(item["port_info"])
        total += len(item["port_info"])

    counter = Counter([info["port_id"] for info in port_info_list])
    top_20 = counter.most_common(20)
    port_percent_list = []
    for port_info in top_20:
        port_id, amount = port_info
        item = {
            "port_id" : port_id,
            "amount" : amount,
            "percent" : "{:.2f}%".format((amount *100.0 ) / total)
        }
        port_percent_list.append(item)

    service_name_list = []
    for info in port_info_list:
        if  not  info.get("product"):
            continue
        if info["product"] or info["version"]:
            service_name = info["service_name"]
            if service_name == "https-alt":
                service_name = "https"

            service_name_list.append(service_name)

    service_top_20 = Counter(service_name_list).most_common(20)
    service_percent_list = []
    for port_info in service_top_20:
        service_name, amount = port_info
        item = {
            "service_name" : service_name,
            "amount" : amount,
            "percent" : "{:.2f}%".format((amount *100.0 ) / len(service_name_list))
        }
        service_percent_list.append(item)



    product_name_list = []
    for info in port_info_list:
        if not info.get("product"):
            continue
        product = info["product"]
        if product and "**" not in product:
            product = product.strip()
            product_name_list.append(product)

    product_top_20 = Counter(product_name_list).most_common(20)
    product_percent_list = []
    for info in product_top_20:
        product, amount = info
        item = {
            "product" : product,
            "amount" : amount,
            "percent" : "{:.2f}%".format((amount *100.0 ) / len(product_name_list))
        }
        product_percent_list.append(item)

    statist = {
        "port_total": total, #端口开放总数
        "port_percent_list": port_percent_list, #端口开放 top 20比例详情
        "service_total": len(service_name_list),  #系统服务类别总数
        "service_percent_list": service_percent_list, #系统服务类别 top 20比例详情
        "product_total": len(product_name_list), #产品种类总数
        "product_percent_list": product_percent_list ##产品种类总数 top 20比例详情
    }
    return statist



class SaveTask(object):
    """docstring for ClassName"""

    def __init__(self, task_id):
        self.task_id = task_id
        self.wb = Workbook()
        self.is_ip_task = False

    def set_style(self, ws):
        font = Font(name="Consolas", color="111111")
        column = "ABCDEFGHIJKLMNO"
        for x in column:
            for y in range(1, 256):
                ws["{}{}".format(x,y)].font = font

    def build_service_xl(self):
        ws = self.wb.create_sheet(title="系统服务")
        ws.column_dimensions['A'].width = 22.0
        ws.column_dimensions['B'].width = 10.0
        ws.column_dimensions['C'].width = 20.0
        ws.column_dimensions['D'].width = 40.0

        column_tilte = ["IP", "端口","服务", "产品", "版本"]
        append_literal_row(ws, column_tilte)
        for item in get_ip_data(self.task_id):
            for port_info in item["port_info"]:
                row = []
                row.append(item["ip"])
                row.append("{}".format(port_info["port_id"]))
                row.append(port_info["service_name"])
                row.append(port_info.get("product", ""))
                row.append(port_info.get("version", ""))
                append_literal_row(ws, row)

        self.set_style(ws)

    def build_ip_xl(self):
        ws = self.wb.create_sheet(title="IP")
        ws.column_dimensions['A'].width = 22.0
        ws.column_dimensions['B'].width = 50.0
        ws.column_dimensions['C'].width = 10.0
        ws.column_dimensions['D'].width = 25.0
        ws.column_dimensions['E'].width = 55.0
        if self.is_ip_task:
            ws.column_dimensions['F'].width = 55.0
            column_tilte = ["IP", "端口信息", "开放端口数目", "geo", "as 编号", "操作系统"]
            append_literal_row(ws, column_tilte)
            for item in get_ip_data(self.task_id):
                row = []
                row.append(item["ip"])

                port_ids = [str(x["port_id"]) for x in item["port_info"]]
                row.append(" \r\n".join(port_ids))
                row.append(len(item["port_info"]))
                raw_geo = item.get("geo_city")
                geo_city = raw_geo if isinstance(raw_geo, dict) else {}
                geo_parts = [c for c in [geo_city.get("country_name"), geo_city.get("region_name"), geo_city.get("city")] if c and c not in ("None", "null", "0")]
                clean_parts = []
                for p in geo_parts:
                    if not clean_parts or clean_parts[-1] != p:
                        clean_parts.append(p)
                row.append("/".join(clean_parts))
                row.append(item.get("geo_asn", {}).get("organization", "") if isinstance(item.get("geo_asn"), dict) else "")

                osname = ""
                if item.get("os_info"):
                    osname = item["os_info"]["name"]
                row.append(osname)
                append_literal_row(ws, row)
        else:
            ws.column_dimensions['F'].width = 60.0
            ws.column_dimensions['G'].width = 40.0
            ws.column_dimensions['H'].width = 40.0
            ws.column_dimensions['I'].width = 20.0
            column_tilte = ["IP", "端口信息", "开放端口数目", "geo", "as 编号"]
            column_tilte.append("domain")
            column_tilte.append("操作系统")
            column_tilte.append("CDN")
            column_tilte.append("类别")
            append_literal_row(ws, column_tilte)
            for item in get_ip_data(self.task_id):
                row = []
                row.append(item["ip"])

                port_ids = [str(x["port_id"]) for x in item["port_info"]]
                row.append(" \r\n".join(port_ids))

                row.append(len(item["port_info"]))
                raw_geo = item.get("geo_city")
                geo_city = raw_geo if isinstance(raw_geo, dict) else {}
                geo_parts = [c for c in [geo_city.get("country_name"), geo_city.get("region_name"), geo_city.get("city")] if c and c not in ("None", "null", "0")]
                clean_parts = []
                for p in geo_parts:
                    if not clean_parts or clean_parts[-1] != p:
                        clean_parts.append(p)
                row.append("/".join(clean_parts))
                row.append(item.get("geo_asn", {}).get("organization", "") if isinstance(item.get("geo_asn"), dict) else "")

                row.append(" \r\n".join(item.get("domain", [])))

                osname = ""
                if item.get("os_info"):
                    osname = item["os_info"]["name"]
                row.append(osname)
                row.append(item.get("cdn_name", ""))
                row.append(item.get("ip_type", ""))
                append_literal_row(ws, row)

        self.set_style(ws)

    def ignore_illegal(self, content):
        ILLEGAL_CHARACTERS_RE = re.compile(r'[\000-\010]|[\013-\014]|[\016-\037]')
        content = ILLEGAL_CHARACTERS_RE.sub(r'', content)
        return content

    def build_site_xl(self):
        ws = self.wb.active
        ws.column_dimensions['A'].width = 35.0
        ws.column_dimensions['B'].width = 40.0
        ws.column_dimensions['C'].width = 60.0
        ws.column_dimensions['D'].width = 20.0
        ws.column_dimensions['E'].width = 30.0
        ws.column_dimensions['F'].width = 48.0
        ws.title = "站点"
        column_tilte = ["site", "title", "指纹", "状态码", "favicon hash", "笔记"]
        append_literal_row(ws, column_tilte)
        site_items = list(get_site_data(self.task_id))
        formatted_notes_map = {}
        normalize_key_fn = None
        notes_loader = globals().get("get_site_notes_for_export")
        if site_items and callable(notes_loader):
            try:
                from app.services import site_note_service
                normalize_key_fn = site_note_service.normalize_site_key
            except Exception:
                normalize_key_fn = lambda s: (s or "").strip().rstrip("/").lower()
            try:
                formatted_notes_map = notes_loader([item.get("site") or "" for item in site_items if item.get("site")]) or {}
            except Exception:
                formatted_notes_map = {}
        for item in site_items:
            row = []
            row.append(self.ignore_illegal(item["site"]))
            row.append(self.ignore_illegal(item["title"]))
            row.append(" \r\n".join([self.ignore_illegal(x["name"]) for x in item["finger"]]))
            row.append(item["status"])
            row.append(item["favicon"].get("hash", ""))
            note_text = ""
            if formatted_notes_map:
                raw_site = item.get("site") or ""
                s_key = normalize_key_fn(raw_site) if callable(normalize_key_fn) else raw_site
                note_text = formatted_notes_map.get(s_key) or formatted_notes_map.get(raw_site) or ""
            row.append(self.ignore_illegal(note_text) if note_text else "")
            append_literal_row(ws, row)

        self.set_style(ws)

    def build_domain_xl(self):
        ws = self.wb.create_sheet(title="域名")
        ws.column_dimensions['A'].width = 30.0
        ws.column_dimensions['B'].width = 20.0
        ws.column_dimensions['C'].width = 50.0
        ws.column_dimensions['D'].width = 50.0

        column_tilte = ["域名", "解析类型", "记录值","关联ip"]

        append_literal_row(ws, column_tilte)
        for item in get_domain_data(self.task_id):
            row = []
            row.append(item["domain"])
            row.append(item["type"])
            row.append(" \r\n".join(item["record"]))
            row.append(" \r\n".join(item["ips"]))
            append_literal_row(ws, row)

        self.set_style(ws)

    def build_statist(self):
        statist = port_service_product_statist(self.task_id)
        ws = self.wb.create_sheet(title="资产统计")
        ws.column_dimensions['A'].width = 20.0
        ws.column_dimensions['F'].width = 20.0
        ws.column_dimensions['K'].width = 40.0
        ws["A1"] = "端口信息统计"
        ws["F1"] = "系统服务信息统计"
        ws["K1"] = "软件产品信息统计"

        ports = ["端口", "数量", "占比"]
        port_percent_list = statist["port_percent_list"]
        port_total = statist["port_total"]
        for port_info in port_percent_list:
            ports.append(port_info["port_id"])
            ports.append(port_info["amount"])
            ports.append(port_info["percent"])

        cnt = 0
        for row in range(5, 27):
            for col in range(1, 4):
                if cnt >= len(ports):
                    continue
                set_literal_cell(ws, column=col, row=row, value=ports[cnt])
                cnt += 1

        ws["A27"] = "端口开放总数"
        ws["A28"] = port_total

        services = ["系统服务", "数量", "占比"]
        service_percent_list = statist["service_percent_list"]
        if len(service_percent_list) >= 0:
            service_total = statist["service_total"]
            for port_info in service_percent_list:
                services.append(port_info["service_name"])
                services.append(port_info["amount"])
                services.append(port_info["percent"])
            cnt = 0
            for row in range(5, 27):
                for col in range(6, 9):
                    if cnt >= len(services):
                        continue
                    set_literal_cell(ws, column=col, row=row, value=services[cnt])
                    cnt += 1
            ws["F27"] = "系统服务类别总数"
            ws["F28"] = service_total

        product = ["产品", "数量", "占比"]
        product_percent_list = statist["product_percent_list"]
        if len(product_percent_list) >= 0:
            product_total = statist["product_total"]
            for port_info in product_percent_list:
                product.append(port_info["product"])
                product.append(port_info["amount"])
                product.append(port_info["percent"])
            cnt = 0
            for row in range(5, 27):
                for col in range(11, 14):
                    if cnt >= len(product):
                        continue
                    set_literal_cell(ws, column=col, row=row, value=product[cnt])
                    cnt += 1
            ws["K27"] = "产品类别总数"
            ws["K28"] = product_total

        self.set_style(ws)

    def run(self):
        task_data = get_task_data(self.task_id)
        if not task_data:
            print("not found {}".format(self.task_id))
            return

        domain = task_data["target"].replace("/", "_")[:20]

        if re.findall(r"\b\d+\.\d+\.\d+\.\d+", domain):
            self.is_ip_task = True
        else:
            if task_data.get("type", "") == "ip":
                self.is_ip_task = True

        self.build_site_xl()
        self.build_ip_xl()
        self.build_service_xl()
        if not self.is_ip_task:
            self.build_domain_xl()

        self.build_statist()

        return save_virtual_workbook(self.wb)


def export_arl(task_id):
    task_id = task_id.strip()
    save = SaveTask(task_id)
    return save.run()
