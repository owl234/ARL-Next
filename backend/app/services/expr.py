import re
import threading
import time
from contextlib import contextmanager
from functools import lru_cache
try:
    from re import _parser as _sre_parse
except ImportError:  # pragma: no cover - Python < 3.11 fallback
    import sre_parse as _sre_parse

try:
    import regex as _regex_engine
    HAS_REGEX_TIMEOUT = True
except ImportError:  # pragma: no cover - fallback when regex package is absent
    _regex_engine = re
    HAS_REGEX_TIMEOUT = False

from app.utils import get_logger
from pyparsing import CaselessLiteral, Word, alphas,\
    nums, QuotedString, Group,ParserElement, infixNotation, opAssoc, ParseException

ParserElement.enablePackrat()


logger = get_logger()
if not HAS_REGEX_TIMEOUT:
    logger.warning("Optional 'regex' package not installed; falling back to stdlib 're' without per-match timeout.")

# 定义操作符
equals = CaselessLiteral("=")
contains = CaselessLiteral("==")
not_contains = CaselessLiteral("!=")
regex_match = CaselessLiteral("~=") | CaselessLiteral("~")
and_op = CaselessLiteral("&&")
or_op = CaselessLiteral("||")
not_op = CaselessLiteral("!")

# 定义变量和值的语法
variable = Word(alphas + "_")

integer = Word(nums)

escape_char = "\\"
quoted_string = QuotedString('"', escChar=escape_char, unquoteResults=False)

# 允许未被双引号包裹的普通字符作为 value（比如 body=X_FIB_Register）以最大化语法兼容性
bare_word = Word(alphas + nums + "_-")
value = quoted_string | integer | bare_word


# 归拢所有的比较操作符，将长操作符置于短操作符之前防止 eager matching 截断
comparison_op = contains | not_contains | regex_match | equals
atom_expr = Group(variable + comparison_op + value) | Group(not_op + variable)

# 定义表达式语法
bool_expr = infixNotation(
    atom_expr,
    [
        (not_op, 1, opAssoc.RIGHT),
        (and_op, 2, opAssoc.LEFT),
        (or_op, 2, opAssoc.LEFT),
    ]
)


# 正则安全与预算边界常量（用于规避超大正文下的回溯耗时失控）
# 200ms 单次硬超时兼顾低配多核多线程 GIL 调度抖动（避免正常短正则误超时）与恶意回溯硬截断
REGEX_MATCH_TIMEOUT_SECONDS = 0.2
FINGERPRINT_REGEX_BUDGET_SECONDS = 1.5
REGEX_MAX_BODY_CHARS = 512 * 1024
REGEX_BODY_HEAD_CHARS = 384 * 1024
REGEX_BODY_TAIL_CHARS = 128 * 1024

_regex_budget_local = threading.local()


class RegexBudget:
    """线程隔离的单站点正则执行预算与文本窗口缓存。"""

    def __init__(self, budget_seconds: float = FINGERPRINT_REGEX_BUDGET_SECONDS,
                 per_match_timeout: float = REGEX_MATCH_TIMEOUT_SECONDS):
        self.budget_seconds = max(0.01, float(budget_seconds))
        self.per_match_timeout = max(0.005, float(per_match_timeout))
        self.elapsed = 0.0
        self.exhausted = False
        self.current_rule = ""
        self.timeout_count = 0
        self.timed_out_rules = []
        self._slice_cache_id = None
        self._slice_cache_text = None

    def get_sliced_text(self, text: str) -> str:
        if len(text) <= REGEX_MAX_BODY_CHARS:
            return text
        tid = id(text)
        if self._slice_cache_id == tid and self._slice_cache_text is not None:
            return self._slice_cache_text
        sliced = slice_regex_text(text)
        self._slice_cache_id = tid
        self._slice_cache_text = sliced
        return sliced

    def record_timeout(self, pattern: str):
        self.timeout_count += 1
        label = self.current_rule or pattern[:60]
        if label not in self.timed_out_rules and len(self.timed_out_rules) < 10:
            self.timed_out_rules.append(label)


def slice_regex_text(
    text: str,
    max_chars: int = REGEX_MAX_BODY_CHARS,
    head_chars: int = REGEX_BODY_HEAD_CHARS,
    tail_chars: int = REGEX_BODY_TAIL_CHARS,
) -> str:
    """超大正文送入正则前取头尾双端窗口，保留 <head> 与 </body> 尾部脚本/页脚特征。"""
    if not isinstance(text, str):
        text = str(text)
    if len(text) <= max_chars:
        return text
    if tail_chars <= 0:
        return text[:head_chars]
    return text[:head_chars] + "\n" + text[-tail_chars:]


