from flask import Flask
from flask_restx import Api
import os
from app import routes
from app.utils import arl_update


arl_app = Flask(__name__)
arl_app.config['BUNDLE_ERRORS'] = True


authorizations = {
    "ApiKeyAuth": {
        "type": "apiKey",
        "in": "header",
        "name": "Token"
    }
}

api = Api(arl_app, prefix="/api", doc="/doc", title='ARL backend API', authorizations=authorizations,
          description='ARL（Asset Reconnaissance Lighthouse）资产侦察灯塔系统', security="ApiKeyAuth", version="2.6.2")

api.add_namespace(routes.task_ns)
api.add_namespace(routes.site_ns)
api.add_namespace(routes.domain_ns)
api.add_namespace(routes.ip_ns)
api.add_namespace(routes.url_ns)
api.add_namespace(routes.user_ns)
api.add_namespace(routes.image_ns)
api.add_namespace(routes.cert_ns)
api.add_namespace(routes.service_ns)
api.add_namespace(routes.fileleak_ns)
api.add_namespace(routes.export_ns)
api.add_namespace(routes.asset_group_ns)
api.add_namespace(routes.asset_scope_ns)
api.add_namespace(routes.asset_domain_ns)
api.add_namespace(routes.asset_ip_ns)
api.add_namespace(routes.asset_site_ns)
api.add_namespace(routes.scheduler_ns)
api.add_namespace(routes.poc_ns)
api.add_namespace(routes.vuln_ns)
api.add_namespace(routes.batch_export_ns)
api.add_namespace(routes.policy_ns)
api.add_namespace(routes.npoc_service_ns)
api.add_namespace(routes.task_fofa_ns)
api.add_namespace(routes.console_ns)
api.add_namespace(routes.cip_ns)
api.add_namespace(routes.fingerprint_ns)
api.add_namespace(routes.stat_finger_ns)
api.add_namespace(routes.github_task_ns)
api.add_namespace(routes.github_result_ns)
api.add_namespace(routes.github_scheduler_ns)
api.add_namespace(routes.github_monitor_result_ns)
api.add_namespace(routes.task_schedule_ns)
api.add_namespace(routes.nuclei_result_ns)
api.add_namespace(routes.wih_ns)
api.add_namespace(routes.asset_wih_ns)
api.add_namespace(routes.asset_cert_ns)
api.add_namespace(routes.asset_service_ns)
api.add_namespace(routes.asset_fileleak_ns)
api.add_namespace(routes.asset_url_ns)
api.add_namespace(routes.asset_vuln_ns)
api.add_namespace(routes.asset_npoc_service_ns)
api.add_namespace(routes.asset_cip_ns)
api.add_namespace(routes.asset_nuclei_result_ns)
api.add_namespace(routes.asset_stat_finger_ns)
api.add_namespace(routes.asset_overview_ns)
api.add_namespace(routes.dashboard_ns)
api.add_namespace(routes.syslog_ns)
api.add_namespace(routes.dictionary_ns)
api.add_namespace(routes.cdn_dict_ns)
api.add_namespace(routes.system_config_ns)
api.add_namespace(routes.icp_ns)
api.add_namespace(routes.brute_dict_ns)
api.add_namespace(routes.mcp_ns)
api.add_namespace(routes.nuclei_ns)
api.add_namespace(routes.backup_ns)
api.add_namespace(routes.site_note_ns)

from app.routes.github_threat import github_threat_bp
arl_app.register_blueprint(github_threat_bp, url_prefix='/api/github_threat')

arl_update()

if __name__ == '__main__':
    arl_app.run(debug=os.getenv("FLASK_DEBUG","false").lower()=="true", port=5003, host="0.0.0.0")
