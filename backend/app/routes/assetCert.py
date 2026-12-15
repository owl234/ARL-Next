from flask_restx import fields, Namespace
from app.utils import get_logger, auth
from . import base_query_fields, ARLResource, get_arl_parser
from app.helpers.asset_scope_filter import ASSET_SCOPE_EXTRA_SEARCH_FIELDS
from app.modules import ErrorMsg
from app import utils

ns = Namespace('asset_cert', description="资产组SSL证书信息")

logger = get_logger()

base_search_fields = {
    'ip': fields.String(description="ip"),
    'port': fields.Integer(description="端口"),
    'cert.subject_dn': fields.String(description="主题名称"),
    'cert.issuer_dn': fields.String(description="签发者名称"),
    'cert.serial_number': fields.String(description="序列号"),
    'cert.validity.start': fields.String(description="开始时间"),
    'cert.validity.end': fields.String(description="结束时间"),
    'cert.fingerprint.sha256': fields.String(description="SHA-256"),
    'cert.fingerprint.sha1': fields.String(description="SHA-1"),
    'cert.fingerprint.md5': fields.String(description="MD5"),
    'cert.extensions.subjectAltName': fields.String(description="备用名称"),
    "save_date__dgt": fields.String(description="发现时间大于等于"),
    "save_date__dlt": fields.String(description="发现时间小于等于"),
    "update_date__dgt": fields.String(description="更新时间大于等于"),
    "update_date__dlt": fields.String(description="更新时间小于等于"),
    "insert_time__dgt": fields.String(description="插入时间大于"),
    "insert_time__dlt": fields.String(description="插入时间小于"),
    "scope_id": fields.String(description="资产范围ID")
}
base_search_fields.update(ASSET_SCOPE_EXTRA_SEARCH_FIELDS)

base_search_fields.update(base_query_fields)


@ns.route('/')
class ARLAssetCert(ARLResource):
    asset_scope_filter_enabled = True
    parser = get_arl_parser(base_search_fields, location='args')

    @auth
    @ns.expect(parser)
    def get(self):
        """
        资产组SSL证书信息查询
        """
        args = self.parser.parse_args()
        data = self.build_data(args=args, collection='asset_cert')
        return data


@ns.route('/export/')
class ARLAssetCertExport(ARLResource):
    asset_scope_filter_enabled = True
    parser = get_arl_parser(base_search_fields, location='args')

    @auth
    @ns.expect(parser)
    def get(self):
        """
        资产组SSL证书导出
        """
        args = self.parser.parse_args()
        response = self.send_export_file(args=args, _type="asset_cert")
        return response


delete_cert_fields = ns.model('deleteAssetCert',  {
    '_id': fields.List(fields.String(required=True, description="数据_id")),
    'scope_id': fields.String(required=False, description="可选资产组 ID")
})


@ns.route('/delete/')
class DeleteARLAssetCert(ARLResource):
    @auth
    @ns.expect(delete_cert_fields)
    def post(self):
        """
        删除资产组中的SSL证书
        """
        args = self.parse_args(delete_cert_fields)
        from app.services.asset_cascade_service import handle_dimension_delete
        return handle_dimension_delete(
            "cert", True, args,
            build_ret_fn=utils.build_ret, success_msg=ErrorMsg.Success, db_getter=utils.conn_db,
        )