@contextmanager
def regex_budget_scope(
    budget_seconds: float = FINGERPRINT_REGEX_BUDGET_SECONDS,
    per_match_timeout: float = REGEX_MATCH_TIMEOUT_SECONDS,
):
    prev = getattr(_regex_budget_local, "budget", None)
    budget = RegexBudget(budget_seconds=budget_seconds, per_match_timeout=per_match_timeout)
    _regex_budget_local.budget = budget
    try:
        yield budget
    finally:
        _regex_budget_local.budget = prev


@lru_cache(maxsize=150000)
def get_compiled_pattern(pattern):
    return _regex_engine.compile(pattern, _regex_engine.IGNORECASE)


# 定义操作符
def safe_regex_match(pattern, text):
    budget = getattr(_regex_budget_local, "budget", None)
    if budget is not None and budget.exhausted:
        return False

    try:
        clean_pat = str(pattern).strip('"')
        compiled_pat = get_compiled_pattern(clean_pat)
        raw_text = text if isinstance(text, str) else str(text)
        target_text = budget.get_sliced_text(raw_text) if budget is not None else slice_regex_text(raw_text)

        if budget is not None:
            remaining = budget.budget_seconds - budget.elapsed
            if remaining <= 0:
                budget.exhausted = True
                return False
            timeout_sec = min(budget.per_match_timeout, remaining)
        else:
            timeout_sec = REGEX_MATCH_TIMEOUT_SECONDS

        t0 = time.perf_counter()
        try:
            if HAS_REGEX_TIMEOUT:
                matched = bool(compiled_pat.search(target_text, timeout=timeout_sec))
            else:
                matched = bool(compiled_pat.search(target_text))
        except TimeoutError:
            if budget is not None:
                budget.record_timeout(clean_pat)
            matched = False
        finally:
            if budget is not None:
                budget.elapsed += time.perf_counter() - t0
                if budget.elapsed >= budget.budget_seconds:
                    budget.exhausted = True
        return matched
    except Exception:
        return False

def str_contains(needle, haystack):
    if isinstance(needle, str) and isinstance(haystack, str):
        return needle.lower() in haystack.lower()
    return needle in haystack


def str_not_contains(needle, haystack):
    if isinstance(needle, str) and isinstance(haystack, str):
        return needle.lower() not in haystack.lower()
    return needle not in haystack


def str_equals(x, y):
    if isinstance(x, str) and isinstance(y, str):
        return x.lower() == y.lower()
    return x == y


operators = {
    '==': str_equals,
    '!=': str_not_contains,
    '=': str_contains,
    '~=': safe_regex_match,
    '~': safe_regex_match,
    '!': lambda x: not x,
    '&&': lambda x, y: x and y,
    '||': lambda x, y: x or y
}


# 对双引号包裹的字符串进行 unquote
def unquote_string(s):
    # 去掉引号
    s = s[1:-1]

    # 处理转义字符
    s = s.replace('\\\\', '\\')
    s = s.replace('\\n', '\n')
    s = s.replace('\\t', '\t')
    s = s.replace('\\r', '\r')
    s = s.replace('\\"', '"')

    return s


REGEX_INDICATOR = re.compile(r"(\(\?:|\[[a-zA-Z0-9_\-\\\\.]{3,}\]|\\[dws]\+|\.\*|\.\+|\\b|\(\?[iIsSmMxX]\))")

# 过于高频的通用网页片段，不作为正则 AC 预筛锚点，避免高频误唤醒
_GENERIC_REGEX_ANCHORS = frozenset({
    "http", "https", "http://", "https://", "www.", ".js", ".css", ".png",
    ".jpg", ".svg", ".ico", ".php", ".html", ".htm", ".min.js", ".com", ".net",
    ".org", "script", "meta", "link", "href", "src", "content", "type", "name",
    "class", "style", "div", "span", "body", "head", "title", "html", "text",
    "/wp-content/", "/wp-content/plugins/", "/wp-content/themes/", "/assets/",
    "/static/", "/js/", "/css/", "cdn.", "version", "ver=", "jquery",
})


_HTML_BOILERPLATE_RE = re.compile(
    r'^[\s<>/="\'\-.,:;?]*'
    r'(?:(?:div|span|script|link|meta|ul|li|ol|a|p|img|svg|html|head|body|form|input|button|style|'
    r'class|id|href|src|rel|type|name|content|value|title|data|alt|lang|charset|http|https|www|text|css|js|min|ver)'
    r'[\s<>/="\'\-.,:;?]*)+$'
)


