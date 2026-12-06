from app.services.dns_query import DNSQueryBase
from app import utils


class Query(DNSQueryBase):
    def __init__(self):
        super(Query, self).__init__()
        self.source_name = "alienvault"
        self.api_url = "https://otx.alienvault.com/"
        self.api_key = None

    def init_key(self, api_key=None, **kwargs):
        self.api_key = str(api_key or "").strip()

    def sub_domains(self, target):
        url = "{}api/v1/indicators/domain/{}/passive_dns".format(self.api_url, target)
        headers = {"X-OTX-API-KEY": self.api_key} if self.api_key else {}
        retries = 3
        items = None
        for attempt in range(retries):
            try:
                response = utils.http_req(url, 'get', headers=headers, proxy_domain="intel", timeout=(10.1, 15.1))
                if response.status_code in (401, 403):
                    self.logger.warning(f"AlienVault auth error for {target}: HTTP {response.status_code}")
                    return []
                items = response.json()
                break
            except Exception as e:
                if attempt == retries - 1:
                    self.logger.warning(f"AlienVault request/json error for {target} after {retries} retries: {e}")
                    return []

        results = []
        if isinstance(items, dict) and "passive_dns" in items:
            for item in items.get("passive_dns", []):
                hostname = item.get("hostname")
                if hostname:
                    results.append(hostname)

        return list(set(results))

