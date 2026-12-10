import datetime
import os
import re
import time
import types
from typing import Any, Dict, List, Optional, Set, Tuple
from lxml import etree
from app import utils
from app.config import Config
from app.modules import CeleryAction
from app.services.github_client import (
    ACCEPT_JSON,
    BUCKET_CORE,
    BUCKET_SEARCH,
    GithubApiResponse,
    GithubAuthError,
    GithubRateLimitError,
    GithubSearchError,
    github_request,
    parse_github_tokens,
)
from app.utils.push import unified_push

logger = utils.get_logger()

ACCEPT_STAR_JSON = "application/vnd.github.star+json"
CVE_ID_RE = re.compile(r"(CVE-(?:19|20)\d{2}-\d{4,7})", re.IGNORECASE)
CVE_NOTIFY_RETRY_WINDOW_SECONDS = 72 * 3600
CVE_SEARCH_PER_PAGE = 100
CVE_SEARCH_MAX_PAGES_AUTH = 5
CVE_SEARCH_MAX_PAGES_ANON = 2
CVE_SEARCH_WATERMARK_OVERLAP_SECONDS = 2 * 3600
CVE_PUSH_WINDOW_SECONDS = 72 * 3600
CVE_MAX_POC_REPOS = 30
CVE_MAX_SEEN_POC_KEYS = 500

# Severity ordering for CVE push filtering
CVE_SEVERITY_RANK = {
    "unknown": 0,
    "low": 1,
    "medium": 2,
    "moderate": 2,
    "high": 3,
    "critical": 4,
}
VALID_CVE_MIN_SEVERITIES = ("all", "medium", "high", "critical")

# Known automated CVE mirror/crawler accounts that duplicate empty or scraped repos
CVE_NOISY_OWNERS = frozenset({
    "nomi-sec",
    "trickest",
    "pocs-bot",
    "cve-bot",
    "cve-monitor",
    "poc-in-github",
    "cvecrawler",
    "autopocexploit",
})

# Signals commonly seen in commercial bait / malware dropper fake-PoC repositories
_COMMERCIAL_LURE_RE = re.compile(
    r"(?:\bt\.me/|\btelegram\b|\bdm\s+to\s+buy\b|\bfor\s+sale\b|\bcontact\s+me\b|"
    r"\bwhatsapp\b|\b0day\s+shop\b|\bbuy\s+full\b|\bfull\s+exploit\s+price\b|"
    r"\bselling\s+poc\b|\bpaid\s+exploit\b|私聊购买|有偿|出售\s*exp|联系\s*tg)",
    re.IGNORECASE,
)
_SUSPICIOUS_LURE_RE = re.compile(
    r"(?:\barchive\s+password\b|\bzip\s+pass(?:word)?\b|\bpass(?:word)?\s*[:=]\s*1234\b|"
    r"\bmediafire\.com\b|\bmega\.nz\b|\bbit\.ly/\b|\btinyurl\.com/\b|\brelease\.zip\b)",
    re.IGNORECASE,
)
_CODE_LANGUAGES = frozenset({
    "python", "go", "rust", "c", "c++", "c#", "java", "ruby", "shell", "powershell",
    "javascript", "typescript", "php", "perl", "kotlin", "swift", "lua", "nim", "zig",
    "dockerfile", "hcl", "makefile",
})


def _threat_github_get(
    url: str,
    params: Optional[Dict[str, Any]] = None,
    accept: str = ACCEPT_JSON,
    etag: Optional[str] = None,
    timeout: Tuple[float, float] = (5, 10),
    bucket: str = BUCKET_CORE,
) -> Tuple[Optional[GithubApiResponse], bool]:
    """
    Shared GitHub GET wrapper for Threat Intelligence monitors:
    - Uses multi-token pool, per-bucket rate pacing, API version header & ETag 304 via github_client.
    - Routes HTTP through `utils.http_req` so proxy_domain='intel' and unit-test mocks work seamlessly.
    - Returns `(GithubApiResponse | None, rate_limited_bool)`.
    """
    def _http_wrapper(*args, **kwargs):
        resp = utils.http_req(*args, **kwargs)
        if resp is None:
            return types.SimpleNamespace(status_code=499, headers={}, json=lambda: {})
        return resp

    try:
        resp = github_request(
            url,
            params=params,
            accept=accept,
            etag=etag or None,
            timeout=timeout,
            proxy_domain="intel",
            bucket=bucket,
            http_fn=_http_wrapper,
            sleep_fn=time.sleep,
            allow_unauthenticated=True,
        )
        return resp, False
    except GithubRateLimitError as exc:
        logger.warning("Threat radar hit GitHub API rate limit on %s: %s", url, exc)
        return None, True
    except GithubAuthError as exc:
        logger.warning("Threat radar GitHub auth/access error on %s: %s", url, exc)
        return None, getattr(exc, "status_code", 0) in (403, 429)
    except GithubSearchError as exc:
        if getattr(exc, "status_code", 0) not in (404, 499):
            logger.warning("Threat radar GitHub client error on %s: %s", url, exc)
        return None, False
    except Exception as exc:
        logger.warning("Threat radar request failed on %s: %s", url, exc)
        return None, False


def _iso_to_utc_dt(raw_str: str) -> Optional[datetime.datetime]:
    if not raw_str:
        return None
    text = str(raw_str).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ"):
        try:
            return datetime.datetime.strptime(text, fmt).replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return None


def _iso_to_bj_str(raw_str: str, include_time: bool = False) -> str:
    dt = _iso_to_utc_dt(raw_str)
    if dt is None:
        return ""
    local_dt = dt + datetime.timedelta(hours=8)
    return local_dt.strftime("%Y-%m-%d %H:%M:%S" if include_time else "%Y-%m-%d")


def normalize_cve_push_timestamp(raw_value: Any, fallback: Any = "") -> str:
    """Normalize a CVE push/insert timestamp to uniform UTC+8 `YYYY-MM-DD HH:MM:SS` text for sorting."""
    if isinstance(raw_value, datetime.datetime):
        if raw_value.tzinfo is not None:
            dt = raw_value.astimezone(datetime.timezone(datetime.timedelta(hours=8)))
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        return raw_value.strftime("%Y-%m-%d %H:%M:%S")

    text = str(raw_value or "").strip()
    if text:
        if re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", text):
            return text[:19]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", text):
            fb = normalize_cve_push_timestamp(fallback) if fallback else ""
            if fb.startswith(text):
                return fb
            return f"{text} 00:00:00"
        iso_converted = _iso_to_bj_str(text, include_time=True)
        if iso_converted:
            return iso_converted

    if fallback:
        return normalize_cve_push_timestamp(fallback)
    return ""