def _is_good_regex_anchor(anchor: str) -> bool:
    if len(anchor) < 3:
        return False
    if anchor in _GENERIC_REGEX_ANCHORS:
        return False
    if not any(ch.isalnum() for ch in anchor):
        return False
    return True


def _anchor_priority_key(alts):
    """优先选单分支、非纯 HTML 模板骨架词（如 `<div class=`）、且最短锚点最长的候选。"""
    boilerplate_penalty = 1 if any(_HTML_BOILERPLATE_RE.match(a) for a in alts) else 0
    return (boilerplate_penalty, len(alts), -min(len(a) for a in alts))


def _extract_subpat_anchors(subpat):
    """从正则 AST 中提取保守的必要字面量析取集（列表内任意一个未出现则正则必不匹配）。"""
    candidates = []
    lit_buf = []

    def flush_lit():
        nonlocal lit_buf
        if lit_buf:
            s = "".join(lit_buf).lower()
            lit_buf = []
            if _is_good_regex_anchor(s):
                candidates.append([s])

    for op, av in subpat:
        op_name = str(op).split(".")[-1]
        if op_name == "LITERAL":
            lit_buf.append(chr(av))
        else:
            flush_lit()
            if op_name == "SUBPATTERN":
                inner = _extract_subpat_anchors(av[3])
                if inner:
                    candidates.append(inner)
            elif op_name in ("MAX_REPEAT", "MIN_REPEAT"):
                min_c, _max_c, item = av
                if min_c >= 1:
                    inner = _extract_subpat_anchors(item)
                    if inner:
                        candidates.append(inner)
            elif op_name == "BRANCH":
                _, branches = av
                merged = []
                ok = True
                for branch in branches:
                    b_anchors = _extract_subpat_anchors(branch)
                    if not b_anchors:
                        ok = False
                        break
                    merged.extend(b_anchors)
                if ok and merged:
                    uniq = list(dict.fromkeys(merged))
                    if len(uniq) <= 8:
                        candidates.append(uniq)
            elif op_name == "ASSERT":
                inner = _extract_subpat_anchors(av[1])
                if inner:
                    candidates.append(inner)
    flush_lit()

    if not candidates:
        return None
    candidates.sort(key=_anchor_priority_key)
    return candidates[0]


@lru_cache(maxsize=150000)
def extract_required_literals(pattern: str):
    """提取正则匹配的必现小写字面量元组（OR 关系）；无法安全提取时返回 None。"""
    try:
        clean_pat = str(pattern).strip('"')
        parsed = _sre_parse.parse(clean_pat, re.IGNORECASE)
        anchors = _extract_subpat_anchors(parsed)
        return tuple(anchors) if anchors else None
    except Exception:
        return None


def preprocess_expression(expr: str) -> str:
    """
    [指纹规则预处理器]
    1. 自动重映射变量: 比如将 server="xxx" 转换为 header="xxx"（在 ARL 中 Server 通常也包含在 Header 中），
       从而避免 Unknown variable 报错并能有效比对。
    2. 解决嵌套双引号冲突: 匹配 body="<a href="http://...">" 形式的不规范双引号，将内部嵌套的引号进行反斜杠转义。
    3. 自动识别伪正则: 历史遗留规则中常有将正则直接包裹在 ="" 中（如 server: nginx(?:/([\\d.]+))?），
       自动提升为 ~= 正则操作符，彻底激活失效规则。
    """
    # 1. 变量映射
    expr = re.sub(r'\bserver\s*(=|==|!=|~=|~)\s*', r'header\1', expr)

    # 2. 引号转义处理与正则操作符提升
    pattern = r'\b([a-zA-Z0-9_\-]+)\s*(=|==|!=|~=|~)\s*"'
    pos = 0
    result = []
    
    while True:
        match = re.search(pattern, expr[pos:])
        if not match:
            result.append(expr[pos:])
            break
            
        start_idx = pos + match.start()
        result.append(expr[pos:start_idx])
        
        var_name = match.group(1)
        op = match.group(2)
        
        rem = expr[pos + match.end():]
        close_pat = r'"(?:\s*\)*\s*(?:\|\||&&)\s*\(*\s*[a-zA-Z0-9_\-]+\s*(?:=|==|!=|~=|~)\s*"|$)'
        close_match = re.search(close_pat, rem)
        if close_match:
            close_quote_idx = close_match.start()
            content = rem[:close_quote_idx]
            content_cleaned = content.replace('\\"', '"').replace('"', '\\"')
            if op in ('=', '==') and REGEX_INDICATOR.search(content_cleaned):
                op = '~='
            result.append(f'{var_name}{op}"{content_cleaned}"')
            pos = pos + match.end() + close_quote_idx + 1
        else:
            last_quote_idx = rem.rfind('"')
            if last_quote_idx != -1:
                content = rem[:last_quote_idx]
                content_cleaned = content.replace('\\"', '"').replace('"', '\\"')
                if op in ('=', '==') and REGEX_INDICATOR.search(content_cleaned):
                    op = '~='
                result.append(f'{var_name}{op}"{content_cleaned}"')
                result.append(rem[last_quote_idx + 1:])
                pos = pos + match.end() + len(rem)
            else:
                result.append(expr[start_idx:pos + match.end()])
                pos = pos + match.end()
                
    return "".join(result)


