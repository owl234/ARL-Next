from app.modules import TaskStatus, TaskType
from app import utils
from app.config import Config
logger = utils.get_logger()


def submit_asset_site_monitor_job(scope_id, name, scheduler_id):
    from app.helpers.task import submit_task

    task_data = {
        'name': name,
        'target': "资产站点更新",
        'start_time': '-',
        'status': TaskStatus.WAITING,
        'type':  TaskType.ASSET_SITE_UPDATE,
        "task_tag": TaskType.ASSET_SITE_UPDATE,
        'options': {
            "scope_id": scope_id,
            "scheduler_id": scheduler_id
        },
        "end_time": "-",
        "service": [],
        "celery_id": ""
    }

    submit_task(task_data)


black_asset_site_list = None


def is_black_asset_site(site):
    """
    判断站点是否命中 black_asset_site.txt。
    默认走 app.utils.blacklist 的结构化通配匹配与文件指纹热加载；
    若测试显式覆盖了模块级 black_asset_site_list，则使用该内存规则集向后兼容。
    """
    from app.utils.blacklist import match_black_asset_site

    if black_asset_site_list is not None:
        return match_black_asset_site(site, rules_override=black_asset_site_list) is not None

    return match_black_asset_site(site) is not None




