"""Web 正文 Simhash 计算辅助模块（单一事实源，供 fetchSite 与泛解析对照共用）。

策略：
1. 常规正文（<= 256 KiB）沿用 simhash.Simhash 原算法，与存量站点监控数据逐比特兼容；
2. 超大正文（> 256 KiB）不截断头尾，采用 100% 全文覆盖的中英文词/双字级 + 8 字节直方图
   64-bit Simhash 算法，完整保留中间正文变动检测能力，并将 10 MiB 级正文耗时收敛至百毫秒级。
"""

import hashlib
import re
from collections import Counter

try:
    import simhash as _simhash_lib
except ImportError:
    _simhash_lib = None

SIMHASH_LEGACY_MAX_CHARS = 256 * 1024
_FULL_SIMHASH_TOKEN_RE = re.compile(r'[\u4e00-\u9fff]{2}|[a-z0-9_]{2,16}')


def compute_full_body_simhash(text: str) -> int:
    """对任意长度文本执行零截断全文 64-bit Simhash（8-Byte Histogram 向量化累加）。"""
    if not text:
        return 0

    lowered = text.lower()
    tokens = _FULL_SIMHASH_TOKEN_RE.findall(lowered)
    if not tokens:
        # 极端兜底：纯符号或极短文本按 4 字符无重叠分块，保证仍能产出稳定指纹
        compact = "".join(lowered.split())
        if not compact:
            return 0
        tokens = [compact[i:i + 4] for i in range(0, len(compact), 4)]

    counts = Counter(tokens)
    b0 = [0] * 256
    b1 = [0] * 256
    b2 = [0] * 256
    b3 = [0] * 256
    b4 = [0] * 256
    b5 = [0] * 256
    b6 = [0] * 256
    b7 = [0] * 256
    blake2b = hashlib.blake2b

    for tok, weight in counts.items():
        digest = blake2b(tok.encode("utf-8", "ignore"), digest_size=8).digest()
        b0[digest[0]] += weight
        b1[digest[1]] += weight
        b2[digest[2]] += weight
        b3[digest[3]] += weight
        b4[digest[4]] += weight
        b5[digest[5]] += weight
        b6[digest[6]] += weight
        b7[digest[7]] += weight

    result = 0
    for byte_idx, bucket in enumerate((b0, b1, b2, b3, b4, b5, b6, b7)):
        bit_base = byte_idx * 8
        for bit in range(8):
            mask = 1 << bit
            acc = 0
            for byte_val in range(256):
                weight_sum = bucket[byte_val]
                if weight_sum:
                    acc += weight_sum if (byte_val & mask) else -weight_sum
            if acc > 0:
                result |= 1 << (bit_base + bit)

    return result


def compute_body_simhash(text: str) -> str:
    """计算站点正文 64-bit Simhash 字符串；异常时安全回退为空字符串。"""
    if not text:
        return ""
    try:
        if not isinstance(text, str):
            text = str(text)
        if len(text) <= SIMHASH_LEGACY_MAX_CHARS and _simhash_lib is not None:
            return str(_simhash_lib.Simhash(text).value)
        return str(compute_full_body_simhash(text))
    except Exception:
        return ""
