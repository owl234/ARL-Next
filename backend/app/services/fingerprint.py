import hashlib
from .expr import (
    parse_expression,
    evaluate_expression,
    unquote_string,
    is_bad_clause_content,
    extract_required_literals,
)

# 缓存，避免重复解析
parsed_cache = {}
_TEXT_FIELDS = ('body', 'header', 'title')


def _score_disjunction(disj: dict):
    """给必现字面量析取集打分：候选字面量越少、最短字面量越长，过滤区分度越高。"""
    all_lits = [lit for vals in disj.values() for lit in vals]
    if not all_lits:
        return (10**9, 0)
    return (len(all_lits), -min(len(lit) for lit in all_lits))


class FingerPrint:
    def __init__(self, app_name: str, human_rule: str):
        self.app_name = app_name
        self.human_rule = human_rule
        self.parsed = None
        # True 表示该规则无法提取安全的必现文本字面量，不能走 AC 短路预筛
        self.has_not_or_regex = False
        self.literals = {'body': set(), 'header': set(), 'title': set()}

    def _extract_required_disjunction(self, parsed):
        """
        布尔代数完备的必要字面量提取：
        返回 dict[field -> set[str]]，含义为“若节点求值为 True，则集合中至少有一个字面量
        必在对应文本字段中出现”；无法保证必要条件时返回 None（绝不误短路）。
        """
        if isinstance(parsed, str) or not isinstance(parsed, list) or not parsed:
            return None

        if len(parsed) == 1:
            return self._extract_required_disjunction(parsed[0])

        if len(parsed) == 2:
            if parsed[0] == '!':
                return None
            return self._extract_required_disjunction(parsed[1])

        if len(parsed) >= 3 and len(parsed) % 2 == 1:
            op_mid = parsed[1]
            if op_mid == '||':
                merged = {'body': set(), 'header': set(), 'title': set()}
                for i in range(0, len(parsed), 2):
                    branch = self._extract_required_disjunction(parsed[i])
                    if not branch:
                        return None
                    for field in _TEXT_FIELDS:
                        merged[field].update(branch.get(field, ()))
                return merged if any(merged.values()) else None

            if op_mid == '&&':
                best = None
                for i in range(0, len(parsed), 2):
                    branch = self._extract_required_disjunction(parsed[i])
                    if branch:
                        if best is None or _score_disjunction(branch) < _score_disjunction(best):
                            best = branch
                return best

            if len(parsed) == 3:
                var, op, val = parsed[0], parsed[1], parsed[2]
                if not isinstance(var, str) or var not in _TEXT_FIELDS:
                    return None
                if op in ('=', '=='):
                    if isinstance(val, str) and val.startswith('"') and val.endswith('"'):
                        if is_bad_clause_content(var, val):
                            return None
                        clean_val = unquote_string(val).lower()
                        if len(clean_val) >= 2:
                            return {var: {clean_val}}
                    elif isinstance(val, str) and not is_bad_clause_content(var, val):
                        clean_val = val.lower()
                        if len(clean_val) >= 2:
                            return {var: {clean_val}}
                    return None
                if op in ('~=', '~'):
                    if is_bad_clause_content(var, val):
                        return None
                    raw_pat = (
                        unquote_string(val)
                        if isinstance(val, str) and val.startswith('"') and val.endswith('"')
                        else str(val)
                    )
                    anchors = extract_required_literals(raw_pat)
                    if anchors:
                        return {var: set(anchors)}
                    return None
                # '!=' 等否定操作符不提供正向必现字面量
                return None

        return None

    def _extract(self, parsed):
        disj = self._extract_required_disjunction(parsed)
        if not disj or not any(disj.values()):
            self.has_not_or_regex = True
            self.literals = {'body': set(), 'header': set(), 'title': set()}
            return
        self.has_not_or_regex = False
        self.literals = {k: set(disj.get(k, ())) for k in _TEXT_FIELDS}

    def identify(self, variables: dict) -> bool:
        if self.parsed is None:
            self.build_parsed()

        if self.parsed is False:
            return False

        return evaluate_expression(self.parsed, variables)

    def build_parsed(self):
        rule_hash = hashlib.md5(self.human_rule.encode()).hexdigest()
        if rule_hash in parsed_cache:
            cached_data = parsed_cache[rule_hash]
            self.parsed = cached_data['parsed']
            self.has_not_or_regex = cached_data['has_not_or_regex']
            self.literals = {k: set(v) for k, v in cached_data['literals'].items()}
        else:
            try:
                self.parsed = parse_expression(self.human_rule)
                self._extract(self.parsed)
            except Exception as e:
                from app.utils import get_logger
                get_logger().warning(f"Failed to parse rule {self.app_name}: {e}")
                self.parsed = False
                self.has_not_or_regex = True
            parsed_cache[rule_hash] = {
                'parsed': self.parsed,
                'has_not_or_regex': self.has_not_or_regex,
                'literals': {k: set(v) for k, v in self.literals.items()}
            }