# 解析表达式
def parse_expression(expression):
    expression = preprocess_expression(expression)
    result = bool_expr.parseString(expression, parseAll=True)
    return result.as_list()


DANGEROUS_STOPWORDS = {
    # 1. HTML meta & common attributes
    "description", "image", "content", "name", "author", "version", 
    "platform", "generator", "publisher", "copyright", "title", 
    "viewport", "keywords", "application-name", "default", "icon", 
    "text", "style", "main", "admin", "index", "user", "password", 
    "submit", "button", "footer", "header", "wrapper", "unclosed string",
    "var json = json.parse", "powered-by", "progid", "web_author", "designer",
    "username", "email", "search", "robots", "refresh", "expires",
    
    # 2. Generic JS code / URL patterns
    "window.location", "location.href", "document.location", "shortcut icon",
    "product", "framwork", "convert", "theme", "host", "server", "download",
    "reporter", "action.php", "plugins", "modules", "redirect", "baseurl", "list",
    "<span>no</span>", "fastjson",
    
    # 3. Generic login/index file names as body clause
    "login.jsp", "login.php", "login.aspx", "admin.php", "index.php", "index.html",
    "default.aspx", "home.php", "index.jsp", "index.do", "home.html", "about",
    "contact", "search", "help", "faq", "error", "404", "500", "forbidden",
    
    # 4. Generic Chinese phrases / error page text
    "入口校验失败", "没有找到站点", "可能原因", "cdn产品", "web服务",
    "检查端口是否正确", "/login", "系统自动生成", "扫码登录更安全",
    "站点创建成功", "文件服务器", "网络准入", "360", "3600防火墙", "防火墙", "防病毒",
    "主账套", "天融信", "广联达", "孚盟云", "明源云", "管理员",
    
    # 5. Short tokens
    "dns", "nas", "vpn", "crm", "cms", "vue", "ext", "iam", "prd",
    "vdi", "vwo", "ywa", "aui", "ce2", "uet", "spr", "h3c", "ait",
    "cws", "jit", "jqt", "llc", "lli", "nps", "usm", "vop", "wcm", "wwp",
    "a1", "_pa", "=fs", "sp=", "atom", "boei", "divi"
}


GENERIC_HEADER_EXACT = {
    # 通用 Content-Type，不具备独立 CMS / 产品辨识度
    "content-type: text/plain", "content-type: text/html",
    "content-type: application/octet-stream", "content-type: text/css",
    "content-type: application/javascript", "content-type: text/javascript",
    "content-type: application/json", "content-type: text/xml",
    "content-type: application/xml",
    # 通用传输与连接头
    "connection: keep-alive", "connection: close",
    "transfer-encoding: chunked", "accept-ranges: bytes",
    # 基础缓存与安全防嗅探头
    "pragma: no-cache", "cache-control: no-cache", "cache-control: private",
    "cache-control: no-store", "cache-control: max-age=0",
    "vary: accept-encoding", "vary: user-agent",
    "x-content-type-options: nosniff"
}