def _parse_local_dt(raw_value: Any) -> Optional[datetime.datetime]:
    if not raw_value:
        return None
    if isinstance(raw_value, datetime.datetime):
        return (
            raw_value.astimezone().replace(tzinfo=None, microsecond=0)
            if raw_value.tzinfo is not None
            else raw_value.replace(microsecond=0)
        )
    raw = str(raw_value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(raw, fmt).replace(microsecond=0)
        except ValueError:
            continue
    parsed_utc = _iso_to_utc_dt(raw)
    if parsed_utc is not None:
        return parsed_utc.astimezone().replace(tzinfo=None, microsecond=0)
    return None


def _is_within_notify_retry_window(insert_time: Any, now_dt: datetime.datetime) -> bool:
    """Restrict automatic CVE alert backfill retries to records inserted within the retry window."""
    inserted_dt = _parse_local_dt(insert_time)
    if inserted_dt is None:
        return False
    # 与 insert_time 写入侧共用 utils.curr_date() 同源本地时钟，避免跨时区或时钟桩偏移
    now_local = _parse_local_dt(utils.curr_date()) or _parse_local_dt(now_dt)
    if now_local is None:
        return False
    return (now_local - inserted_dt).total_seconds() <= CVE_NOTIFY_RETRY_WINDOW_SECONDS


def _api_repo_to_web_url(repo_api_url: str) -> str:
    if not repo_api_url:
        return ""
    return repo_api_url.replace("https://api.github.com/repos/", "https://github.com/").rstrip("/")


def normalize_cve_severity(raw_severity: Any, cvss_score: Optional[float] = None) -> str:
    sev = str(raw_severity or "").strip().lower()
    if sev == "moderate":
        sev = "medium"
    if sev in ("critical", "high", "medium", "low"):
        return sev
    if cvss_score is not None:
        try:
            score = float(cvss_score)
            if score >= 9.0:
                return "critical"
            if score >= 7.0:
                return "high"
            if score >= 4.0:
                return "medium"
            if score > 0:
                return "low"
        except (TypeError, ValueError):
            pass
    return "unknown"


def evaluate_poc_repo(item: Dict[str, Any], now_dt: Optional[datetime.datetime] = None) -> Tuple[int, List[str]]:
    """
    Score a candidate CVE PoC GitHub repository (0-100) and emit anti-fake-PoC risk flags.
    """
    now = now_dt or datetime.datetime.now(datetime.timezone.utc)
    score = 40
    flags: List[str] = []

    stars = int(item.get("stargazers_count") or 0)
    size_kb = int(item.get("size") or 0)
    lang_raw = str(item.get("language") or "").strip()
    lang_lower = lang_raw.lower()
    desc = str(item.get("description") or "").strip()
    repo_name = str(item.get("name") or "").strip()
    combined_text = f"{repo_name} {desc}"

    if stars >= 50:
        score += 25
    elif stars >= 20:
        score += 20
    elif stars >= 5:
        score += 12
    elif stars >= 1:
        score += 5

    if lang_lower in _CODE_LANGUAGES:
        score += 15
    elif not lang_raw:
        if size_kb < 20:
            score -= 15
            flags.append("readme_only")
        else:
            score -= 5

    if len(desc) >= 20:
        score += 10
    if size_kb >= 5:
        score += 5
    elif 0 < size_kb <= 2:
        score -= 10

    if _COMMERCIAL_LURE_RE.search(combined_text):
        score -= 35
        flags.append("commercial_lure")

    if _SUSPICIOUS_LURE_RE.search(combined_text):
        score -= 35
        flags.append("suspicious_lure")

    created_dt = _iso_to_utc_dt(item.get("created_at") or "")
    if created_dt is not None and (now - created_dt).total_seconds() <= 24 * 3600 and stars == 0 and not lang_raw:
        score -= 10
        flags.append("low_trust_new_repo")

    return max(0, min(100, score)), flags


def _is_noisy_cve_repo(item: Dict[str, Any]) -> bool:
    if not isinstance(item, dict):
        return True
    if item.get("fork") is True:
        return True
    if "size" in item and int(item.get("size") or 0) <= 0:
        return True
    owner_login = str((item.get("owner") or {}).get("login") or "").strip().lower()
    if owner_login in CVE_NOISY_OWNERS:
        return True
    return False


def _sort_poc_repos(poc_repos: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        poc_repos,
        key=lambda r: (
            int(r.get("quality_score") or 0),
            int(r.get("stars") or 0),
            str(r.get("pushed_at_time") or r.get("pushed_at") or ""),
        ),
        reverse=True,
    )


def _normalize_poc_key(raw_value: Any) -> str:
    text = str(raw_value or "").strip()
    if not text:
        return ""
    for prefix in ("https://github.com/", "http://github.com/"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
            break
    return text.strip("/").lower()


def _build_seen_poc_keys(
    existing_keys: List[Any],
    kept_pocs: List[Dict[str, Any]],
    candidate_pocs: List[Dict[str, Any]],
) -> List[str]:
    """Maintain bounded, deduplicated `owner/repo` keys with retained top PoCs pinned first."""
    ordered: List[str] = []
    seen: Set[str] = set()
    sources = (
        [_normalize_poc_key(p.get("full_name") or p.get("html_url")) for p in kept_pocs if isinstance(p, dict)]
        + [_normalize_poc_key(k) for k in existing_keys]
        + [_normalize_poc_key(p.get("full_name") or p.get("html_url")) for p in candidate_pocs if isinstance(p, dict)]
    )
    for key in sources:
        if not key or key in seen:
            continue
        seen.add(key)
        ordered.append(key)
        if len(ordered) >= CVE_MAX_SEEN_POC_KEYS:
            break
    return ordered


def _should_push_cve(cve_doc: Dict[str, Any], best_poc: Dict[str, Any], cve_cfg: Dict[str, Any]) -> bool:
    """Evaluate quality gate + user push filters (min_severity, watch_keywords, only_asset_matched)."""
    risk_flags = set(best_poc.get("risk_flags") or [])
    if "commercial_lure" in risk_flags or "suspicious_lure" in risk_flags:
        return False

    min_sev = str((cve_cfg or {}).get("min_severity") or "all").strip().lower()
    if min_sev in ("medium", "high", "critical"):
        sev_rank = CVE_SEVERITY_RANK.get(str(cve_doc.get("severity") or "unknown").lower(), 0)
        if sev_rank < CVE_SEVERITY_RANK[min_sev]:
            return False

    if bool((cve_cfg or {}).get("only_asset_matched", False)):
        if not (cve_doc.get("asset_matched_tags") or []):
            return False

    raw_kws = (cve_cfg or {}).get("watch_keywords") or []
    watch_kws = [str(k).strip().lower() for k in raw_kws if str(k).strip()]
    if watch_kws:
        haystack = " ".join([
            str(cve_doc.get("cve_name") or ""),
            str(cve_doc.get("desc") or ""),
            " ".join(str(p) for p in (cve_doc.get("affected_products") or [])),
            " ".join(str(t) for t in (cve_doc.get("asset_matched_tags") or [])),
            str(best_poc.get("description") or ""),
            str(best_poc.get("full_name") or ""),
        ]).lower()
        if not any(kw in haystack for kw in watch_kws):
            return False

    return True


class ThreatIntelligencePush:
    @staticmethod
    def push_msg(title, body):
        if 'CVE' in title:
            push_type = 'github_cve'
        elif '工具' in title or '监控' in title:
            push_type = 'github_tools'
        elif '大佬' in title or '动态' in title or '研究员' in title:
            push_type = 'github_hackers'
        else:
            push_type = 'github_leak'

        return bool(unified_push(push_type, title, body))


class GithubCveMonitorTask:
    def __init__(self):
        self.collection = "github_cve_history"
        self._finger_cache: Optional[List[Tuple[str, re.Pattern]]] = None

    def fetch_mitre_cve_desc(self, cve_id, default_desc=""):
        """Legacy MITRE HTML fallback retained for resilience and backward compatibility."""
        try:
            url = f"https://cve.mitre.org/cgi-bin/cvename.cgi?name={cve_id}"
            res = utils.http_req(url, timeout=(3, 5), proxy_domain="intel")
            if res and getattr(res, "text", ""):
                html = etree.HTML(res.text)
                if html is not None:
                    elements = html.xpath('//*[@id="GeneratedTable"]/table//tr[4]/td/text()')
                    if elements:
                        des = elements[0].strip()
                        if des:
                            return des
        except Exception as e:
            logger.warning(f"Fetch MITRE desc failed for {cve_id}: {e}")
        return default_desc if default_desc else "No description available on MITRE yet."

    def fetch_ghsa_metadata(self, cve_id: str) -> Dict[str, Any]:
        """Query GitHub Advisory Database REST API (/advisories?cve_id=...)."""
        resp, _ = _threat_github_get(
            "https://api.github.com/advisories",
            params={"cve_id": cve_id, "per_page": 3},
            timeout=(4, 6),
            bucket=BUCKET_CORE,
        )
        if not resp or resp.not_modified or not isinstance(resp.data, list) or not resp.data:
            return {}

        adv = resp.data[0]
        if not isinstance(adv, dict):
            return {}

        desc = str(adv.get("summary") or adv.get("description") or "").strip()
        if len(desc) > 800:
            desc = desc[:800] + "..."
        cvss_obj = adv.get("cvss") or {}
        cvss_score = None
        if isinstance(cvss_obj, dict) and cvss_obj.get("score") is not None:
            try:
                cvss_score = round(float(cvss_obj.get("score")), 1)
            except (TypeError, ValueError):
                cvss_score = None

        severity = normalize_cve_severity(adv.get("severity"), cvss_score)
        cwes: List[str] = []
        for cwe in adv.get("cwes") or []:
            if isinstance(cwe, dict) and cwe.get("cwe_id"):
                cid = str(cwe["cwe_id"]).strip()
                if cid and cid not in cwes:
                    cwes.append(cid)

        products: List[str] = []
        for vuln in adv.get("vulnerabilities") or []:
            if not isinstance(vuln, dict):
                continue
            pkg = vuln.get("package") or {}
            if isinstance(pkg, dict):
                pname = str(pkg.get("name") or "").strip()
                if pname and pname not in products:
                    products.append(pname)

        return {
            "desc": desc,
            "severity": severity,
            "cvss_score": cvss_score,
            "cwes": cwes[:5],
            "affected_products": products[:8],
            "ghsa_id": str(adv.get("ghsa_id") or "").strip(),
            "source": "ghsa",
        }

    def fetch_cve_services_metadata(self, cve_id: str) -> Dict[str, Any]:
        """Query CVE Services Official 5.0 JSON API (cveawg.mitre.org/api/cve/{cve_id})."""
        try:
            url = f"https://cveawg.mitre.org/api/cve/{cve_id}"
            res = utils.http_req(url, timeout=(4, 6), proxy_domain="intel")
            if not res or getattr(res, "status_code", 0) != 200:
                return {}
            data = res.json()
            if not isinstance(data, dict):
                return {}
        except Exception as exc:
            logger.debug("CVE Services JSON lookup failed for %s: %s", cve_id, exc)
            return {}

        cna = (data.get("containers") or {}).get("cna") or {}
        if not isinstance(cna, dict):
            return {}

        desc = ""
        for entry in cna.get("descriptions") or []:
            if not isinstance(entry, dict):
                continue
            val = str(entry.get("value") or "").strip()
            lang = str(entry.get("lang") or "").lower()
            if val and (lang.startswith("en") or not desc):
                desc = val
                if lang.startswith("en"):
                    break
        if len(desc) > 800:
            desc = desc[:800] + "..."

        cvss_score = None
        raw_sev = ""
        for metric in cna.get("metrics") or []:
            if not isinstance(metric, dict):
                continue
            for key in ("cvssV4_0", "cvssV3_1", "cvssV3_0", "cvssV2_0"):
                mobj = metric.get(key)
                if isinstance(mobj, dict) and mobj.get("baseScore") is not None:
                    try:
                        cvss_score = round(float(mobj["baseScore"]), 1)
                    except (TypeError, ValueError):
                        pass
                    raw_sev = str(mobj.get("baseSeverity") or raw_sev)
                    break
            if cvss_score is not None:
                break

        cwes: List[str] = []
        for pt in cna.get("problemTypes") or []:
            if not isinstance(pt, dict):
                continue
            for d in pt.get("descriptions") or []:
                if isinstance(d, dict) and d.get("cweId"):
                    cid = str(d["cweId"]).strip()
                    if cid and cid not in cwes:
                        cwes.append(cid)

        products: List[str] = []
        for aff in cna.get("affected") or []:
            if not isinstance(aff, dict):
                continue
            vendor = str(aff.get("vendor") or "").strip()
            product = str(aff.get("product") or "").strip()
            if product and product.lower() not in ("n/a", "unspecified"):
                label = f"{vendor} {product}".strip() if (vendor and vendor.lower() not in ("n/a", "unspecified") and vendor.lower() not in product.lower()) else product
                if label not in products:
                    products.append(label)

        return {
            "desc": desc,
            "severity": normalize_cve_severity(raw_sev, cvss_score),
            "cvss_score": cvss_score,
            "cwes": cwes[:5],
            "affected_products": products[:8],
            "source": "cve_services",
        }

    def enrich_cve_metadata(self, cve_id: str, default_desc: str = "") -> Dict[str, Any]:
        """Enrich CVE from GHSA -> CVE Services JSON API -> MITRE HTML fallback."""
        meta: Dict[str, Any] = {
            "desc": default_desc or "",
            "severity": "unknown",
            "cvss_score": None,
            "cwes": [],
            "affected_products": [],
            "ghsa_id": "",
            "intel_source": "github_repo",
        }

        ghsa = self.fetch_ghsa_metadata(cve_id)
        if ghsa:
            if ghsa.get("desc"):
                meta["desc"] = ghsa["desc"]
            if ghsa.get("severity") and ghsa["severity"] != "unknown":
                meta["severity"] = ghsa["severity"]
            if ghsa.get("cvss_score") is not None:
                meta["cvss_score"] = ghsa["cvss_score"]
            if ghsa.get("cwes"):
                meta["cwes"] = ghsa["cwes"]
            if ghsa.get("affected_products"):
                meta["affected_products"] = ghsa["affected_products"]
            if ghsa.get("ghsa_id"):
                meta["ghsa_id"] = ghsa["ghsa_id"]
            meta["intel_source"] = "ghsa"

        # Query CVE Services JSON if GHSA missed severity/score/products or returned nothing
        if meta["severity"] == "unknown" or not meta["affected_products"] or meta["intel_source"] == "github_repo":
            cna = self.fetch_cve_services_metadata(cve_id)
            if cna:
                if (not meta["desc"] or meta["desc"] == default_desc) and cna.get("desc"):
                    meta["desc"] = cna["desc"]
                if meta["severity"] == "unknown" and cna.get("severity") != "unknown":
                    meta["severity"] = cna["severity"]
                if meta["cvss_score"] is None and cna.get("cvss_score") is not None:
                    meta["cvss_score"] = cna["cvss_score"]
                if not meta["cwes"] and cna.get("cwes"):
                    meta["cwes"] = cna["cwes"]
                if not meta["affected_products"] and cna.get("affected_products"):
                    meta["affected_products"] = cna["affected_products"]
                if meta["intel_source"] == "github_repo":
                    meta["intel_source"] = "cve_services"

        if meta["intel_source"] == "github_repo":
            mitre_desc = self.fetch_mitre_cve_desc(cve_id, default_desc=default_desc)
            if mitre_desc and mitre_desc != "No description available on MITRE yet.":
                meta["desc"] = mitre_desc
                if mitre_desc != default_desc:
                    meta["intel_source"] = "mitre"

        if not meta["desc"]:
            meta["desc"] = default_desc or "暂无官方与仓库描述"
        return meta

    def match_local_nuclei(self, cve_id: str) -> Tuple[bool, List[str]]:
        """Check whether local custom or community Nuclei templates cover this CVE."""
        matched_ids: List[str] = []
        cve_upper = cve_id.upper()
        cve_lower = cve_id.lower()
        try:
            col = utils.conn_db("nuclei_template")
            cursor = col.find(
                {
                    "$or": [
                        {"template_id": {"$regex": re.escape(cve_upper), "$options": "i"}},
                        {"tags": {"$in": [cve_lower, cve_upper]}},
                    ]
                },
                {"template_id": 1},
            )
            for doc in cursor:
                tid = str(doc.get("template_id") or "").strip()
                if tid and tid not in matched_ids:
                    matched_ids.append(tid)
                if len(matched_ids) >= 5:
                    break
        except Exception as exc:
            logger.debug("Nuclei MongoDB lookup skipped for %s: %s", cve_id, exc)

        if not matched_ids:
            try:
                from app.services.nuclei_template_service import get_community_templates_dir
                c_dir = get_community_templates_dir()
                if c_dir:
                    parts = cve_upper.split("-")
                    yr = parts[1] if len(parts) >= 3 else ""
                    candidates = [
                        os.path.join(c_dir, "http", "cves", yr, f"{cve_upper}.yaml"),
                        os.path.join(c_dir, "cves", yr, f"{cve_upper}.yaml"),
                        os.path.join(c_dir, "network", "cves", yr, f"{cve_upper}.yaml"),
                    ]
                    for p in candidates:
                        if os.path.isfile(p):
                            matched_ids.append(cve_upper)
                            break
            except Exception as exc:
                logger.debug("Nuclei community dir lookup skipped for %s: %s", cve_id, exc)

        return bool(matched_ids), matched_ids[:5]

    def _load_asset_fingerprints(self) -> List[Tuple[str, re.Pattern]]:
        if self._finger_cache is not None:
            return self._finger_cache
        names: Dict[str, str] = {}
        for col_name in ("stat_finger", "asset_stat_finger"):
            try:
                col = utils.conn_db(col_name)
                for doc in col.find({}, {"name": 1}):
                    raw = str(doc.get("name") or "").strip()
                    if len(raw) >= 3 and raw.lower() not in names:
                        names[raw.lower()] = raw
            except Exception:
                continue
        compiled: List[Tuple[str, re.Pattern]] = []
        for low, orig in names.items():
            # Word-boundary regex for ASCII identifiers; plain substring for CJK names
            if re.search(r"[\u4e00-\u9fff]", orig):
                pat = re.compile(re.escape(orig), re.IGNORECASE)
            else:
                pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(low)}(?![A-Za-z0-9])", re.IGNORECASE)
            compiled.append((orig, pat))
        self._finger_cache = compiled
        return compiled

    def match_local_asset_fingerprints(self, text_blobs: List[str]) -> List[str]:
        corpus = " ".join(t for t in text_blobs if t)
        if not corpus:
            return []
        matched: List[str] = []
        for orig, pat in self._load_asset_fingerprints():
            if pat.search(corpus):
                matched.append(orig)
                if len(matched) >= 8:
                    break
        return matched

    def _resolve_search_cutoff(self, now_dt: datetime.datetime, last_finish_time: Any = 0) -> datetime.datetime:
        floor_dt = now_dt - datetime.timedelta(seconds=CVE_PUSH_WINDOW_SECONDS)
        overlap = datetime.timedelta(seconds=CVE_SEARCH_WATERMARK_OVERLAP_SECONDS)
        try:
            ts = float(last_finish_time or 0)
        except (TypeError, ValueError):
            ts = 0.0
        if ts > 0:
            try:
                watermark_dt = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc) - overlap
                ceiling_dt = now_dt - overlap
                return max(floor_dt, min(watermark_dt, ceiling_dt))
            except (OverflowError, OSError, ValueError):
                pass
        return floor_dt

    def _search_cve_repos(self, now_dt: datetime.datetime, last_finish_time: Any = 0) -> List[Dict[str, Any]]:
        since_date = (now_dt - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
        year = now_dt.year
        queries = [
            f"CVE-20 pushed:>={since_date}",
            f"CVE-{year} pushed:>={since_date}",
        ]
        has_tokens = bool(parse_github_tokens(getattr(Config, "GITHUB_TOKEN", "")))
        max_pages = CVE_SEARCH_MAX_PAGES_AUTH if has_tokens else CVE_SEARCH_MAX_PAGES_ANON
        cutoff_dt = self._resolve_search_cutoff(now_dt, last_finish_time=last_finish_time)

        dedup_items: Dict[str, Dict[str, Any]] = {}
        halted_by_rate_limit = False
        for q in queries:
            if halted_by_rate_limit:
                break
            for page in range(1, max_pages + 1):
                resp, rate_limited = _threat_github_get(
                    "https://api.github.com/search/repositories",
                    params={
                        "q": q,
                        "sort": "updated",
                        "order": "desc",
                        "per_page": CVE_SEARCH_PER_PAGE,
                        "page": page,
                    },
                    timeout=(10, 10),
                    bucket=BUCKET_SEARCH,
                )
                if rate_limited:
                    logger.error(
                        "GitHub API Rate Limit hit while searching CVEs (%s, page=%s). Halting remaining pages.",
                        q,
                        page,
                    )
                    halted_by_rate_limit = True
                    break
                if not resp or not isinstance(resp.data, dict):
                    break
                raw_items = resp.data.get("items") or []
                page_items = [it for it in raw_items if isinstance(it, dict)][:CVE_SEARCH_PER_PAGE]
                reached_cutoff = False
                for item in page_items:
                    full_name = _normalize_poc_key(item.get("full_name") or item.get("html_url"))
                    if full_name and full_name not in dedup_items:
                        dedup_items[full_name] = item
                    marker_dt = _iso_to_utc_dt(str(item.get("updated_at") or item.get("pushed_at") or ""))
                    if marker_dt is not None and marker_dt < cutoff_dt:
                        reached_cutoff = True
                if len(page_items) < CVE_SEARCH_PER_PAGE or reached_cutoff:
                    break
        return list(dedup_items.values())

    def run(self):
        logger.info("Starting Github CVE Monitor Task...")
        self._finger_cache = None
        now_dt = datetime.datetime.now(datetime.timezone.utc)

        try:
            db = utils.conn_db(self.collection)
            cve_cfg = utils.conn_db("system_config").find_one({"_id": "cve_radar_config"}) or {}
            items = self._search_cve_repos(now_dt, last_finish_time=cve_cfg.get("last_finish_time", 0))
            if not items:
                return

            # Group filtered candidate PoC repos by CVE ID
            grouped_pocs: Dict[str, List[Dict[str, Any]]] = {}
            for item in items:
                if _is_noisy_cve_repo(item):
                    continue

                name_raw = str(item.get("name") or "")
                desc_raw = str(item.get("description") or "").strip()
                cve_match = CVE_ID_RE.findall(name_raw) or CVE_ID_RE.findall(desc_raw)
                if not cve_match:
                    continue

                cve_id = cve_match[0].upper()
                pushed_at_str = str(item.get("pushed_at") or "")
                pushed_at_dt = _iso_to_utc_dt(pushed_at_str)
                if pushed_at_dt is None:
                    continue
                if (now_dt - pushed_at_dt).total_seconds() > 72 * 3600:
                    continue

                pushed_at_date = _iso_to_bj_str(pushed_at_str, include_time=False)
                pushed_at_time = _iso_to_bj_str(pushed_at_str, include_time=True)
                quality_score, risk_flags = evaluate_poc_repo(item, now_dt=now_dt)
                repo_url = str(item.get("html_url") or "").strip()
                full_name = str(item.get("full_name") or repo_url).strip()

                poc_entry = {
                    "full_name": full_name,
                    "html_url": repo_url,
                    "description": desc_raw[:300],
                    "stars": int(item.get("stargazers_count") or 0),
                    "forks": int(item.get("forks_count") or 0),
                    "size": int(item.get("size") or 0),
                    "language": str(item.get("language") or ""),
                    "pushed_at": pushed_at_date,
                    "pushed_at_time": pushed_at_time,
                    "quality_score": quality_score,
                    "risk_flags": risk_flags,
                }
                grouped_pocs.setdefault(cve_id, []).append(poc_entry)

            for cve_id, new_pocs in grouped_pocs.items():
                sorted_new = _sort_poc_repos(new_pocs)
                best_new = sorted_new[0]
                existing = db.find_one({"cve_name": cve_id})

                if existing is None:
                    meta = self.enrich_cve_metadata(cve_id, default_desc=best_new["description"])
                    nuclei_matched, nuclei_templates = self.match_local_nuclei(cve_id)
                    asset_matched_tags = self.match_local_asset_fingerprints([
                        meta.get("desc", ""),
                        " ".join(meta.get("affected_products") or []),
                        best_new["description"],
                    ])

                    insert_time = utils.curr_date()
                    latest_pushed_date = max(str(p.get("pushed_at") or "") for p in sorted_new)
                    latest_pushed_at = max(
                        normalize_cve_push_timestamp(
                            p.get("pushed_at_time") or p.get("pushed_at"),
                            fallback=insert_time,
                        )
                        for p in sorted_new
                    )
                    kept_pocs = sorted_new[:CVE_MAX_POC_REPOS]
                    seen_poc_keys = _build_seen_poc_keys([], kept_pocs, sorted_new)
                    doc = {
                        "cve_name": cve_id,
                        "cve_url": best_new["html_url"],
                        "pushed_at": latest_pushed_date or best_new["pushed_at"],
                        "last_pushed_at": latest_pushed_at,
                        "insert_time": insert_time,
                        "desc": meta["desc"],
                        "severity": meta["severity"],
                        "cvss_score": meta["cvss_score"],
                        "cwes": meta["cwes"],
                        "affected_products": meta["affected_products"],
                        "ghsa_id": meta["ghsa_id"],
                        "intel_source": meta["intel_source"],
                        "poc_repos": kept_pocs,
                        "seen_poc_keys": seen_poc_keys,
                        "poc_count": len(seen_poc_keys),
                        "best_quality_score": best_new["quality_score"],
                        "risk_flags": best_new["risk_flags"],
                        "nuclei_matched": nuclei_matched,
                        "nuclei_templates": nuclei_templates,
                        "asset_matched_tags": asset_matched_tags,
                        "pushed_notified": False,
                    }
                    result = db.update_one(
                        {"cve_name": cve_id},
                        {"$setOnInsert": doc},
                        upsert=True,
                    )
                    if result.upserted_id is not None:
                        logger.info("New CVE found: %s (severity=%s, pocs=%s)", cve_id, meta["severity"], len(sorted_new))
                        if _should_push_cve(doc, best_new, cve_cfg) and self._push_cve_alert(doc, best_new):
                            db.update_one({"_id": result.upserted_id}, {"$set": {"pushed_notified": True}})
                else:
                    # Merge multiple PoCs into existing CVE without swallowing higher-quality PoCs
                    merged_map: Dict[str, Dict[str, Any]] = {}
                    for old_poc in existing.get("poc_repos") or []:
                        if isinstance(old_poc, dict) and old_poc.get("full_name"):
                            merged_map[_normalize_poc_key(old_poc["full_name"])] = old_poc
                    if not merged_map and existing.get("cve_url"):
                        legacy_url = str(existing["cve_url"])
                        legacy_slug = legacy_url.replace("https://github.com/", "").strip("/")
                        merged_map[_normalize_poc_key(legacy_slug or legacy_url)] = {
                            "full_name": legacy_slug,
                            "html_url": legacy_url,
                            "description": "",
                            "stars": 0,
                            "forks": 0,
                            "size": 1,
                            "language": "",
                            "pushed_at": str(existing.get("pushed_at") or ""),
                            "quality_score": 25,
                            "risk_flags": [],
                        }
                    for npoc in sorted_new:
                        merged_map[_normalize_poc_key(npoc["full_name"] or npoc["html_url"])] = npoc

                    all_candidates = list(merged_map.values())
                    merged_pocs = _sort_poc_repos(all_candidates)[:CVE_MAX_POC_REPOS]
                    seen_poc_keys = _build_seen_poc_keys(
                        existing.get("seen_poc_keys") or [],
                        merged_pocs,
                        all_candidates,
                    )
                    poc_count = min(
                        CVE_MAX_SEEN_POC_KEYS,
                        max(len(seen_poc_keys), int(existing.get("poc_count") or 0)),
                    )
                    top_poc = merged_pocs[0]
                    latest_pushed = max(
                        [str(existing.get("pushed_at") or "")] + [str(p.get("pushed_at") or "") for p in sorted_new + merged_pocs]
                    )
                    existing_insert_time = existing.get("insert_time") or ""
                    ts_candidates = [
                        normalize_cve_push_timestamp(existing.get("last_pushed_at"), fallback=""),
                        normalize_cve_push_timestamp(existing.get("pushed_at"), fallback=existing_insert_time),
                    ] + [
                        normalize_cve_push_timestamp(p.get("pushed_at_time") or p.get("pushed_at"), fallback="")
                        for p in sorted_new + merged_pocs
                    ]
                    latest_pushed_at = max(ts_candidates) if ts_candidates else ""

                    update_fields: Dict[str, Any] = {
                        "poc_repos": merged_pocs,
                        "seen_poc_keys": seen_poc_keys,
                        "poc_count": poc_count,
                        "cve_url": top_poc["html_url"],
                        "pushed_at": latest_pushed,
                        "last_pushed_at": latest_pushed_at,
                        "best_quality_score": top_poc["quality_score"],
                        "risk_flags": top_poc["risk_flags"],
                    }

                    # Backfill missing enrichment for legacy CVE records
                    if not existing.get("severity") or existing.get("severity") == "unknown":
                        meta = self.enrich_cve_metadata(cve_id, default_desc=existing.get("desc") or top_poc["description"])
                        update_fields.update({
                            "severity": meta["severity"],
                            "cvss_score": meta["cvss_score"],
                            "cwes": meta["cwes"],
                            "affected_products": meta["affected_products"],
                            "ghsa_id": meta["ghsa_id"],
                            "intel_source": meta["intel_source"],
                        })
                        if meta["desc"] and (not existing.get("desc") or existing.get("desc") == "暂无官方与仓库描述"):
                            update_fields["desc"] = meta["desc"]

                    if "nuclei_matched" not in existing:
                        nm, nt = self.match_local_nuclei(cve_id)
                        update_fields["nuclei_matched"] = nm
                        update_fields["nuclei_templates"] = nt

                    if "asset_matched_tags" not in existing:
                        update_fields["asset_matched_tags"] = self.match_local_asset_fingerprints([
                            update_fields.get("desc") or existing.get("desc") or "",
                            " ".join(update_fields.get("affected_products") or existing.get("affected_products") or []),
                        ])

                    # Push once only if earlier record had never been delivered and is still within retry window
                    already_notified = existing.get("pushed_notified", True)
                    merged_view = {**existing, **update_fields}
                    if (
                        not already_notified
                        and _is_within_notify_retry_window(existing_insert_time, now_dt)
                        and _should_push_cve(merged_view, top_poc, cve_cfg)
                        and self._push_cve_alert(merged_view, top_poc)
                    ):
                        update_fields["pushed_notified"] = True

                    db.update_one({"cve_name": cve_id}, {"$set": update_fields})
        except Exception as e:
            logger.exception(f"GithubCveMonitorTask Error: {e}")

    def _push_cve_alert(self, doc: Dict[str, Any], top_poc: Dict[str, Any]):
        cve_id = doc["cve_name"]
        sev = str(doc.get("severity") or "unknown").upper()
        score_str = f" (CVSS {doc['cvss_score']})" if doc.get("cvss_score") is not None else ""
        products = ", ".join(doc.get("affected_products") or [])
        asset_tags = ", ".join(doc.get("asset_matched_tags") or [])
        nuclei_note = "已覆盖" if doc.get("nuclei_matched") else "未覆盖"

        lines = [
            f"**CVE 编号**: {cve_id} | **严重级别**: {sev}{score_str}",
            f"**优选 PoC**: {top_poc['html_url']} (★ {top_poc.get('stars', 0)} | 质量分 {top_poc.get('quality_score', 0)})",
        ]
        if products:
            lines.append(f"**受影响组件**: {products}")
        if asset_tags:
            lines.append(f"**命中我方指纹**: {asset_tags}")
        lines.append(f"**本地 Nuclei 模板**: {nuclei_note}")
        lines.append(f"**漏洞描述**: \n{doc.get('desc') or '暂无描述'}")

        title = f"🚨 发现新公开的 {cve_id} Github 利用代码！"
        return ThreatIntelligencePush.push_msg(title, "\n".join(lines) + "\n")


class GithubToolsMonitorTask:
    def __init__(self):
        self.collection = "github_tools_target"

    def _detect_latest_version(
        self, repo_url: str, include_prerelease: bool, stored_etag: str, stored_endpoint: str
    ) -> Tuple[Optional[Dict[str, Any]], bool, bool]:
        """
        3-tier version detection: Release -> Tag -> Default Branch Commit.
        Returns: (version_info | None, not_modified, rate_limited)
        """
        web_repo_url = _api_repo_to_web_url(repo_url)

        # Tier 1: Releases
        rel_etag = stored_etag if stored_endpoint in ("", "release") else None
        resp, rate_limited = _threat_github_get(
            f"{repo_url}/releases",
            params={"per_page": 5},
            etag=rel_etag,
            timeout=(5, 10),
            bucket=BUCKET_CORE,
        )
        if rate_limited:
            return None, False, True
        if resp and resp.not_modified:
            return None, True, False
        if resp and isinstance(resp.data, list) and len(resp.data) > 0:
            chosen = None
            for rel in resp.data:
                if not isinstance(rel, dict):
                    continue
                if rel.get("draft"):
                    continue
                if rel.get("prerelease") and not include_prerelease:
                    continue
                chosen = rel
                break
            if chosen is not None:
                assets = []
                for a in (chosen.get("assets") or [])[:15]:
                    if isinstance(a, dict) and a.get("name") and a.get("browser_download_url"):
                        assets.append({
                            "name": str(a["name"]),
                            "size": int(a.get("size") or 0),
                            "download_url": str(a["browser_download_url"]),
                            "download_count": int(a.get("download_count") or 0),
                        })
                return {
                    "track_mode": "release",
                    "last_tag": str(chosen.get("tag_name") or ""),
                    "last_commit_time": _iso_to_bj_str(chosen.get("published_at") or chosen.get("created_at") or ""),
                    "release_url": str(chosen.get("html_url") or ""),
                    "release_name": str(chosen.get("name") or ""),
                    "release_notes": str(chosen.get("body") or "")[:4000],
                    "release_assets": assets,
                    "is_prerelease": bool(chosen.get("prerelease")),
                    "etag": resp.etag,
                    "etag_endpoint": "release",
                }, False, False

        # Tier 2: Tags fallback (for repos using git tags without GitHub Releases)
        tag_etag = stored_etag if stored_endpoint == "tag" else None
        resp_tag, rate_limited = _threat_github_get(
            f"{repo_url}/tags",
            params={"per_page": 1},
            etag=tag_etag,
            timeout=(5, 10),
            bucket=BUCKET_CORE,
        )
        if rate_limited:
            return None, False, True
        if resp_tag and resp_tag.not_modified:
            return None, True, False
        if resp_tag and isinstance(resp_tag.data, list) and len(resp_tag.data) > 0:
            latest_tag = resp_tag.data[0]
            if isinstance(latest_tag, dict) and latest_tag.get("name"):
                tag_name = str(latest_tag["name"])
                sha = str((latest_tag.get("commit") or {}).get("sha") or "")
                return {
                    "track_mode": "tag",
                    "last_tag": tag_name,
                    "last_commit_time": "",
                    "release_url": f"{web_repo_url}/releases/tag/{tag_name}",
                    "release_name": f"Tag {tag_name}",
                    "release_notes": f"Tag {tag_name} (commit {sha[:7]})" if sha else f"Tag {tag_name}",
                    "release_assets": [],
                    "is_prerelease": False,
                    "etag": resp_tag.etag,
                    "etag_endpoint": "tag",
                }, False, False

        # Tier 3: Default branch commits fallback (e.g. sqlmap / rolling-release repos)
        commit_etag = stored_etag if stored_endpoint == "commit" else None
        resp_commit, rate_limited = _threat_github_get(
            f"{repo_url}/commits",
            params={"per_page": 1},
            etag=commit_etag,
            timeout=(5, 10),
            bucket=BUCKET_CORE,
        )
        if rate_limited:
            return None, False, True
        if resp_commit and resp_commit.not_modified:
            return None, True, False
        if resp_commit and isinstance(resp_commit.data, list) and len(resp_commit.data) > 0:
            latest_c = resp_commit.data[0]
            if isinstance(latest_c, dict) and latest_c.get("sha"):
                sha = str(latest_c["sha"])
                cobj = latest_c.get("commit") or {}
                msg = str(cobj.get("message") or "").strip()
                cdate_raw = (
                    (cobj.get("committer") or {}).get("date")
                    or (cobj.get("author") or {}).get("date")
                    or ""
                )
                return {
                    "track_mode": "commit",
                    "last_tag": f"commit@{sha[:7]}",
                    "last_commit_time": _iso_to_bj_str(cdate_raw),
                    "release_url": str(latest_c.get("html_url") or f"{web_repo_url}/commit/{sha}"),
                    "release_name": msg.splitlines()[0][:120] if msg else f"commit@{sha[:7]}",
                    "release_notes": msg[:4000],
                    "release_assets": [],
                    "is_prerelease": False,
                    "etag": resp_commit.etag,
                    "etag_endpoint": "commit",
                }, False, False

        return None, False, False

    def run(self):
        logger.info("Starting Github Tools Monitor Task...")
        db = utils.conn_db(self.collection)
        targets = list(db.find({}))

        for target in targets:
            repo_url = target.get('repo_url')
            if not repo_url:
                continue

            try:
                include_pre = bool(target.get("include_prerelease", False))
                stored_etag = str(target.get("etag") or "").strip()
                stored_ep = str(target.get("etag_endpoint") or "").strip()

                info, not_modified, rate_limited = self._detect_latest_version(
                    repo_url, include_pre, stored_etag, stored_ep
                )
                if rate_limited:
                    logger.warning("GitHub API rate limit hit in Tools monitor, halting current scan.")
                    break
                if not_modified or not info:
                    continue

                new_tag = info["last_tag"]
                old_tag = target.get('last_tag', '')
                needs_backfill = (
                    'release_notes' not in target
                    or 'release_url' not in target
                    or 'track_mode' not in target
                    or 'release_assets' not in target
                    or (info["etag"] and info["etag"] != stored_etag)
                )

                if new_tag != old_tag or needs_backfill:
                    update_fields = {
                        "last_tag": new_tag,
                        "last_commit_time": info["last_commit_time"] or target.get("last_commit_time", ""),
                        "release_url": info["release_url"],
                        "release_name": info["release_name"],
                        "release_notes": info["release_notes"],
                        "release_assets": info["release_assets"],
                        "track_mode": info["track_mode"],
                        "is_prerelease": info["is_prerelease"],
                        "etag": info["etag"],
                        "etag_endpoint": info["etag_endpoint"],
                    }
                    if new_tag != old_tag:
                        result = db.update_one(
                            {"_id": target["_id"], "last_tag": old_tag},
                            {"$set": update_fields}
                        )
                        if result.modified_count > 0 and old_tag != '':
                            update_log = info["release_notes"] or 'No update log provided.'
                            download_url = info["release_url"]
                            tool_name = repo_url.split('/')[-1]
                            mode_badge = f" [{info['track_mode'].upper()}]" if info["track_mode"] != "release" else ""
                            title = f"🛠️ 工具 [{tool_name}] 发布了新版本{mode_badge}: {new_tag}"
                            body_lines = [
                                f"**地址**: {download_url}",
                                f"**追踪模式**: {info['track_mode']}",
                            ]
                            if info["release_assets"]:
                                asset_links = "\n".join(
                                    f"- [{a['name']}]({a['download_url']})" for a in info["release_assets"][:5]
                                )
                                body_lines.append(f"**下载产物**:\n{asset_links}")
                            body_lines.append(f"**更新日志**:\n{update_log}")
                            ThreatIntelligencePush.push_msg(title, "\n".join(body_lines))
                    else:
                        db.update_one({"_id": target["_id"]}, {"$set": update_fields})
            except Exception as e:
                logger.error(f"Failed to check tool {repo_url}: {e}")


class GithubHackersMonitorTask:
    def __init__(self):
        self.collection = "github_hackers_target"
        self.history_collection = "github_hackers_history"

    def _check_repos(self, target: Dict[str, Any], db, history_db, now_dt: datetime.datetime) -> bool:
        """
        Baseline-diff repository tracking:
        - First run builds `baseline_repos` silently for historical repos (recording/pushing only <24h repos
          for backward compatibility without alert storm).
        - Subsequent runs catch ANY newly visible non-fork repo (including old private repos turned public
          and repos created during downtime).
        Returns True if rate-limited.
        """
        github_id = target["github_id"]
        resp, rate_limited = _threat_github_get(
            f"https://api.github.com/users/{github_id}/repos",
            params={"sort": "pushed", "direction": "desc", "per_page": 30},
            etag=str(target.get("repos_etag") or "").strip() or None,
            timeout=(5, 10),
            bucket=BUCKET_CORE,
        )
        if rate_limited:
            return True
        if not resp or resp.not_modified or not isinstance(resp.data, list):
            return False

        baseline_ready = bool(target.get("repos_baseline_ready"))
        known_repos: Set[str] = {str(r).lower() for r in (target.get("baseline_repos") or []) if r}
        if not baseline_ready:
            # Seed with any historical docs already stored for this researcher
            for hdoc in history_db.find(
                {
                    "$or": [
                        {"owner": {"$regex": f"^{re.escape(github_id)}$", "$options": "i"}},
                        {"full_name": {"$regex": f"^{re.escape(github_id)}/", "$options": "i"}},
                    ]
                },
                {"full_name": 1, "event_type": 1},
            ):
                if hdoc.get("event_type", "repo") == "repo" and hdoc.get("full_name"):
                    known_repos.add(str(hdoc["full_name"]).lower())

        for repo in resp.data:
            if not isinstance(repo, dict) or repo.get("fork"):
                continue
            full_name = str(repo.get("full_name") or "").strip()
            if not full_name:
                continue
            full_lower = full_name.lower()
            if full_lower in known_repos:
                continue

            created_at_raw = str(repo.get("created_at") or "")
            created_at_dt = _iso_to_utc_dt(created_at_raw)
            is_recent_24h = (
                created_at_dt is not None and (now_dt - created_at_dt).total_seconds() <= 24 * 3600
            )

            # During initial baseline build, absorb older historical repos silently (no alert flood)
            if not baseline_ready and not is_recent_24h:
                known_repos.add(full_lower)
                continue

            known_repos.add(full_lower)
            description = str(repo.get("description") or "").strip()
            download_url = str(repo.get("html_url") or f"https://github.com/{full_name}")
            language = str(repo.get("language") or "")
            stargazers_count = int(repo.get("stargazers_count") or 0)
            created_local_str = _iso_to_bj_str(created_at_raw, include_time=True)
            pushed_local_str = _iso_to_bj_str(str(repo.get("pushed_at") or ""), include_time=True)

            legacy_exists = history_db.find_one({
                "full_name": full_name,
                "$or": [{"event_type": "repo"}, {"event_type": {"$exists": False}}],
            })
            if legacy_exists:
                continue

            result = history_db.update_one(
                {"full_name": full_name, "event_type": "repo"},
                {
                    "$setOnInsert": {
                        "event_type": "repo",
                        "full_name": full_name,
                        "owner": github_id,
                        "html_url": download_url,
                        "description": description,
                        "language": language,
                        "stargazers_count": stargazers_count,
                        "created_at": created_local_str,
                        "pushed_at": pushed_local_str,
                        "insert_time": utils.curr_date(),
                    }
                },
                upsert=True,
            )
            if result.upserted_id is not None:
                name = repo.get("name") or full_name.split("/")[-1]
                push_desc = description or "作者未写描述"
                title = f"👨‍💻 研究员 [{github_id}] 发布了新仓库!"
                body = (
                    f"**仓库名称**: {name}\n"
                    f"**项目地址**: {download_url}\n"
                    f"**语言 / Star**: {language or '-'} / ★ {stargazers_count}\n"
                    f"**项目描述**: {push_desc}\n"
                )
                ThreatIntelligencePush.push_msg(title, body)

        db.update_one(
            {"_id": target["_id"]},
            {
                "$set": {
                    "repos_baseline_ready": True,
                    "baseline_repos": sorted(known_repos)[-200:],
                    "repos_etag": resp.etag,
                }
            },
        )
        return False

    def _check_stars(self, target: Dict[str, Any], db, history_db) -> bool:
        """Track newly starred repositories using Accept: application/vnd.github.star+json."""
        github_id = target["github_id"]
        resp, rate_limited = _threat_github_get(
            f"https://api.github.com/users/{github_id}/starred",
            params={"per_page": 20},
            accept=ACCEPT_STAR_JSON,
            etag=str(target.get("stars_etag") or "").strip() or None,
            timeout=(5, 10),
            bucket=BUCKET_CORE,
        )
        if rate_limited:
            return True
        if not resp or resp.not_modified or not isinstance(resp.data, list):
            return False

        baseline_ready = bool(target.get("stars_baseline_ready"))
        known_stars: Set[str] = {str(s).lower() for s in (target.get("baseline_stars") or []) if s}

        for entry in resp.data:
            if not isinstance(entry, dict):
                continue
            repo = entry.get("repo") if isinstance(entry.get("repo"), dict) else entry
            starred_at_raw = str(entry.get("starred_at") or repo.get("pushed_at") or "")
            full_name = str(repo.get("full_name") or "").strip()
            if not full_name:
                continue
            full_lower = full_name.lower()
            if full_lower in known_stars:
                continue

            known_stars.add(full_lower)
            # First run builds baseline silently to prevent historical Star flood
            if not baseline_ready:
                continue

            description = str(repo.get("description") or "").strip()
            html_url = str(repo.get("html_url") or f"https://github.com/{full_name}")
            language = str(repo.get("language") or "")
            stargazers_count = int(repo.get("stargazers_count") or 0)
            starred_local = _iso_to_bj_str(starred_at_raw, include_time=True)

            result = history_db.update_one(
                {"owner": github_id, "full_name": full_name, "event_type": "star"},
                {
                    "$setOnInsert": {
                        "event_type": "star",
                        "owner": github_id,
                        "full_name": full_name,
                        "html_url": html_url,
                        "description": description,
                        "language": language,
                        "stargazers_count": stargazers_count,
                        "starred_at": starred_local,
                        "created_at": starred_local,
                        "insert_time": utils.curr_date(),
                    }
                },
                upsert=True,
            )
            if result.upserted_id is not None:
                title = f"⭐ 研究员 [{github_id}] 关注(Star)了新项目: {full_name}"
                body = (
                    f"**项目地址**: {html_url}\n"
                    f"**语言 / Star**: {language or '-'} / ★ {stargazers_count}\n"
                    f"**项目描述**: {description or '作者未写描述'}\n"
                )
                ThreatIntelligencePush.push_msg(title, body)

        db.update_one(
            {"_id": target["_id"]},
            {
                "$set": {
                    "stars_baseline_ready": True,
                    "baseline_stars": sorted(known_stars)[-200:],
                    "stars_etag": resp.etag,
                }
            },
        )
        return False

    def _check_gists(self, target: Dict[str, Any], db, history_db) -> bool:
        """Track newly published public Gists of a researcher."""
        github_id = target["github_id"]
        resp, rate_limited = _threat_github_get(
            f"https://api.github.com/users/{github_id}/gists",
            params={"per_page": 10},
            etag=str(target.get("gists_etag") or "").strip() or None,
            timeout=(5, 10),
            bucket=BUCKET_CORE,
        )
        if rate_limited:
            return True
        if not resp or resp.not_modified or not isinstance(resp.data, list):
            return False

        baseline_ready = bool(target.get("gists_baseline_ready"))
        known_gists: Set[str] = {str(g) for g in (target.get("baseline_gists") or []) if g}

        for g in resp.data:
            if not isinstance(g, dict):
                continue
            gist_id = str(g.get("id") or "").strip()
            if not gist_id or gist_id in known_gists:
                continue

            known_gists.add(gist_id)
            if not baseline_ready:
                continue

            files_map = g.get("files") or {}
            file_names = list(files_map.keys()) if isinstance(files_map, dict) else []
            first_lang = ""
            if isinstance(files_map, dict):
                for fmeta in files_map.values():
                    if isinstance(fmeta, dict) and fmeta.get("language"):
                        first_lang = str(fmeta["language"])
                        break
            desc = str(g.get("description") or "").strip() or (", ".join(file_names[:4]) or "Public Gist")
            html_url = str(g.get("html_url") or f"https://gist.github.com/{github_id}/{gist_id}")
            created_local = _iso_to_bj_str(str(g.get("created_at") or g.get("updated_at") or ""), include_time=True)
            full_name = f"{github_id}/gist:{gist_id[:10]}"

            result = history_db.update_one(
                {"owner": github_id, "gist_id": gist_id, "event_type": "gist"},
                {
                    "$setOnInsert": {
                        "event_type": "gist",
                        "owner": github_id,
                        "gist_id": gist_id,
                        "full_name": full_name,
                        "html_url": html_url,
                        "description": desc[:300],
                        "language": first_lang,
                        "stargazers_count": 0,
                        "files": file_names[:8],
                        "created_at": created_local,
                        "insert_time": utils.curr_date(),
                    }
                },
                upsert=True,
            )
            if result.upserted_id is not None:
                title = f"📝 研究员 [{github_id}] 发布了公开 Gist!"
                body = (
                    f"**Gist 地址**: {html_url}\n"
                    f"**文件列表**: {', '.join(file_names[:5]) or '-'}\n"
                    f"**描述**: {desc}\n"
                )
                ThreatIntelligencePush.push_msg(title, body)

        db.update_one(
            {"_id": target["_id"]},
            {
                "$set": {
                    "gists_baseline_ready": True,
                    "baseline_gists": sorted(known_gists)[-100:],
                    "gists_etag": resp.etag,
                }
            },
        )
        return False

    def run(self):
        logger.info("Starting Github Hackers Monitor Task...")
        db = utils.conn_db(self.collection)
        history_db = utils.conn_db(self.history_collection)
        cfg = utils.conn_db("system_config").find_one({"_id": "hackers_radar_config"}) or {}

        default_track_repos = cfg.get("track_repos", True)
        default_track_stars = bool(cfg.get("track_stars", False))
        default_track_gists = bool(cfg.get("track_gists", False))

        targets = list(db.find({}))
        now_dt = datetime.datetime.now(datetime.timezone.utc)

        for target in targets:
            github_id = target.get('github_id')
            if not github_id:
                continue

            track_repos = default_track_repos if target.get("track_repos") is None else bool(target.get("track_repos"))
            track_stars = default_track_stars if target.get("track_stars") is None else bool(target.get("track_stars"))
            track_gists = default_track_gists if target.get("track_gists") is None else bool(target.get("track_gists"))

            try:
                if track_repos and self._check_repos(target, db, history_db, now_dt):
                    logger.warning("Rate limit hit while checking repos for %s, halting scan.", github_id)
                    break
                if track_stars and self._check_stars(target, db, history_db):
                    logger.warning("Rate limit hit while checking stars for %s, halting scan.", github_id)
                    break
                if track_gists and self._check_gists(target, db, history_db):
                    logger.warning("Rate limit hit while checking gists for %s, halting scan.", github_id)
                    break
            except Exception as e:
                logger.error(f"Failed to check hacker {github_id}: {e}")


THREAT_CONFIG_MAP = {
    "cve": {
        "config_id": "cve_radar_config",
        "action": CeleryAction.GITHUB_THREAT_CVE,
        "task_cls": GithubCveMonitorTask,
        "name": "CVE 威胁情报监控"
    },
    "tools": {
        "config_id": "tools_radar_config",
        "action": CeleryAction.GITHUB_THREAT_TOOLS,
        "task_cls": GithubToolsMonitorTask,
        "name": "安全工具更新监控"
    },
    "hackers": {
        "config_id": "hackers_radar_config",
        "action": CeleryAction.GITHUB_THREAT_HACKERS,
        "task_cls": GithubHackersMonitorTask,
        "name": "黑客大牛动态监控"
    }
}

LOCK_TIMEOUT_SECONDS = 1800  # 30 分钟超时自愈


def dispatch_threat_task(task_type: str, force: bool = False):
    """
    非阻塞调度派发：通过 MongoDB CAS 锁防重，并将任务投递至 Celery arlgithub 异步队列
    """
    if task_type not in THREAT_CONFIG_MAP:
        return False, f"未知的威胁情报类型: {task_type}"

    meta = THREAT_CONFIG_MAP[task_type]
    config_id = meta["config_id"]
    action = meta["action"]
    db = utils.conn_db("system_config")
    now = time.time()

    conf = db.find_one({"_id": config_id}) or {}
    is_running = conf.get("is_running", False)
    running_since = conf.get("running_since", 0)

    # 僵尸状态自愈检测：如果标记为 running 但已超时，自动释放
    if is_running and (now - running_since > LOCK_TIMEOUT_SECONDS):
        logger.warning(f"Threat task [{task_type}] exceeded lock window ({LOCK_TIMEOUT_SECONDS}s). Auto self-healing.")
        is_running = False

    if is_running and not force:
        return False, f"{meta['name']} 正在后台执行中，请勿重复调度"

    # CAS 原子占锁
    query = {
        "_id": config_id,
        "$or": [
            {"is_running": {"$ne": True}},
            {"running_since": {"$lt": now - LOCK_TIMEOUT_SECONDS}}
        ]
    }
    update = {
        "$set": {
            "is_running": True,
            "running_since": now,
            "last_run_time": now
        }
    }

    if not conf:
        try:
            db.update_one(
                {"_id": config_id},
                {"$setOnInsert": {"enabled": False, "interval": 6}, **update},
                upsert=True,
            )
            acquired = True
        except Exception as exc:
            if getattr(exc, "code", None) == 11000 or exc.__class__.__name__ == "DuplicateKeyError":
                res = db.update_one(query, update)
                acquired = res.modified_count > 0
            else:
                raise
    else:
        # 无论定时或手动 force 触发，均遵循原子互斥锁（仅在未运行或锁超时时抢锁），防并发重跑与重复推送
        res = db.update_one(query, update)
        acquired = res.modified_count > 0

    if not acquired:
        return False, f"{meta['name']} 正在后台执行中，请稍后刷新"

    # 投递至 Celery arlgithub 异步队列
    try:
        from app import celerytask
        task_options = {
            "celery_action": action,
            "data": {
                "name": meta["name"],
                "task_type": task_type,
                "dispatch_time": now
            }
        }
        celery_res = celerytask.arl_github.delay(options=task_options)
        logger.info(f"Dispatched {meta['name']} to Celery arlgithub successfully (id: {celery_res.id})")
        return True, "任务已成功提交至 Celery 后台队列"
    except Exception as e:
        logger.exception(f"Failed to dispatch {meta['name']} to Celery: {e}")
        db.update_one({"_id": config_id}, {"$set": {"is_running": False}})
        return False, f"任务派发失败: {e}"


def run_threat_task_worker(task_type: str):
    """
    Celery Worker 实际执行体：运行监控并在结束后释放 is_running 锁
    """
    if task_type not in THREAT_CONFIG_MAP:
        logger.error(f"Unknown threat task_type in worker: {task_type}")
        return

    meta = THREAT_CONFIG_MAP[task_type]
    config_id = meta["config_id"]
    db = utils.conn_db("system_config")
    start_t = time.time()
    logger.info(f"Celery worker running threat task: {meta['name']}")

    try:
        task_instance = meta["task_cls"]()
        task_instance.run()
    except Exception as e:
        logger.exception(f"Unhandled error in {meta['name']}: {e}")
    finally:
        elapsed = time.time() - start_t
        logger.info(f"Completed {meta['name']}, elapsed: {elapsed:.2f}s. Releasing lock.")
        db.update_one({"_id": config_id}, {"$set": {"is_running": False, "last_finish_time": time.time()}})


def threat_intelligence_scheduler():
    """
    调度器轻量巡检：毫秒级判定周期并异步派发，严禁同步执行阻塞主循环
    """
    now = time.time()
    db = utils.conn_db("system_config")

    for task_type, meta in THREAT_CONFIG_MAP.items():
        try:
            config_id = meta["config_id"]
            conf = db.find_one({"_id": config_id}) or {"enabled": False, "interval": 6}
            if not conf.get("enabled", False):
                continue

            interval_hours = conf.get("interval", 6)
            last_run = conf.get("last_run_time", 0)
            if now - last_run > 3600 * interval_hours:
                success, msg = dispatch_threat_task(task_type)
                if success:
                    logger.info(f"[Scheduler] 成功触发定时调度: {meta['name']}")
                else:
                    logger.debug(f"[Scheduler] 跳过定时调度 {meta['name']}: {msg}")
        except Exception as e:
            logger.error(f"Threat intelligence schedule error for {task_type}: {e}")