def is_bad_clause_content(var: str, val: str) -> bool:
    var_lower = str(var).lower()
    val_clean = unquote_string(val) if isinstance(val, str) and val.startswith('"') and val.endswith('"') else str(val)
    val_lower = val_clean.strip().lower()
    
    if val_lower in DANGEROUS_STOPWORDS:
        return True
    if var_lower in ("body", "title") and len(val_clean.strip()) <= 2:
        return True
    if var_lower == "body" and val_clean.strip().isdigit() and len(val_clean.strip()) <= 4:
        return True
    if var_lower == "header":
        # 规范化 Header 空格（抹平冒号前后多余空格及连续空白，规避类似 content-length : 19 或 content-type:   text/plain 的空格绕过）
        val_norm = re.sub(r'\s*:\s*', ': ', val_lower)
        val_norm = re.sub(r'\s+', ' ', val_norm).strip()

        # 1. 拦截完全通用的协议头
        if val_norm in GENERIC_HEADER_EXACT:
            return True
        # 2. 拦截单独以 Content-Length 长度作为独立条件的泛化规则（如 content-length: 19）
        if val_norm.startswith("content-length:") and val_norm[15:].strip().isdigit():
            return True
        # 3. 拦截仅有 Header Key 无实际 Value 的极短/泛化原子条件
        if val_norm.rstrip(":") in ("content-type", "content-length", "connection", "server", "host", "date", "accept", "cookie"):
            return True
        if len(val_clean.strip()) <= 2:
            return True
    return False


#  递归求值
def evaluate_expression(parsed, variables):
    if isinstance(parsed, str):
        if parsed in variables:
            return variables[parsed]
        elif parsed.startswith('"'):
            return unquote_string(parsed)
        else:
            # 优雅降级：遇到任何未定义的变量，隐式返回空字符串
            return ""

    elif len(parsed) == 1:
        return evaluate_expression(parsed[0], variables)
    elif len(parsed) == 2:
        return operators[parsed[0]](evaluate_expression(parsed[1], variables))
    elif len(parsed) == 3:
        var = parsed[0]
        op = parsed[1]
        val = parsed[2]
        if op == '&&':
            left_val = evaluate_expression(var, variables)
            return bool(left_val) and bool(evaluate_expression(val, variables))
        if op == '||':
            left_val = evaluate_expression(var, variables)
            return bool(left_val) or bool(evaluate_expression(val, variables))
        # 引擎层安全防御：若原子条件为泛化停用词或极短无意义词，直接判定不匹配
        if op in ('=', '==', '~=', '~') and is_bad_clause_content(var, val):
            return False
        return operators[op](evaluate_expression(val, variables), evaluate_expression(var, variables))
    elif len(parsed) > 3 and len(parsed) % 2 == 1:
        val = evaluate_expression(parsed[0], variables)
        for i in range(1, len(parsed), 2):
            op = parsed[i]
            if op == '&&' and not val:
                return False
            if op == '||' and val:
                return True
            next_val = evaluate_expression(parsed[i+1], variables)
            val = operators[op](val, next_val)
        return val



def evaluate(expression, variables):
    parsed = parse_expression(expression)
    return evaluate_expression(parsed, variables)


def _check_expression(expression):
    variables = {
        'body': "",
        'header': "",
        'title': "",
        'icon_hash': ""
    }
    try:
        parsed = parse_expression(expression)
        
        # 检查是否全部由垃圾停用词构成
        def extract_atoms(node):
            atoms = []
            if isinstance(node, list):
                if len(node) == 3 and isinstance(node[0], str) and isinstance(node[1], str):
                    atoms.append((node[0], node[1], node[2]))
                else:
                    for child in node:
                        atoms.extend(extract_atoms(child))
            return atoms
            
        atoms = extract_atoms(parsed)
        if atoms:
            all_bad = all(is_bad_clause_content(a[0], a[2]) for a in atoms)
            if all_bad:
                raise ValueError(f"规则包含高危泛化词/无意义原子条件，已拦截: {expression}")
            for _, op, val in atoms:
                if op in ('~=', '~'):
                    raw_pat = unquote_string(val) if isinstance(val, str) and val.startswith('"') and val.endswith('"') else str(val)
                    clean_pat = str(raw_pat).strip('"')
                    try:
                        get_compiled_pattern(clean_pat)
                    except Exception as re_err:
                        raise ValueError(f"Invalid regex pattern '{clean_pat}': {re_err}")

        return evaluate_expression(parsed, variables)
    except ParseException as e:
        raise ValueError(f"Invalid expression: {expression}  exception: {e}")
    except ValueError as e:
        raise e
    except Exception as e:
        raise ValueError(f"Error evaluating expression: {expression} exception: {e}")


def check_expression(expression):
    try:
        _check_expression(expression)
        return True
    except ValueError as e:
        logger.error(e)
        return False


def check_expression_with_error(expression):
    try:
        _check_expression(expression)
        return True, None
    except ValueError as e:
        return False, e


